"""Figures and numbers for the report and slides, made from the tables of a finished run.

Nothing is scored here. Every number is read from the CSV tables that ``report`` wrote under
``results/<run>/`` and from the results file itself, so the report, the slides and the summary
cite the same figures.
"""

import csv
import hashlib
import json
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from aeroverse.config import ReviewLogRef, RunConfig
from aeroverse.errors import DataError, ValidationError
from aeroverse.evalx import figures, stats
from aeroverse.evalx.questions import Ambiguity
from aeroverse.evalx.report import (
    agreement_section,
    markdown_table,
    percent,
    points,
    probability,
    retrieval_section,
)
from aeroverse.layer.review import FixCategory, read_log
from aeroverse.logging import get_logger

log = get_logger(__name__)


@dataclass(frozen=True)
class Run:
    name: str
    frame: pd.DataFrame
    directory: Path
    results: Path

    @property
    def commit(self) -> str:
        return ", ".join(sorted(self.frame.git_commit.str[:7].unique()))

    @property
    def citation(self) -> str:
        return f"run {self.name}, commit {self.commit}"


@dataclass(frozen=True)
class Review:
    title: str
    log: Path
    fixes: dict[str, int]  # by category
    entries: int  # layer entries the fixes touched
    minutes: float | None  # None when the log does not record time
    categories_assigned_later: bool

    @property
    def total(self) -> int:
        return sum(self.fixes.values())


@dataclass(frozen=True)
class WriteupSummary:
    directory: Path
    files: tuple[Path, ...]


def _rows(path: Path) -> list[dict]:
    try:
        with path.open(encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise DataError(f"cannot read {path}: {exc}") from exc


def read_review(source: ReviewLogRef) -> Review | None:
    """Fix counts of one review log; None when nothing has been logged in it.

    A log with its own category column also records minutes. An older log without one needs a
    file that assigns a category to each fix id.
    """
    if not source.log.exists():
        return None
    if source.categories is None:
        fixes = read_log(source.log)
        if not fixes:
            return None
        counts = Counter(f.category.value for f in fixes)
        entries = len({f.entry_id for f in fixes})
        minutes = sum(f.minutes_spent for f in fixes)
        return Review(source.title, source.log, dict(counts), entries, minutes, False)
    rows = _rows(source.log)
    assigned = {row["fix"]: row["category"] for row in _rows(source.categories)}
    ids = {row["fix"] for row in rows}
    unknown = sorted(set(assigned.values()) - {c.value for c in FixCategory})
    if ids != set(assigned) or unknown:
        raise ValidationError(
            f"{source.categories} must give each fix in {source.log} one known category; "
            f"unmatched fixes {sorted(ids ^ set(assigned))}, unknown categories {unknown}"
        )
    if not ids:
        return None
    entries = len({row["entry"] for row in rows})
    return Review(source.title, source.log, dict(Counter(assigned.values())), entries, None, True)


def _load_run(config: RunConfig) -> Run:
    results = config.paths.results_dir / f"{config.name}.jsonl"
    directory = results.with_suffix("")
    if not (directory / "accuracy.csv").exists():
        raise DataError(f"no report under {directory}; run the report step first")
    return Run(config.name, stats.load_results(results), directory, results)


def _table(run: Run, name: str) -> pd.DataFrame:
    path = run.directory / f"{name}.csv"
    if not path.exists():
        return pd.DataFrame()
    return pd.read_csv(path, dtype={"setup": str, "model": str})


def main_results(run: Run) -> pd.DataFrame:
    """The main result table: one row per model and setup, accuracies in percent."""
    table = _table(run, "accuracy")
    columns = {
        "execution_accuracy": "execution_accuracy_pct",
        "ci_low": "ci_low_pct",
        "ci_high": "ci_high_pct",
        "exact_accuracy": "exact_match_pct",
    }
    scaled = table.assign(**{new: (table[old] * 100).round(1) for old, new in columns.items()})
    scaled["setup_label"] = [figures.LABELS[s] for s in scaled.setup]
    scaled["run"], scaled["commit"] = run.name, run.commit
    order = ["model", "setup", "setup_label", *columns.values()]
    return scaled[[*order, "questions", "answers", "run", "commit"]]


def _main_cells(table: pd.DataFrame, models: tuple[str, ...]) -> tuple[list[str], list[list[str]]]:
    setups = list(dict.fromkeys(table.setup))
    header = ["Setup"]
    for model in models:
        header += [f"{model}\nexecution % (95% CI)", "exact\nmatch %"]
    rows = []
    for setup in setups:
        cells = [figures.LABELS[setup]]
        for model in models:
            found = table[(table.model == model) & (table.setup == setup)]
            if found.empty:
                cells += ["-", "-"]
                continue
            r = found.iloc[0]
            cells.append(
                f"{r.execution_accuracy_pct:.1f}  ({r.ci_low_pct:.1f} to {r.ci_high_pct:.1f})"
            )
            cells.append(f"{r.exact_match_pct:.1f}")
        rows.append(cells)
    return header, rows


def _section(title: str, note: str, body: str) -> list[str]:
    return ["", f"## {title}", "", *([note, ""] if note else []), body]


def _by_group(table: pd.DataFrame, key: str, order: list[str]) -> str:
    wide = table.pivot(index=["model", "setup"], columns=key, values="execution_accuracy")
    rows = list(table[["model", "setup"]].drop_duplicates().itertuples(index=False))
    wide = wide.reindex(pd.MultiIndex.from_tuples(rows, names=["model", "setup"])).reset_index()
    counts = table.groupby(key)["questions"].max()
    return markdown_table(
        wide,
        {"model": ("Model", str), "setup": ("Setup", str)}
        | {c: (f"{c.replace('_', ' ')} (n={counts[c]})", percent) for c in order if c in wide},
    )


def _whole(value: float) -> str:
    return f"{value:.0f}"


def _plain(columns: dict[str, tuple[str, Callable]]) -> dict[str, tuple[str, Callable]]:
    return {"model": ("Model", str), "setup": ("Setup", str), **columns}


def _latency(run: Run, models_in_order: tuple[str, ...]) -> list[str]:
    path = run.directory / "latency.jsonl"
    if not path.exists():
        return []
    # Parsed line by line, so that no value is converted (a commit id stays text).
    lines = path.read_text(encoding="utf-8").splitlines()
    timed = pd.DataFrame([json.loads(line) for line in lines if line.strip()])
    table = timed.groupby(["model", "setup"], sort=False).agg(
        answers=("total_ms", "size"), total=("total_ms", "median")
    )
    table = table.reset_index().sort_values(
        "model", key=lambda names: names.map(models_in_order.index), kind="stable"
    )
    models = timed.groupby("model", sort=False)["total_ms"].median()
    commits = ", ".join(sorted(timed.git_commit.str[:7].unique()))
    note = (
        f"Median seconds per answer, fresh calls on development questions, measured "
        f"{min(timed.measured_at)[:10]} at commit {commits}. Over all setups: "
        + "; ".join(f"{model} {value / 1000:.2f} s" for model, value in models.items())
        + ". Too few answers per setup to rank setups."
    )
    body = markdown_table(
        table,
        _plain(
            {"answers": ("Answers", _whole), "total": ("Median s", lambda v: f"{v / 1000:.2f}")}
        ),
    )
    return _section("Latency", note, body)


def _reviews(reviews: list[tuple[ReviewLogRef, Review | None]]) -> list[str]:
    lines = ["", "## Review of the drafted layer"]
    for source, review in reviews:
        lines += ["", f"### {source.title}", ""]
        if review is None:
            lines.append(f"No fixes logged in {source.log}.")
            continue
        minutes = "not recorded" if review.minutes is None else f"{review.minutes:g}"
        lines.append(
            f"Fixes: {review.total}; layer entries touched: {review.entries}; "
            f"minutes: {minutes}. Log: {review.log}."
        )
        if review.categories_assigned_later:
            lines.append(
                f"The log has no categories; they were assigned afterwards in {source.categories}."
            )
        lines += ["", "| Category | Fixes |", "| --- | --- |"]
        lines += [f"| {c.value} | {review.fixes.get(c.value, 0)} |" for c in FixCategory]
    return lines


def numbers(config: RunConfig, run: Run, reviews: list) -> str:
    """Every number of the final tables, with the run and commit to cite."""
    frame = run.frame
    digest = hashlib.sha256(run.results.read_bytes()).hexdigest()
    accuracy = _table(run, "accuracy")
    lines = [
        f"# Numbers to cite: {run.name}",
        "",
        "Generated by `aeroverse writeup` from the tables in this run's results folder. Cite every "
        f"figure as **{run.citation}**.",
        "",
        f"- Results file: {run.results}, sha256 {digest[:16]}",
        f"- Answers: {len(frame)}; infrastructure failures: "
        f"{len(frame) - len(stats.scored(frame))}; cost of these answers: "
        f"${frame.cost_usd.sum():.2f}",
        f"- Grid: {frame.question_id.nunique()} questions, {frame.setup.nunique()} setups, "
        f"{frame['repeat'].nunique()} repeats, models {', '.join(config.llm.models)}",
        f"- Questions sha256 {frame.questions_sha256.iloc[0][:12]}; data fingerprint "
        f"{frame.data_fingerprint.iloc[0][:12]}",
    ]
    lines += _section(
        "Main result",
        "Execution accuracy in percent, repeats averaged, with a 95% bootstrap interval.",
        markdown_table(
            accuracy,
            _plain(
                {
                    "execution_accuracy": ("Execution", percent),
                    "ci_low": ("Low", percent),
                    "ci_high": ("High", percent),
                    "exact_accuracy": ("Exact match", percent),
                    "stable": ("Stable", percent),
                    "valid": ("Valid", percent),
                    "retried": ("Retried", percent),
                }
            ),
        ),
    )
    comparisons = _table(run, "comparisons")
    if not comparisons.empty:
        lines += _section(
            "Planned comparisons",
            "Difference in points, paired by question; exact McNemar, Holm within model.",
            markdown_table(
                comparisons,
                {
                    "model": ("Model", str),
                    "hypothesis": ("Hypothesis", str),
                    "comparison": ("Comparison", str),
                    "difference": ("Difference", points),
                    "ci_low": ("Low", points),
                    "ci_high": ("High", points),
                    "p_value": ("p", probability),
                    "p_holm": ("p (Holm)", probability),
                },
            ),
        )
    categories = _table(run, "categories")
    lines += _section(
        "By question category",
        "Execution accuracy in percent.",
        _by_group(categories, "category", list(figures.CATEGORIES)),
    )
    ambiguity = _table(run, "ambiguity")
    if not ambiguity.empty:
        lines += _section(
            "By type of ambiguity",
            "Execution accuracy in percent. **The tags were added after the results had been "
            "seen: exploratory.**",
            _by_group(ambiguity, "ambiguity", [a.value for a in Ambiguity]),
        )
    failures = _table(run, "failure_counts")
    if not failures.empty:
        counted = [c for c in failures.columns if c not in ("model", "setup")]
        totals = failures[counted].sum().astype(int)
        by_label = ", ".join(
            f"{name.replace('_', ' ')} {totals[name]}" for name in counted if name != "wrong"
        )
        note = (
            "Wrong answers, every repeat counted; the labels come from heuristic rules, and "
            "those the rules could not explain are labelled by hand in "
            "`questions/test_failure_labels.csv`. "
            f"In all: {totals['wrong']} ({by_label})."
        )
        columns = {name: (name.replace("_", " "), _whole) for name in counted}
        lines += _section("Wrong answers", note, markdown_table(failures, _plain(columns)))
    usage = _table(run, "usage")
    lines += _section(
        "Tokens and cost per answer",
        "",
        markdown_table(
            usage,
            _plain(
                {
                    "input_tokens": ("Input tokens", _whole),
                    "output_tokens": ("Output tokens", _whole),
                    "cost_per_answer_usd": ("USD per answer", lambda v: f"{v:.5f}"),
                    "total_cost_usd": ("USD total", lambda v: f"{v:.3f}"),
                }
            ),
        ),
    )
    for name, section in (("agreement", agreement_section), ("retrieval", retrieval_section)):
        table = _table(run, name)
        if not table.empty:
            lines += section(table)
    lines += _latency(run, config.llm.models)
    lines += _reviews(reviews)
    return "\n".join(lines) + "\n"


def build_writeup(config: RunConfig) -> WriteupSummary:
    """Write the tables, high-resolution figures and the numbers file for one finished run."""
    settings = config.writeup
    if settings is None:
        raise ValidationError("the run config has no writeup section")
    run = _load_run(config)
    directory = run.directory / "writeup"
    directory.mkdir(parents=True, exist_ok=True)
    models = config.llm.models
    written = []

    table = main_results(run)
    table.to_csv(directory / "main_results.csv", index=False)
    header, rows = _main_cells(table, models)
    footnote = (
        f"{run.citation}. {run.frame.question_id.nunique()} test questions, "
        f"{run.frame['repeat'].nunique()} repeats; interval: bootstrap over questions."
    )
    figures.table_figure(header, rows, footnote, directory / "main_results.png", settings.dpi)
    written += [directory / "main_results.csv", directory / "main_results.png"]

    ambiguity = _table(run, "ambiguity")
    if not ambiguity.empty:
        ambiguity.to_csv(directory / "ambiguity.csv", index=False)
        figures.category_figure(
            ambiguity,
            models,
            directory / "ambiguity.png",
            "ambiguity",
            tuple(a.value for a in Ambiguity),
            dpi=settings.dpi,
            note=f"{run.citation}. Tags added after the results were seen: exploratory.",
        )
        written += [directory / "ambiguity.csv", directory / "ambiguity.png"]

    reviews = [(source, read_review(source)) for source in settings.review_logs]
    logged = [review for _, review in reviews if review is not None]
    if logged:
        records = [
            {
                "review": r.title,
                "category": c.value,
                "fixes": r.fixes.get(c.value, 0),
                "total_fixes": r.total,
                "total_minutes": "not recorded" if r.minutes is None else f"{r.minutes:g}",
            }
            for r in logged
            for c in FixCategory
        ]
        pd.DataFrame(records).to_csv(directory / "review_log.csv", index=False)
        figures.review_figure(logged, directory / "review_log.png", settings.dpi)
        written += [directory / "review_log.csv", directory / "review_log.png"]

    figures.architecture_figure(settings.architecture_figure, settings.dpi)
    (directory / "numbers.md").write_text(numbers(config, run, reviews), encoding="utf-8")
    written += [settings.architecture_figure, directory / "numbers.md"]
    log.info("writeup built", extra={"directory": str(directory), "files": len(written)})
    return WriteupSummary(directory, tuple(written))
