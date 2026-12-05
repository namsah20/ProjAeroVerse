from pathlib import Path

import duckdb
import pytest
import yaml
from factories import FakeBTS, cancelled_row, flight_row, warehouse_config, warehouse_files

from aeroverse.config import RunConfig
from aeroverse.errors import DataError
from aeroverse.ingest.download import download_all
from aeroverse.ingest.load import ingest
from aeroverse.marts.build import build_marts


def _load(
    directory: Path, january: list[dict], february: list[dict], **flights_contract: object
) -> RunConfig:
    config = warehouse_config(directory)
    path = config.paths.contracts_dir / "flights.yaml"
    path.write_text(yaml.safe_dump({**yaml.safe_load(path.read_text()), **flights_contract}))
    files = FakeBTS(warehouse_files(january, february))
    download_all(config, fetcher=files, sleep=lambda _: None)
    ingest(config)
    return config


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> RunConfig:
    directory = tmp_path_factory.mktemp("marts dir & x")
    old = flight_row(month=1, DOT_ID_Reporting_Airline=20417, Flight_Number_Reporting_Airline="1")
    new = flight_row(month=2, OriginState="NY")
    config = _load(
        directory, [old], [new, cancelled_row(month=2, Flight_Number_Reporting_Airline=2)]
    )
    assert build_marts(config).rebuilt
    return config


def _query(config: RunConfig, sql: str) -> list[tuple]:
    with duckdb.connect(str(config.paths.database), read_only=True) as con:
        return con.execute(sql).fetchall()


def test_star_schema_tables_exist(built: RunConfig) -> None:
    tables = {row[0] for row in _query(built, "SHOW TABLES")}
    assert tables == {
        "fact_flight",
        "dim_airport",
        "dim_carrier",
        "dim_date",
        "dim_cancel_reason",
        "state_region",
    }


def test_reused_carrier_code_stays_two_airlines(built: RunConfig) -> None:
    rows = _query(
        built, "SELECT carrier_key, carrier_code, carrier_name FROM dim_carrier ORDER BY 1"
    )
    assert rows == [(20397, "OH", "PSA Airlines Inc."), (20417, "OH", "Comair Inc.")]


def test_airport_reaches_city_market_and_census_region(built: RunConfig) -> None:
    rows = _query(
        built,
        "SELECT airport_code, airport_name, city_market_name, census_region FROM dim_airport "
        "ORDER BY 1",
    )
    assert rows == [
        (
            "JFK",
            "John F. Kennedy International",
            "New York City, NY (Metropolitan Area)",
            "Northeast",
        ),
        ("LAX", "Los Angeles International", "Los Angeles, CA (Metropolitan Area)", "West"),
    ]


def test_facts_keep_every_flight(built: RunConfig) -> None:
    assert _query(built, "SELECT count(*), count(*) FILTER (WHERE cancelled) FROM fact_flight") == [
        (3, 1)
    ]


def test_rerun_is_a_no_op(built: RunConfig) -> None:
    before = built.paths.database.stat().st_mtime_ns
    assert not build_marts(built).rebuilt
    assert built.paths.database.stat().st_mtime_ns == before


def test_failed_data_test_publishes_nothing(tmp_path: Path) -> None:
    unknown = flight_row(month=1, DOT_ID_Reporting_Airline=99999)
    # Without the reference rules the unknown airline reaches dbt, whose tests must catch it.
    config = _load(tmp_path, [unknown], [flight_row(month=2)], reference_rules=[])
    with pytest.raises(DataError, match="dbt build failed"):
        build_marts(config)
    assert not config.paths.database.exists()


def test_marts_need_loaded_data(tmp_path: Path) -> None:
    with pytest.raises(DataError, match="run the ingest step"):
        build_marts(warehouse_config(tmp_path))
