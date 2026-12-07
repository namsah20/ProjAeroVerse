import dataclasses
import json
from pathlib import Path

import pytest
from factories import REPO
from fakes import FakeModel
from warehouse import built_warehouse, notes_schema

from aeroverse.config import AnsweringConfig, RunConfig, Setup
from aeroverse.context.builders import BUILDERS, Context, Resources, prose_layer, render_prompt
from aeroverse.errors import LLMError, ValidationError
from aeroverse.evalx.metrics import exact_match, execution_match, values_equal
from aeroverse.evalx.questions import Question
from aeroverse.layer.loader import load_layer
from aeroverse.llm.cache import ResponseCache
from aeroverse.llm.client import LLMClient, TransportError
from aeroverse.marts.schema import read_column_notes
from aeroverse.pipeline.answer import Status, answer_question
from aeroverse.pipeline.executor import QueryResult
from aeroverse.pipeline.validator import validate_sql

SCHEMA = notes_schema()
LAYER = load_layer(REPO / "layers/curated", SCHEMA)
PATHS = LAYER.join_pairs()


def _question(text: str = "What was the on-time rate in 2025?", number: int = 1) -> Question:
    return Question(
        id=f"D{number:03d}", category="simple", question=text, reference_sql="SELECT 1 AS x"
    )


def _resources() -> Resources:
    layers = dict.fromkeys((Setup.C, Setup.F, Setup.D_RAW, Setup.D_REVIEWED), LAYER)
    examples = (_question("How many flights were there?", 2), _question())
    return Resources(SCHEMA, read_column_notes(), layers, examples, 85, 25, (2008, 2024, 2025))


def test_each_setup_has_its_own_context() -> None:
    contexts = {s: BUILDERS[s](_question(), _resources()) for s in Setup}
    text = {s: c.text for s, c in contexts.items()}
    assert all(c.setup is s for s, c in contexts.items())
    assert "fact_flight(" in text[Setup.A]
    assert "negative means early" not in text[Setup.A]
    assert "negative means early" in text[Setup.B] and "SEMANTIC LAYER" not in text[Setup.B]
    assert "SEMANTIC LAYER" in text[Setup.C] and "on_time_rate" in text[Setup.C]
    assert "WORKED EXAMPLES" in text[Setup.E] and "SEMANTIC LAYER" not in text[Setup.E]
    assert "BACKGROUND" in text[Setup.F] and "- name:" not in text[Setup.F]
    # Only the layer setups give the validator join paths to enforce.
    assert {s for s, c in contexts.items() if c.join_paths} == {
        Setup.C,
        Setup.D_RAW,
        Setup.D_REVIEWED,
    }
    prompts = {render_prompt(c, "q").system for c in contexts.values()}
    assert len(prompts) == 1  # every setup gets the same instructions


def test_prose_carries_every_definition_of_the_layer() -> None:
    prose = prose_layer(LAYER)
    for entry in LAYER.entries():
        assert entry.description.rstrip(".") in prose
    for metric in LAYER.metrics:
        assert metric.expression in prose


def test_strong_prompt_never_shows_a_question_its_own_answer() -> None:
    text = BUILDERS[Setup.E](_question(), _resources()).text
    assert "How many flights were there?" in text
    assert "What was the on-time rate in 2025?" not in text


def test_strong_prompt_names_the_loaded_years() -> None:
    # The published run's wording, unchanged, so its cache keys stay as they were.
    published = BUILDERS[Setup.E](_question(), _resources()).text
    assert "5. The data covers the calendar years 2008, 2024 and 2025 only." in published
    wider = dataclasses.replace(_resources(), years=(2008, 2019, 2020, 2025))
    assert "years 2008, 2019, 2020 and 2025 only" in BUILDERS[Setup.E](_question(), wider).text


def test_missing_layer_is_reported() -> None:
    resources = Resources(SCHEMA, {}, {}, (), 85, 25, (2008, 2024, 2025))
    with pytest.raises(ValidationError, match="needs a layer"):
        BUILDERS[Setup.C](_question(), resources)


GOOD_JOINS = [
    "SELECT count(*) FROM fact_flight f JOIN dim_airport o ON o.airport_id = f.origin_airport_id "
    "JOIN dim_airport d ON f.dest_airport_id = d.airport_id WHERE o.state_code = d.state_code",
    "SELECT count(*) FROM fact_flight JOIN dim_date USING (flight_date)",
    "WITH x AS (SELECT carrier_key, count(*) n FROM fact_flight GROUP BY 1) "
    "SELECT c.carrier_name, x.n FROM x JOIN dim_carrier c ON c.carrier_key = x.carrier_key",
    "SELECT count(*) FROM fact_flight, dim_carrier "
    "WHERE fact_flight.carrier_key = dim_carrier.carrier_key",
    "SELECT 1 UNION ALL SELECT count(*) FROM dim_date",
]


@pytest.mark.parametrize("sql", GOOD_JOINS)
def test_legal_queries_pass(sql: str) -> None:
    validate_sql(sql, SCHEMA, PATHS)


@pytest.mark.parametrize(
    ("sql", "message"),
    [
        ("DROP TABLE fact_flight", "exactly one SELECT"),
        ("SELECT 1; SELECT 2", "exactly one SELECT"),
        ("SELECT FROM WHERE (", "does not parse"),
        ("SELECT * FROM flights", "unknown table 'flights'"),
        ("SELECT * FROM read_csv('.env')", "unknown table"),
        ("SELECT * FROM other.fact_flight_x", "unknown table"),
    ],
)
def test_invalid_queries_are_rejected_in_every_setup(sql: str, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        validate_sql(sql, SCHEMA)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1 FROM fact_flight f JOIN dim_airport a ON a.airport_id = f.carrier_key",
        "SELECT 1 FROM fact_flight f, dim_carrier c WHERE f.flight_number = c.carrier_key",
        "SELECT 1 FROM fact_flight JOIN dim_airport ON origin_airport_id = city_market_id",
        "SELECT 1 FROM dim_airport JOIN dim_carrier USING (carrier_key)",
    ],
)
def test_illegal_joins_are_rejected_only_with_a_layer(sql: str) -> None:
    validate_sql(sql, SCHEMA)
    if "USING" in sql:
        return  # nothing else owns the column, so DuckDB reports it at execution
    with pytest.raises(ValidationError, match="not a legal join path"):
        validate_sql(sql, SCHEMA, PATHS)


def test_using_an_illegal_column_is_rejected() -> None:
    sql = "SELECT 1 FROM dim_date JOIN fact_flight USING (flight_date)"
    validate_sql(sql, SCHEMA, PATHS)
    with pytest.raises(ValidationError, match="not a legal join path"):
        validate_sql(sql, SCHEMA, frozenset())


def _result(*rows: tuple, columns: int | None = None, truncated: bool = False) -> QueryResult:
    width = columns or len(rows[0])
    return QueryResult(tuple(f"c{i}" for i in range(width)), rows, truncated)


@pytest.mark.parametrize(
    ("expected", "actual", "equal"),
    [
        (77.0, 76.32, False),  # the strictness that matters
        (76.32, 76.3249, True),
        (76.32, 76.33, False),
        (100, 100.0, True),
        (100, 100.004, False),
        (100.0, 100, True),
        (None, None, True),
        (None, 0, False),
        (True, 1, False),
        ("OH ", "OH", True),
        ("OH", "oh", False),
    ],
)
def test_values(expected: object, actual: object, equal: bool) -> None:
    assert values_equal(expected, actual) is equal


def test_execution_match_ignores_column_order_and_names() -> None:
    reference = _result(("ATL", 10), ("DFW", 9))
    swapped = _result((10, "ATL"), (9, "DFW"))
    assert execution_match(reference, swapped, ordered=True)
    reordered = _result(("DFW", 9), ("ATL", 10))
    assert execution_match(reference, reordered, ordered=False)
    assert not execution_match(reference, reordered, ordered=True)


@pytest.mark.parametrize(
    "predicted",
    [
        _result(("ATL", 10)),
        _result(("ATL", 10, 1), ("DFW", 9, 1)),
        _result(("ATL", 9), ("DFW", 10)),
        _result(("ATL", 10), ("DFW", 9), truncated=True),
        _result(("ATL", 10), ("ATL", 10)),
    ],
)
def test_execution_mismatches(predicted: QueryResult) -> None:
    assert not execution_match(_result(("ATL", 10), ("DFW", 9)), predicted, ordered=False)


def test_exact_match_ignores_only_formatting() -> None:
    assert exact_match("select  a from t", "SELECT a\nFROM t;")
    assert not exact_match("SELECT a FROM t", "SELECT a AS b FROM t")
    assert exact_match("not sql (", "NOT SQL (")


@pytest.fixture(scope="module")
def warehouse(tmp_path_factory: pytest.TempPathFactory) -> RunConfig:
    return built_warehouse(tmp_path_factory.mktemp("pipeline"))


def _reply(sql: str) -> str:
    return json.dumps({"reading": "r", "sql": sql})


def _answer(
    config: RunConfig,
    tmp_path: Path,
    model: FakeModel,
    context: Context | None = None,
    answering: AnsweringConfig | None = None,
):
    client = LLMClient(config.llm, ResponseCache(tmp_path / "c"), model, sleep=lambda _: None)
    return answer_question(
        "How many flights?",
        context or Context(Setup.A, "ctx"),
        client=client,
        model=config.llm.models[0],
        repeat=1,
        schema=SCHEMA,
        database=config.paths.database,
        limits=config.limits,
        answering=answering,
    )


def test_good_answer(warehouse: RunConfig, tmp_path: Path) -> None:
    answer = _answer(warehouse, tmp_path, FakeModel(_reply("SELECT count(*) FROM fact_flight")))
    assert answer.status is Status.OK
    assert answer.result.rows == ((3,),)
    assert (answer.attempts, len(answer.calls)) == (1, 1)


@pytest.mark.parametrize("bad", ["SELECT * FROM nowhere", "SELECT no_column FROM fact_flight"])
def test_failing_sql_gets_one_retry_with_the_error(
    warehouse: RunConfig, tmp_path: Path, bad: str
) -> None:
    model = FakeModel(_reply(bad), _reply("SELECT 1 AS x"))
    answer = _answer(warehouse, tmp_path, model)
    assert (answer.status, answer.attempts) == (Status.OK, 2)
    assert "previous query was rejected" in model.requests[1].prompt
    assert bad in model.requests[1].prompt


def test_only_one_retry(warehouse: RunConfig, tmp_path: Path) -> None:
    model = FakeModel(_reply("SELECT * FROM nowhere"))
    answer = _answer(warehouse, tmp_path, model)
    assert (answer.status, answer.attempts, len(model.requests)) == (Status.BAD_SQL, 2, 2)
    assert "unknown table" in answer.error


def test_layer_join_check_applies(warehouse: RunConfig, tmp_path: Path) -> None:
    sql = "SELECT count(*) FROM fact_flight f JOIN dim_carrier c ON c.carrier_key=f.flight_number"
    context = Context(Setup.C, "ctx", join_paths=PATHS)
    answer = _answer(warehouse, tmp_path, FakeModel(_reply(sql)), context)
    assert answer.status is Status.BAD_SQL
    assert "legal join path" in answer.error


def _full_reply(sql: str = "", refuse: bool = False, reason: str = "") -> str:
    return json.dumps({"sql": sql, "reading_used": "r", "refuse": refuse, "reason": reason})


def test_a_refusal_is_returned_as_such(warehouse: RunConfig, tmp_path: Path) -> None:
    model = FakeModel(_full_reply(refuse=True, reason="no ticket prices"))
    answer = _answer(warehouse, tmp_path, model, answering=AnsweringConfig(refusal=True))
    assert (answer.status, answer.refusal) == (Status.REFUSED, "no ticket prices")
    assert (answer.sql, answer.result, len(model.requests)) == ("", None, 1)
    request = model.requests[0]
    assert '"refuse"' in request.system and "refuse" in request.response_schema


def test_with_refusal_allowed_a_query_is_still_answered(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    model = FakeModel(_full_reply("SELECT 1 AS x"))
    answer = _answer(warehouse, tmp_path, model, answering=AnsweringConfig(refusal=True))
    assert (answer.status, answer.reading) == (Status.OK, "r")
    assert answer.model_seconds >= 0 and answer.check_seconds > 0


@pytest.mark.parametrize("reply", ['{"sql": "SELECT 1"}', _full_reply(refuse=True)])
def test_an_incomplete_refusal_reply_is_malformed(
    warehouse: RunConfig, tmp_path: Path, reply: str
) -> None:
    answering = AnsweringConfig(refusal=True)
    answer = _answer(warehouse, tmp_path, FakeModel(reply), answering=answering)
    assert answer.status is Status.MALFORMED


def test_the_published_pipeline_ignores_a_refuse_field(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    model = FakeModel(_full_reply("SELECT 1 AS x", refuse=True, reason="x"))
    answer = _answer(warehouse, tmp_path, model)
    assert answer.status is Status.OK
    assert model.requests[0].response_schema == ""


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT altitude FROM fact_flight",
        "SELECT f.altitude FROM fact_flight f",
        "SELECT count(*) FROM fact_flight f WHERE f.carrier_name = 'x'",
        "WITH x AS (SELECT carrier_key FROM fact_flight) SELECT missing FROM x",
    ],
)
def test_unknown_columns_are_rejected_when_checked(sql: str) -> None:
    validate_sql(sql, SCHEMA)  # off by default: DuckDB rejects it at execution
    with pytest.raises(ValidationError, match="unknown column"):
        validate_sql(sql, SCHEMA, check_columns=True)


@pytest.mark.parametrize(
    "sql",
    [
        *GOOD_JOINS,
        "SELECT carrier_key AS k, count(*) AS n FROM fact_flight GROUP BY k ORDER BY n DESC",
        "SELECT s.n FROM (SELECT count(*) AS n FROM fact_flight) s",
        "SELECT x.k FROM (SELECT carrier_key FROM fact_flight) x(k)",
        "SELECT f.*, d.year FROM fact_flight f JOIN dim_date d USING (flight_date)",
        "SELECT count(*) FROM fact_flight WHERE EXTRACT(YEAR FROM flight_date) = 2025",
        "SELECT list_transform([1, 2], v -> v + 1) FROM dim_date",
        "SELECT CURRENT_DATE, TRUE FROM dim_date",
    ],
)
def test_known_columns_pass_the_check(sql: str) -> None:
    validate_sql(sql, SCHEMA, check_columns=True)


def test_unusable_replies(warehouse: RunConfig, tmp_path: Path) -> None:
    answer = _answer(warehouse, tmp_path, FakeModel('{"sql": ""}'))
    assert (answer.status, len(answer.calls)) == (Status.MALFORMED, 2)


def test_infrastructure_failure_is_not_an_answer(warehouse: RunConfig, tmp_path: Path) -> None:
    with pytest.raises(LLMError) as info:
        _answer(warehouse, tmp_path, FakeModel(TransportError("503", 503)))
    assert info.value.infrastructure
