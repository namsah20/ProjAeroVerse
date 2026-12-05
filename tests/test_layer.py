import csv
from pathlib import Path

import pytest
import yaml
from factories import REPO
from warehouse import notes_schema

from aeroverse.errors import LayerError
from aeroverse.layer.loader import build_layer, layer_hash, load_layer
from aeroverse.layer.retriever import retrieve
from aeroverse.marts.schema import read_schema

SCHEMA = notes_schema()
FILE = Path("layers/x.yaml")

# The exact slice for fixed questions. A change here changes what the model is shown.
EXACT = {
    "What was the on-time rate in 2025?": [
        "flights",
        "on_time_rate",
        "flight_airline_join",
        "origin_airport_join",
        "destination_airport_join",
        "flight_date_join",
        "cancellation_reason_join",
        "reporting_format",
    ],
    "How many flights left New York in winter 2025?": [
        "flights",
        "airports",
        "scheduled_flights",
        "city_market",
        "flight_airline_join",
        "origin_airport_join",
        "destination_airport_join",
        "flight_date_join",
        "cancellation_reason_join",
        "reporting_format",
        "winter_season",
        "new_york_meaning",
        "city_means_market",
        "direction_of_travel",
    ],
    "Cancellation rates for the Northeast": [
        "flights",
        "airports",
        "cancellation_rate",
        "census_region",
        "flight_airline_join",
        "origin_airport_join",
        "destination_airport_join",
        "flight_date_join",
        "cancellation_reason_join",
        "reporting_format",
        "census_regions",
        "direction_of_travel",
    ],
    "Which airlines used the code OH?": [
        "flights",
        "airlines",
        "airline_name",
        "flight_airline_join",
        "origin_airport_join",
        "destination_airport_join",
        "flight_date_join",
        "cancellation_reason_join",
        "reporting_format",
        "airline_identity",
        "code_without_year",
    ],
    "zzz qqq": [
        "flights",
        "flight_airline_join",
        "origin_airport_join",
        "destination_airport_join",
        "flight_date_join",
        "cancellation_reason_join",
        "reporting_format",
    ],
}


def _curated():
    return load_layer(REPO / "layers/curated", SCHEMA)


def test_curated_layer_is_valid_against_the_marts() -> None:
    layer = _curated()
    assert {"on_time_rate", "winter_season", "new_york_meaning"} <= {
        e.name for e in layer.entries()
    }
    assert (
        frozenset({"fact_flight.dest_airport_id", "dim_airport.airport_id"}) in layer.join_pairs()
    )
    assert len(layer_hash(REPO / "layers/curated")) == 64


def _metric(**changes: object) -> dict:
    return {
        "name": "m",
        "description": "d",
        "source": "curated",
        "expression": "count(fact_flight.cancelled)",
        **changes,
    }


@pytest.mark.parametrize(
    ("document", "entry", "field", "message"),
    [
        ({"metrics": [_metric(expression="count(")]}, "m", "expression", "does not parse"),
        ({"metrics": [_metric(expression="count(cancelled)")]}, "m", "expression", "table.column"),
        (
            {"metrics": [_metric(expression="sum(fact_flight.nope)")]},
            "m",
            "expression",
            "unknown column",
        ),
        ({"metrics": [_metric(expression="sum(nope.x)")]}, "m", "expression", "unknown table"),
        ({"metrics": [_metric(surprise=1)]}, "m", "surprise", "Extra inputs"),
        ({"metrics": [_metric(requires=["ghost"])]}, "m", "requires", "unknown entry"),
        ({"metrics": [_metric(), _metric()]}, "m", "name", "already used"),
        ({"metrics": [{"name": "m"}]}, "m", "description", "required"),
        (
            {"metrics": [{"name": "m", "description": "d", "expression": "1"}]},
            "m",
            "source",
            "required",
        ),
        ({"metrics": [_metric(source="guessed")]}, "m", "source", "'curated'"),
        (
            {
                "joins": [
                    {
                        "name": "j",
                        "source": "curated",
                        "description": "d",
                        "left": "fact_flight.x",
                        "right": "dim_date.flight_date",
                    }
                ]
            },
            "j",
            "left",
            "unknown column",
        ),
        (
            {"tables": [{"name": "t", "description": "d", "source": "curated", "table": "nope"}]},
            "t",
            "table",
            "unknown",
        ),
        (
            {
                "rules": [
                    {"name": "r", "description": "d", "source": "curated", "condition": "x > 1"}
                ]
            },
            "r",
            "condition",
            "table.column",
        ),
        ({"metrics": "text"}, None, "metrics", "must be a list"),
        ({"widgets": []}, None, "widgets", "unknown section"),
    ],
)
def test_invalid_layers_name_file_entry_and_field(
    document: dict, entry: str | None, field: str, message: str
) -> None:
    with pytest.raises(LayerError, match=message) as info:
        build_layer({FILE: document}, SCHEMA)
    assert (info.value.file, info.value.entry, info.value.field) == (FILE, entry, field)


@pytest.mark.parametrize(("content", "message"), [("a: [", "cannot read"), ("- 1", "mapping")])
def test_unreadable_layer_files(tmp_path: Path, content: str, message: str) -> None:
    (tmp_path / "bad.yaml").write_text(content)
    with pytest.raises(LayerError, match=message):
        load_layer(tmp_path, SCHEMA)


def test_empty_layers_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(LayerError, match="no layer YAML"):
        load_layer(tmp_path, SCHEMA)
    (tmp_path / "empty.yaml").write_text(yaml.safe_dump({"metrics": []}))
    with pytest.raises(LayerError, match="no entries"):
        load_layer(tmp_path, SCHEMA)


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What was the on-time rate last year?", {"on_time_rate"}),
        ("How many flights left New York in winter?", {"new_york_meaning", "winter_season"}),
        ("Cancellation rates for the Northeast", {"cancellation_rate", "census_regions"}),
        ("Which airlines used the code OH?", {"airline_identity", "code_without_year", "airlines"}),
    ],
)
def test_retriever_picks_relevant_entries(question: str, expected: set[str]) -> None:
    layer = _curated()
    chosen = retrieve(layer, question, threshold=85, max_entries=25)
    names = {e.name for e in chosen.entries()}
    assert expected | {"reporting_format", "origin_airport_join"} <= names
    assert len(names) < len(layer.entries())
    assert retrieve(layer, question, threshold=85, max_entries=25) == chosen  # deterministic


def test_unrelated_question_gets_only_the_standing_entries() -> None:
    chosen = retrieve(_curated(), "zzz qqq", threshold=85, max_entries=25)
    assert all(entry.always for entry in chosen.entries())


def test_schema_reader_requires_the_marts(tmp_path: Path) -> None:
    import duckdb

    from aeroverse.errors import DataError

    with pytest.raises(DataError, match="does not exist"):
        read_schema(tmp_path / "none.duckdb")
    with duckdb.connect(str(tmp_path / "empty.duckdb")) as con:
        con.execute("CREATE TABLE other (x INT)")
    with pytest.raises(DataError, match="missing"):
        read_schema(tmp_path / "empty.duckdb")


STANDING = ["flights", "reporting_format"]
JOINS = [
    "flight_airline_join",
    "origin_airport_join",
    "destination_airport_join",
    "flight_date_join",
    "cancellation_reason_join",
]


def _ids(question: str, max_entries: int = 25) -> list[str]:
    chosen = retrieve(_curated(), question, threshold=85, max_entries=max_entries)
    return [entry.name for entry in chosen.entries()]


@pytest.mark.parametrize(("question", "expected"), sorted(EXACT.items()))
def test_a_fixed_question_returns_exactly_these_entries(question: str, expected: list[str]) -> None:
    assert _ids(question) == expected


def _everything() -> str:
    return " ".join(
        " ".join((entry.name.replace("_", " "), *entry.synonyms)) for entry in _curated().entries()
    )


def test_the_slice_respects_the_size_cap() -> None:
    assert len(_ids(_everything(), max_entries=100)) == len(_curated().entries())
    capped = _ids(_everything(), max_entries=12)
    assert len(capped) <= 12
    assert set(STANDING) | set(JOINS) <= set(capped)
    assert capped == _ids(_everything(), max_entries=12)


def test_a_capped_slice_keeps_required_entries_together() -> None:
    layer = _curated()
    required = {entry.name: set(entry.requires) for entry in layer.entries()}
    capped = set(_ids(_everything(), max_entries=15))
    assert all(required[name] <= capped for name in capped)


def test_a_cap_below_the_standing_entries_is_an_error() -> None:
    with pytest.raises(LayerError, match="standing entries"):
        _ids("anything", max_entries=3)


def test_every_curated_entry_documents_its_source_and_metrics_their_denominator() -> None:
    layer = _curated()
    assert {entry.source for entry in layer.entries()} == {"curated"}
    assert all(metric.denominator for metric in layer.metrics)
    assert any(entry.alternatives for entry in layer.rules)


def test_reviewed_sources_match_the_review_log() -> None:
    layer = load_layer(REPO / "layers/reviewed", SCHEMA)
    with (REPO / "layers/review_log.csv").open(encoding="utf-8") as handle:
        logged = {row["entry"] for row in csv.DictReader(handle)}
    assert {entry.name for entry in layer.entries() if entry.source == "reviewed"} == logged
