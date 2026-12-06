"""Failure labels and ambiguity tags, on a database small enough to work out by hand."""

from collections.abc import Iterator
from pathlib import Path

import duckdb
import pytest
import yaml

from aeroverse.errors import DataError, ValidationError
from aeroverse.evalx.failures import Analyser, Label, label_failures, load_manual_labels, sql_digest
from aeroverse.evalx.questions import (
    Ambiguity,
    Question,
    ambiguity_tags,
    file_hash,
    load_annotations,
)
from aeroverse.marts.schema import read_schema

# Code OH belonged to Old (2008 only) and now belongs to New (2024 on). Newark is in the New York
# market but in New Jersey; Buffalo is in New York State but not in the market.
TABLES = """
CREATE TABLE dim_date AS
  SELECT CAST(d AS DATE) AS flight_date, year(d) AS year, month(d) AS month
  FROM (SELECT unnest(range(DATE '2008-01-01', DATE '2008-04-01', INTERVAL 1 DAY)) AS d
        UNION ALL
        SELECT unnest(range(DATE '2024-01-01', DATE '2026-01-01', INTERVAL 1 DAY)));
CREATE TABLE dim_carrier (carrier_key INTEGER, carrier_code VARCHAR, carrier_name VARCHAR,
  first_flight_date DATE, last_flight_date DATE);
INSERT INTO dim_carrier VALUES
  (1, 'OH', 'Old', DATE '2008-01-01', DATE '2008-03-31'),
  (2, 'OH', 'New', DATE '2024-01-01', DATE '2025-12-31'),
  (3, 'DL', 'Delta', DATE '2008-01-01', DATE '2025-12-31');
CREATE TABLE dim_cancel_reason (cancel_code VARCHAR);
CREATE TABLE dim_airport (airport_id INTEGER, airport_code VARCHAR, state_code VARCHAR,
  market VARCHAR);
INSERT INTO dim_airport VALUES
  (1, 'JFK', 'NY', 'NYC'), (2, 'EWR', 'NJ', 'NYC'), (3, 'BUF', 'NY', 'Buffalo'),
  (4, 'DEN', 'CO', 'Denver');
CREATE TABLE fact_flight (flight_date DATE, carrier_key INTEGER, origin_airport_id INTEGER,
  dest_airport_id INTEGER, cancelled BOOLEAN, diverted BOOLEAN, arr_delay DOUBLE,
  dep_delay DOUBLE, arr_del15 BOOLEAN);
"""
JOINS = frozenset(
    frozenset(pair)
    for pair in (
        ("fact_flight.flight_date", "dim_date.flight_date"),
        ("fact_flight.carrier_key", "dim_carrier.carrier_key"),
        ("fact_flight.origin_airport_id", "dim_airport.airport_id"),
        ("fact_flight.dest_airport_id", "dim_airport.airport_id"),
    )
)


@pytest.fixture(scope="module")
def analyser(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Analyser]:
    database = tmp_path_factory.mktemp("labels") / "small.duckdb"
    with duckdb.connect(str(database)) as con:
        con.execute(TABLES)
    found = Analyser(database, read_schema(database), JOINS)
    yield found
    found.close()


COUNT = "SELECT count(*) FROM fact_flight f "
ORIGIN = COUNT + "JOIN dim_airport a ON a.airport_id = f.origin_airport_id "
DEST = COUNT + "JOIN dim_airport a ON a.airport_id = f.dest_airport_id "
CARRIER = COUNT + "JOIN dim_carrier c ON c.carrier_key = f.carrier_key "
LATEST_OH = (
    "f.carrier_key = (SELECT carrier_key FROM dim_carrier WHERE carrier_code = 'OH' "
    "ORDER BY last_flight_date DESC LIMIT 1)"
)
WINTER = "f.flight_date BETWEEN DATE '2024-12-01' AND DATE '2025-02-28'"
BY_DATE = COUNT + "JOIN dim_date d ON d.flight_date = f.flight_date WHERE "
RATE = "SELECT 100.0 * count(*) FILTER (WHERE f.arr_delay < 15{extra}) / {below} FROM fact_flight f"
COMPLETED = "count(*) FILTER (WHERE NOT f.cancelled AND NOT f.diverted)"
GOOD_RATE = RATE.format(extra="", below=COMPLETED)


@pytest.mark.parametrize(
    ("reference", "predicted", "expected"),
    [
        # The same dates, written two ways.
        (COUNT + "WHERE year(f.flight_date) = 2025", BY_DATE + "d.year = 2025", []),
        # Winter is December to February, not three months of one year.
        (
            COUNT + "WHERE " + WINTER,
            BY_DATE + "d.year = 2025 AND d.month IN (1, 2, 12)",
            [Label.WRONG_TIME_WINDOW],
        ),
        # Alternatives that restrict the same thing add up.
        (
            COUNT + "WHERE (year(f.flight_date) = 2008 AND f.carrier_key = 1) "
            "OR (year(f.flight_date) = 2024 AND f.carrier_key = 2)",
            CARRIER + "WHERE c.carrier_code = 'OH' AND year(f.flight_date) IN (2008, 2024)",
            [],
        ),
        # The metro area is not the state.
        (
            ORIGIN + "WHERE a.market = 'NYC'",
            ORIGIN + "WHERE a.state_code = 'NY'",
            [Label.WRONG_ENTITY],
        ),
        # A reused code takes in both airlines, unless only one of them flew in the window.
        (
            COUNT + "WHERE " + LATEST_OH,
            CARRIER + "WHERE c.carrier_code = 'OH'",
            [Label.WRONG_ENTITY],
        ),
        (
            COUNT + "WHERE year(f.flight_date) = 2025 AND " + LATEST_OH,
            CARRIER + "WHERE c.carrier_code = 'OH' AND year(f.flight_date) = 2025",
            [],
        ),
        # Departures counted as arrivals.
        (
            ORIGIN + "WHERE a.airport_code = 'DEN'",
            DEST + "WHERE a.airport_code = 'DEN'",
            [Label.WRONG_JOIN],
        ),
        # A path the layer does not allow.
        (
            ORIGIN + "WHERE a.airport_code = 'DEN'",
            COUNT + "JOIN dim_airport a ON a.airport_id = f.carrier_key "
            "WHERE a.airport_code = 'DEN'",
            [Label.WRONG_JOIN, Label.WRONG_ENTITY],
        ),
        # A join that nothing reads changes nothing.
        (
            ORIGIN + "WHERE a.airport_code = 'DEN'",
            ORIGIN + "JOIN dim_airport b ON b.airport_id = f.dest_airport_id "
            "WHERE a.airport_code = 'DEN'",
            [],
        ),
        # Naming every airport is no restriction.
        (COUNT, ORIGIN + "WHERE a.airport_id IN (1, 2, 3, 4)", []),
        # Cancelled and diverted flights left in the denominator.
        (GOOD_RATE, RATE.format(extra="", below="count(*)"), [Label.WRONG_DENOMINATOR]),
        (
            GOOD_RATE,
            RATE.format(extra="", below="count(*)") + " WHERE f.cancelled = FALSE",
            [Label.WRONG_DENOMINATOR],
        ),
        (
            GOOD_RATE,
            RATE.format(extra="", below="count(*)")
            + " WHERE f.cancelled = 0 AND f.diverted != TRUE",
            [],
        ),
        # Arrival delay is empty for cancelled and diverted flights; departure delay is not.
        (GOOD_RATE, "SELECT avg(CAST(f.arr_delay < 15 AS INT)) FROM fact_flight f", []),
        (
            "SELECT avg(f.dep_delay) FILTER (WHERE NOT f.cancelled) FROM fact_flight f",
            "SELECT avg(f.dep_delay) FROM fact_flight f WHERE f.dep_delay IS NOT NULL",
            [Label.WRONG_DENOMINATOR],
        ),
        # A condition that cannot be read is not guessed at.
        (
            COUNT + "WHERE year(f.flight_date) = 2025",
            COUNT + "WHERE year(f.flight_date) = f.carrier_key",
            [],
        ),
        (COUNT, "this is not ( SQL", []),
    ],
)
def test_rules(analyser: Analyser, reference: str, predicted: str, expected: list) -> None:
    assert list(analyser.signals(reference, predicted)) == expected


def _question(number: int, **changes: object) -> Question:
    fields = {"id": f"T{number:03d}", "category": "simple", "question": f"Question {number}?"}
    if not changes.get("should_refuse"):
        fields["reference_sql"] = ORIGIN + "WHERE a.market = 'NYC'"
    return Question.model_validate({**fields, **changes})


def _record(number: int, status: str, sql: object, matched: bool = False) -> dict:
    return {
        "question_id": f"T{number:03d}",
        "category": "simple",
        "setup": "A",
        "model": "m",
        "repeat": 1,
        "status": status,
        "sql": sql,
        "execution_match": matched,
    }


def test_every_wrong_answer_gets_one_label_and_hand_labels_win(analyser: Analyser) -> None:
    state = ORIGIN + "WHERE a.state_code = 'NY'"
    odd = ORIGIN + "WHERE a.market = 'NYC' LIMIT 0"
    questions = {q.id: q for q in [_question(i) for i in range(1, 8)]}
    questions["T005"] = _question(5, should_refuse=True)
    records = [
        _record(1, "ok", state),
        _record(2, "refused", ""),
        _record(3, "bad_sql", "SELEC"),
        _record(4, "malformed", float("nan")),
        _record(5, "ok", state),
        _record(6, "ok", odd),
        _record(7, "ok", state, matched=True),
        _record(1, "infrastructure", ""),
    ]
    rows = label_failures(records, questions, analyser)
    assert [r["label"] for r in rows] == [
        "wrong_entity",
        "unnecessary_refusal",
        "invalid_sql",
        "invalid_sql",
        "missed_refusal",
        "needs_manual_label",
    ]
    manual = {("T006", sql_digest(odd)): "limit_zero", ("T001", sql_digest("other")): "ignored"}
    labelled = label_failures(records, questions, analyser, manual)
    assert [r["label"] for r in labelled][-1] == "limit_zero"
    assert labelled[-1]["rule_label"] == "needs_manual_label"
    assert labelled[0]["label"] == "wrong_entity"


def test_manual_label_files(tmp_path: Path) -> None:
    assert load_manual_labels(None) == {}
    path = tmp_path / "labels.csv"
    with pytest.raises(DataError, match="cannot read"):
        load_manual_labels(path)
    path.write_text("question_id,manual_label\nT001,x\n")
    with pytest.raises(DataError, match="sql_sha"):
        load_manual_labels(path)
    path.write_text("question_id,sql_sha,manual_label\nT001,abc, threshold \nT002,def,\n")
    assert load_manual_labels(path) == {("T001", "abc"): "threshold"}


def test_an_analyser_needs_a_database(tmp_path: Path) -> None:
    with pytest.raises(DataError, match="marts step"):
        Analyser(tmp_path / "none.duckdb", {}, frozenset())


def _files(tmp_path: Path, tags: dict, sha: str | None = None) -> tuple[Path, Path]:
    questions = tmp_path / "q.yaml"
    entries = [
        {
            "id": f"T00{i}",
            "category": "simple",
            "question": f"Question number {i}?",
            "reference_sql": "SELECT count(*) FROM fact_flight",
        }
        for i in (1, 2)
    ]
    questions.write_text(yaml.safe_dump({"questions": entries}))
    annotations = tmp_path / "a.yaml"
    annotations.write_text(
        yaml.safe_dump(
            {
                "questions_sha256": sha or file_hash(questions),
                "added_after_results": True,
                "ambiguity": tags,
            }
        )
    )
    return annotations, questions


def test_annotations_tag_a_frozen_file(tmp_path: Path) -> None:
    annotations, questions = _files(tmp_path, {"none": ["T001"], "time": ["T002"]})
    loaded = load_annotations(annotations, questions)
    assert loaded.added_after_results
    both = (_question(1), _question(2))
    assert ambiguity_tags(both, loaded) == {"T001": Ambiguity.NONE, "T002": Ambiguity.TIME}
    assert ambiguity_tags(both, None) == {}
    with pytest.raises(ValidationError, match="without an ambiguity tag: T003"):
        ambiguity_tags((*both, _question(3)), loaded)
    with pytest.raises(ValidationError, match="tagged both"):
        ambiguity_tags((_question(1, ambiguity="metric"), both[1]), loaded)


@pytest.mark.parametrize(
    ("tags", "sha", "message"),
    [
        ({"none": ["T001"]}, "0" * 64, "different version"),
        ({"none": ["T001"], "time": ["T001"]}, None, "tagged twice"),
        ({"none": ["T009"]}, None, "not in the questions"),
        ({"weather": ["T001"]}, None, "invalid annotation file"),
    ],
)
def test_bad_annotation_files(tmp_path: Path, tags: dict, sha: str | None, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        load_annotations(*_files(tmp_path, tags, sha))


def test_a_missing_annotation_file(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="cannot read"):
        load_annotations(tmp_path / "none.yaml", tmp_path / "q.yaml")


def test_the_published_tags_match_the_frozen_questions() -> None:
    root = Path(__file__).parents[1] / "questions"
    loaded = load_annotations(root / "test_annotations.yaml", root / "test.yaml")
    assert loaded.added_after_results
    assert sum(len(ids) for ids in loaded.ambiguity.values()) == 75
