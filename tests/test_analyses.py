"""Why exact and execution match differ, and what the retriever missed."""

import pytest
from warehouse import notes_schema

from aeroverse.evalx.agreement import DIFFERENCES, STEPS, agreement_table, compare
from aeroverse.evalx.questions import Question
from aeroverse.evalx.retrieval import columns_read, dimension_columns, retrieval_table, score
from aeroverse.layer.spec import Dimension, Layer

SCHEMA = notes_schema()
REFERENCE = (
    "select count(*) as flights from fact_flight f "
    "where year(f.flight_date) = 2025 and not f.cancelled"
)


def differing(result: dict[str, bool]) -> set[str]:
    return {name for name in DIFFERENCES if result[name]}


def steps(result: dict[str, bool]) -> list[bool]:
    return [result[name] for name in STEPS]


def test_formatting_alone_is_already_an_exact_match() -> None:
    result = compare(REFERENCE, REFERENCE.upper().replace("SELECT", "select\n"), SCHEMA)
    assert steps(result)[1:] == [steps(result)[0]] * 2
    assert not differing(result)


def test_only_names_differ() -> None:
    renamed = (
        "SELECT count(*) AS total FROM fact_flight AS x "
        "WHERE year(x.flight_date) = 2025 AND NOT x.cancelled"
    )
    result = compare(REFERENCE, renamed, SCHEMA)
    assert steps(result) == [False, True, True]
    assert not differing(result)


def test_only_the_order_of_conditions_differs() -> None:
    reordered = (
        "select count(*) as flights from fact_flight f "
        "where not f.cancelled and year(f.flight_date) = 2025"
    )
    assert steps(compare(REFERENCE, reordered, SCHEMA)) == [False, False, True]


def test_airport_aliases_are_named_after_the_end_of_the_flight() -> None:
    template = (
        "select count(*) from fact_flight f "
        "join dim_airport {a} on {a}.airport_id = f.origin_airport_id "
        "join dim_airport {b} on f.dest_airport_id = {b}.airport_id "
        "where {a}.airport_code = 'BOS' and {b}.airport_code = 'JFK'"
    )
    result = compare(template.format(a="o", b="d"), template.format(a="x", b="y"), SCHEMA)
    assert result["same_but_names"]


def test_clauses_that_still_differ_are_named() -> None:
    other = (
        "SELECT count(f.flight_date) FROM fact_flight f "
        "JOIN dim_date d ON f.flight_date = d.flight_date "
        "JOIN dim_carrier c ON c.carrier_key = f.carrier_key "
        "WHERE d.year = 2025 AND NOT f.cancelled AND c.carrier_name ILIKE '%x%'"
    )
    result = compare(REFERENCE, other, SCHEMA)
    assert steps(result) == [False, False, False]
    assert differing(result) == {
        "other_tables",
        "other_select",
        "other_filters",
        "calendar_join",
        "count_form",
        "pattern_match",
    }


def test_a_subquery_on_one_side_changes_the_shape() -> None:
    wrapped = f"with t as ({REFERENCE}) select flights from t"
    assert compare(REFERENCE, wrapped, SCHEMA)["other_shape"]


def test_unreadable_sql_is_left_unexplained() -> None:
    result = compare(REFERENCE, "select from where", SCHEMA)
    assert steps(result) == [False, False, False]
    assert not differing(result)


def question(identifier: str, sql: str) -> Question:
    return Question(id=identifier, text=f"Question {identifier}?", type="simple", reference_sql=sql)


def answer(identifier: str, matched: bool, sql: str, entries: list[str], setup: str = "C") -> dict:
    return {
        "model": "m",
        "setup": setup,
        "question_id": identifier,
        "execution_match": matched,
        "sql": sql,
        "entry_ids": entries,
    }


def test_agreement_counts_only_right_answers() -> None:
    records = [
        answer("T001", True, REFERENCE, []),
        answer("T001", True, REFERENCE.replace("flights ", "n "), []),
        answer("T001", False, "select 1", []),
    ]
    table = agreement_table(records, [question("T001", REFERENCE)], SCHEMA, ("m",), ("A", "C"))
    row = table.iloc[0]
    assert (len(table), row["setup"], row["correct"]) == (1, "C", 2)
    assert (row["same_text"], row["same_but_names"]) == (0.5, 1.0)


def layer() -> Layer:
    def dimension(name: str, expression: str) -> Dimension:
        return Dimension(name=name, description=name, expression=expression, source="curated")

    return Layer(
        dimensions=(
            dimension("market", "dim_airport.city_market_name"),
            dimension("code", "dim_airport.airport_code"),
            dimension("pair", "dim_airport.city_name || dim_airport.state_code"),
        )
    )


def test_only_single_column_dimensions_are_scored() -> None:
    assert dimension_columns(layer()) == {
        "market": "dim_airport.city_market_name",
        "code": "dim_airport.airport_code",
    }


def test_columns_used_only_to_join_are_not_read() -> None:
    read = columns_read(
        "select city_market_name from fact_flight f "
        "join dim_airport a on a.airport_id = f.origin_airport_id where not f.cancelled",
        SCHEMA,
    )
    assert read == {"dim_airport.city_market_name", "fact_flight.cancelled"}
    assert columns_read("not sql at all (", SCHEMA) == set()


@pytest.mark.parametrize(
    ("needed", "retrieved", "expected"),
    [
        ({"a", "b"}, {"a"}, (0.5, 1.0, 0.0)),
        ({"a"}, {"a", "b"}, (1.0, 0.5, 1.0)),
        (set(), {"a"}, (None, 0.0, None)),
        ({"a"}, set(), (0.0, None, 0.0)),
    ],
)
def test_retrieval_scores(needed: set, retrieved: set, expected: tuple) -> None:
    result = score(needed, retrieved)
    assert (result["recall"], result["precision"], result["complete"]) == expected


def test_accuracy_is_split_by_whether_a_dimension_was_missed() -> None:
    sql = (
        "select count(*) from fact_flight f "
        "join dim_airport a on a.airport_id = f.origin_airport_id where a.city_market_name = 'x'"
    )
    plain = "select count(*) from fact_flight"
    questions = [question("T001", sql), question("T002", sql), question("T003", plain)]
    records = [
        answer("T001", True, sql, ["market", "metric"]),
        answer("T002", False, sql, ["code"]),
        answer("T003", True, plain, []),
        answer("T001", True, sql, [], setup="A"),
    ]
    row = retrieval_table(records, questions, {"C": layer()}, SCHEMA, ("m",)).iloc[0]
    assert (row["needing"], row["recall"], row["precision"]) == (2, 0.5, 0.5)
    assert (row["questions_complete"], row["accuracy_complete"]) == (1, 1.0)
    assert (row["questions_missed"], row["accuracy_missed"]) == (1, 0.0)
    assert retrieval_table([], questions, {"C": layer()}, SCHEMA, ("m",)).empty
