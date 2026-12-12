"""Read-only data of the other pages: the layers, data quality and the published evaluation.

Nothing is computed that the pipeline did not already write; scoring happens only in ``evalx``.
"""

import json
import re
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from aeroverse.config import RunConfig, Setup, load_config
from aeroverse.context.resources import layer_directory
from aeroverse.errors import DataError, ValidationError
from aeroverse.evalx import stats
from aeroverse.evalx.ablation import FULL, VARIANTS
from aeroverse.evalx.questions import load_questions
from aeroverse.ingest.summary import summarise
from aeroverse.layer.loader import load_layer
from aeroverse.marts.schema import Schema
from aeroverse.web.history import NotFound
from aeroverse.web.service import describe, entries_by_kind

LAYER_TITLES = {
    Setup.C: "Curated",
    Setup.D_RAW: "Drafted by the model",
    Setup.D_REVIEWED: "Drafted, then reviewed",
}


def layers(config: RunConfig, schema: Schema) -> list[dict[str, Any]]:
    found = []
    for setup, title in LAYER_TITLES.items():
        if setup not in config.experiment.setups:
            continue
        directory = layer_directory(config, setup)
        layer = load_layer(directory, schema)
        found.append(
            {
                "setup": setup.value,
                "title": title,
                "directory": directory.as_posix(),
                "entries": [describe(kind, entry) for kind, entry in entries_by_kind(layer)],
            }
        )
    return found


def _check(rule: dict[str, Any]) -> str:
    """What a contract rule asks of a row, in one line."""
    if "expr" in rule:
        return " ".join(str(rule["expr"]).split())
    if "lookup" in rule:
        return f"{rule['column']} is listed in the {rule['lookup']} lookup"
    columns = ", ".join(rule.get("columns", [])) or "the whole row"
    return f"no two rows share {columns}"


def _contract(path: Path) -> dict[str, Any]:
    try:
        contract = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise DataError(f"cannot read the contract {path}: {exc}") from exc
    rules = [
        {"name": rule["name"], "severity": rule.get("severity", "error"), "check": _check(rule)}
        for section in ("row_rules", "reference_rules", "unique_rules")
        for rule in contract.get(section, [])
    ]
    return {"name": contract["name"], "columns": len(contract.get("columns", [])), "rules": rules}


def quality(config: RunConfig) -> dict[str, Any]:
    """What the last ingest loaded and set aside, from its manifest, and the contracts."""
    path = config.paths.parquet_dir / "manifest.json"
    try:
        datasets = json.loads(path.read_text(encoding="utf-8"))["datasets"]
    except (OSError, ValueError, KeyError) as exc:
        raise DataError(f"no load manifest at {path}; run the ingest step first") from exc
    contracts = sorted(config.paths.contracts_dir.glob("*.yaml"))
    return {
        **summarise(datasets),
        "months": by_month(datasets),
        "crosscheck": _crosscheck(config),
        "contracts": [_contract(c) for c in contracts],
    }


MONTHLY = re.compile(r"^flights/year=(\d{4})/month=(\d{1,2})$")


def by_month(datasets: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """What the load read, kept and set aside for each month of flights, in order."""
    found = []
    for name, record in datasets.items():
        if matched := MONTHLY.match(name):
            found.append(
                {
                    "year": int(matched[1]),
                    "month": int(matched[2]),
                    "read": record["rows_read"],
                    "loaded": record["rows_loaded"],
                    "quarantined": record["rows_quarantined"] + record.get("parse_rejects", 0),
                    "warnings": sum(record.get("warnings", {}).values()),
                }
            )
    return sorted(found, key=lambda row: (row["year"], row["month"]))


def _crosscheck(config: RunConfig) -> dict[str, Any] | None:
    """The agreement with the published aggregates, if `make crosscheck` was run on this data;
    else that of the run the evaluation pages show, as the online config reads the same data."""
    for run in dict.fromkeys((config.name, _run(config))):
        path = config.paths.results_dir / run / "crosscheck.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as exc:
            raise DataError(f"cannot read {path}: {exc}") from exc
    return None


def _csv(directory: Path, name: str) -> list[dict[str, Any]]:
    path = directory / f"{name}.csv"
    if not path.exists():
        return []
    frame = pd.read_csv(path, dtype={"setup": str, "model": str})
    return json.loads(frame.to_json(orient="records"))


def _run(config: RunConfig) -> str:
    """The run whose results are shown: a config on newer data still shows the published run."""
    return (config.web.results_run if config.web else None) or config.name


def runs(config: RunConfig) -> dict[str, str]:
    """The runs the evaluation pages can show, with a line about each; the main one first."""
    others = config.web.other_runs if config.web else {}
    return {_run(config): "The published run on the frozen test questions.", **others}


def _shown(config: RunConfig, run: str | None) -> tuple[str, RunConfig]:
    """The run asked for, and the config its questions and setups are read from.

    Another run has its own questions: its config is the one the runner stored beside its results.
    """
    name = run or _run(config)
    if name not in runs(config):
        raise NotFound(f"no run {name} is shown here")
    if name == _run(config):
        return name, config
    stored = config.paths.results_dir / name / "config.yaml"
    if not stored.exists():
        raise NotFound(f"no results for the run {name}; run its experiment first")
    try:
        return name, load_config(stored)
    except ValidationError as exc:
        raise DataError(f"the stored config of the run {name} cannot be read: {exc}") from exc


def _ablation_model(config: RunConfig, run: str, rows: list[dict[str, Any]]) -> str | None:
    """The model the ablation used, from the config stored beside one variant's results."""
    variants = [row["variant"] for row in rows if row["variant"] != FULL]
    if not variants:
        return None
    stored = config.paths.results_dir / f"{run}-ablation-{variants[0]}" / "config.yaml"
    try:
        return load_config(stored).llm.models[0]
    except ValidationError:
        return None


def evaluation(config: RunConfig, run: str | None = None) -> dict[str, Any]:
    """The tables the report wrote for one run, and the ablation of the curated layer if any."""
    name, own = _shown(config, run)
    directory = config.paths.results_dir / name
    if not (directory / "accuracy.csv").exists():
        raise NotFound(f"no report under {directory}; run the report step first")
    frame = stats.load_results(directory.with_suffix(".jsonl"))
    ablation = [
        {**row, "removes": VARIANTS[row["variant"]].removes if row["variant"] in VARIANTS else ""}
        for row in _csv(directory, "ablation")
    ]
    return {
        "run": name,
        "about": runs(config)[name],
        "runs": [{"name": key, "about": about} for key, about in runs(config).items()],
        "commit": ", ".join(sorted(frame.git_commit.str[:7].unique())),
        "answers": len(frame),
        "questions": int(frame.question_id.nunique()),
        "repeats": int(frame["repeat"].nunique()),
        "models": [m for m in own.llm.models if m in set(frame.model)],
        "accuracy": _csv(directory, "accuracy"),
        "comparisons": _csv(directory, "comparisons"),
        "categories": _csv(directory, "categories"),
        "ambiguity": _csv(directory, "ambiguity"),
        "failures": _csv(directory, "failure_counts"),
        "ablation": ablation,
        "ablation_model": _ablation_model(config, name, ablation),
    }


def questions(config: RunConfig, run: str | None = None) -> list[dict[str, Any]]:
    """Every question of the run with the share of repeats each setup answered rightly."""
    name, own = _shown(config, run)
    results = config.paths.results_dir / f"{name}.jsonl"
    if not results.exists():
        raise NotFound(f"no results at {results}; run the experiment first")
    scores = stats.per_question(stats.load_results(results))
    by_question: dict[str, dict[str, dict[str, float]]] = {}
    for row in scores.itertuples(index=False):
        by_question.setdefault(row.question_id, {}).setdefault(row.model, {})[row.setup] = float(
            row.score
        )
    return [
        {
            "id": q.id,
            "category": q.category.value,
            "question": q.question,
            "scores": by_question[q.id],
        }
        for q in load_questions(own.paths.questions_file)
        if q.id in by_question
    ]


def question(
    config: RunConfig, question_id: str, model: str, run: str | None = None
) -> dict[str, Any]:
    """One question: its reference query and what every setup replied."""
    name, own = _shown(config, run)
    found = {q.id: q for q in load_questions(own.paths.questions_file)}.get(question_id)
    if found is None:
        raise NotFound(f"no question {question_id}")
    results = config.paths.results_dir / f"{name}.jsonl"
    if not results.exists():
        raise NotFound(f"no results at {results}; run the experiment first")
    frame = stats.load_results(results)
    mine = frame[(frame.question_id == question_id) & (frame.model == model)]
    order = {setup.value: i for i, setup in enumerate(own.experiment.setups)}
    answers = sorted(
        mine.to_dict("records"), key=lambda r: (order.get(r["setup"], 99), r["repeat"])
    )
    fields = ("setup", "repeat", "status", "execution_match", "sql", "reading", "error")
    return {
        "id": found.id,
        "question": found.question,
        "reference_sql": found.reference_sql,
        "model": model,
        "answers": [{name: record[name] for name in fields} for record in answers],
    }
