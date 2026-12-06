"""The three-step drafter and the review log, with a scripted model."""

from pathlib import Path

import duckdb
import pytest
import yaml
from factories import REPO
from fakes import FakeModel
from typer.testing import CliRunner
from warehouse import built_warehouse

from aeroverse import cli
from aeroverse.config import RunConfig, load_config
from aeroverse.errors import LayerError, LLMError, ValidationError
from aeroverse.layer.drafter import (
    DRAFT_FILE,
    INPUT_FILE,
    column_statistics,
    draft_layer,
    plan_draft,
    sample_rows,
)
from aeroverse.layer.loader import load_layer
from aeroverse.layer.review import apply_review, read_log, start_review
from aeroverse.llm.client import TransportError
from aeroverse.marts.schema import Table, read_schema

ONTOLOGY = """
tables:
  - name: flights
    description: One row per scheduled flight.
    table: fact_flight
    source: curated
dimensions:
  - name: year
    description: Calendar year.
    expression: year(fact_flight.flight_date)
"""
METRICS = """```yaml
metrics:
  - name: flight_count
    description: Scheduled flights.
    expression: count(fact_flight.cancelled)
    synonyms: [flights, how many]
    requires: [flights]
```"""
JOINS = """
joins:
  - name: flight_date_join
    description: "Flights to the calendar: one date each."
    left: fact_flight.flight_date
    right: dim_date.flight_date
rules:
  - name: completed
    description: Completed flights are neither cancelled nor diverted.
    condition: NOT fact_flight.cancelled AND NOT fact_flight.diverted
"""


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> RunConfig:
    return built_warehouse(tmp_path_factory.mktemp("drafter"))


def _configure(base: RunConfig, tmp_path: Path) -> RunConfig:
    raw = base.model_dump(mode="json")
    # Nothing the drafter must not see even exists.
    raw["paths"].update(
        curated_layer_dir=str(tmp_path / "no-curated-layer"),
        questions_file=str(tmp_path / "no-questions.yaml"),
        dev_questions_file=str(tmp_path / "no-dev-questions.yaml"),
        drafted_layer_dir=str(tmp_path / "drafted"),
        reviewed_layer_dir=str(tmp_path / "reviewed"),
        review_copy_dir=str(tmp_path / "working"),
        review_log_file=str(tmp_path / "review_log.csv"),
        cache_dir=str(tmp_path / "cache"),
        cache_archive=None,
    )
    raw["llm"].update(max_retries=0)
    (tmp_path / "run.yaml").write_text(yaml.safe_dump(raw))
    return load_config(tmp_path / "run.yaml")


def _drafted(base: RunConfig, tmp_path: Path) -> RunConfig:
    config = _configure(base, tmp_path)
    draft_layer(config, FakeModel(ONTOLOGY, METRICS, JOINS))
    return config


def test_statistics_and_samples_of_a_small_table(tmp_path: Path) -> None:
    with duckdb.connect() as con:
        con.execute("CREATE TABLE t (code VARCHAR, n INTEGER)")
        con.execute("INSERT INTO t VALUES ('b', 1), ('a', 2), ('b', NULL), ('b', 2)")
        table = Table("t", (("code", "VARCHAR"), ("n", "INTEGER")))
        lines = column_statistics(con, table, top=2).splitlines()
        assert lines[0] == "STATISTICS FOR t (4 rows)"
        assert lines[2] == "code | 2 | 0.0000 | a | b | b (3), a (1)"
        assert lines[3] == "n | 2 | 0.2500 | 1 | 2 | 2 (2), 1 (1)"
        first = sample_rows(con, table, 2)
        assert len(first.splitlines()) == 4 and first == sample_rows(con, table, 2)


def test_three_steps_each_see_the_data_and_the_steps_before(
    base: RunConfig, tmp_path: Path
) -> None:
    config = _configure(base, tmp_path)
    model = FakeModel(ONTOLOGY, METRICS, JOINS)
    report = draft_layer(config, model)
    assert (report.replies, report.entries, report.model) == ((1, 1, 1), 5, config.draft.model)
    first, second, third = (r.prompt for r in model.requests)
    for prompt in (first, second, third):
        assert "STATISTICS FOR dim_carrier" in prompt and "SAMPLE ROWS OF fact_flight" in prompt
    assert "STEP 1 OF 3" in first and "ENTRIES FROM EARLIER STEPS" not in first
    assert "name: year" in second and "STEP 2 OF 3" in second
    assert "name: flight_count" in third and "STEP 3 OF 3" in third
    assert {r.mime_type for r in model.requests} == {"text/plain"}
    curated = (REPO / "layers/curated/rules.yaml").read_text()
    rule = yaml.safe_load(curated)["rules"][0]["description"][:40]
    assert all(rule not in r.prompt + r.system for r in model.requests)

    layer = load_layer(config.paths.drafted_layer_dir, read_schema(config.paths.database))
    assert {e.source for e in layer.entries()} == {"drafted"}  # whatever the reply claimed
    text = (config.paths.drafted_layer_dir / DRAFT_FILE).read_text()
    assert text.startswith(f"# Drafted by {config.draft.model}") and "sha256" in text
    assert "STATISTICS FOR" in (config.paths.drafted_layer_dir / INPUT_FILE).read_text()
    with pytest.raises(ValidationError, match="already holds a draft"):
        draft_layer(config, model)
    assert len(model.requests) == 3


def test_a_step_gets_two_repairs(base: RunConfig, tmp_path: Path) -> None:
    config = _configure(base, tmp_path)
    unknown = "metrics: [{name: x, description: d, expression: count(fact_flight.nope)}]"
    model = FakeModel(ONTOLOGY, "metrics: [unclosed", unknown, METRICS, JOINS)
    report = draft_layer(config, model)
    assert report.replies == (1, 3, 1)
    assert "not valid YAML" in model.requests[2].prompt
    assert "unknown column 'fact_flight.nope'" in model.requests[3].prompt


@pytest.mark.parametrize(
    ("reply", "problem"),
    [
        (JOINS, "returns only metrics"),
        ("metrics: none", "must be a list"),
        ("metrics: []", "no entries"),
        ("just words", "must be a YAML mapping"),
    ],
)
def test_a_step_that_stays_invalid_stops_the_draft(
    base: RunConfig, tmp_path: Path, reply: str, problem: str
) -> None:
    config = _configure(base, tmp_path)
    model = FakeModel(ONTOLOGY, reply)
    with pytest.raises(LayerError, match=f"could not draft metrics and synonyms.*{problem}"):
        draft_layer(config, model)
    assert len(model.requests) == 4  # one reply and two repairs
    assert not config.paths.drafted_layer_dir.exists()  # nothing partial


def test_an_unreachable_model_is_not_a_bad_draft(base: RunConfig, tmp_path: Path) -> None:
    config = _configure(base, tmp_path)
    with pytest.raises(LLMError, match="failed after"):
        draft_layer(config, FakeModel(TransportError("503", 503)))


def test_a_dry_run_forecasts_without_calling(base: RunConfig, tmp_path: Path) -> None:
    config = _configure(base, tmp_path)
    shown = plan_draft(config)
    assert "3 calls, at most 9 with repairs" in shown and "estimated cost $" in shown


def _edit(config: RunConfig, change: object) -> None:
    path = config.paths.review_copy_dir / DRAFT_FILE
    document = yaml.safe_load(path.read_text())
    change(document)
    path.write_text(yaml.safe_dump(document))


def _log(config: RunConfig, *rows: str) -> None:
    header = "entry_id,what_was_wrong,fix,minutes_spent,category"
    config.paths.review_log_file.write_text("\n".join((header, *rows)) + "\n")


def _three_changes(document: dict) -> None:
    document["metrics"][0]["expression"] = "count(*)"  # changed
    del document["dimensions"][0]  # removed
    document["rules"].append({"name": "winter", "description": "December to February."})  # added


ROWS = (
    "flight_count,counts a column,count rows,5,wrong definition",
    "year,duplicate of the calendar,removed,1.5,Wrong_Default",
    "winter,no definition of winter,added one,4,missing entry",
)


def test_review_marks_changes_and_summarises_the_log(base: RunConfig, tmp_path: Path) -> None:
    config = _drafted(base, tmp_path)
    copy, record = start_review(config)
    assert read_log(record) == ()
    assert "Working copy" in (copy / DRAFT_FILE).read_text()
    with pytest.raises(ValidationError, match="already holds a working copy"):
        start_review(config)
    with pytest.raises(ValidationError, match="nothing differs"):
        apply_review(config)

    _edit(config, _three_changes)
    _log(config, *ROWS)
    report = apply_review(config)
    assert (report.changed, report.added, report.removed) == (
        ("flight_count",),
        ("winter",),
        ("year",),
    )
    assert (report.fixes, report.minutes) == (3, 10.5)
    layer = load_layer(config.paths.reviewed_layer_dir, read_schema(config.paths.database))
    sources = {e.name: e.source for e in layer.entries()}
    assert sources == {
        "flights": "drafted",
        "flight_count": "reviewed",
        "flight_date_join": "drafted",
        "completed": "drafted",
        "winter": "reviewed",
    }
    summary = report.summary.read_text()
    assert "Fixes logged: 3; minutes spent: 10.5" in summary
    assert "| wrong definition | 1 | 5 |" in summary and "| wrong join | 0 | 0 |" in summary
    assert "added: 1; removed: 1; unchanged: 3" in summary
    assert apply_review(config).fixes == 3  # its own output may be replaced


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        (ROWS[:2], "changed but not logged: winter"),
        ((*ROWS, "completed,x,y,1,wrong join"), "logged but not changed: completed"),
        (("flight_count,x,y,soon,wrong definition",), "line 2, minutes_spent"),
        (("flight_count,x,y,1,typo",), "line 2, category"),
    ],
)
def test_a_log_that_does_not_match_is_refused(
    base: RunConfig, tmp_path: Path, rows: tuple, message: str
) -> None:
    config = _drafted(base, tmp_path)
    start_review(config)
    _edit(config, _three_changes)
    _log(config, *rows)
    with pytest.raises(ValidationError, match=message):
        apply_review(config)
    assert not config.paths.reviewed_layer_dir.exists()


def test_review_protects_other_layers_and_checks_its_inputs(
    base: RunConfig, tmp_path: Path
) -> None:
    config = _drafted(base, tmp_path)
    start_review(config)
    _edit(config, _three_changes)
    _log(config, *ROWS)
    config.paths.reviewed_layer_dir.mkdir()
    (config.paths.reviewed_layer_dir / "layer.yaml").write_text("# published\n")
    with pytest.raises(ValidationError, match="results may depend on it"):
        apply_review(config)
    assert (config.paths.reviewed_layer_dir / "layer.yaml").read_text() == "# published\n"
    config.paths.review_log_file.write_text("entry,reason\n")
    with pytest.raises(ValidationError, match="must have the columns"):
        read_log(config.paths.review_log_file)
    with pytest.raises(ValidationError, match="cannot read the review log"):
        read_log(tmp_path / "absent.csv")
    without = config.model_copy(
        update={"paths": config.paths.model_copy(update={"review_copy_dir": None})}
    )
    with pytest.raises(ValidationError, match="review_copy_dir"):
        start_review(without)
    nothing = config.model_copy(
        update={
            "paths": config.paths.model_copy(
                update={"drafted_layer_dir": tmp_path / "empty", "review_copy_dir": tmp_path / "w2"}
            )
        }
    )
    with pytest.raises(ValidationError, match="there is no draft"):
        start_review(nothing)
    with pytest.raises(ValidationError, match="there is no layer"):
        apply_review(nothing)


def test_commands(base: RunConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _configure(base, tmp_path)
    monkeypatch.setattr(cli, "gemini_transport", lambda: FakeModel(ONTOLOGY, METRICS, JOINS))
    runner = CliRunner()
    arguments = ["--config", str(tmp_path / "run.yaml")]
    planned = runner.invoke(cli.app, ["draft", *arguments, "--dry-run"])
    assert planned.exit_code == 0 and "3 calls" in planned.output
    drafted = runner.invoke(cli.app, ["draft", *arguments])
    assert drafted.exit_code == 0, drafted.output
    assert "draft: 5 entries" in drafted.output and "replies per step 1, 1, 1" in drafted.output
    started = runner.invoke(cli.app, ["review-start", *arguments])
    assert started.exit_code == 0, started.output
    refused = runner.invoke(cli.app, ["review-apply", *arguments])
    assert refused.exit_code == 1 and "nothing differs" in refused.output
    _edit(config, _three_changes)
    _log(config, *ROWS)
    applied = runner.invoke(cli.app, ["review-apply", *arguments])
    assert applied.exit_code == 0, applied.output
    assert "1 changed, 1 added, 1 removed; 3 fixes, 10.5 minutes" in applied.output


def test_the_redraft_config_leaves_the_published_layers_alone() -> None:
    published = load_config(REPO / "configs/final.yaml").paths
    redraft = load_config(REPO / "configs/redraft.yaml").paths
    assert redraft.curated_layer_dir == published.curated_layer_dir
    assert redraft.drafted_layer_dir != published.drafted_layer_dir
    assert redraft.reviewed_layer_dir != published.reviewed_layer_dir
