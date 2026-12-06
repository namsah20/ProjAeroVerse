"""Tables, figures and a readable summary from one results file."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from aeroverse.config import RunConfig
from aeroverse.errors import DataError
from aeroverse.evalx import figures, stats
from aeroverse.evalx.questions import file_hash, load_questions
from aeroverse.evalx.runner import selected_results
from aeroverse.logging import get_logger

log = get_logger(__name__)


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


def _summary(
    frame: pd.DataFrame,
    config: RunConfig,
    planned: int,
    tables: dict[str, pd.DataFrame],
    images: list[str],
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
    categories = tables["categories"]
    wide = categories.pivot(
        index=["model", "setup"], columns="category", values="execution_accuracy"
    )
    order = list(categories[["model", "setup"]].drop_duplicates().itertuples(index=False))
    wide = wide.reindex(pd.MultiIndex.from_tuples(order, names=["model", "setup"])).reset_index()
    parts += [
        "",
        "## By question category",
        "",
        markdown_table(
            wide,
            {"model": ("Model", str), "setup": ("Setup", str)}
            | {c: (c.replace("_", " "), percent) for c in figures.CATEGORIES if c in wide.columns},
        ),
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
    directory = path.with_suffix("")
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    for name, table in tables.items():
        if table.empty:
            continue
        table.to_csv(directory / f"{name}.csv", index=False, float_format="%.6f")
        written.append(f"{name}.csv")
    images = ["accuracy.png", "categories.png"]
    figures.accuracy_figure(tables["accuracy"].dropna(), models, directory / images[0])
    figures.category_figure(tables["categories"], models, directory / images[1])
    if not tables["comparisons"].empty:
        images.append("comparisons.png")
        figures.comparison_figure(tables["comparisons"], models, directory / images[2])
    (directory / "summary.md").write_text(
        _summary(frame, config, planned, tables, images), encoding="utf-8"
    )
    written += [*images, "summary.md"]
    log.info("report written", extra={"directory": str(directory), "records": len(frame)})
    lost = len(frame) - len(stats.scored(frame))
    return ReportSummary(directory, tuple(written), len(frame), planned, lost)
