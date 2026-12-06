"""What can be said about a result without a model, and a check of what a model said."""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from aeroverse.pipeline.columns import (
    is_number,
    is_percent,
    row_name,
    runs_over_time,
    split_columns,
)

MAX_MEASURES = 3
# Measures whose values over several rows must not be added up.
NOT_ADDITIVE = re.compile(r"rate|share|percent|pct|avg|average|mean|median|max|min|rank|per_")
SCALES = {"thousand": 1e3, "k": 1e3, "million": 1e6, "m": 1e6, "billion": 1e9, "b": 1e9}
# A quoted figure: not part of a code such as B6 or 9E, and not an ordinal such as 2nd.
NUMBER = re.compile(
    r"(?<![A-Za-z0-9_.])(?P<whole>\d{1,3}(?:,\d{3})+|\d+)(?P<decimals>\.\d+)?"
    r"(?:\s*(?P<word>thousand|million|billion)\b|(?P<letter>[kKMB])(?![A-Za-z0-9]))?"
    r"(?!\d|(?:st|nd|rd|th)\b|[A-Z])"
)
# After a figure, these make it a measurement rather than a count of the rows shown.
UNIT = re.compile(r"\s*-?\s*(%|percent|points?\b|minutes?\b|hours?\b|miles\b|flights?\b)")


@dataclass(frozen=True)
class Fact:
    text: str
    values: tuple[float, ...]


def _rounded(value: float) -> float | int:
    value = round(value, 2)
    return int(value) if value == int(value) else value


def facts(columns: Sequence[str], rows: Sequence[Sequence[Any]], *, truncated: bool) -> list[Fact]:
    """Extremes, gaps, sums and changes, computed here so that no model has to."""
    if len(rows) < 2:
        return []
    measures, labels = split_columns(columns, rows)
    over_time = runs_over_time(columns, rows, labels)
    found: list[Fact] = []
    for index in measures[:MAX_MEASURES]:
        column = columns[index]
        named = [
            (row_name(row, labels) or f"row {number}", row[index])
            for number, row in enumerate(rows, start=1)
            if is_number(row[index])
        ]
        if len(named) < 2:
            continue
        highest, lowest = max(named, key=lambda n: n[1]), min(named, key=lambda n: n[1])
        gap = _rounded(highest[1] - lowest[1])
        unit = " percentage points" if is_percent(column) else ""
        found.append(Fact(f"highest {column}: {highest[1]} ({highest[0]})", (highest[1],)))
        found.append(Fact(f"lowest {column}: {lowest[1]} ({lowest[0]})", (lowest[1],)))
        found.append(Fact(f"gap between highest and lowest {column}: {gap}{unit}", (gap,)))
        if over_time:
            (start, first), (end, last) = named[0], named[-1]
            change = _rounded(last - first)
            text = f"change in {column} from {start} to {end}: {change}{unit}"
            values: tuple[float, ...] = (change,)
            if first and not is_percent(column):
                relative = _rounded(100 * (last - first) / abs(first))
                text += f" ({relative}%)"
                values += (relative,)
            found.append(Fact(text, values))
        whole = all(isinstance(value, int) for _, value in named)
        if whole and not truncated and not NOT_ADDITIVE.search(column.lower()):
            total = sum(value for _, value in named)
            found.append(Fact(f"sum of {column} over these {len(named)} rows: {total}", (total,)))
    return found


def changes(
    asked: str,
    before_columns: Sequence[str],
    before_rows: Sequence[Sequence[Any]],
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
) -> list[Fact]:
    """How a single figure differs from the one of the same name found for ``asked`` earlier."""
    if len(rows) != 1 or len(before_rows) != 1:
        return []
    found = []
    for index in split_columns(columns, rows)[0][:MAX_MEASURES]:
        column = columns[index]
        if column not in before_columns:
            continue
        before, now = before_rows[0][list(before_columns).index(column)], rows[0][index]
        if not is_number(before) or not is_number(now):
            continue
        gap = _rounded(abs(now - before))
        unit = " percentage points" if is_percent(column) else ""
        direction = "higher than" if now > before else "lower than" if now < before else "from"
        text = f"{column} here is {gap}{unit} {direction} the {before} found earlier"
        values: tuple[float, ...] = (gap, before)
        if before and not is_percent(column):
            relative = _rounded(100 * abs(now - before) / abs(before))
            text += f" ({relative}%)"
            values += (relative,)
        found.append(Fact(f"{text} for the question: {asked}", values))
    return found


@dataclass(frozen=True)
class Quoted:
    text: str
    value: float  # scaled: "1.2 million" is 1200000
    tolerance: float  # half a unit in the last quoted digit
    bare: bool  # a small whole number with no unit


def quoted_numbers(text: str) -> list[Quoted]:
    found = []
    for match in NUMBER.finditer(text):
        decimals = match["decimals"] or ""
        scale_name = (match["word"] or match["letter"] or "").lower()
        scale = SCALES.get(scale_name, 1.0)
        value = float(match["whole"].replace(",", "") + decimals) * scale
        tolerance = 0.5 * 10 ** -max(len(decimals) - 1, 0) * scale
        bare = not decimals and not scale_name and not UNIT.match(text, match.end())
        found.append(Quoted(match.group(0).strip(), value, tolerance, bare))
    return found


def known_numbers(rows: Iterable[Sequence[Any]], texts: Iterable[str]) -> list[float]:
    """Every figure a reply may repeat: the cells of a result and the numbers in ``texts``."""
    known: list[float] = []
    strings = list(texts)
    for row in rows:
        for cell in row:
            if is_number(cell):
                known.append(float(cell))
            elif isinstance(cell, str):
                strings.append(cell)
    for text in strings:
        known.extend(number.value for number in quoted_numbers(text))
    return known


def unsupported(text: str, known: Sequence[float], *, row_count: int = 0) -> list[str]:
    """The figures in ``text`` that nothing supports.

    A figure is supported when a known number rounds to it at the precision it is quoted in,
    ignoring the sign ("fell by 2.1"). A bare whole number no larger than the number of rows
    counts rows ("the top 3").
    """
    missing = []
    for number in quoted_numbers(text):
        if any(abs(abs(value) - number.value) <= number.tolerance + 1e-9 for value in known):
            continue
        if number.bare and number.value <= row_count:
            continue
        missing.append(number.text)
    return missing
