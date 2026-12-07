"""What the columns of a result hold, judged from their names and values by fixed rules."""

import math
import re
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from itertools import pairwise
from typing import Any

# Numbers that name something rather than measure it.
IDENTIFIER = re.compile(
    r"^(year|quarter|month|day|day_of_week|day_of_month|flight_number)$|_(id|key)$"
)
OVER_TIME = re.compile(r"^(year|quarter|month|day|day_of_month|flight_date|date)$")
# Whole words only: "operated_flights" holds "rate" but is a count.
PERCENT = {"rate", "rates", "share", "shares", "percent", "percentage", "pct"}


def plain(value: Any) -> Any:
    """A value that JSON can hold."""
    if isinstance(value, Decimal):
        value = float(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_percent(column: str) -> bool:
    return not PERCENT.isdisjoint(re.split(r"[^a-z]+", column.lower()))


def split_columns(
    columns: Sequence[str], rows: Sequence[Sequence[Any]]
) -> tuple[list[int], list[int]]:
    """The positions of the measures and of the labels. ``rows`` must already be plain values."""
    measures: list[int] = []
    labels: list[int] = []
    for index, column in enumerate(columns):
        values = [row[index] for row in rows if row[index] is not None]
        numeric = bool(values) and all(map(is_number, values))
        (measures if numeric and not IDENTIFIER.search(column.lower()) else labels).append(index)
    return measures, labels


def row_name(row: Sequence[Any], labels: Sequence[int]) -> str:
    return " · ".join(str(row[i]) for i in labels if row[i] is not None)


def skips_years(periods: Sequence[Any]) -> bool:
    """True when periods that start with a year jump over one, as 2008 to 2024 does.

    A line would join the two as though they were neighbours.
    """
    years = [re.match(r"(?:19|20)\d\d(?!\d)", str(period)) for period in periods]
    if not all(years):
        return False
    numbers = sorted({int(year.group()) for year in years})
    return any(later - earlier > 1 for earlier, later in pairwise(numbers))


def runs_over_time(
    columns: Sequence[str], rows: Sequence[Sequence[Any]], labels: Sequence[int]
) -> bool:
    """True when the one label is a period and the rows are in its order."""
    if len(labels) != 1 or OVER_TIME.search(columns[labels[0]].lower()) is None:
        return False
    periods = [row[labels[0]] for row in rows]
    return (
        bool(periods)
        and periods[0] is not None
        and all(a is not None and b is not None and a < b for a, b in pairwise(periods))
    )
