"""Tables, figures and a readable summary from one results file."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from aeroverse.config import RunConfig, Setup
from aeroverse.context.resources import layer_directory
from aeroverse.errors import DataError
from aeroverse.evalx import figures, stats
from aeroverse.evalx.agreement import DIFFERENCES, STEPS, agreement_table
from aeroverse.evalx.failures import FIELDS, Label, label_run
from aeroverse.evalx.questions import (
    Ambiguity,
    ambiguity_tags,
    file_hash,
    load_annotations,
    load_questions,
)
from aeroverse.evalx.retrieval import retrieval_table
from aeroverse.evalx.runner import selected_results
from aeroverse.layer.loader import load_layer
from aeroverse.logging import get_logger
from aeroverse.marts.schema import read_schema

log = get_logger(__name__)

# The setups whose context is a slice of a layer chosen by the retriever.
RETRIEVING = (Setup.C, Setup.D_RAW, Setup.D_REVIEWED)
STEP_HEADINGS = ("Same text", "Same but for names", "Same but for order too")


@dataclass(frozen=True)
class ReportSummary:
    directory: Path
    files: tuple[str, ...]
    records: int
    planned: int
    infrastructure: int


def percent(value: float) -> str:
    return "-" if pd.isna(value) else f"{value * 100:.1f}"


def points(value: float) -> str:
    return "-" if pd.isna(value) else f"{value * 100:+.1f}"


def probability(value: float) -> str:
    return "<0.001" if value < 0.001 else f"{value:.3f}"


def markdown_table(table: pd.DataFrame, columns: dict[str, tuple[str, Callable]]) -> str:
    """``columns`` maps a column of ``table`` to its heading and formatter."""
    lines = [
        "| " + " | ".join(heading for heading, _ in columns.values()) + " |",
        "|" + " --- |" * len(columns),
    ]
    for row in table.to_dict("records"):
        cells = [formatter(row.get(name, float("nan"))) for name, (_, formatter) in columns.items()]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _count(value: float) -> str:
    return f"{value:.0f}"


def _grouped(table: pd.DataFrame, key: str, order: list[str]) -> str:
    """Accuracy with one row per model and setup and one column per group."""
    wide = table.pivot(index=["model", "setup"], columns=key, values="execution_accuracy")
    rows = list(table[["model", "setup"]].drop_duplicates().itertuples(index=False))
    wide = wide.reindex(pd.MultiIndex.from_tuples(rows, names=["model", "setup"])).reset_index()
    counts = table.groupby(key)["questions"].max()
    return markdown_table(
        wide,
        {"model": ("Model", str), "setup": ("Setup", str)}
        | {c: (f"{c.replace('_', ' ')} ({counts[c]})", percent) for c in order if c in wide},
    )


def _ambiguity_section(table: pd.DataFrame, added_after_results: bool) -> list[str]:
    note = "Percent of questions, repeats averaged; the number of questions is in brackets."
    if added_after_results:
        note += (
            " The tags were added after the results had been seen, so this breakdown is "
            "exploratory."
        )
    order = [a.value for a in Ambiguity]
    return ["", "## By type of ambiguity", "", note, "", _grouped(table, "ambiguity", order)]


def _failure_section(failures: list[dict] | None, table: pd.DataFrame) -> list[str]:
    parts = ["", "## Wrong answers", ""]
    if failures is None:
        return [*parts, "Not labelled: the labelling rules need the database."]
    if not failures:
        return [*parts, "There are none."]
    by_hand = sum(bool(row["manual_label"]) for row in failures)
    unlabelled = sum(row["label"] == Label.MANUAL.value for row in failures)
    labels = [label.value for label in Label if label.value in table]
    labels += sorted(set(table.columns) - set(labels) - {"model", "setup", "wrong"})
    return [
        *parts,
        f"Number of wrong answers, every repeat counted. Labels come from rules comparing what "
        f"the generated and the reference query select, so treat them as heuristic. Where "
        f"several apply, the first of time window, join, entity and denominator counts. "
        f"Labelled by hand: {by_hand}. Still needing a label: {unlabelled}. Every answer is "
        f"listed in failures.csv.",
        "",
        markdown_table(
            table.fillna(0),
            {"model": ("Model", str), "setup": ("Setup", str), "wrong": ("Wrong", _count)}
            | {name: (name.replace("_", " "), _count) for name in labels},
        ),
    ]


def agreement_section(table: pd.DataFrame) -> list[str]:
    key = {"model": ("Model", str), "setup": ("Setup", str), "correct": ("Right answers", _count)}
    steps = {name: (heading, percent) for name, heading in zip(STEPS, STEP_HEADINGS, strict=True)}
    differences = {name: (name.replace("_", " "), percent) for name in DIFFERENCES}
    return [
        "",
        "## Why exact and execution match disagree",
        "",
        "Over the answers that returned the right rows, in percent. The first table brings the "
        "generated and the reference text closer step by step: formatting, then output and table "
        "names, then the order of conditions and joins.",
        "",
        markdown_table(table, key | steps),
        "",
        "Share of the same answers whose query still differs from the reference in each way. One "
        "answer may differ in several. Column definitions are in `evalx/agreement.py`.",
        "",
        markdown_table(table, key | differences),
    ]


def retrieval_section(table: pd.DataFrame) -> list[str]:
    return [
        "",
        "## Retrieval",
        "",
        "How well the retriever picked the dimensions that stand for one column. A question needs "
        "one when its reference query reads that column; metrics and business rules are not "
        "scored. Recall, precision and 'all retrieved' are in percent, averaged over questions. "
        "The last four columns split execution accuracy by whether any needed dimension was "
        "missed. Descriptive; added after the results had been seen, and not used for tuning.",
        "",
        markdown_table(
            table,
            {
                "model": ("Model", str),
                "setup": ("Setup", str),
                "needing": ("Questions needing one", _count),
                "recall": ("Recall", percent),
                "precision": ("Precision", percent),
                "complete": ("All retrieved", percent),
                "questions_complete": ("n", _count),
                "accuracy_complete": ("Accuracy when all retrieved", percent),
                "questions_missed": ("n missed", _count),
                "accuracy_missed": ("Accuracy when one missed", percent),
            },
        ),
    ]


def _query_analyses(
    config: RunConfig, records: list[dict], questions: list
) -> dict[str, pd.DataFrame]:
    """The tables that need the mart schema; none when there is no database."""
    if not config.paths.database.exists():
        return {}
    schema = read_schema(config.paths.database)
    models = config.llm.models
    setups = tuple(setup.value for setup in Setup if setup in config.experiment.setups)
    ran = {record["setup"] for record in records}
    layers = {}
    for setup in RETRIEVING:
        directory = layer_directory(config, setup)
        if setup in config.experiment.setups and setup.value in ran and directory.is_dir():
            layers[setup.value] = load_layer(directory, schema)
    return {
        "agreement": agreement_table(records, questions, schema, models, setups),
        "retrieval": retrieval_table(records, questions, layers, schema, models),
    }


def _summary(
    frame: pd.DataFrame,
    config: RunConfig,
    planned: int,
    tables: dict[str, pd.DataFrame],
    images: list[str],
    extra: list[str],
) -> str:
    first = frame.iloc[0]
    commits = ", ".join(sorted(frame.git_commit.str[:7].unique()))
    dirty = " (with uncommitted changes)" if frame.git_dirty.any() else ""
    lost = int(len(frame) - len(stats.scored(frame)))
    accuracy = tables["accuracy"]
    parts = [
        f"# Results: {first['run']}",
        "",
        f"- Answers: {len(frame)} of {planned} planned; infrastructure failures: {lost}",
        f"- Code: commit {commits}{dirty}",
        f"- Questions: sha256 {first.questions_sha256[:12]}; data: {first.data_fingerprint[:12]}",
        f"- Cost of these answers: ${frame.cost_usd.sum():.4f}",
    ]
    if len(frame) < planned:
        parts += ["", "**Incomplete run. Do not quote these numbers as final.**"]
    optional = {
        "strict_accuracy": ("Strict execution", percent),
        "refusal_accuracy": ("Refusal accuracy", percent),
    }
    parts += [
        "",
        "## Accuracy",
        "",
        f"Percent of questions, repeats averaged. Interval: {config.report.confidence:.0%} "
        "bootstrap over questions. Stable: questions whose repeats all agree. Valid: answers whose "
        "query passed the checks and ran.",
        "",
        markdown_table(
            accuracy,
            {
                "model": ("Model", str),
                "setup": ("Setup", str),
                "questions": ("Questions", _count),
                "execution_accuracy": ("Execution", percent),
                "ci_low": ("Low", percent),
                "ci_high": ("High", percent),
                **{name: spec for name, spec in optional.items() if name in accuracy},
                "exact_accuracy": ("Exact match", percent),
                "stable": ("Stable", percent),
                "valid": ("Valid", percent),
                "bad_sql": ("Bad SQL", percent),
                "malformed": ("Malformed", percent),
                "retried": ("Retried", percent),
                "infrastructure": ("Infra", _count),
            },
        ),
    ]
    comparisons = tables["comparisons"]
    if not comparisons.empty:
        parts += [
            "",
            "## Planned comparisons",
            "",
            "Difference in percentage points, paired by question. p: exact McNemar on the majority "
            "verdict per question; Holm correction within each model.",
            "",
            markdown_table(
                comparisons,
                {
                    "model": ("Model", str),
                    "hypothesis": ("Hypothesis", str),
                    "comparison": ("Comparison", str),
                    "questions": ("Questions", _count),
                    "difference": ("Difference", points),
                    "ci_low": ("Low", points),
                    "ci_high": ("High", points),
                    "only_first": ("Only first right", _count),
                    "only_second": ("Only second right", _count),
                    "p_value": ("p", probability),
                    "p_holm": ("p (Holm)", probability),
                },
            ),
        ]
    parts += [
        "",
        "## By question category",
        "",
        _grouped(tables["categories"], "category", list(figures.CATEGORIES)),
        *extra,
        "",
        "## Tokens and cost per answer",
        "",
        markdown_table(
            tables["usage"],
            {
                "model": ("Model", str),
                "setup": ("Setup", str),
                "input_tokens": ("Input", _count),
                "output_tokens": ("Output", _count),
                "thought_tokens": ("Thinking", _count),
                "cost_per_answer_usd": ("USD per answer", lambda v: f"{v:.5f}"),
                "total_cost_usd": ("USD total", lambda v: f"{v:.3f}"),
            },
        ),
        "",
        "## Figures",
        "",
        *[f"![{name.removesuffix('.png')}]({name})" for name in images],
        "",
    ]
    return "\n".join(parts)


def build_report(config: RunConfig, *, limit: int | None = None) -> ReportSummary:
    """Rebuild every table and figure for one run. Needs no model and no API key."""
    path, limit = selected_results(config, limit)
    frame = stats.load_results(path)
    if frame.questions_sha256.iloc[0] != file_hash(config.paths.questions_file):
        raise DataError(
            f"{path} was produced with a different version of {config.paths.questions_file}; "
            "rerun the experiment"
        )
    questions = load_questions(config.paths.questions_file)[:limit]
    annotations = None
    if config.paths.annotations_file:
        annotations = load_annotations(config.paths.annotations_file, config.paths.questions_file)
    tags = ambiguity_tags(load_questions(config.paths.questions_file), annotations)
    models = config.llm.models
    planned = (
        len(questions) * len(config.experiment.setups) * len(models) * config.experiment.repeats
    )
    if stats.scored(frame).empty:
        raise DataError(f"{path} holds only infrastructure failures; there is nothing to score")
    tables = {
        "accuracy": stats.accuracy_table(frame, config.report, models),
        "categories": stats.category_table(frame, models),
        "comparisons": stats.comparison_table(frame, config.report, models),
        "usage": stats.usage_table(frame, models),
        "questions": stats.question_table(frame, models),
    }
    failures = label_run(config, frame.to_dict("records"), questions)
    if failures is None:
        log.warning("failures_not_labelled", extra={"database": str(config.paths.database)})
    tables["failure_counts"] = stats.failure_table(failures or [], models)
    if tags:
        tables["ambiguity"] = stats.ambiguity_table(frame, tags, models)
    tables |= _query_analyses(config, frame.to_dict("records"), questions)
    directory = path.with_suffix("")
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    for name, table in tables.items():
        if table.empty:
            continue
        table.to_csv(directory / f"{name}.csv", index=False, float_format="%.6f")
        written.append(f"{name}.csv")
    if failures is not None:
        listing = pd.DataFrame(failures, columns=list(FIELDS))
        listing.to_csv(directory / "failures.csv", index=False)
        written.append("failures.csv")
    images = ["accuracy.png", "categories.png"]
    figures.accuracy_figure(tables["accuracy"].dropna(), models, directory / images[0])
    figures.category_figure(tables["categories"], models, directory / images[1])
    if not tables["comparisons"].empty:
        images.append("comparisons.png")
        figures.comparison_figure(tables["comparisons"], models, directory / images[-1])
    extra = []
    if tags:
        after = bool(annotations and annotations.added_after_results)
        extra += _ambiguity_section(tables["ambiguity"], after)
        images.append("ambiguity.png")
        order = tuple(a.value for a in Ambiguity)
        figures.category_figure(
            tables["ambiguity"], models, directory / images[-1], "ambiguity", order
        )
    extra += _failure_section(failures, tables["failure_counts"])
    for name, section in (("agreement", agreement_section), ("retrieval", retrieval_section)):
        if name in tables and not tables[name].empty:
            extra += section(tables[name])
    (directory / "summary.md").write_text(
        _summary(frame, config, planned, tables, images, extra), encoding="utf-8"
    )
    written += [*images, "summary.md"]
    log.info("report written", extra={"directory": str(directory), "records": len(frame)})
    lost = len(frame) - len(stats.scored(frame))
    return ReportSummary(directory, tuple(written), len(frame), planned, lost)
