import pytest
from typer.testing import CliRunner

from aeroverse.cli import app

STEPS = ["data", "ingest", "marts", "layers", "experiment", "report", "all"]


@pytest.mark.parametrize("step", STEPS)
def test_each_step_reports_not_implemented(step: str) -> None:
    result = CliRunner().invoke(app, [step])
    assert result.exit_code == 0
    assert result.output == f"{step}: not implemented yet\n"


@pytest.mark.parametrize("step", ["experiment", "all"])
def test_limit_flag_is_accepted_and_must_be_positive(step: str) -> None:
    assert CliRunner().invoke(app, [step, "--limit", "2"]).exit_code == 0
    assert CliRunner().invoke(app, [step, "--limit", "0"]).exit_code != 0
