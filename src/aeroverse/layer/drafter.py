"""Ask the model to draft a semantic layer from the schema and a profile of the data.

The drafter sees the mart tables, statistics for every column and a few sample rows. It never
sees the business definitions, the curated layer, any question or any reference SQL: it is given
only the database and its own prompts.

The layer is drafted in three steps (ontology and dimensions; metrics and synonyms; joins and
rules). Each reply is YAML, checked with the same models as every layer, together with the steps
before it, and gets a limited number of repair attempts.
"""

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
import yaml

from aeroverse.config import RunConfig, Setup
from aeroverse.context.builders import PROMPTS, schema_block
from aeroverse.errors import LayerError, LLMError, ValidationError
from aeroverse.layer.loader import build_layer, layer_files, load_layer
from aeroverse.llm.cache import ResponseCache
from aeroverse.llm.client import (
    CHARS_PER_TOKEN,
    LLMClient,
    LLMRequest,
    Transport,
    generate_checked,
)
from aeroverse.logging import get_logger
from aeroverse.marts.schema import Schema, Table, read_schema

log = get_logger(__name__)

DRAFT_FILE = "layer.yaml"
INPUT_FILE = "input.txt"  # the data profile the model was shown, kept for audit
SYSTEM_PROMPT = "draft_system.txt"
VALUE_WIDTH = 60
# Used only to forecast cost: the reply of one step, including thinking.
ASSUMED_OUTPUT_TOKENS = 8000


@dataclass(frozen=True)
class Step:
    name: str
    sections: tuple[str, ...]
    prompt: str  # file under context/prompts


STEPS = (
    Step("ontology and dimensions", ("tables", "dimensions"), "draft_1_ontology.txt"),
    Step("metrics and synonyms", ("metrics",), "draft_2_metrics.txt"),
    Step("joins and rules", ("joins", "rules"), "draft_3_joins_rules.txt"),
)


@dataclass(frozen=True)
class DraftReport:
    path: Path
    model: str
    replies: tuple[int, ...]  # per step; more than one means a repair
    entries: int
    cost_usd: float


def _short(value: object) -> str:
    text = "NULL" if value is None else " ".join(str(value).split())
    return text if len(text) <= VALUE_WIDTH else text[: VALUE_WIDTH - 3] + "..."


def column_statistics(con: duckdb.DuckDBPyConnection, table: Table, top: int) -> str:
    """Distinct count, null rate, smallest, largest and most frequent values of every column."""
    rows = con.execute(f'SELECT count(*) FROM "{table.name}"').fetchone()[0]
    lines = [
        f"STATISTICS FOR {table.name} ({rows} rows)",
        "column | distinct | null rate | min | max | most frequent values (rows)",
    ]
    for column, _ in table.columns:
        name = f'"{column}"'
        distinct, filled, low, high = con.execute(
            f"SELECT count(DISTINCT {name}), count({name}), min({name}), max({name}) "
            f'FROM "{table.name}"'
        ).fetchone()
        frequent = con.execute(
            f'SELECT {name}, count(*) AS n FROM "{table.name}" WHERE {name} IS NOT NULL '
            f"GROUP BY 1 ORDER BY n DESC, 1 LIMIT {int(top)}"
        ).fetchall()
        missing = (rows - filled) / rows if rows else 0.0
        values = ", ".join(f"{_short(value)} ({count})" for value, count in frequent)
        lines.append(
            f"{column} | {distinct} | {missing:.4f} | {_short(low)} | {_short(high)} | {values}"
        )
    return "\n".join(lines)


def sample_rows(con: duckdb.DuckDBPyConnection, table: Table, count: int) -> str:
    """A few rows spread over the table, the same ones every time."""
    columns = ", ".join(f'"{name}"' for name, _ in table.columns)
    rows = con.execute(
        f'SELECT {columns} FROM "{table.name}" ORDER BY hash({columns}), {columns} '
        f"LIMIT {int(count)}"
    ).fetchall()
    lines = [f"SAMPLE ROWS OF {table.name}", " | ".join(table.column_names)]
    lines += [" | ".join(_short(value) for value in row) for row in rows]
    return "\n".join(lines)


def draft_input(schema: Schema, database: Path, *, samples: int, top: int) -> str:
    """Everything the model is told about the data."""
    blocks = [schema_block(schema)]
    with duckdb.connect(str(database), read_only=True) as con:
        for table in schema.values():
            blocks.append(column_statistics(con, table, top))
            if samples:
                blocks.append(sample_rows(con, table, samples))
    return "\n\n".join(blocks)


def _dump(document: Mapping[str, Any]) -> str:
    # Through JSON so that dates and the like become plain strings.
    plain = json.loads(json.dumps(document, default=str))
    return yaml.safe_dump(plain, sort_keys=False, width=100, allow_unicode=True)


def _prompt_text(name: str) -> str:
    return (PROMPTS / name).read_text(encoding="utf-8")


def step_request(model: str, step: Step, data: str, earlier: Mapping[str, Any]) -> LLMRequest:
    parts = [data]
    if earlier:
        parts.append(f"ENTRIES FROM EARLIER STEPS\n{_dump(earlier)}")
    parts.append(_prompt_text(step.prompt))
    return LLMRequest(
        model=model,
        system=_prompt_text(SYSTEM_PROMPT),
        prompt="\n\n".join(parts),
        mime_type="text/plain",
    )


def _parse_yaml(text: str) -> dict[str, Any]:
    body = text.strip()
    fenced = re.fullmatch(r"```(?:ya?ml)?\s*(.*?)\s*```", body, flags=re.DOTALL)
    try:
        value = yaml.safe_load(fenced.group(1) if fenced else body)
    except yaml.YAMLError as exc:
        raise ValueError(f"the reply is not valid YAML: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError("the reply must be a YAML mapping from section name to a list")
    return value


def _check_step(
    step: Step, reply: dict, earlier: Mapping[str, Any], schema: Schema, target: Path
) -> dict:
    """The step's sections, marked as drafted, valid together with the earlier steps."""
    unexpected = sorted(map(str, set(reply) - set(step.sections)))
    if unexpected:
        raise ValueError(
            f"this step returns only {', '.join(step.sections)}; not {', '.join(unexpected)}"
        )
    document = {}
    for section, items in reply.items():
        if not isinstance(items, list):
            raise ValueError(f"section {section} must be a list")
        # Whatever the model claims, everything it wrote is drafted.
        document[section] = [
            {**item, "source": "drafted"} if isinstance(item, dict) else item for item in items
        ]
    if not any(document.values()):
        raise ValueError(f"no entries for {step.name}")
    documents = {Path(f"{target} ({step.name})"): document}
    if earlier:
        documents = {Path(f"{target} (earlier steps)"): dict(earlier), **documents}
    try:
        build_layer(documents, schema)
    except LayerError as exc:
        raise ValueError(str(exc)) from exc
    return document


def _refuse_overwrite(directory: Path) -> None:
    if layer_files(directory):
        raise ValidationError(
            f"{directory} already holds a draft, which results may depend on; "
            "set paths.drafted_layer_dir to a new directory"
        )


def draft_layer(config: RunConfig, transport: Transport) -> DraftReport:
    """Write a new drafted layer. Nothing is written unless all three steps succeed."""
    directory = config.paths.drafted_layer_dir
    _refuse_overwrite(directory)
    target = directory / DRAFT_FILE
    schema = read_schema(config.paths.database)
    data = draft_input(
        schema,
        config.paths.database,
        samples=config.draft.sample_rows,
        top=config.draft.top_values,
    )
    settings = config.llm.model_copy(
        update={
            "thinking_level": config.draft.thinking_level,
            "max_output_tokens": config.draft.max_output_tokens,
        }
    )
    client = LLMClient(settings, ResponseCache(config.paths.cache_dir), transport)

    layer: dict[str, Any] = {}
    replies: list[int] = []
    cost, served = 0.0, ""
    for step in STEPS:
        request = step_request(config.draft.model, step, data, layer)

        def check(text: str, step: Step = step) -> dict:
            return _check_step(step, _parse_yaml(text), layer, schema, target)

        try:
            document, responses = generate_checked(
                client,
                request,
                check,
                repairs=config.draft.repair_attempts,
                noun="YAML",
                instruction="Reply again with only the corrected YAML for this step.",
            )
        except LLMError as exc:
            if exc.infrastructure:
                raise
            raise LayerError(f"the model could not draft {step.name}: {exc}", file=target) from exc
        layer.update(document)
        replies.append(len(responses))
        cost += sum(response.cost_usd for response in responses)
        served = responses[-1].model_version
        log.info("draft_step_done", extra={"step": step.name, "replies": len(responses)})

    prompts = hashlib.sha256(
        "".join(_prompt_text(n) for n in (SYSTEM_PROMPT, *(s.prompt for s in STEPS))).encode()
    ).hexdigest()
    header = (
        f"# Drafted by {served} from the mart schema, column statistics and sample rows "
        f"({INPUT_FILE}),\n"
        f"# in three steps: {'; '.join(step.name for step in STEPS)}.\n"
        f"# Replies used per step: {', '.join(map(str, replies))}; cost ${cost:.4f}.\n"
        f"# Prompts: src/aeroverse/context/prompts/draft_*.txt, sha256 {prompts[:12]}.\n"
        "# Do not edit: reviewed copies are made with `aeroverse review-apply`.\n"
    )
    directory.mkdir(parents=True, exist_ok=True)
    (directory / INPUT_FILE).write_text(data + "\n", encoding="utf-8")
    target.write_text(header + _dump(layer), encoding="utf-8")
    entries = sum(len(items) for items in layer.values())
    return DraftReport(target, served, tuple(replies), entries, cost)


def plan_draft(config: RunConfig) -> str:
    """What a draft would send and cost, without calling the model."""
    _refuse_overwrite(config.paths.drafted_layer_dir)
    schema = read_schema(config.paths.database)
    data = draft_input(
        schema,
        config.paths.database,
        samples=config.draft.sample_rows,
        top=config.draft.top_values,
    )
    client = LLMClient(config.llm, ResponseCache(config.paths.cache_dir), _no_calls)
    model = config.draft.model
    expected = worst = 0.0
    sizes = []
    for done, step in enumerate(STEPS):
        request = step_request(model, step, data, {})
        # Later steps also carry the earlier replies, taken at the assumed reply size.
        tokens = (len(request.system) + len(request.prompt)) // CHARS_PER_TOKEN
        tokens += done * ASSUMED_OUTPUT_TOKENS
        sizes.append(tokens)
        expected += client.cost(model, tokens, ASSUMED_OUTPUT_TOKENS)
        worst += client.cost(model, tokens, config.draft.max_output_tokens) * (
            config.draft.repair_attempts + 1
        )
    most = len(STEPS) * (config.draft.repair_attempts + 1)
    return (
        f"draft with {model}: {len(STEPS)} calls, at most {most} with repairs; about "
        f"{', '.join(map(str, sizes))} input tokens per step\n"
        f"estimated cost ${expected:.2f}, at most ${worst:.2f}; "
        f"${config.llm.budget_usd - client.spent_usd:.2f} left of ${config.llm.budget_usd:.2f}"
    )


def _no_calls(*_: object) -> None:
    raise AssertionError("a dry run makes no calls")


def prepare_layers(config: RunConfig, transport: Transport) -> dict[str, int]:
    """Validate every layer the run needs, drafting setup D's layer if none exists yet.

    Returns the number of entries per setup. The reviewed layer is a human product and is
    never generated here.
    """
    schema = read_schema(config.paths.database)
    drafted = config.paths.drafted_layer_dir
    wants_draft = {Setup.D_RAW, Setup.D_REVIEWED} & set(config.experiment.setups)
    if wants_draft and not layer_files(drafted):
        draft_layer(config, transport)
    directories = {
        Setup.C: config.paths.curated_layer_dir,
        Setup.F: config.paths.curated_layer_dir,
        Setup.D_RAW: drafted,
        Setup.D_REVIEWED: config.paths.reviewed_layer_dir,
    }
    return {
        setup.value: len(load_layer(directories[setup], schema).entries())
        for setup in config.experiment.setups
        if setup in directories
    }
