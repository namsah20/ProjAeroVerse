"""Choose how to draw a result table. A fixed rule, so the same result is drawn the same way."""

from collections.abc import Sequence
from typing import Any

from aeroverse.pipeline.columns import (
    is_number,
    is_percent,
    row_name,
    runs_over_time,
    skips_years,
    split_columns,
)

MAX_LINE_POINTS = 200
MAX_TILES = 6
MIN_PARTS = 3  # fewer shares than this read better as single figures
MIN_LINE_POINTS = 3  # two periods are compared better side by side than as a line


def _is_whole(row: Sequence[Any], measures: Sequence[int]) -> bool:
    values = [row[i] for i in measures]
    return all(is_number(v) and v >= 0 for v in values) and abs(sum(values) - 100) <= 1


def _breakdown(
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    measures: Sequence[int],
    labels: Sequence[int],
) -> dict[str, Any] | None:
    """Shares that add up to a whole are drawn part by part: one row as bars, two rows as
    pairs of bars side by side.
    """
    if len(rows) > 2 or len(measures) < MIN_PARTS:
        return None
    if not all(is_percent(columns[i]) for i in measures):
        return None
    if not all(_is_whole(row, measures) for row in rows):
        return None
    parts = [columns[i].removesuffix("_pct").replace("_", " ") for i in measures]
    if len(rows) == 1:
        return {
            "kind": "bar",
            "label": "part",
            "categories": parts,
            "clipped": False,
            "measures": [
                {"name": "share", "percent": True, "values": [rows[0][i] for i in measures]}
            ],
        }
    if not labels:
        return None
    return {
        "kind": "parts",
        "categories": parts,
        "series": [
            {"name": row_name(row, labels), "values": [row[i] for i in measures]} for row in rows
        ],
    }


def chart_for(
    columns: Sequence[str], rows: Sequence[Sequence[Any]], max_bars: int
) -> dict[str, Any] | None:
    """``rows`` must already be plain values. None when there is nothing worth drawing."""
    if not rows:
        return None
    measures, labels = split_columns(columns, rows)
    if not measures:
        return None
    if breakdown := _breakdown(columns, rows, measures, labels):
        return breakdown
    if len(rows) == 1:
        tiles = [
            {"label": columns[i], "value": rows[0][i], "percent": is_percent(columns[i])}
            for i in measures[:MAX_TILES]
        ]
        return {"kind": "tiles", "tiles": tiles}
    if not labels:
        return None
    over_time = len(rows) >= MIN_LINE_POINTS and runs_over_time(columns, rows, labels)
    limit = MAX_LINE_POINTS if over_time else max_bars
    joined = over_time and not skips_years([row[labels[0]] for row in rows])
    return {
        "kind": "line" if joined else "bar",
        "label": " · ".join(columns[i] for i in labels),
        "categories": [row_name(row, labels) for row in rows[:limit]],
        "clipped": len(rows) > limit,
        "measures": [
            {
                "name": columns[i],
                "percent": is_percent(columns[i]),
                "values": [row[i] for row in rows[:limit]],
            }
            for i in measures
        ],
    }
