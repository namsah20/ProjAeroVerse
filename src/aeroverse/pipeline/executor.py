"""Run one read-only query in DuckDB with limits on time, memory, rows and result size.

Generated SQL is untrusted: the database is opened read-only, access to files and the
network is switched off, and only a single SELECT statement is accepted.
"""

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb

from aeroverse.errors import DataError, ValidationError


@dataclass(frozen=True)
class QueryResult:
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    truncated: bool


# Enough for any question the data can answer; the run config sets the values in use.
MEMORY_LIMIT_MB = 2048
MAX_RESULT_CHARS = 1_000_000


def _connect(database: Path, memory_limit_mb: int) -> duckdb.DuckDBPyConnection:
    if not database.exists():
        raise DataError(f"database {database} does not exist; run the marts step first")
    return duckdb.connect(
        str(database),
        read_only=True,
        config={
            "enable_external_access": False,
            "memory_limit": f"{memory_limit_mb}MB",
            "lock_configuration": True,
        },
    )


def _characters(rows: list[tuple[Any, ...]]) -> int:
    """The text a result holds. Numbers and dates are small and counted as nothing."""
    return sum(
        len(cell) if isinstance(cell, (str, bytes)) else len(str(cell))
        for row in rows
        for cell in row
        if isinstance(cell, (str, bytes, list, tuple, dict))
    )


def execute_query(
    database: Path,
    sql: str,
    *,
    timeout_seconds: float,
    row_limit: int,
    memory_limit_mb: int = MEMORY_LIMIT_MB,
    max_result_chars: int = MAX_RESULT_CHARS,
) -> QueryResult:
    """Execute ``sql``. Anything wrong with the query raises ValidationError."""
    with _connect(database, memory_limit_mb) as con:
        try:
            statements = con.extract_statements(sql)
        except duckdb.Error as exc:
            raise ValidationError(f"SQL does not parse: {exc}") from exc
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            raise ValidationError("exactly one SELECT statement is allowed")

        expired = threading.Event()

        def interrupt() -> None:
            expired.set()
            con.interrupt()

        timer = threading.Timer(timeout_seconds, interrupt)
        timer.start()
        try:
            cursor = con.execute(statements[0])
            columns = tuple(column[0] for column in cursor.description)
            rows = cursor.fetchmany(row_limit + 1)
        except duckdb.Error as exc:
            if expired.is_set():
                raise ValidationError(f"query exceeded the {timeout_seconds}s timeout") from exc
            raise ValidationError(f"query failed: {exc}") from exc
        finally:
            timer.cancel()
    if _characters(rows[:row_limit]) > max_result_chars:
        raise ValidationError(f"the result holds more than {max_result_chars} characters of text")
    return QueryResult(columns, tuple(rows[:row_limit]), truncated=len(rows) > row_limit)
