from functools import partial
from pathlib import Path

import pytest
from factories import FakeBTS, default_files, make_config
from typer.testing import CliRunner

from aeroverse import cli
from aeroverse.ingest.download import download_all

PENDING = ["marts", "layers", "experiment", "report", "all"]


@pytest.mark.parametrize("step", PENDING)
def test_unbuilt_steps_say_so(step: str) -> None:
    result = CliRunner().invoke(cli.app, [step])
    assert result.exit_code == 0
    assert result.output == f"{step}: not implemented yet\n"


@pytest.mark.parametrize("step", ["experiment", "all"])
def test_limit_flag_is_accepted_and_must_be_positive(step: str) -> None:
    assert CliRunner().invoke(cli.app, [step, "--limit", "2"]).exit_code == 0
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
