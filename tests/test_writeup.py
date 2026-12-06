import csv
from pathlib import Path

import pytest
import yaml
from factories import REPO
from test_report import MODELS, configured, grid, results_for, write
from typer.testing import CliRunner

from aeroverse import cli
from aeroverse.config import ReviewLogRef, RunConfig, load_config
from aeroverse.errors import DataError, ValidationError
from aeroverse.evalx.report import build_report
from aeroverse.evalx.writeup import build_writeup, read_review

PUBLISHED = ("fix,date,layer_file,entry,field,change,reason", "F1,2026-01-01,m.yaml,a,sql,c,r")
CURRENT = "entry_id,what_was_wrong,fix,minutes_spent,category"


def file(path: Path, *lines: str) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def reviews(tmp_path: Path) -> list[dict]:
    published = file(tmp_path / "old.csv", *PUBLISHED, "F2,2026-01-01,m.yaml,b,sql,c,r")
    assigned = file(
        tmp_path / "categories.csv",
        "fix,category,note",
        "F1,wrong definition,n",
        "F2,missing entry,n",
    )
    empty = file(tmp_path / "new.csv", CURRENT)
    return [
        {"title": "Published", "log": str(published), "categories": str(assigned)},
        {"title": "Second", "log": str(empty)},
    ]


def with_writeup(tmp_path: Path, logs: list[dict]) -> RunConfig:
    configured(tmp_path)
    raw = yaml.safe_load((tmp_path / "run.yaml").read_text())
    raw["writeup"] = {
        "architecture_figure": str(tmp_path / "figures" / "architecture.png"),
        "dpi": 100,
        "review_logs": logs,
    }
    (tmp_path / "run.yaml").write_text(yaml.safe_dump(raw))
    return load_config(tmp_path / "run.yaml")


def reported(tmp_path: Path) -> RunConfig:
    config = with_writeup(tmp_path, reviews(tmp_path))
    results_for(config, grid())
    build_report(config)
    return config


def test_the_numbers_are_the_report_numbers_with_run_and_commit(tmp_path: Path) -> None:
    config = reported(tmp_path)
    summary = build_writeup(config)
    assert all(path.stat().st_size > 0 for path in summary.files)
    assert {path.name for path in summary.files} == {
        "main_results.csv",
        "main_results.png",
        "review_log.csv",
        "review_log.png",
        "architecture.png",
        "numbers.md",
    }
    with (summary.directory / "main_results.csv").open() as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == len(MODELS) * 2
    first = rows[0]
    assert (first["setup"], first["execution_accuracy_pct"]) == ("A", "25.0")
    assert (first["run"], first["commit"]) == (config.name, "ccccccc")
    text = (summary.directory / "numbers.md").read_text()
    assert f"run {config.name}, commit ccccccc" in text
    # The same rows as the report's summary.
    report = (summary.directory.parent / "summary.md").read_text()
    assert "| gemini-3.8-flash | C | 8 | 100.0 |" in report
    assert "| gemini-3.8-flash | C | 100.0 |" in text
    assert "| gemini-3.8-flash | H1 | C - A | +75.0 |" in text
    assert "Fixes: 2; layer entries touched: 2; minutes: not recorded" in text
    assert "assigned afterwards" in text
    assert f"No fixes logged in {tmp_path / 'new.csv'}" in text


def test_ambiguity_and_latency_appear_when_the_report_has_them(tmp_path: Path) -> None:
    config = reported(tmp_path)
    directory = config.paths.results_dir / config.name
    file(
        directory / "ambiguity.csv",
        "model,setup,ambiguity,questions,execution_accuracy",
        f"{MODELS[0]},A,none,4,0.5",
        f"{MODELS[0]},C,none,4,1.0",
        f"{MODELS[1]},A,none,4,0.5",
        f"{MODELS[1]},C,none,4,1.0",
    )
    timed = {"setup": "A", "git_commit": "e" * 40, "measured_at": "2026-01-02T10:00:00+00:00"}
    write(
        directory / "latency.jsonl",
        [{**timed, "model": m, "total_ms": 1500.0} for m in reversed(MODELS)],
    )
    summary = build_writeup(config)
    assert (summary.directory / "ambiguity.png").exists()
    text = (summary.directory / "numbers.md").read_text()
    assert "added after the results had been seen" in text
    assert "measured 2026-01-02 at commit eeeeeee" in text
    assert text.index(f"| {MODELS[0]} | A | 1 | 1.50 |") < text.index(f"| {MODELS[1]} | A | 1 |")


def test_a_log_with_its_own_categories_counts_minutes(tmp_path: Path) -> None:
    log = file(
        tmp_path / "log.csv",
        CURRENT,
        "a,w,f,2.5,wrong join",
        "a,w,f,1,wrong join",
        "b,w,f,4,missing entry",
    )
    review = read_review(ReviewLogRef(title="t", log=log))
    assert review is not None
    assert (review.total, review.entries, review.minutes) == (3, 2, 7.5)
    assert review.fixes == {"wrong join": 2, "missing entry": 1}
    assert read_review(ReviewLogRef(title="t", log=tmp_path / "absent.csv")) is None


@pytest.mark.parametrize(
    "assigned", [("F2,missing entry,n",), ("F1,typo,n",), ("F1,missing entry,n", "F9,wrong join,n")]
)
def test_categories_must_match_the_log(tmp_path: Path, assigned: tuple[str, ...]) -> None:
    log = file(tmp_path / "log.csv", *PUBLISHED)
    categories = file(tmp_path / "categories.csv", "fix,category,note", *assigned)
    with pytest.raises(ValidationError, match="one known category"):
        read_review(ReviewLogRef(title="t", log=log, categories=categories))


def test_the_published_review_log_is_fully_categorised() -> None:
    config = load_config(REPO / "configs/final.yaml")
    assert config.writeup is not None
    published = config.writeup.review_logs[0]
    review = read_review(
        published.model_copy(
            update={
                "log": REPO / published.log,
                "categories": REPO / published.categories,
            }
        )
    )
    assert review is not None
    assert (review.total, review.entries, review.minutes) == (8, 11, None)


def test_writeup_needs_its_section_and_a_report(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="no writeup section"):
        build_writeup(configured(tmp_path))
    config = with_writeup(tmp_path, [])
    results_for(config, grid())
    with pytest.raises(DataError, match="run the report step first"):
        build_writeup(config)


def test_writeup_command(tmp_path: Path) -> None:
    reported(tmp_path)
    result = CliRunner().invoke(cli.app, ["writeup", "--config", str(tmp_path / "run.yaml")])
    assert result.exit_code == 0, result.output
    assert "writeup: 6 files" in result.output
