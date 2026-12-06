import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from factories import REPO
from fakes import FakeModel
from typer.testing import CliRunner
from warehouse import built_warehouse

from aeroverse import cli
from aeroverse.config import RunConfig, load_config
from aeroverse.errors import DataError, LayerError, LLMError, ValidationError
from aeroverse.evalx.runner import check_frozen, describe, plan_run, run_experiment
from aeroverse.layer.drafter import DRAFT_FILE, prepare_layers
from aeroverse.llm.cache import ResponseCache
from aeroverse.llm.client import LLMClient, TransportError
from aeroverse.marts.build import state_file

DRAFT = {
    "metrics": [
        {
            "name": "n",
            "description": "d",
            "source": "drafted",
            "expression": "count(fact_flight.cancelled)",
        }
    ]
}


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> RunConfig:
    return built_warehouse(tmp_path_factory.mktemp("runner"))


def _configure(base: RunConfig, tmp_path: Path, **experiment: object) -> RunConfig:
    """The warehouse of ``base`` with fresh questions, cache, results and layer folders."""
    raw = base.model_dump(mode="json")
    raw["paths"].update(
        questions_file=str(tmp_path / "questions.yaml"),
        dev_questions_file=str(tmp_path / "questions.yaml"),
        results_dir=str(tmp_path / "results"),
        cache_dir=str(tmp_path / "cache"),
        cache_archive=None,
        curated_layer_dir=str(REPO / "layers/curated"),
        drafted_layer_dir=str(tmp_path / "drafted"),
        reviewed_layer_dir=str(tmp_path / "reviewed"),
    )
    raw["llm"].update(workers=2, max_retries=0)
    raw["experiment"].update(
        setups=["A", "C", "E", "F"],
        repeats=2,
        question_limit=None,
        fewshot_ids=["D002"],
        freeze_tag=None,
    )
    raw["experiment"].update(experiment)
    questions = [
        {
            "id": f"D{i:03d}",
            "category": "simple",
            "question": f"How many flights, take {i}?",
            "reference_sql": "SELECT count(*) FROM fact_flight",
        }
        for i in (1, 2, 3)
    ]
    (tmp_path / "questions.yaml").write_text(yaml.safe_dump({"questions": questions}))
    path = tmp_path / "run.yaml"
    path.write_text(yaml.safe_dump(raw))
    return load_config(path)


def _client(config: RunConfig, model: FakeModel) -> LLMClient:
    return LLMClient(config.llm, ResponseCache(config.paths.cache_dir), model, sleep=lambda _: None)


def _good() -> FakeModel:
    return FakeModel(json.dumps({"sql": "SELECT count(*) AS n FROM fact_flight", "reading": "all"}))


def _records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_grid_is_scored_with_provenance(base: RunConfig, tmp_path: Path) -> None:
    config = _configure(base, tmp_path)
    model = _good()
    summary = run_experiment(config, _client(config, model))
    assert (summary.records, summary.planned, summary.statuses) == (24, 24, {"ok": 24})
    records = _records(summary.path)
    assert summary.path.name == "smoke.jsonl"
    assert all(r["execution_match"] and not r["exact_match"] for r in records)
    first = records[0]
    assert len(first["git_commit"]) == 40
    assert len(first["questions_sha256"]) == 64 and first["data_fingerprint"]
    assert {r["layer_sha256"] != "" for r in records if r["setup"] in "CF"} == {True}
    assert [r["repeat"] for r in records] == [1] * 12 + [2] * 12

    calls = len(model.requests)
    again = run_experiment(config, _client(config, model))
    assert len(model.requests) == calls  # everything came from the cache
    assert _records(again.path) == records


def test_limit_writes_a_separate_file(base: RunConfig, tmp_path: Path) -> None:
    config = _configure(base, tmp_path, repeats=1)
    summary = run_experiment(config, _client(config, _good()), limit=1)
    assert (summary.records, summary.path.name) == (4, "smoke.limit1.jsonl")


def test_unreachable_model_is_not_a_wrong_answer(base: RunConfig, tmp_path: Path) -> None:
    config = _configure(base, tmp_path, setups=["A"], repeats=1)
    summary = run_experiment(config, _client(config, FakeModel(TransportError("503", 503))))
    assert summary.statuses == {"infrastructure": 3}


def test_a_dead_service_stops_the_run(base: RunConfig, tmp_path: Path) -> None:
    config = _configure(base, tmp_path, repeats=3)
    with pytest.raises(LLMError, match=r"run stopped after \d+ of 36.*in a row"):
        run_experiment(config, _client(config, FakeModel(TransportError("503", 503))))


def test_fatal_error_saves_what_was_done(base: RunConfig, tmp_path: Path) -> None:
    config = _configure(base, tmp_path, setups=["A"], repeats=1)
    config = config.model_copy(update={"llm": config.llm.model_copy(update={"workers": 1})})
    model = FakeModel('{"sql": "SELECT 1"}', TransportError("401 bad key", 401))
    with pytest.raises(LLMError, match="rerun to resume"):
        run_experiment(config, _client(config, model))
    assert len(_records(config.paths.results_dir / "smoke.jsonl")) == 1


def test_startup_checks(base: RunConfig, tmp_path: Path) -> None:
    config = _configure(base, tmp_path, setups=["D-raw"])
    with pytest.raises(LayerError, match="no layer YAML"):
        run_experiment(config, _client(config, _good()))
    config = _configure(base, tmp_path, setups=["E"], fewshot_ids=["D999"])
    with pytest.raises(ValidationError, match="few-shot ids"):
        run_experiment(config, _client(config, _good()))
    config = _configure(base, tmp_path)
    config.paths.questions_file.write_text("questions: []\n")
    with pytest.raises(ValidationError, match="no questions"):
        run_experiment(config, _client(config, _good()))


def test_bad_reference_sql_and_missing_build_record(base: RunConfig, tmp_path: Path) -> None:
    config = _configure(base, tmp_path, setups=["A"])
    text = config.paths.questions_file.read_text()
    config.paths.questions_file.write_text(text.replace("count(*)", "count(nope)"))
    with pytest.raises(ValidationError, match="reference SQL of D001"):
        run_experiment(config, _client(config, _good()))
    config = _configure(base, tmp_path, setups=["A"])
    record = state_file(config.paths.database)
    saved = record.read_text()
    record.unlink()
    try:
        with pytest.raises(DataError, match="no build record"):
            run_experiment(config, _client(config, _good()))
    finally:
        record.write_text(saved)


def test_frozen_questions_must_match_their_tag(
    base: RunConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    config = _configure(base, tmp_path, freeze_tag="frozen")
    config = config.model_copy(
        update={"paths": config.paths.model_copy(update={"questions_file": Path("questions.yaml")})}
    )

    def git(*arguments: str) -> None:
        identity = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.hooksPath=/dev/null"]
        subprocess.run(["git", *identity, *arguments], check=True, capture_output=True)

    git("init", "-q")
    with pytest.raises(ValidationError, match="not frozen"):
        check_frozen(config)
    git("add", "questions.yaml")
    git("commit", "-qm", "q")
    git("tag", "frozen")
    check_frozen(config)
    Path("questions.yaml").write_text("questions: []\n")
    with pytest.raises(ValidationError, match="differs from its frozen version"):
        check_frozen(config)


def test_layers_step_drafts_once_and_never_writes_the_review(
    base: RunConfig, tmp_path: Path
) -> None:
    config = _configure(base, tmp_path, setups=["C", "D-raw"])
    model = FakeModel('{"metrics": [{"name": "broken"}]}', json.dumps(DRAFT))
    counts = prepare_layers(config, model)
    assert counts["D-raw"] == 1 and counts["C"] > 10
    assert len(model.requests) == 2 and "description" in model.requests[1].prompt
    drafted = (config.paths.drafted_layer_dir / DRAFT_FILE).read_text()
    assert drafted.startswith("# Drafted by gemini-3.8-flash")
    prompt = model.requests[0].prompt
    assert "Comair" in prompt and "Winter of year" not in prompt  # no business definitions
    prepare_layers(config, model)
    assert len(model.requests) == 2
    with pytest.raises(LayerError, match="no layer YAML"):
        prepare_layers(_configure(base, tmp_path, setups=["D-reviewed"]), model)


@pytest.mark.parametrize(
    ("reply", "error", "message"),
    [
        ('{"nonsense": []}', LayerError, "could not draft"),
        (TransportError("503", 503), LLMError, "failed after"),
    ],
)
def test_drafting_failures(
    base: RunConfig, tmp_path: Path, reply: object, error: type, message: str
) -> None:
    config = _configure(base, tmp_path, setups=["D-raw"])
    with pytest.raises(error, match=message):
        prepare_layers(config, FakeModel(reply))


def test_cli_layers_and_experiment(
    base: RunConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _configure(base, tmp_path, setups=["A", "C"], repeats=1)
    monkeypatch.setattr(cli, "build_client", lambda llm, *_: _client(config, _good()))
    runner = CliRunner()
    arguments = ["--config", str(tmp_path / "run.yaml")]
    layers = runner.invoke(cli.app, ["layers", *arguments])
    assert layers.exit_code == 0, layers.output
    assert "layers: valid, entries per setup: C=" in layers.output
    result = runner.invoke(cli.app, ["experiment", *arguments, "--limit", "1"])
    assert result.exit_code == 0, result.output
    assert "experiment: 2/2 answers (ok=2)" in result.output


def test_a_copy_of_the_config_is_kept_beside_the_results(base: RunConfig, tmp_path: Path) -> None:
    config = _configure(base, tmp_path, setups=["A"], repeats=1)
    summary = run_experiment(config, _client(config, _good()))
    text = (summary.path.with_suffix("") / "config.yaml").read_text()
    assert text.startswith("# The config of this run, at commit ")
    assert load_config(summary.path.with_suffix("") / "config.yaml") == config


def test_a_lost_cache_resumes_from_the_results_file(base: RunConfig, tmp_path: Path) -> None:
    config = _configure(base, tmp_path, setups=["A", "C"], repeats=1)
    first = run_experiment(config, _client(config, _good()))
    records = _records(first.path)
    shutil.rmtree(config.paths.cache_dir)

    model = _good()
    again = run_experiment(config, _client(config, model))
    assert (again.reused, model.requests) == (len(records), [])
    assert _records(again.path) == records

    # An answer lost to an unreachable model, or made with other settings, is asked again.
    lost = [{**records[0], "status": "infrastructure"}, *records[1:]]
    first.path.write_text("".join(json.dumps(r) + "\n" for r in lost))
    model = _good()
    assert run_experiment(config, _client(config, model)).reused == len(records) - 1
    assert len(model.requests) == 1
    shutil.rmtree(config.paths.cache_dir)
    warmer = config.model_copy(update={"llm": config.llm.model_copy(update={"temperature": 0.5})})
    assert run_experiment(warmer, _client(warmer, _good())).reused == 0


def test_a_damaged_results_file_is_not_overwritten(base: RunConfig, tmp_path: Path) -> None:
    config = _configure(base, tmp_path, setups=["A"], repeats=1)
    path = config.paths.results_dir / "smoke.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("{half\n")
    with pytest.raises(DataError, match="damaged"):
        run_experiment(config, _client(config, _good()))
    assert path.read_text() == "{half\n"


def test_dry_run_counts_calls_without_making_them(base: RunConfig, tmp_path: Path) -> None:
    config = _configure(base, tmp_path, setups=["A", "C"], repeats=1)
    model = _good()
    plan = plan_run(config, _client(config, model))
    answers = 3 * 2 * len(config.llm.models)
    assert (plan.answers, plan.calls, plan.cached, plan.reused) == (answers, answers, 0, 0)
    assert 0 < plan.estimated_usd < plan.ceiling_usd
    assert model.requests == [] and not (config.paths.results_dir / "smoke.jsonl").exists()
    assert f"{answers} calls to make" in describe(plan)

    run_experiment(config, _client(config, model))
    replay = plan_run(config, _client(config, model))
    assert (replay.calls, replay.cached, replay.estimated_usd) == (0, answers, 0.0)
    shutil.rmtree(config.paths.cache_dir)
    assert plan_run(config, _client(config, model)).reused == answers


def test_cli_dry_run(base: RunConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _configure(base, tmp_path, setups=["A"], repeats=1)
    monkeypatch.setattr(cli, "build_client", lambda llm, *_: _client(config, _good()))
    result = CliRunner().invoke(
        cli.app, ["experiment", "--config", str(tmp_path / "run.yaml"), "--dry-run"]
    )
    assert result.exit_code == 0, result.output
    assert "dry run: 3 answers" in result.output
    assert not (config.paths.results_dir / "smoke.jsonl").exists()
