"""Choose how to draw a result table. A fixed rule, so the same result is drawn the same way."""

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
PERCENT = re.compile(r"rate|share|percent|pct")
MAX_LINE_POINTS = 200
MAX_TILES = 4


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


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def chart_for(
    columns: Sequence[str], rows: Sequence[Sequence[Any]], max_bars: int
) -> dict[str, Any] | None:
    """``rows`` must already be plain values. None when there is nothing worth drawing."""
    if not rows:
        return None
    names = [column.lower() for column in columns]
    measures, labels = [], []
    for index, name in enumerate(names):
        values = [row[index] for row in rows if row[index] is not None]
        numeric = bool(values) and all(map(_is_number, values))
        (measures if numeric and not IDENTIFIER.search(name) else labels).append(index)
    if not measures:
        return None
    if len(rows) == 1:
        tiles = [
            {"label": columns[i], "value": rows[0][i], "percent": bool(PERCENT.search(names[i]))}
            for i in measures[:MAX_TILES]
        ]
        return {"kind": "tiles", "tiles": tiles}
    if not labels:
        return None
    categories = [" · ".join(str(row[i]) for i in labels) for row in rows]
    first = rows[0][labels[0]]
    ascending = [row[labels[0]] for row in rows]
    over_time = (
        len(labels) == 1
        and OVER_TIME.search(names[labels[0]]) is not None
        and first is not None
        and all(a is not None and b is not None and a < b for a, b in pairwise(ascending))
    )
    limit = MAX_LINE_POINTS if over_time else max_bars
    return {
        "kind": "line" if over_time else "bar",
        "label": " · ".join(columns[i] for i in labels),
        "categories": categories[:limit],
        "clipped": len(rows) > limit,
        "measures": [
            {
                "name": columns[i],
                "percent": bool(PERCENT.search(names[i])),
                "values": [row[i] for row in rows[:limit]],
            }
            for i in measures
        ],
    }
