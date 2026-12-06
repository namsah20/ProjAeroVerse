"""A 20-row fixture database, three questions and a scripted model, from raw files to report."""

import json
from pathlib import Path

import pytest
import yaml
from factories import REPO, FakeBTS, cancelled_row, flight_row, warehouse_config, warehouse_files
from fakes import FakeModel
from typer.testing import CliRunner

from aeroverse import cli
from aeroverse.config import RunConfig, Setup, load_config
from aeroverse.errors import ValidationError
from aeroverse.evalx.harness import ScriptedModel, check_harness
from aeroverse.evalx.questions import file_hash
from aeroverse.evalx.report import build_report
from aeroverse.evalx.runner import run_experiment
from aeroverse.ingest.download import download_all
from aeroverse.ingest.load import ingest
from aeroverse.llm.cache import ResponseCache
from aeroverse.llm.client import LLMClient, LLMRequest
from aeroverse.marts.build import build_marts
from aeroverse.pipeline.answer import Status, answer
from aeroverse.pipeline.ask import ask, render

LATE = {
    "ArrTime": "1030",
    "ArrDelay": "30.00",
    "ArrDel15": "1.00",
    "CarrierDelay": "30.00",
    "WeatherDelay": "0.00",
    "NASDelay": "0.00",
    "SecurityDelay": "0.00",
    "LateAircraftDelay": "0.00",
}
# 20 flights: 2 cancelled, 4 late, 14 on time. On-time rate over completed flights: 77.78.
QUESTIONS = {
    "How many flights were scheduled?": ("SELECT count(*) AS n FROM fact_flight", ((20,),)),
    "How many flights were cancelled?": (
        "SELECT count(*) AS n FROM fact_flight WHERE cancelled",
        ((2,),),
    ),
    "What was the on-time rate?": (
        "SELECT round(100.0 * count(*) FILTER (WHERE NOT arr_del15) / count(*), 2) AS rate "
        "FROM fact_flight WHERE NOT cancelled AND NOT diverted",
        ((77.78,),),
    ),
}


def _flights(month: int, first: int, count: int, **overrides: object) -> list[dict]:
    row = cancelled_row if overrides.pop("cancelled", False) else flight_row
    return [
        row(month=month, Flight_Number_Reporting_Airline=str(first + i), **overrides)
        for i in range(count)
    ]


@pytest.fixture(scope="module")
def warehouse(tmp_path_factory: pytest.TempPathFactory) -> RunConfig:
    directory = tmp_path_factory.mktemp("twenty")
    config = warehouse_config(directory)
    january = _flights(1, 100, 10) + _flights(1, 200, 2, **LATE)
    february = (
        _flights(2, 300, 4) + _flights(2, 400, 2, **LATE) + _flights(2, 500, 2, cancelled=True)
    )
    download_all(config, fetcher=FakeBTS(warehouse_files(january, february)), sleep=lambda _: None)
    ingest(config)
    build_marts(config)
    return config


def _configure(base: RunConfig, tmp_path: Path) -> RunConfig:
    raw = base.model_dump(mode="json")
    raw["paths"].update(
        questions_file=str(tmp_path / "questions.yaml"),
        dev_questions_file=str(tmp_path / "questions.yaml"),
        results_dir=str(tmp_path / "results"),
        cache_dir=str(tmp_path / "cache"),
        cache_archive=None,
        curated_layer_dir=str(REPO / "layers/curated"),
    )
    raw["experiment"].update(
        setups=["A", "C", "E", "F"], repeats=1, question_limit=None, fewshot_ids=[], freeze_tag=None
    )
    questions = [
        {"id": f"D{i:03d}", "category": "simple", "question": text, "reference_sql": sql}
        for i, (text, (sql, _)) in enumerate(QUESTIONS.items(), start=1)
    ]
    (tmp_path / "questions.yaml").write_text(yaml.safe_dump({"questions": questions}))
    (tmp_path / "run.yaml").write_text(yaml.safe_dump(raw))
    return load_config(tmp_path / "run.yaml")


def _knows_the_answers(request: LLMRequest) -> str:
    asked = request.prompt.split("Question: ")[-1].splitlines()[0]
    return json.dumps({"sql": QUESTIONS[asked][0], "reading": "as asked"})


def _client(config: RunConfig, reply: object = _knows_the_answers) -> LLMClient:
    return LLMClient(config.llm, ResponseCache(config.paths.cache_dir), FakeModel(reply))


def test_the_fixture_has_twenty_flights(warehouse: RunConfig, tmp_path: Path) -> None:
    config = _configure(warehouse, tmp_path)
    client = _client(config)
    for question, (_, rows) in QUESTIONS.items():
        result = answer(question, Setup.C, config.llm.models[0], config=config, client=client)
        assert (result.status, result.rows) == (Status.OK, rows)
        assert result.used_ids and result.context_tokens > 100
        assert (result.input_tokens, result.cached) == (1000, False)
        assert result.total_seconds >= result.model_seconds + result.check_seconds > 0


def test_three_questions_from_raw_files_to_report(warehouse: RunConfig, tmp_path: Path) -> None:
    config = _configure(warehouse, tmp_path)
    summary = run_experiment(config, _client(config))
    cells = 3 * 4 * len(config.llm.models)
    assert (summary.records, summary.statuses) == (cells, {"ok": cells})
    assert all(
        json.loads(line)["execution_match"] for line in summary.path.read_text().splitlines()
    )
    report = build_report(config)
    assert report.records == cells and (report.directory / "summary.md").exists()


def test_report_labels_wrong_answers_and_breaks_them_down_by_ambiguity(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    config = _configure(warehouse, tmp_path)
    annotations = tmp_path / "annotations.yaml"
    annotations.write_text(
        yaml.safe_dump(
            {
                "questions_sha256": file_hash(config.paths.questions_file),
                "added_after_results": True,
                "ambiguity": {"none": ["D001", "D002"], "metric": ["D003"]},
            }
        )
    )
    config = config.model_copy(
        update={"paths": config.paths.model_copy(update={"annotations_file": annotations})}
    )

    def counts_cancelled_flights_as_completed(request: LLMRequest) -> str:
        reply = _knows_the_answers(request)
        return reply.replace(
            "count(*), 2) AS rate FROM fact_flight WHERE NOT cancelled AND NOT diverted",
            "count(*), 2) AS rate FROM fact_flight",
        ).replace("/ count(*), 2)", "/ count(*), 2)")

    run_experiment(config, _client(config, counts_cancelled_flights_as_completed))
    report = build_report(config)
    assert {"failures.csv", "ambiguity.csv", "ambiguity.png"} <= set(report.files)
    summary = (report.directory / "summary.md").read_text()
    assert "## By type of ambiguity" in summary and "exploratory" in summary
    assert "| none (2) | metric (1) |" in summary
    assert "## Wrong answers" in summary and "Still needing a label: 0" in summary
    wrong = (report.directory / "failures.csv").read_text().splitlines()[1:]
    assert len(wrong) == 4 * len(config.llm.models)
    assert all("D003" in line and "wrong_denominator" in line for line in wrong)


def test_ask_renders_answers_and_refusals(warehouse: RunConfig, tmp_path: Path) -> None:
    config = _configure(warehouse, tmp_path)
    question = "How many flights were scheduled?"
    shown = render(ask(config, _client(config), question, Setup.A))
    assert "setup A" in shown and "result (1 rows):" in shown and "  20" in shown
    assert "layer entries: none" in shown and "new call" in shown
    again = render(ask(config, _client(config), question, Setup.A))
    assert "from the cache" in again and "$0.00000" in again

    refuse = json.dumps({"sql": "", "reading_used": "r", "refuse": True, "reason": "no fares"})
    result = ask(config, _client(config, refuse), "What did a ticket cost?", Setup.C, refusal=True)
    assert result.status is Status.REFUSED
    assert "refused:  no fares" in render(result)

    broken = json.dumps({"sql": "SELECT nope FROM fact_flight"})
    result = ask(config, _client(config, broken), "Broken?", Setup.A, check_columns=True)
    assert "error:    unknown column 'nope'" in render(result)


def test_long_results_are_cut(warehouse: RunConfig, tmp_path: Path) -> None:
    config = _configure(warehouse, tmp_path)
    reply = json.dumps({"sql": "SELECT flight_number, repeat('x', 60) FROM fact_flight"})
    shown = render(ask(config, _client(config, reply), "All of them?", Setup.A), rows=3)
    assert "... 17 more rows" in shown and "xxx..." in shown


def test_ask_command(warehouse: RunConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _configure(warehouse, tmp_path)
    monkeypatch.setattr(cli, "build_client", lambda llm, *_: _client(config))
    arguments = ["--config", str(tmp_path / "run.yaml")]
    result = CliRunner().invoke(
        cli.app, ["ask", "How many flights were cancelled?", "--setup", "C", *arguments]
    )
    assert result.exit_code == 0, result.output
    assert "setup C, " in result.output and "total spent so far" in result.output


def test_other_readings_and_refusals_are_scored(warehouse: RunConfig, tmp_path: Path) -> None:
    config = _configure(warehouse, tmp_path)
    config = config.model_copy(
        update={"answering": config.answering.model_copy(update={"refusal": True})}
    )
    questions = [
        {
            "id": "S001",
            "type": "ambiguous_metric",
            "text": "How many flights were there?",
            "reference_sql": "SELECT count(*) AS n FROM fact_flight",
            "valid_readings": [
                {
                    "sql": "SELECT count(*) AS n FROM fact_flight WHERE NOT cancelled",
                    "reason": "flown",
                }
            ],
        },
        {
            "id": "S002",
            "type": "unanswerable",
            "text": "What did a ticket cost?",
            "should_refuse": True,
        },
    ]
    config.paths.questions_file.write_text(yaml.safe_dump({"questions": questions}))

    def reply(request: LLMRequest) -> str:
        refuse = "ticket" in request.prompt.split("Question: ")[-1]
        sql = "" if refuse else "SELECT count(*) FROM fact_flight WHERE NOT cancelled"
        return json.dumps(
            {
                "sql": sql,
                "reading_used": "r",
                "refuse": refuse,
                "reason": "no fares" if refuse else "",
            }
        )

    summary = run_experiment(config, _client(config, reply))
    records = [json.loads(line) for line in summary.path.read_text().splitlines()]
    first = next(r for r in records if r["question_id"] == "S001")
    assert (first["execution_match"], first["strict_match"], first["exact_match"]) == (
        True,
        False,
        False,
    )
    second = next(r for r in records if r["question_id"] == "S002")
    assert (second["status"], second["execution_match"], second["should_refuse"]) == (
        "refused",
        True,
        True,
    )
    shown = (build_report(config).directory / "summary.md").read_text()
    assert "Strict execution" in shown and "Refusal accuracy" in shown


def test_harness_check_runs_resumes_and_reports(
    warehouse: RunConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _configure(warehouse, tmp_path)
    config = config.model_copy(
        update={"answering": config.answering.model_copy(update={"refusal": True})}
    )
    count = "SELECT count(*) AS n FROM fact_flight"
    questions = [
        {
            "id": f"S{i:03d}",
            "type": "simple",
            "text": f"How many flights, take {i}?",
            "reference_sql": count,
        }
        for i in range(1, 8)
    ]
    questions.append(
        {
            "id": "S008",
            "type": "unanswerable",
            "text": "What did a ticket cost?",
            "should_refuse": True,
        }
    )
    config.paths.questions_file.write_text(yaml.safe_dump({"questions": questions}))
    cells = 8 * 4 * len(config.llm.models)

    summary = check_harness(config)
    assert summary.results.name == "smoke-fake.jsonl"
    assert (summary.records, summary.planned, summary.calls_on_rerun) == (cells, cells, 0)
    # Of eight questions: one wrong, one broken, one refused for no reason, five right.
    assert summary.matches == cells * 5 // 8
    assert set(summary.statuses) == {"ok", "bad_sql", "refused"}
    assert summary.report.exists()
    assert not list(config.paths.cache_dir.glob("*"))  # the real cache is never touched

    monkeypatch.setattr(cli, "load_config", lambda _: config)
    result = CliRunner().invoke(cli.app, ["harness-check", "--limit", "2"])
    assert result.exit_code == 0, result.output
    assert "0 on the rerun" in result.output


def test_the_scripted_model_needs_a_known_question() -> None:
    with pytest.raises(ValidationError, match="does not know"):
        ScriptedModel(())(LLMRequest("m", "s", "x\nQuestion: Unheard of?"), None)
