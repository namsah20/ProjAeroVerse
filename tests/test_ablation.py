"""The ablation of the curated layer: damaged copies, the comparison and the run."""

import copy
from pathlib import Path

import pandas as pd
import pytest
import yaml
from factories import REPO
from test_layer import SCHEMA
from test_runner import _client, _configure, _good, base
from typer.testing import CliRunner

from aeroverse import cli
from aeroverse.config import AblationConfig, ReportConfig, RunConfig, load_config
from aeroverse.errors import DataError, ValidationError
from aeroverse.evalx.ablation import (
    FULL,
    VARIANTS,
    compare,
    damaged,
    plan_ablation,
    read_layer,
    render,
    run_ablation,
    variant_config,
    write_variants,
)
from aeroverse.evalx.runner import results_path, run_experiment
from aeroverse.layer.loader import layer_hash, load_layer

__all__ = ["base"]  # the module fixture of test_runner

CURATED = REPO / "layers/curated"
REPORT = ReportConfig(bootstrap_samples=200, confidence=0.9, seed=1)


def entries(documents: dict) -> list[dict]:
    return [e for sections in documents.values() for items in sections.values() for e in items]


# The damaged layers ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", list(VARIANTS))
def test_every_variant_leaves_a_layer_that_still_loads(name: str, tmp_path: Path) -> None:
    documents = read_layer(CURATED)
    for file, sections in damaged(documents, VARIANTS[name]).items():
        (tmp_path / file).write_text(yaml.safe_dump(sections, sort_keys=False), encoding="utf-8")
    layer = load_layer(tmp_path, SCHEMA)
    whole = load_layer(CURATED, SCHEMA)
    assert len(layer.entries()) <= len(whole.entries())


def test_each_variant_takes_out_only_its_own_part() -> None:
    documents = read_layer(CURATED)
    whole = {
        s: sum(len(i) for d in documents.values() for k, i in d.items() if k == s)
        for s in ("tables", "metrics", "dimensions", "joins", "rules")
    }

    def count(variant: str, section: str) -> int:
        made = damaged(documents, VARIANTS[variant])
        return sum(len(d.get(section, [])) for d in made.values())

    assert count("no_rules", "rules") == 0 and count("no_rules", "metrics") == whole["metrics"]
    assert count("no_joins", "joins") == 0 and count("no_joins", "rules") == whole["rules"]
    assert count("no_dimensions", "dimensions") == 0
    assert count("no_dimensions", "tables") == whole["tables"]
    made = entries(damaged(documents, VARIANTS["no_synonyms"]))
    assert not any("synonyms" in e for e in made) and any(
        "synonyms" in e for e in entries(documents)
    )
    made = entries(damaged(documents, VARIANTS["no_readings"]))
    assert not any({"denominator", "null_handling", "alternatives"} & set(e) for e in made)


def test_a_variant_does_not_change_what_the_next_one_starts_from() -> None:
    documents = read_layer(CURATED)
    before = copy.deepcopy(documents)
    for variant in VARIANTS.values():
        damaged(documents, variant)
    assert documents == before


def test_a_requirement_on_a_removed_entry_is_dropped() -> None:
    documents = {
        "a.yaml": {"rules": [{"name": "r", "description": "d", "source": "curated"}]},
        "b.yaml": {
            "metrics": [
                {
                    "name": "m",
                    "description": "d",
                    "source": "curated",
                    "expression": "count(x.y)",
                    "requires": ["r"],
                },
                {
                    "name": "n",
                    "description": "d",
                    "source": "curated",
                    "expression": "count(x.y)",
                    "requires": ["r", "m"],
                },
            ]
        },
    }
    made = damaged(documents, VARIANTS["no_rules"])
    assert list(made) == ["b.yaml"]  # the file with only rules is gone
    first, second = made["b.yaml"]["metrics"]
    assert "requires" not in first and second["requires"] == ["m"]


def test_the_damaged_copies_are_written_and_the_layer_is_left_alone(
    base: RunConfig, tmp_path: Path
) -> None:
    config = _with_ablation(_configure(base, tmp_path), tmp_path)
    before = layer_hash(CURATED)
    stale = tmp_path / "layers/no_rules/old.yaml"
    stale.parent.mkdir(parents=True)
    stale.write_text("rules: []\n")
    written = write_variants(config)
    assert set(written) == set(config.ablation.variants)  # type: ignore[union-attr]
    assert not stale.exists()
    assert not list((written["no_rules"]).glob("rules.yaml"))
    assert (written["no_synonyms"] / "rules.yaml").is_file()
    assert layer_hash(CURATED) == before


def test_an_unknown_variant_or_a_missing_section_is_refused(
    base: RunConfig, tmp_path: Path
) -> None:
    config = _with_ablation(_configure(base, tmp_path), tmp_path, variants=("no_rules", "no_fun"))
    with pytest.raises(ValidationError, match=r"unknown ablation variant.*no_fun"):
        write_variants(config)
    with pytest.raises(ValidationError, match="has no ablation section"):
        (tmp_path / "other").mkdir()
        write_variants(_configure(base, tmp_path / "other"))


def test_the_ablation_model_must_be_one_the_run_uses(tmp_path: Path) -> None:
    raw = yaml.safe_load((REPO / "configs/final.yaml").read_text())
    raw["ablation"]["model"] = "gemini-9"
    with pytest.raises(ValidationError, match=r"not one of llm\.models"):
        load_config_from(raw, tmp_path)
    raw["ablation"]["model"] = "gemini-3.8-flash"
    raw["ablation"]["variants"] = ["no_rules", "no_rules"]
    with pytest.raises(ValidationError):
        load_config_from(raw, tmp_path)


def test_the_shipped_config_names_known_variants() -> None:
    config = load_config(REPO / "configs/final.yaml")
    assert config.ablation is not None
    assert set(config.ablation.variants) <= set(VARIANTS)
    assert config.ablation.model in config.llm.models


def test_a_variant_runs_setup_c_alone_with_its_own_layer_and_results(
    base: RunConfig, tmp_path: Path
) -> None:
    config = _with_ablation(_configure(base, tmp_path), tmp_path)
    made = variant_config(config, "no_rules", tmp_path / "layers/no_rules")
    assert made.name == f"{config.name}-ablation-no_rules"
    assert made.paths.curated_layer_dir == tmp_path / "layers/no_rules"
    assert [s.value for s in made.experiment.setups] == ["C"]
    assert made.llm.models == (config.ablation.model,)  # type: ignore[union-attr]
    assert config.paths.curated_layer_dir == CURATED  # the original is untouched


# The comparison -------------------------------------------------------------------------------


def frame(verdicts: dict[str, bool], *, model: str = "m", repeat: int = 1) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "question_id": q,
                "setup": "C",
                "model": model,
                "repeat": repeat,
                "category": "simple" if q < "T5" else "ambiguous",
                "status": "ok",
                "execution_match": v,
            }
            for q, v in verdicts.items()
        ]
    )


def test_the_comparison_counts_who_is_right_only_with_the_part() -> None:
    questions = [f"T{i}" for i in range(1, 9)]
    full = frame({q: True for q in questions})
    worse = frame({q: i >= 3 for i, q in enumerate(questions)})  # three go wrong
    same = frame({q: True for q in questions})
    table, categories = compare(full, {"worse": worse, "same": same}, model="m", report=REPORT)
    by_name = table.set_index("variant")
    assert list(table.variant) == [FULL, "worse", "same"]
    assert by_name.loc["worse", "difference"] == pytest.approx(-3 / 8)
    assert (by_name.loc["worse", "only_full"], by_name.loc["worse", "only_variant"]) == (3, 0)
    assert by_name.loc["same", "difference"] == 0 and by_name.loc["same", "p_value"] == 1.0
    assert (
        by_name.loc["worse", "ci_low"]
        <= by_name.loc["worse", "difference"]
        <= by_name.loc["worse", "ci_high"]
    )
    assert by_name.loc["worse", "p_holm"] >= by_name.loc["worse", "p_value"]
    assert list(categories.columns) == ["category", FULL, "worse", "same"]
    assert categories.set_index("category").loc["simple", FULL] == 1.0


def test_infrastructure_failures_and_other_models_are_not_compared() -> None:
    full = frame({"T1": True, "T2": True})
    broken = frame({"T1": False, "T2": False})
    broken.loc[broken.question_id == "T1", "status"] = "infrastructure"
    other = frame({"T1": False, "T2": False}, model="n")
    table, _ = compare(full, {"v": broken}, model="m", report=REPORT)
    assert table.set_index("variant").loc["v", "questions"] == 1  # only T2 was answered
    with pytest.raises(DataError, match="no setup C answers of m"):
        compare(other, {"v": broken}, model="m", report=REPORT)
    with pytest.raises(DataError, match="no answers in common"):
        compare(full, {"v": other}, model="m", report=REPORT)


def test_the_report_says_what_each_variant_removes() -> None:
    full = frame({"T1": True, "T2": True})
    table, categories = compare(
        full, {"no_rules": frame({"T1": True, "T2": False})}, model="m", report=REPORT
    )
    text = render(table, categories, model="m", removes={"no_rules": "the rules"}, note="A note.")
    assert text.startswith("# Ablation of the curated layer")
    assert "| full | nothing | 2 | 100.0 |" in text
    assert "| no_rules | the rules | 2 | 50.0 | -50.0 |" in text
    assert "## By question category" in text and text.rstrip().endswith("A note.")


# The run --------------------------------------------------------------------------------------


def _with_ablation(
    config: RunConfig, tmp_path: Path, variants: tuple[str, ...] = ("no_rules", "no_synonyms")
) -> RunConfig:
    settings = AblationConfig(
        model=config.llm.models[0], variants=variants, layers_dir=tmp_path / "layers"
    )
    return config.model_copy(update={"ablation": settings})


def load_config_from(raw: dict, directory: Path) -> RunConfig:
    path = directory / "run.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return load_config(path)


def test_the_variants_are_run_and_compared_with_the_published_run(
    base: RunConfig, tmp_path: Path
) -> None:
    config = _with_ablation(_configure(base, tmp_path, setups=["C"], repeats=1), tmp_path)
    client = _client(config, _good())
    run_experiment(config, client)  # the published run, here with a model that is always right
    plans = plan_ablation(config, client)
    assert set(plans) == {"no_rules", "no_synonyms"} and all(p.answers == 3 for p in plans.values())
    summaries, target = run_ablation(config, client)
    assert all(s.records == 3 for s in summaries.values())
    assert target == config.paths.results_dir / config.name / "ablation.md"
    text = target.read_text(encoding="utf-8")
    assert "| no_rules |" in text and "| no_synonyms |" in text and "| full | nothing | 3 |" in text
    assert (target.parent / "ablation.csv").is_file()
    assert (target.parent / "ablation_categories.csv").is_file()
    assert results_path(variant_config(config, "no_rules", tmp_path), None).is_file()


def test_a_smoke_run_says_so(base: RunConfig, tmp_path: Path) -> None:
    config = _with_ablation(_configure(base, tmp_path, setups=["C"], repeats=1), tmp_path)
    client = _client(config, _good())
    run_experiment(config, client)
    _, target = run_ablation(config, client, limit=1)
    assert target is not None and "Smoke run" in target.read_text(encoding="utf-8")


def test_the_command_estimates_without_a_call_and_then_runs(
    base: RunConfig, tmp_path: Path
) -> None:
    config = _with_ablation(_configure(base, tmp_path, setups=["C"], repeats=1), tmp_path)
    run_experiment(config, _client(config, _good()))
    raw = yaml.safe_load((tmp_path / "run.yaml").read_text())
    raw["ablation"] = {
        "model": config.llm.models[0],
        "variants": ["no_joins"],
        "layers_dir": str(tmp_path / "layers"),
    }
    path = tmp_path / "ablate.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    dry = CliRunner().invoke(cli.app, ["ablate", "--config", str(path), "--dry-run"])
    assert dry.exit_code == 0, dry.output
    assert "no_joins: 3 answers" in dry.output and "in all about $" in dry.output
    assert not list(config.paths.results_dir.glob("*ablation*"))  # a dry run answers nothing
