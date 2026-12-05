from pathlib import Path

import pytest
import yaml
from factories import REPO

from aeroverse.errors import LayerError
from aeroverse.layer.loader import build_layer, layer_hash, load_layer
from aeroverse.layer.retriever import retrieve
from aeroverse.marts.schema import MART_TABLES, Schema, Table, read_column_notes, read_schema


def _schema() -> Schema:
    """The mart columns, taken from the dbt notes so that no database is needed."""
    notes = read_column_notes()
    return {
        name: Table(name, tuple((column, "VARCHAR") for column in notes[name] if column))
        for name in MART_TABLES
    }


SCHEMA = _schema()
FILE = Path("layers/x.yaml")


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
            {
                "joins": [
                    {
                        "name": "j",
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
        ({"tables": [{"name": "t", "description": "d", "table": "nope"}]}, "t", "table", "unknown"),
        (
            {"rules": [{"name": "r", "description": "d", "condition": "x > 1"}]},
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
    chosen = retrieve(layer, question, threshold=85)
    names = {e.name for e in chosen.entries()}
    assert expected | {"reporting_format", "origin_airport_join"} <= names
    assert len(names) < len(layer.entries())
    assert retrieve(layer, question, threshold=85) == chosen  # deterministic


def test_unrelated_question_gets_only_the_standing_entries() -> None:
    chosen = retrieve(_curated(), "zzz qqq", threshold=85)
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
