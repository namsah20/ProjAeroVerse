"""Read the physical schema of the marts, and the column notes written beside the dbt models."""

from dataclasses import dataclass
from pathlib import Path

import duckdb
import yaml

from aeroverse.errors import DataError

# The tables a question may use. Seeds and other helpers are deliberately left out.
MART_TABLES = ("fact_flight", "dim_airport", "dim_carrier", "dim_date", "dim_cancel_reason")
NOTES_FILE = Path(__file__).parent / "models" / "marts" / "schema.yml"


@dataclass(frozen=True)
class Table:
    name: str
    columns: tuple[tuple[str, str], ...]  # (name, type)

    @property
    def column_names(self) -> tuple[str, ...]:
        return tuple(name for name, _ in self.columns)


Schema = dict[str, Table]


def read_schema(database: Path) -> Schema:
    if not database.exists():
        raise DataError(f"database {database} does not exist; run the marts step first")
    with duckdb.connect(str(database), read_only=True) as con:
        rows = con.execute(
            "SELECT table_name, column_name, data_type FROM information_schema.columns "
            "ORDER BY table_name, ordinal_position"
        ).fetchall()
    schema = {}
    for table in MART_TABLES:
        columns = tuple((column, kind) for name, column, kind in rows if name == table)
        if not columns:
            raise DataError(f"table {table} is missing from {database}; rebuild the marts")
        schema[table] = Table(table, columns)
    return schema


def read_column_notes(path: Path = NOTES_FILE) -> dict[str, dict[str, str]]:
    """Return ``{table: {column: note}}``; the table's own description is under ``""``."""
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {
        model["name"]: {
            "": model.get("description", ""),
            **{c["name"]: c.get("description", "") for c in model.get("columns", [])},
        }
        for model in document["models"]
    }
