import json
from pathlib import Path

import numpy as np
import pytest
import yaml
from factories import make_config
from typer.testing import CliRunner

from aeroverse import cli
from aeroverse.config import ReportConfig, RunConfig, load_config
from aeroverse.errors import DataError
from aeroverse.evalx import stats
from aeroverse.evalx.questions import file_hash
from aeroverse.evalx.report import build_report

SETTINGS = ReportConfig(bootstrap_samples=500)
PRIMARY, SECOND = "gemini-3.8-flash", "gemini-3.5-flash-lite"
MODELS = (PRIMARY, SECOND)


def record(question: int, setup: str, matched: bool, **changes: object) -> dict:
    base = {
        "question_id": f"D{question:03d}",
        "category": "simple" if question <= 4 else "time",
        "setup": setup,
        "model": PRIMARY,
        "repeat": 1,
        "status": "ok",
        "execution_match": matched,
        "exact_match": False,
        "attempts": 1,
        "input_tokens": 100,
        "output_tokens": 10,
        "thought_tokens": 0,
        "cost_usd": 0.001,
        "run": "test",
        "questions_sha256": "q" * 64,
        "data_fingerprint": "d" * 64,
        "git_commit": "c" * 40,
        "git_dirty": False,
    }
    return {**base, **changes}


def grid() -> list[dict]:
    """Eight questions: C is always right, A only on the first two."""
    return [
        record(q, setup, setup == "C" or q <= 2, model=model)
        for model in MODELS
        for q in range(1, 9)
        for setup in ("A", "C")
    ]


def write(path: Path, records: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return path


def test_repeats_are_averaged_and_infrastructure_failures_left_out(tmp_path: Path) -> None:
    records = [
        record(1, "A", True, repeat=1),
        record(1, "A", False, repeat=2),
        record(1, "A", False, repeat=3, status="infrastructure"),
        record(2, "A", True, repeat=1, attempts=2),
        record(2, "A", True, repeat=2),
        record(2, "A", True, repeat=3),
    ]
    frame = stats.load_results(write(tmp_path / "r.jsonl", records))
    row = stats.accuracy_table(frame, SETTINGS, MODELS).iloc[0]
    assert (row.questions, row.answers, row.infrastructure) == (2, 5, 1)
    assert row.execution_accuracy == pytest.approx(0.75)
    assert row.stable == pytest.approx(0.5)
    assert row.retried == pytest.approx(0.2)
    assert 0.5 <= row.ci_low <= row.execution_accuracy <= row.ci_high <= 1.0


def test_bootstrap_is_reproducible_and_collapses_without_variation() -> None:
    values = np.array([0.0, 1.0, 1.0, 0.0, 1.0])
    assert stats.bootstrap_interval(values, SETTINGS) == stats.bootstrap_interval(values, SETTINGS)
    assert stats.bootstrap_interval(np.ones(5), SETTINGS) == (1.0, 1.0)


@pytest.mark.parametrize(("first", "second", "p"), [(0, 0, 1.0), (6, 0, 0.03125), (3, 3, 1.0)])
def test_mcnemar_exact(first: int, second: int, p: float) -> None:
    assert stats.mcnemar_exact(first, second) == pytest.approx(p)


def test_planned_comparisons_are_paired_and_holm_corrected(tmp_path: Path) -> None:
    records = grid() + [record(q, "E", q <= 5, model=PRIMARY) for q in range(1, 9)]
    frame = stats.load_results(write(tmp_path / "r.jsonl", records))
    table = stats.comparison_table(frame, SETTINGS, MODELS)
    primary = table[table.model == PRIMARY].set_index("comparison")
    assert list(primary.index) == ["C - A", "E - A", "C - E"]
    assert primary.loc["C - A", "difference"] == pytest.approx(0.75)
    assert (primary.loc["C - A", "only_first"], primary.loc["C - A", "only_second"]) == (6, 0)
    assert primary.loc["C - A", "p_value"] == pytest.approx(0.03125)
    assert primary.loc["C - A", "p_holm"] == pytest.approx(0.09375)
    # The correction family is one model: the second model has a single comparison.
    other = table[table.model == SECOND]
    assert other.p_holm.tolist() == other.p_value.tolist()


@pytest.mark.parametrize(
    ("records", "message"),
    [
        ([], "is empty"),
        ([record(1, "A", True), record(1, "A", True)], "same answer twice"),
        (
            [record(1, "A", True), record(2, "A", True, data_fingerprint="other")],
            "mixes different data_fingerprint",
        ),
        ([{"question_id": "D001"}], "lacks values for"),
    ],
)
def test_untrustworthy_results_are_refused(
    tmp_path: Path, records: list[dict], message: str
) -> None:
    with pytest.raises(DataError, match=message):
        stats.load_results(write(tmp_path / "r.jsonl", records))


def test_missing_and_damaged_results_files(tmp_path: Path) -> None:
    with pytest.raises(DataError, match="run the experiment first"):
        stats.load_results(tmp_path / "absent.jsonl")
    (tmp_path / "bad.jsonl").write_text("{not json\n")
    with pytest.raises(DataError, match="damaged"):
        stats.load_results(tmp_path / "bad.jsonl")


def configured(tmp_path: Path) -> RunConfig:
    make_config(tmp_path)
    raw = yaml.safe_load((tmp_path / "run.yaml").read_text())
    questions = tmp_path / "questions.yaml"
    questions.write_text(
        yaml.safe_dump(
            {
                "questions": [
                    {
                        "id": f"D{i:03d}",
                        "category": "simple" if i <= 4 else "time",
                        "question": f"How many flights, take {i}?",
                        "reference_sql": "SELECT count(*) FROM fact_flight",
                    }
                    for i in range(1, 9)
                ]
            }
        )
    )
    raw["paths"].update(questions_file=str(questions), results_dir=str(tmp_path / "results"))
    raw["experiment"].update(setups=["A", "C"], repeats=1, question_limit=None, freeze_tag=None)
    raw["llm"]["models"] = list(MODELS)
    raw["report"] = {"bootstrap_samples": 500}
    (tmp_path / "run.yaml").write_text(yaml.safe_dump(raw))
    return load_config(tmp_path / "run.yaml")


def results_for(config: RunConfig, records: list[dict], suffix: str = "") -> None:
    digest = file_hash(config.paths.questions_file)
    write(
        config.paths.results_dir / f"{config.name}{suffix}.jsonl",
        [{**r, "questions_sha256": digest} for r in records],
    )


def test_report_writes_tables_figures_and_summary_identically_twice(tmp_path: Path) -> None:
    config = configured(tmp_path)
    results_for(config, grid())
    first = build_report(config)
    assert set(first.files) == {
        "accuracy.csv",
        "categories.csv",
        "comparisons.csv",
        "usage.csv",
        "questions.csv",
        "accuracy.png",
        "categories.png",
        "comparisons.png",
        "summary.md",
    }
    assert (first.records, first.planned, first.infrastructure) == (32, 32, 0)
    contents = {name: (first.directory / name).read_bytes() for name in first.files}
    summary = contents["summary.md"].decode()
    assert "| gemini-3.8-flash | C | 8 | 100.0 |" in summary
    assert "| gemini-3.8-flash | H1 | C - A | 8 | +75.0 |" in summary
    assert "Incomplete" not in summary
    build_report(config)
    assert {name: (first.directory / name).read_bytes() for name in first.files} == contents


def test_a_limited_incomplete_run_is_labelled_and_kept_apart(tmp_path: Path) -> None:
    config = configured(tmp_path)
    results_for(config, [record(1, "A", True), record(2, "A", True)], ".limit2")
    summary = build_report(config, limit=2)
    assert summary.directory.name.endswith(".limit2")
    assert (summary.records, summary.planned) == (2, 8)
    assert "Incomplete run" in (summary.directory / "summary.md").read_text()
    assert "comparisons.csv" not in summary.files


def test_report_refuses_results_for_other_questions(tmp_path: Path) -> None:
    config = configured(tmp_path)
    write(config.paths.results_dir / f"{config.name}.jsonl", grid())
    with pytest.raises(DataError, match="different version"):
        build_report(config)


def test_report_refuses_a_run_with_nothing_scored(tmp_path: Path) -> None:
    config = configured(tmp_path)
    results_for(config, [record(1, "A", False, status="infrastructure")])
    with pytest.raises(DataError, match="nothing to score"):
        build_report(config)


def test_report_command(tmp_path: Path) -> None:
    config = configured(tmp_path)
    results_for(config, grid())
    result = CliRunner().invoke(cli.app, ["report", "--config", str(tmp_path / "run.yaml")])
    assert result.exit_code == 0, result.output
    assert "report: 32/32 answers, 0 infrastructure failures" in result.output


def test_strict_validity_and_refusal_accuracy(tmp_path: Path) -> None:
    """Four answers: a second reading, a plain match, a right refusal, an unnecessary one."""
    records = [
        record(1, "A", True, strict_match=False),
        record(2, "A", True),
        record(3, "A", True, status="refused", should_refuse=True),
        record(4, "A", False, status="refused"),
    ]
    frame = stats.load_results(write(tmp_path / "r.jsonl", records))
    row = stats.accuracy_table(frame, SETTINGS, MODELS).iloc[0]
    assert row.execution_accuracy == pytest.approx(0.75)
    assert row.strict_accuracy == pytest.approx(0.5)
    assert row.refusal_accuracy == pytest.approx(0.75)
    assert row.valid == pytest.approx(0.5)


def test_plain_results_have_no_strict_or_refusal_columns(tmp_path: Path) -> None:
    frame = stats.load_results(write(tmp_path / "r.jsonl", grid()))
    table = stats.accuracy_table(frame, SETTINGS, MODELS)
    assert not {"strict_accuracy", "refusal_accuracy"} & set(table.columns)
    assert "valid" in table
