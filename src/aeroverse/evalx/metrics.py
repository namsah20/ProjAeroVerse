"""Score an answer against the reference result. Numeric comparison is strict."""

import datetime
from decimal import Decimal
from itertools import permutations
from typing import Any

import sqlglot

from aeroverse.pipeline.executor import QueryResult

# Half of the last reported decimal: it forgives a missing round(x, 2) and nothing more.
ROUNDING = 0.005 + 1e-9
MAX_COLUMNS = 8


def _normal(value: Any) -> Any:
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (Decimal, float)):
        return float(value)
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, str):
        return value.strip()
    return value


def values_equal(expected: Any, actual: Any) -> bool:
    expected, actual = _normal(expected), _normal(actual)
    if isinstance(expected, bool) or isinstance(actual, bool):
        return type(expected) is type(actual) and expected == actual
    if isinstance(expected, int) and isinstance(actual, (int, float)):
        return expected == actual  # counts must be exact
    if isinstance(expected, float) and isinstance(actual, (int, float)):
        return abs(expected - actual) <= ROUNDING
    return expected == actual


def _rows_equal(expected: tuple, actual: tuple) -> bool:
    return all(values_equal(e, a) for e, a in zip(expected, actual, strict=True))


def _tables_equal(expected: list[tuple], actual: list[tuple], ordered: bool) -> bool:
    if ordered:
        return all(_rows_equal(e, a) for e, a in zip(expected, actual, strict=True))
    remaining = list(actual)
    for row in expected:
        for position, candidate in enumerate(remaining):
            if _rows_equal(row, candidate):
                del remaining[position]
                break
        else:
            return False
    return True


def execution_match(reference: QueryResult, predicted: QueryResult, ordered: bool) -> bool:
    """Same shape and same values. Column names and column order are not significant."""
    width = len(reference.columns)
    if predicted.truncated or len(predicted.columns) != width:
        return False
    if len(predicted.rows) != len(reference.rows):
        return False
    expected = list(reference.rows)
    if width > MAX_COLUMNS:
        return _tables_equal(expected, list(predicted.rows), ordered)
    return any(
        _tables_equal(expected, [tuple(row[i] for i in order) for row in predicted.rows], ordered)
        for order in permutations(range(width))
    )


def canonical_sql(sql: str) -> str:
    try:
        tree = sqlglot.parse_one(sql.strip().rstrip(";"), dialect="duckdb")
    except sqlglot.errors.SqlglotError:
        return " ".join(sql.split()).lower()
    return tree.sql(dialect="duckdb", normalize=True, comments=False)


def exact_match(reference_sql: str, predicted_sql: str) -> bool:
    """The same query text once formatting and keyword case are normalised."""
    return canonical_sql(reference_sql) == canonical_sql(predicted_sql)
