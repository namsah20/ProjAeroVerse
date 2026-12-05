"""Ask the model to draft a semantic layer from the schema and a profile of the data.

The drafter sees what an analyst new to the company would see: tables, column notes and
values in the data. It never sees the business definitions, the curated layer or any question.
"""

import json
from pathlib import Path

import duckdb
import yaml

from aeroverse.config import RunConfig, Setup
from aeroverse.context.builders import PROMPTS, annotated_schema_block
from aeroverse.errors import LayerError, LLMError
from aeroverse.layer.loader import build_layer, layer_files, load_layer
from aeroverse.llm.cache import ResponseCache
from aeroverse.llm.client import LLMClient, LLMRequest, Transport, generate_json
from aeroverse.marts.schema import Schema, read_column_notes, read_schema

DRAFT_FILE = "layer.yaml"

PROFILE_QUERIES = {
    "airlines": "SELECT carrier_key, carrier_code, carrier_name, first_flight_date, "
    "last_flight_date FROM dim_carrier ORDER BY carrier_code, first_flight_date",
    "census regions and divisions": "SELECT DISTINCT census_region, census_division "
    "FROM dim_airport ORDER BY ALL",
    "city markets with several airports": "SELECT city_market_id, city_market_name, "
    "string_agg(airport_code || ' ' || state_code, ', ' ORDER BY airport_code) AS airports "
    "FROM dim_airport GROUP BY ALL HAVING count(*) > 2 ORDER BY count(*) DESC, 1 LIMIT 12",
    "cancellation reasons": "SELECT * FROM dim_cancel_reason ORDER BY 1",
    "flights per year": "SELECT year(flight_date) AS year, count(*) AS flights, "
    "count(*) FILTER (WHERE cancelled) AS cancelled, "
    "count(*) FILTER (WHERE diverted) AS diverted, "
    "count(*) FILTER (WHERE cancelled AND dep_delay IS NOT NULL) AS cancelled_with_dep_delay, "
    "count(carrier_delay) AS with_delay_causes FROM fact_flight GROUP BY 1 ORDER BY 1",
}


def profile_data(database: Path) -> str:
    sections = []
    with duckdb.connect(str(database), read_only=True) as con:
        for title, query in PROFILE_QUERIES.items():
            cursor = con.execute(query)
            header = " | ".join(column[0] for column in cursor.description)
            rows = "\n".join(" | ".join(map(str, row)) for row in cursor.fetchall())
            sections.append(f"{title.upper()}\n{header}\n{rows}")
    return "\n\n".join(sections)


def draft_prompt(schema: Schema, database: Path) -> LLMRequest:
    system = (PROMPTS / "draft_layer.txt").read_text(encoding="utf-8")
    context = annotated_schema_block(schema, read_column_notes())
    return LLMRequest(model="", system=system, prompt=f"{context}\n\n{profile_data(database)}")


def _stamp_source(document: dict) -> dict:
    """Mark every entry as drafted, whatever the model may have claimed."""
    return {
        section: [
            {**item, "source": "drafted"} if isinstance(item, dict) else item for item in items
        ]
        if isinstance(items, list)
        else items
        for section, items in document.items()
    }


def draft_layer(config: RunConfig, transport: Transport) -> Path:
    """Write the drafted layer. The reply must pass the same validation as any layer."""
    schema = read_schema(config.paths.database)
    settings = config.llm.model_copy(
        update={
            "thinking_level": config.draft.thinking_level,
            "max_output_tokens": config.draft.max_output_tokens,
        }
    )
    client = LLMClient(settings, ResponseCache(config.paths.cache_dir), transport)
    base = draft_prompt(schema, config.paths.database)
    request = LLMRequest(model=config.draft.model, system=base.system, prompt=base.prompt)
    target = config.paths.drafted_layer_dir / DRAFT_FILE

    def check(document: dict) -> dict:
        stamped = _stamp_source(document)
        try:
            build_layer({target: stamped}, schema)
        except LayerError as exc:
            raise ValueError(str(exc)) from exc
        return stamped

    try:
        document, responses = generate_json(client, request, check)
    except LLMError as exc:
        if exc.infrastructure:
            raise
        raise LayerError(f"the model could not draft a valid layer: {exc}", file=target) from exc
    served = responses[-1].model_version
    cost = sum(response.cost_usd for response in responses)
    header = (
        f"# Drafted by {served} from the schema, column notes and a data profile.\n"
        f"# Replies used: {len(responses)}; cost ${cost:.4f}. Do not edit: reviewed copies "
        "live in layers/reviewed/.\n"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    body = yaml.safe_dump(json.loads(json.dumps(document)), sort_keys=False, width=100)
    target.write_text(header + body, encoding="utf-8")
    return target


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
