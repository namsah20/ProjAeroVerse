"""A tiny built warehouse, and the mart schema without a database."""

from pathlib import Path

from factories import FakeBTS, cancelled_row, flight_row, warehouse_config, warehouse_files

from aeroverse.config import RunConfig
from aeroverse.ingest.download import download_all
from aeroverse.ingest.load import ingest
from aeroverse.marts.build import build_marts
from aeroverse.marts.schema import MART_TABLES, Schema, Table, read_column_notes


def notes_schema() -> Schema:
    """The mart columns, taken from the dbt notes so that no database is needed."""
    notes = read_column_notes()
    return {
        name: Table(name, tuple((column, "VARCHAR") for column in notes[name] if column))
        for name in MART_TABLES
    }


def built_warehouse(directory: Path) -> RunConfig:
    """Two carriers sharing the code OH, three flights, one of them cancelled."""
    config = warehouse_config(directory)
    january = [flight_row(month=1, DOT_ID_Reporting_Airline=20417)]
    february = [flight_row(month=2), cancelled_row(month=2, Flight_Number_Reporting_Airline=2)]
    files = FakeBTS(warehouse_files(january, february))
    download_all(config, fetcher=files, sleep=lambda _: None)
    ingest(config)
    build_marts(config)
    return config
