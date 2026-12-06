"""What is each part of the curated layer worth? Take one part out, answer the test set again.

Setup C gives the model a slice of the curated layer. This module writes damaged copies of that
layer, each without one part (the rules, the join paths, the dimensions, the synonyms, or the
denominators and other readings of the metrics), and runs setup C alone on the frozen questions
with each copy. The answers are compared with the published run of setup C on the same
questions. The layer itself is never edited, and nothing is tuned: this only measures.

One model and one repeat are used, so the comparison is made with the first repeat of the
published run. A question counts as a pair of verdicts (right or wrong with and without the part).
"""

import copy
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd
import yaml
from statsmodels.stats.multitest import multipletests

from aeroverse.config import AblationConfig, ReportConfig, RunConfig, Setup
from aeroverse.errors import DataError, LayerError, ValidationError
from aeroverse.evalx.report import markdown_table, percent, points, probability
from aeroverse.evalx.runner import RunPlan, RunSummary, plan_run, results_path, run_experiment
from aeroverse.evalx.stats import bootstrap_interval, load_results, mcnemar_exact, scored
from aeroverse.layer.loader import layer_files
from aeroverse.llm.client import LLMClient
from aeroverse.logging import get_logger

log = get_logger(__name__)

Sections = dict[str, list[dict[str, Any]]]
FULL = "full"


@dataclass(frozen=True)
class Variant:
    name: str
    removes: str  # said in the report
    change: Callable[[Sections], Sections]


def _drop(section: str) -> Callable[[Sections], Sections]:
    return lambda sections: {k: v for k, v in sections.items() if k != section}


def _strip(*fields: str) -> Callable[[Sections], Sections]:
    def change(sections: Sections) -> Sections:
        return {
            section: [{k: v for k, v in entry.items() if k not in fields} for entry in entries]
            for section, entries in sections.items()
        }

    return change


VARIANTS: dict[str, Variant] = {
    v.name: v
    for v in (
        Variant(
            "no_rules", "the business rules (airline identity, code reuse, formats)", _drop("rules")
        ),
        Variant("no_joins", "the legal join paths", _drop("joins")),
        Variant("no_dimensions", "the dimensions (periods, places, regions)", _drop("dimensions")),
        Variant(
            "no_synonyms",
            "every synonym, so the retriever matches names and text only",
            _strip("synonyms"),
        ),
        Variant(
            "no_readings",
            "the denominator, null handling and other readings of each metric",
            _strip("denominator", "null_handling", "alternatives"),
        ),
    )
}


def _names(documents: dict[str, Sections]) -> set[str]:
    return {
        entry["name"]
        for sections in documents.values()
        for items in sections.values()
        for entry in items
    }


def damaged(documents: dict[str, Sections], variant: Variant) -> dict[str, Sections]:
    """The files of the layer after ``variant``: empty files go, and so do dangling ``requires``."""
    # A copy, so that one variant never changes what the next one starts from.
    changed = {name: variant.change(copy.deepcopy(s)) for name, s in documents.items()}
    changed = {name: sections for name, sections in changed.items() if any(sections.values())}
    present = _names(changed)
    for sections in changed.values():
        for entries in sections.values():
            for entry in entries:
                if "requires" in entry:
                    kept = [name for name in entry["requires"] if name in present]
                    if kept:
                        entry["requires"] = kept
                    else:
                        del entry["requires"]
    return changed


def read_layer(directory: Path) -> dict[str, Sections]:
    files = layer_files(directory)
    if not files:
        raise LayerError("no layer YAML files found", file=directory)
    documents: dict[str, Sections] = {}
    for file in files:
        try:
            documents[file.name] = yaml.safe_load(file.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise LayerError(f"cannot read YAML: {exc}", file=file) from exc
    return documents


def write_variants(config: RunConfig) -> dict[str, Path]:
    """Write the damaged copies of the curated layer, replacing any earlier copy."""
    settings = _settings(config)
    unknown = sorted(set(settings.variants) - set(VARIANTS))
    if unknown:
        raise ValidationError(
            f"unknown ablation variant(s) {', '.join(unknown)}; known: {', '.join(VARIANTS)}"
        )
    documents = read_layer(config.paths.curated_layer_dir)
    written: dict[str, Path] = {}
    for name in settings.variants:
        directory = settings.layers_dir / name
        directory.mkdir(parents=True, exist_ok=True)
        for old in directory.glob("*.yaml"):
            old.unlink()
        for file, sections in damaged(documents, VARIANTS[name]).items():
            body = yaml.safe_dump(sections, sort_keys=False, width=100, allow_unicode=True)
            (directory / file).write_text(body, encoding="utf-8")
        written[name] = directory
    return written


def _settings(config: RunConfig) -> AblationConfig:
    if config.ablation is None:
        raise ValidationError(f"config {config.name} has no ablation section")
    return config.ablation


def variant_config(config: RunConfig, name: str, directory: Path) -> RunConfig:
    """The run of setup C with the damaged layer: its own name, its own results file."""
    settings = _settings(config)
    return config.model_copy(
        update={
            "name": f"{config.name}-ablation-{name}",
            "paths": config.paths.model_copy(update={"curated_layer_dir": directory}),
            "llm": config.llm.model_copy(update={"models": (settings.model,)}),
            "experiment": config.experiment.model_copy(
                update={"setups": (Setup.C,), "repeats": settings.repeats, "question_limit": None}
            ),
        }
    )


def plan_ablation(
    config: RunConfig, client: LLMClient, *, limit: int | None = None
) -> dict[str, RunPlan]:
    """The calls each variant would make. Writes the damaged layers, calls no model."""
    layers = write_variants(config)
    return {
        name: plan_run(variant_config(config, name, directory), client, limit=limit)
        for name, directory in layers.items()
    }


def run_ablation(
    config: RunConfig, client: LLMClient, *, limit: int | None = None
) -> tuple[dict[str, RunSummary], Path | None]:
    """Answer the questions with each damaged layer, then write the comparison."""
    layers = write_variants(config)
    summaries: dict[str, RunSummary] = {}
    for name, directory in layers.items():
        log.info("ablation_variant", extra={"variant": name, "layer": directory})
        summaries[name] = run_experiment(
            variant_config(config, name, directory), client, limit=limit
        )
    return summaries, write_ablation(config, limit=limit)


# What is compared --------------------------------------------------------------------------


def _verdicts(frame: pd.DataFrame, model: str, repeat: int) -> pd.Series:
    """One verdict per question: did setup C match the reference, in one repeat."""
    own = scored(frame)
    own = own[(own.setup == Setup.C.value) & (own.model == model) & (own.repeat == repeat)]
    return own.set_index("question_id")["execution_match"].astype(bool)


def compare(
    full: pd.DataFrame,
    variants: dict[str, pd.DataFrame],
    *,
    model: str,
    report: ReportConfig,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The overall table, and accuracy by question category, with and without each part."""
    repeat = int(full.repeat.min())
    base = _verdicts(full, model, repeat)
    if base.empty:
        raise DataError(f"the published run has no setup C answers of {model}")
    categories = full.drop_duplicates("question_id").set_index("question_id")["category"]
    rows = [{"variant": FULL, "questions": len(base), "accuracy": float(base.mean())}]
    by_category = {FULL: base.groupby(categories.reindex(base.index)).mean()}
    for name, frame in variants.items():
        verdicts = _verdicts(frame, model, int(frame.repeat.min()))
        paired = pd.concat([base.rename("full"), verdicts.rename("variant")], axis=1, join="inner")
        paired = paired.astype(bool)
        if paired.empty:
            raise DataError(f"variant {name} has no answers in common with the published run")
        first = paired["full"].to_numpy()
        second = paired["variant"].to_numpy()
        low, high = bootstrap_interval(first.astype(float) - second.astype(float), report)
        only_full = int((first & ~second).sum())
        only_variant = int((second & ~first).sum())
        rows.append(
            {
                "variant": name,
                "questions": len(paired),
                "accuracy": float(second.mean()),
                "difference": float(second.mean() - first.mean()),
                "ci_low": -high,  # the interval above is of full minus variant
                "ci_high": -low,
                "only_full": only_full,
                "only_variant": only_variant,
                "p_value": mcnemar_exact(only_full, only_variant),
            }
        )
        by_category[name] = paired["variant"].groupby(categories.reindex(paired.index)).mean()
    table = pd.DataFrame(rows)
    tested = table["p_value"].notna()
    if tested.any():
        table.loc[tested, "p_holm"] = multipletests(table.loc[tested, "p_value"], method="holm")[1]
    by_category_table = pd.DataFrame(by_category)[[FULL, *variants]].reset_index()
    by_category_table = by_category_table.rename(columns={by_category_table.columns[0]: "category"})
    return table, by_category_table


def render(
    table: pd.DataFrame, categories: pd.DataFrame, *, model: str, removes: dict[str, str], note: str
) -> str:
    named = table.assign(removes=table["variant"].map({FULL: "nothing", **removes}))
    lines = [
        "# Ablation of the curated layer",
        "",
        f"Setup C answered the frozen test questions with {model}, once per variant. Each variant "
        "is the curated layer without one part. The comparison is with the first repeat of the "
        "published run of setup C on the same questions. Differences are in percentage points; "
        "the interval is a bootstrap over questions; p is an exact McNemar test, Holm-corrected "
        "over the variants.",
        "",
        markdown_table(
            named,
            {
                "variant": ("Variant", str),
                "removes": ("Removes", str),
                "questions": ("Questions", lambda v: f"{v:.0f}"),
                "accuracy": ("Execution match %", percent),
                "difference": ("Difference (points)", points),
                "ci_low": ("CI low", points),
                "ci_high": ("CI high", points),
                "only_full": (
                    "Right only with the part",
                    lambda v: "-" if pd.isna(v) else f"{v:.0f}",
                ),
                "only_variant": (
                    "Right only without it",
                    lambda v: "-" if pd.isna(v) else f"{v:.0f}",
                ),
                "p_holm": ("p (Holm)", lambda v: "-" if pd.isna(v) else probability(v)),
            },
        ),
        "",
        "## By question category (execution match %)",
        "",
        markdown_table(
            categories,
            {"category": ("Category", str), **{c: (c, percent) for c in categories.columns[1:]}},
        ),
    ]
    if note:
        lines += ["", note]
    return "\n".join(lines) + "\n"


def write_ablation(config: RunConfig, *, limit: int | None = None) -> Path | None:
    """Compare the variants' results files with the published run and write the report."""
    settings = _settings(config)
    full = load_results(results_path(config, None))
    variants = {
        name: load_results(
            results_path(variant_config(config, name, settings.layers_dir / name), limit)
        )
        for name in settings.variants
    }
    table, categories = compare(full, variants, model=settings.model, report=config.report)
    note = (
        "Smoke run: only the first questions were answered, so these figures say little."
        if limit
        else ""
    )
    directory = config.paths.results_dir / config.name
    directory.mkdir(parents=True, exist_ok=True)
    table.to_csv(directory / "ablation.csv", index=False)
    categories.to_csv(directory / "ablation_categories.csv", index=False)
    target = directory / "ablation.md"
    removes = {name: VARIANTS[name].removes for name in settings.variants}
    target.write_text(
        render(table, categories, model=settings.model, removes=removes, note=note),
        encoding="utf-8",
    )
    return target
