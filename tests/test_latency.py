import json
from itertools import count
from pathlib import Path

import pytest
from fakes import FakeModel
from test_runner import _configure, _good
from typer.testing import CliRunner
from warehouse import built_warehouse

from aeroverse import cli
from aeroverse.config import LatencyConfig, RunConfig
from aeroverse.errors import LLMError, ValidationError
from aeroverse.evalx.latency import Stopwatch, run_latency
from aeroverse.llm.cache import ResponseCache
from aeroverse.llm.client import LLMRequest, TransportError


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> RunConfig:
    return built_warehouse(tmp_path_factory.mktemp("latency"))


def _timed(base: RunConfig, tmp_path: Path, **experiment: object) -> RunConfig:
    config = _configure(base, tmp_path, **{"setups": ["A", "F"], **experiment})
    return config.model_copy(update={"latency": LatencyConfig(question_ids=("D001", "D003"))})


def _ticking():
    """A clock that advances one second every time it is read."""
    ticks = count()
    return lambda: float(next(ticks))


def _records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_each_cell_is_timed_once_and_reruns_are_free(base: RunConfig, tmp_path: Path) -> None:
    config = _timed(base, tmp_path)
    model = _good()
    summary = run_latency(config, model, clock=_ticking())
    cells = 2 * 2 * len(config.llm.models)
    assert (summary.measured, summary.reused, summary.failed) == (cells, 0, 0)
    assert len(model.requests) == cells + len(config.llm.models)  # plus the warm-up calls
    records = _records(summary.path)
    first = records[0]
    assert (first["context_ms"], first["model_ms"], first["status"]) == (1000, 1000, "ok")
    assert first["total_ms"] == first["context_ms"] + first["model_ms"] + first["local_ms"]
    assert "| A | 2 |" in summary.report.read_text()

    # Nothing is cached for replay, but the money is counted in the shared ledger.
    cache = ResponseCache(config.paths.cache_dir)
    assert not list(config.paths.cache_dir.glob("*/*.json"))
    assert cache.spent_usd() == pytest.approx(summary.spent_usd) and summary.spent_usd > 0

    again = run_latency(config, model, clock=_ticking())
    assert (again.measured, again.reused, again.spent_usd) == (0, cells, summary.spent_usd)
    assert len(model.requests) == cells + len(config.llm.models)
    assert _records(again.path) == records


def test_limit_times_the_first_questions_and_a_full_run_resumes(
    base: RunConfig, tmp_path: Path
) -> None:
    config = _timed(base, tmp_path, setups=["A"])
    models = len(config.llm.models)
    assert run_latency(config, _good(), limit=1).measured == models
    full = run_latency(config, _good())
    assert (full.measured, full.reused) == (models, models)


def test_a_failed_call_is_skipped_and_tried_again(base: RunConfig, tmp_path: Path) -> None:
    config = _timed(base, tmp_path, setups=["A"])
    good = _good().replies[0]
    models = len(config.llm.models)
    model = FakeModel(*[good] * models, TransportError("503", 503), good)  # warm-up, then fail
    first = run_latency(config, model)
    assert first.failed == 1
    assert run_latency(config, _good()).measured == 1


def test_nothing_timed_is_an_error(base: RunConfig, tmp_path: Path) -> None:
    config = _timed(base, tmp_path, setups=["A"])
    good = _good().replies[0]
    model = FakeModel(*[good] * len(config.llm.models), TransportError("503", 503))
    with pytest.raises(LLMError, match="no answer could be timed"):
        run_latency(config, model)
    with pytest.raises(LLMError, match="rejected"):
        run_latency(config, FakeModel(TransportError("401 bad key", 401)))


def test_bad_settings(base: RunConfig, tmp_path: Path) -> None:
    config = _timed(base, tmp_path)
    with pytest.raises(ValidationError, match="no latency section"):
        run_latency(config.model_copy(update={"latency": None}), _good())
    unknown = config.model_copy(update={"latency": LatencyConfig(question_ids=("D999",))})
    with pytest.raises(ValidationError, match="D999"):
        run_latency(unknown, _good())
    path = config.paths.results_dir / config.name / "latency.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("{not json\n")
    with pytest.raises(ValidationError, match="damaged"):
        run_latency(config, _good())


def test_waiting_and_failed_attempts_are_kept_apart() -> None:
    watch = Stopwatch(
        FakeModel(TransportError("429", 429), "{}"), sleep=lambda _: None, clock=_ticking()
    )
    request = LLMRequest(model="m", system="s", prompt="p")
    with pytest.raises(TransportError):
        watch.send(request, None)
    watch.sleep(30)
    watch.send(request, None)
    assert (watch.failed, watch.waited, watch.replied, watch.failures) == (1, 1, 1, 1)


def test_cli(base: RunConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _timed(base, tmp_path, setups=["A"])
    monkeypatch.setattr(cli, "load_config", lambda _: config)
    monkeypatch.setattr(cli, "gemini_transport", _good)
    result = CliRunner().invoke(cli.app, ["latency", "--limit", "1"])
    assert result.exit_code == 0, result.output
    assert f"latency: {len(config.llm.models)} timed, 0 already timed" in result.output
