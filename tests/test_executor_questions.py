from pathlib import Path

import duckdb
import pytest
import yaml
from factories import REPO, warehouse_config
from typer.testing import CliRunner

from aeroverse import cli
from aeroverse.config import RunConfig
from aeroverse.errors import DataError, ValidationError
from aeroverse.evalx.questions import check_questions, file_hash, load_questions
from aeroverse.pipeline.executor import execute_query


@pytest.fixture
def config(tmp_path: Path) -> RunConfig:
    config = warehouse_config(tmp_path)
    with duckdb.connect(str(config.paths.database)) as con:
        con.execute("CREATE TABLE t AS SELECT range AS n FROM range(10)")
    return config


def _run(config: RunConfig, sql: str, timeout: float = 5, limit: int = 100):
    return execute_query(config.paths.database, sql, timeout_seconds=timeout, row_limit=limit)


def test_returns_columns_rows_and_truncation(config: RunConfig) -> None:
    result = _run(config, "SELECT n, n * 2 AS twice FROM t ORDER BY n", limit=2)
    assert result.columns == ("n", "twice")
    assert result.rows == ((0, 0), (1, 2))
    assert result.truncated
    assert not _run(config, "WITH a AS (SELECT 1 AS x) SELECT x FROM a;").truncated


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM t",
        "DROP TABLE t",
        "SELECT 1; SELECT 2",
        "ATTACH 'x.db'",
        "SET enable_external_access = true",
        "COPY t TO 'out.csv'",
    ],
)
def test_only_a_single_select_is_allowed(config: RunConfig, sql: str) -> None:
    with pytest.raises(ValidationError, match="exactly one SELECT"):
        _run(config, sql)


def test_generated_sql_cannot_read_files(config: RunConfig, tmp_path: Path) -> None:
    secret = tmp_path / "secret.csv"
    secret.write_text("key\nhunter2\n")
    with pytest.raises(ValidationError, match="query failed"):
        _run(config, f"SELECT * FROM read_csv('{secret}')")


@pytest.mark.parametrize(
    ("sql", "message"),
    [("SELEC 1", "does not parse"), ("SELECT missing FROM t", "query failed")],
)
def test_bad_sql_is_reported(config: RunConfig, sql: str, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        _run(config, sql)


def test_slow_query_is_interrupted(config: RunConfig) -> None:
    slow = "SELECT count(*) FROM range(100000000) a, range(100000) b WHERE a.range + b.range = -1"
    with pytest.raises(ValidationError, match="timeout"):
        _run(config, slow, timeout=0.2)


def test_missing_database(tmp_path: Path) -> None:
    with pytest.raises(DataError, match="run the marts step"):
        execute_query(tmp_path / "none.duckdb", "SELECT 1", timeout_seconds=1, row_limit=1)


def _write(path: Path, *queries: str) -> Path:
    questions = [
        {
            "id": f"D{i:03d}",
            "category": "simple",
            "question": f"Question number {i}?",
            "reference_sql": sql,
        }
        for i, sql in enumerate(queries, start=1)
    ]
    path.write_text(yaml.safe_dump({"questions": questions}))
    return path


def test_check_reports_each_kind_of_problem(config: RunConfig, tmp_path: Path) -> None:
    path = _write(
        tmp_path / "q.yaml",
        "SELECT count(*) FROM t",
        "SELECT secret_column FROM t",
        "SELECT n FROM t WHERE n < 0",
        "SELECT sum(n) FROM t WHERE n < 0",
    )
    assert [(p.id, p.kind) for p in check_questions(config, path)] == [
        ("D002", "sql_error"),
        ("D003", "no_rows"),
        ("D004", "all_null"),
    ]
    assert len(file_hash(path)) == 64

    runner = CliRunner()
    arguments = ["check-questions", "--config", str(tmp_path / "run.yaml"), "--file", str(path)]
    quiet = runner.invoke(cli.app, arguments)
    assert quiet.exit_code == 1
    assert "3 problem(s)" in quiet.output
    assert "secret_column" not in quiet.output  # the default output never quotes the SQL
    assert "secret_column" in runner.invoke(cli.app, [*arguments, "--verbose"]).output


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("questions: [{id: X1}]", "invalid question file"),
        ("questions: [unclosed", "cannot read"),
    ],
)
def test_invalid_question_files(tmp_path: Path, content: str, message: str) -> None:
    path = tmp_path / "q.yaml"
    path.write_text(content)
    with pytest.raises(ValidationError, match=message):
        load_questions(path)


def test_duplicate_ids_are_rejected(tmp_path: Path) -> None:
    path = _write(tmp_path / "q.yaml", "SELECT 1 AS one", "SELECT 2 AS two")
    path.write_text(path.read_text().replace("D002", "D001"))
    with pytest.raises(ValidationError, match="duplicate id: D001"):
        load_questions(path)


def _file(tmp_path: Path, *questions: dict) -> Path:
    path = tmp_path / "q.yaml"
    path.write_text(yaml.safe_dump({"questions": list(questions)}))
    return path


def test_the_full_question_format(config: RunConfig, tmp_path: Path) -> None:
    path = _file(
        tmp_path,
        {
            "id": "S001",
            "type": "ambiguous_metric",
            "text": "How large is the biggest number?",
            "ambiguity": "metric",
            "reference_sql": "SELECT max(n) FROM t",
            "valid_readings": [{"sql": "SELECT count(*) FROM t", "reason": "how many"}],
            "starter": True,
        },
        {"id": "S002", "type": "unanswerable", "text": "What did it cost?", "should_refuse": True},
    )
    first, second = load_questions(path)
    assert (first.question[:3], first.category, first.ambiguity) == (
        "How",
        "ambiguous_metric",
        "metric",
    )
    assert first.starter and first.valid_readings[0].reason == "how many"
    assert second.should_refuse and second.reference_sql == ""
    assert check_questions(config, path) == []


def test_a_broken_valid_reading_is_reported(config: RunConfig, tmp_path: Path) -> None:
    path = _file(
        tmp_path,
        {
            "id": "S001",
            "type": "simple",
            "text": "How many rows are there?",
            "reference_sql": "SELECT count(*) FROM t",
            "valid_readings": [{"sql": "SELECT n FROM t WHERE n > 99", "reason": "none"}],
        },
    )
    (problem,) = check_questions(config, path)
    assert (problem.id, problem.kind) == ("S001", "no_rows")
    assert problem.detail.startswith("reading 1: ")


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"type": "simple"}, "reference_sql is required"),
        ({"type": "unanswerable", "reference_sql": "SELECT count(*) FROM t"}, "should_refuse"),
        (
            {"type": "simple", "should_refuse": True, "reference_sql": "SELECT count(*) FROM t"},
            "no reference SQL",
        ),
    ],
)
def test_refusal_questions_must_be_consistent(tmp_path: Path, fields: dict, message: str) -> None:
    path = _file(tmp_path, {"id": "S001", "text": "How many rows are there?", **fields})
    with pytest.raises(ValidationError, match=message):
        load_questions(path)


def test_the_starter_file_shows_every_type() -> None:
    starter = load_questions(REPO / "questions/starter.yaml")
    assert len(starter) == 20 and all(q.starter and q.id.startswith("S") for q in starter)
    assert {q.category.value for q in starter} == {
        "simple",
        "ranking",
        "time",
        "ambiguous_metric",
        "code_reuse",
        "geography",
        "unanswerable",
    }
    assert any(q.valid_readings for q in starter) and any(q.should_refuse for q in starter)
    others = [load_questions(REPO / f"questions/{name}.yaml") for name in ("dev", "test")]
    assert not {q.question for q in starter} & {q.question for file in others for q in file}
