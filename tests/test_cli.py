from functools import partial
from pathlib import Path

import pytest
from factories import FakeBTS, default_files, make_config
from fakes import FakeModel
from typer.testing import CliRunner

from aeroverse import cli
from aeroverse.ingest.download import download_all
from aeroverse.llm.cache import ResponseCache
from aeroverse.llm.client import LLMClient


def test_limit_must_be_positive() -> None:
    for step in ("experiment", "all"):
        assert CliRunner().invoke(cli.app, [step, "--limit", "0"]).exit_code != 0


def test_data_then_ingest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make_config(tmp_path)
    config = str(tmp_path / "run.yaml")
    monkeypatch.setattr(
        cli, "download_all", partial(download_all, fetcher=FakeBTS(default_files()))
    )
    runner = CliRunner()

    first = runner.invoke(cli.app, ["data", "--config", config])
    assert first.exit_code == 0, first.output
    assert "data: 3 downloaded, 0 already verified, 3 newly pinned" in first.output

    second = runner.invoke(cli.app, ["ingest", "--config", config])
    assert second.exit_code == 0, second.output
    assert "ingest: 3 built, 0 up to date, 4 rows loaded, 0 quarantined" in second.output


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["data", "--config", "absent.yaml"], "error (ValidationError): cannot read config"),
        (["ingest", "--config", "{config}"], "error (DataError): raw file"),
    ],
)
def test_expected_failures_exit_with_a_clear_message(
    tmp_path: Path, arguments: list[str], message: str
) -> None:
    make_config(tmp_path)
    arguments = [a.format(config=tmp_path / "run.yaml") for a in arguments]
    result = CliRunner().invoke(cli.app, arguments)
    assert result.exit_code == 1
    assert message in result.output
    assert "Traceback" not in result.output


def test_probe_reports_tokens_and_spend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make_config(tmp_path)
    monkeypatch.setattr(
        cli,
        "build_client",
        lambda llm, *_: LLMClient(
            llm, ResponseCache(tmp_path / "cache"), FakeModel('{"ok": true}')
        ),
    )
    result = CliRunner().invoke(cli.app, ["probe", "--config", str(tmp_path / "run.yaml")])
    assert result.exit_code == 0, result.output
    assert "gemini-3.8-flash: answered by gemini-3.8-flash, 1000 in, 200 out" in result.output
    assert "total spent so far: $0.0015 of $9.00" in result.output


def test_all_runs_every_step_in_order_with_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple] = []
    for name in ("data", "ingest", "marts", "layers", "experiment", "report"):

        def stub(*args, step=name, **options):
            calls.append((step, *args[1:]))

        monkeypatch.setattr(cli, name, stub)
    result = CliRunner().invoke(cli.app, ["all", "--limit", "2"])
    assert result.exit_code == 0, result.output
    assert calls == [
        ("data",),
        ("ingest",),
        ("marts",),
        ("layers",),
        ("experiment", 2),
        ("report", 2),
    ]


def test_all_stops_at_the_first_failure() -> None:
    result = CliRunner().invoke(cli.app, ["all", "--config", "absent.yaml"])
    assert result.exit_code == 1
    assert result.output.count("error (ValidationError)") == 1


def test_run_takes_the_config_as_an_argument(monkeypatch: pytest.MonkeyPatch) -> None:
    passed: list[tuple] = []
    monkeypatch.setattr(cli, "experiment", lambda *args: passed.append(args))
    result = CliRunner().invoke(cli.app, ["run", "some.yaml", "--limit", "2", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert passed == [(Path("some.yaml"), 2, True)]
