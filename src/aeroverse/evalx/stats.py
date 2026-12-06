"""Statistical comparison of setups. The plan behind it is in docs/analysis_plan.md.

The unit of analysis is the question. Repeats of one question are not independent, so they are
averaged first. Infrastructure failures are not answers: they are counted and left out.
"""

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import binomtest
from statsmodels.stats.multitest import multipletests

from aeroverse.config import ReportConfig, Setup
from aeroverse.errors import DataError
from aeroverse.pipeline.answer import Status

KEY = ["question_id", "setup", "model", "repeat"]
PROVENANCE = ["run", "questions_sha256", "data_fingerprint"]
COLUMNS = [
    *KEY,
    *PROVENANCE,
    "category",
    "status",
    "execution_match",
    "exact_match",
    "attempts",
    "input_tokens",
    "output_tokens",
    "thought_tokens",
    "cost_usd",
    "git_commit",
    "git_dirty",
]


@dataclass(frozen=True)
class Comparison:
    first: Setup
    second: Setup
    hypothesis: str

    @property
    def label(self) -> str:
        return f"{self.first.value} - {self.second.value}"


# Fixed before the final run. Adding a comparison after seeing results would be fishing.
PLANNED = (
    Comparison(Setup.C, Setup.A, "H1"),
    Comparison(Setup.E, Setup.A, "H2"),
    Comparison(Setup.C, Setup.E, "H2"),
    Comparison(Setup.F, Setup.E, "H3"),
    Comparison(Setup.C, Setup.F, "H3"),
    Comparison(Setup.D_RAW, Setup.B, "H4"),
    Comparison(Setup.C, Setup.D_RAW, "H4"),
    Comparison(Setup.C, Setup.D_REVIEWED, "H4"),
)


def load_results(path: Path) -> pd.DataFrame:
    """Read one results file, refusing anything that cannot be analysed as a single run."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        records = [json.loads(line) for line in lines if line.strip()]
    except OSError as exc:
        raise DataError(f"no results at {path}; run the experiment first") from exc
    except ValueError as exc:
        raise DataError(f"results file {path} is damaged: {exc}") from exc
    if not records:
        raise DataError(f"results file {path} is empty")
    frame = pd.DataFrame.from_records(records)
    missing = [column for column in COLUMNS if column not in frame or frame[column].isna().any()]
    if missing:
        raise DataError(f"results file {path} lacks values for: {', '.join(missing)}")
    mixed = [column for column in PROVENANCE if frame[column].nunique() > 1]
    if mixed:
        raise DataError(f"results file {path} mixes different {', '.join(mixed)}")
    if frame.duplicated(KEY).any():
        raise DataError(f"results file {path} holds the same answer twice")
    # Written only for questions with other valid readings, or that should be refused.
    if "strict_match" in frame:
        frame["strict_match"] = frame["strict_match"].fillna(frame["execution_match"]).astype(bool)
    if "should_refuse" in frame:
        frame["should_refuse"] = frame["should_refuse"].fillna(False).astype(bool)
    return frame


def has_refusals(frame: pd.DataFrame) -> bool:
    return "should_refuse" in frame or bool((frame.status == Status.REFUSED.value).any())


def scored(frame: pd.DataFrame) -> pd.DataFrame:
    return frame[frame["status"] != Status.INFRASTRUCTURE.value]


def per_question(frame: pd.DataFrame, column: str = "execution_match") -> pd.DataFrame:
    """Share of repeats that matched, for every model, setup and question."""
    values = scored(frame).assign(score=lambda f: f[column].astype(float))
    grouped = values.groupby(["model", "setup", "question_id", "category"], sort=True)
    return grouped["score"].mean().reset_index()


def bootstrap_interval(values: np.ndarray, config: ReportConfig) -> tuple[float, float]:
    """Percentile interval for the mean, resampling questions."""
    values = np.asarray(values, dtype=float)
    generator = np.random.default_rng(config.seed)
    picks = generator.integers(0, len(values), size=(config.bootstrap_samples, len(values)))
    means = values[picks].mean(axis=1)
    tail = (1 - config.confidence) / 2
    low, high = np.quantile(means, [tail, 1 - tail])
    return float(low), float(high)


def _ordered(table: pd.DataFrame, models: tuple[str, ...]) -> pd.DataFrame:
    """Sort rows by configured model order, then by setup order."""
    setups = [setup.value for setup in Setup]
    ranks = {
        "model": {m: i for i, m in enumerate(models)},
        "setup": {s: i for i, s in enumerate(setups)},
    }
    by = [column for column in ("model", "setup", "category") if column in table]
    return table.sort_values(
        by, key=lambda c: c.map(ranks[c.name]) if c.name in ranks else c, kind="stable"
    ).reset_index(drop=True)


def accuracy_table(
    frame: pd.DataFrame, config: ReportConfig, models: tuple[str, ...]
) -> pd.DataFrame:
    """One row per model and setup. Accuracies are fractions."""
    execution = per_question(frame)
    exact = per_question(frame, "exact_match")
    strict = per_question(frame, "strict_match") if "strict_match" in frame else None
    refusals = has_refusals(frame)
    if refusals:
        expected = frame.get("should_refuse", False)
        frame = frame.assign(refused_rightly=(frame.status == Status.REFUSED.value) == expected)
    rows = []
    for (model, setup), answers in frame.groupby(["model", "setup"]):
        usable = scored(answers)
        questions = execution[(execution.model == model) & (execution.setup == setup)]["score"]
        row = {
            "model": model,
            "setup": setup,
            "questions": len(questions),
            "answers": len(usable),
            "infrastructure": len(answers) - len(usable),
        }
        if len(questions):
            low, high = bootstrap_interval(questions.to_numpy(), config)
            exact_scores = exact[(exact.model == model) & (exact.setup == setup)]["score"]
            row.update(
                execution_accuracy=questions.mean(),
                ci_low=low,
                ci_high=high,
                exact_accuracy=exact_scores.mean(),
                # Questions whose repeats all agree on right or wrong.
                stable=questions.isin([0.0, 1.0]).mean(),
                bad_sql=(usable.status == Status.BAD_SQL.value).mean(),
                malformed=(usable.status == Status.MALFORMED.value).mean(),
                retried=(usable.attempts > 1).mean(),
                valid=(usable.status == Status.OK.value).mean(),  # passed the checks and ran
            )
            if strict is not None:
                mine = strict[(strict.model == model) & (strict.setup == setup)]
                row["strict_accuracy"] = mine["score"].mean()
            if refusals:
                # Share of answers that refused exactly when they should have.
                row["refusal_accuracy"] = usable["refused_rightly"].mean()
        rows.append(row)
    return _ordered(pd.DataFrame(rows), models)


def category_table(frame: pd.DataFrame, models: tuple[str, ...]) -> pd.DataFrame:
    grouped = per_question(frame).groupby(["model", "setup", "category"])["score"]
    table = grouped.agg(questions="count", execution_accuracy="mean").reset_index()
    return _ordered(table, models)


def ambiguity_table(
    frame: pd.DataFrame, tags: dict[str, str], models: tuple[str, ...]
) -> pd.DataFrame:
    """Accuracy by what each question leaves open."""
    scores = per_question(frame)
    scores = scores.assign(ambiguity=scores.question_id.map(tags))
    grouped = scores.groupby(["model", "setup", "ambiguity"])["score"]
    table = grouped.agg(questions="count", execution_accuracy="mean").reset_index()
    return _ordered(table, models)


def failure_table(failures: list[dict], models: tuple[str, ...]) -> pd.DataFrame:
    """Wrong answers (all repeats) by label, one row per model and setup."""
    if not failures:
        return pd.DataFrame()
    counts = pd.DataFrame(failures).groupby(["model", "setup", "label"]).size()
    table = counts.unstack(fill_value=0)
    table.insert(0, "wrong", table.sum(axis=1))
    table.columns.name = None
    return _ordered(table.reset_index(), models)


def usage_table(frame: pd.DataFrame, models: tuple[str, ...]) -> pd.DataFrame:
    grouped = scored(frame).groupby(["model", "setup"])
    table = grouped.agg(
        input_tokens=("input_tokens", "mean"),
        output_tokens=("output_tokens", "mean"),
        thought_tokens=("thought_tokens", "mean"),
        cost_per_answer_usd=("cost_usd", "mean"),
        total_cost_usd=("cost_usd", "sum"),
    ).reset_index()
    return _ordered(table, models)


def mcnemar_exact(only_first: int, only_second: int) -> float:
    """Two-sided exact McNemar test on the discordant pairs."""
    total = only_first + only_second
    return 1.0 if total == 0 else float(binomtest(only_first, total, 0.5).pvalue)


def comparison_table(
    frame: pd.DataFrame, config: ReportConfig, models: tuple[str, ...]
) -> pd.DataFrame:
    """Planned paired comparisons, Holm-corrected within each model."""
    scores = per_question(frame)
    rows = []
    for model in models:
        wide = scores[scores.model == model].pivot(
            index="question_id", columns="setup", values="score"
        )
        family = []
        for comparison in PLANNED:
            names = [comparison.first.value, comparison.second.value]
            if not set(names) <= set(wide.columns):
                continue
            paired = wide[names].dropna()
            if paired.empty:
                continue
            first, second = paired[names[0]].to_numpy(), paired[names[1]].to_numpy()
            low, high = bootstrap_interval(first - second, config)
            # McNemar needs one verdict per question: right in more than half of the repeats.
            only_first = int(((first > 0.5) & ~(second > 0.5)).sum())
            only_second = int(((second > 0.5) & ~(first > 0.5)).sum())
            family.append(
                {
                    "model": model,
                    "hypothesis": comparison.hypothesis,
                    "comparison": comparison.label,
                    "questions": len(paired),
                    "difference": float((first - second).mean()),
                    "ci_low": low,
                    "ci_high": high,
                    "only_first": only_first,
                    "only_second": only_second,
                    "p_value": mcnemar_exact(only_first, only_second),
                }
            )
        if family:
            corrected = multipletests([row["p_value"] for row in family], method="holm")[1]
            for row, value in zip(family, corrected, strict=True):
                row["p_holm"] = float(value)
        rows.extend(family)
    return pd.DataFrame(rows)


def question_table(frame: pd.DataFrame, models: tuple[str, ...]) -> pd.DataFrame:
    """Per-question scores side by side, for error analysis."""
    wide = per_question(frame).pivot(
        index=["model", "question_id", "category"], columns="setup", values="score"
    )
    columns = [setup.value for setup in Setup if setup.value in wide.columns]
    table = wide[columns].reset_index()
    table.columns.name = None
    rank = {m: i for i, m in enumerate(models)}
    return table.sort_values(
        ["model", "question_id"], key=lambda c: c.map(rank) if c.name == "model" else c
    ).reset_index(drop=True)
