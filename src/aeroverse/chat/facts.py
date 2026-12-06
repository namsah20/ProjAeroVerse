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
MAX_ALIGNED = 5  # rows compared with the earlier result
MIN_RATIO, MAX_RATIO = 1.5, 100  # "x times the lowest" is said only between these
# A base this small, or this much smaller than the largest, is worth a word of caution.
SMALL_BASE = 100
SMALL_SHARE = 50
BASE = re.compile(r"flights|count|number|^n$|^n_|_n$|total|departures|arrivals|operated")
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


def readable(column: str) -> str:
    """A column name as a person would say it: ``on_time_rate`` is "on-time rate"."""
    return column.replace("_", " ").replace("on time", "on-time")


def _unit(column: str) -> str:
    return " percentage points" if is_percent(column) else ""


def _additive(column: str, named: Sequence[tuple[str, Any]], truncated: bool) -> bool:
    """Whole counts that may be added up and compared with their total."""
    whole = all(isinstance(value, int) for _, value in named)
    return whole and not truncated and not NOT_ADDITIVE.search(column.lower())


def _order_facts(column: str, named: list[tuple[str, Any]]) -> list[Fact]:
    name, unit = readable(column), _unit(column)
    ranked = sorted(named, key=lambda n: n[1], reverse=True)
    (top, top_value), (low, low_value) = ranked[0], ranked[-1]
    gap = _rounded(top_value - low_value)
    found = [
        Fact(f"highest {name}: {top_value} ({top})", (top_value,)),
        Fact(f"lowest {name}: {low_value} ({low})", (low_value,)),
        Fact(f"gap between highest and lowest {name}: {gap}{unit}", (gap,)),
    ]
    if len(ranked) >= 3:
        second, second_value = ranked[1]
        behind = _rounded(top_value - second_value)
        found.append(
            Fact(
                f"second highest {name}: {second_value} ({second}), {behind}{unit} behind the "
                f"highest ({top})",
                (second_value, behind),
            )
        )
    if not is_percent(column) and low_value > 0 and MIN_RATIO <= top_value / low_value <= MAX_RATIO:
        ratio = _rounded(top_value / low_value)
        found.append(Fact(f"the highest {name} is {ratio} times the lowest", (ratio,)))
    return found


def _total_facts(
    column: str, named: list[tuple[str, Any]], truncated: bool, *, shares: bool
) -> list[Fact]:
    """The sum of whole counts, and how much of it the leaders make up."""
    if not _additive(column, named, truncated):
        return []
    name = readable(column)
    total = sum(value for _, value in named)
    found = [Fact(f"sum of {name} over these {len(named)} rows: {total}", (total,))]
    if shares and total > 0:
        ranked = sorted(named, key=lambda n: n[1], reverse=True)
        share = _rounded(100 * ranked[0][1] / total)
        found.append(
            Fact(f"{ranked[0][0]} makes up {share}% of the sum of {name} over these rows", (share,))
        )
        if len(ranked) >= 4:
            lead = _rounded(100 * sum(value for _, value in ranked[:3]) / total)
            found.append(Fact(f"the top 3 together make up {lead}% of that sum", (lead,)))
    return found


def _series_facts(column: str, named: list[tuple[str, Any]]) -> list[Fact]:
    name, unit = readable(column), _unit(column)
    (start, first), (end, last) = named[0], named[-1]
    change = _rounded(last - first)
    text = f"change in {name} from {start} to {end}: {change}{unit}"
    values: tuple[float, ...] = (change,)
    if first and not is_percent(column):
        relative = _rounded(100 * (last - first) / abs(first))
        text += f" ({relative}%)"
        values += (relative,)
    found = [Fact(text, values)]
    if len(named) >= 3:
        (before, earlier), (after, latest) = named[-2], named[-1]
        step = _rounded(latest - earlier)
        way = "rose" if latest > earlier else "fell" if latest < earlier else "held"
        found.append(
            Fact(
                f"the latest step, from {before} to {after}, {way} by {abs(step)}{unit}"
                if step
                else f"the latest step, from {before} to {after}, held at {latest}",
                (abs(step), latest) if step else (latest,),
            )
        )
    return found


def _small_base(
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    measures: Sequence[int],
    labels: Sequence[int],
) -> list[Fact]:
    """A rate that rests on very few flights, next to rates that rest on many."""
    bases = [i for i in measures if BASE.search(columns[i].lower()) and not is_percent(columns[i])]
    rates = [i for i in measures if is_percent(columns[i])]
    if not bases or not rates or len(rows) < 3:
        return []
    base, rate = bases[0], rates[0]
    counted = [
        (row_name(row, labels) or f"row {n}", row[base], row[rate])
        for n, row in enumerate(rows, start=1)
        if is_number(row[base]) and is_number(row[rate])
    ]
    if len(counted) < 3:
        return []
    biggest = max(count for _, count, _ in counted)
    who, count, value = min(counted, key=lambda c: c[1])
    if count <= 0 or (count >= SMALL_BASE and count * SMALL_SHARE >= biggest):
        return []
    return [
        Fact(
            f"{who} rests on only {count} {readable(columns[base])}, against {biggest} for the "
            f"largest, so its {readable(columns[rate])} of {value} is a thin base",
            (count, biggest, value),
        )
    ]


def parts(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[Fact]:
    """The shares of one row that add up to a whole, such as the causes of delay."""
    if len(rows) != 1:
        return []
    measures, _ = split_columns(columns, rows)
    shares = [
        (readable(columns[i]), rows[0][i])
        for i in measures
        if is_percent(columns[i]) and is_number(rows[0][i])
    ]
    if len(shares) < 3 or not 98 <= sum(value for _, value in shares) <= 102:
        return []
    ranked = sorted(shares, key=lambda part: part[1], reverse=True)
    both = _rounded(ranked[0][1] + ranked[1][1])
    return [
        Fact(f"largest part: {ranked[0][0]}, {ranked[0][1]}", (ranked[0][1],)),
        Fact(f"smallest part: {ranked[-1][0]}, {ranked[-1][1]}", (ranked[-1][1],)),
        Fact(f"the two largest parts together: {both}", (both,)),
    ]


def facts(columns: Sequence[str], rows: Sequence[Sequence[Any]], *, truncated: bool) -> list[Fact]:
    """Extremes, gaps, shares and changes, computed here so that no model has to."""
    if len(rows) < 2:
        return parts(columns, rows)
    measures, labels = split_columns(columns, rows)
    over_time = runs_over_time(columns, rows, labels)
    found: list[Fact] = []
    for index in measures[:MAX_MEASURES]:
        named = [
            (row_name(row, labels) or f"row {number}", row[index])
            for number, row in enumerate(rows, start=1)
            if is_number(row[index])
        ]
        if len(named) < 2:
            continue
        found += _order_facts(columns[index], named)
        if over_time:
            found += _series_facts(columns[index], named)
        found += _total_facts(columns[index], named, truncated, shares=not over_time)
    return found + _small_base(columns, rows, measures, labels)


def changes(
    asked: str,
    before_columns: Sequence[str],
    before_rows: Sequence[Sequence[Any]],
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
) -> list[Fact]:
    """How this result differs from the earlier one for the question ``asked``.

    One figure is compared with one figure of the same name. Several rows are compared by their
    labels, for the labels that both results have.
    """
    if len(rows) == 1 and len(before_rows) == 1:
        return _single_changes(asked, before_columns, before_rows[0], columns, rows[0])
    return _aligned_changes(asked, before_columns, before_rows, columns, rows)


def _single_changes(
    asked: str,
    before_columns: Sequence[str],
    before_row: Sequence[Any],
    columns: Sequence[str],
    row: Sequence[Any],
) -> list[Fact]:
    found = []
    for index in split_columns(columns, [row])[0][:MAX_MEASURES]:
        column = columns[index]
        if column not in before_columns:
            continue
        before, now = before_row[list(before_columns).index(column)], row[index]
        if not is_number(before) or not is_number(now):
            continue
        gap = _rounded(abs(now - before))
        direction = "higher than" if now > before else "lower than" if now < before else "from"
        unit = _unit(column)
        text = f"{readable(column)} here is {gap}{unit} {direction} the {before} found earlier"
        values: tuple[float, ...] = (gap, before)
        if before and not is_percent(column):
            relative = _rounded(100 * abs(now - before) / abs(before))
            text += f" ({relative}%)"
            values += (relative,)
        found.append(Fact(f"{text} for the question: {asked}", values))
    return found


def _aligned_changes(
    asked: str,
    before_columns: Sequence[str],
    before_rows: Sequence[Sequence[Any]],
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
) -> list[Fact]:
    measures, labels = split_columns(columns, rows)
    _, before_labels = split_columns(before_columns, before_rows)
    shared = [
        i
        for i in labels
        if columns[i] in before_columns and list(before_columns).index(columns[i]) in before_labels
    ]
    if not shared or not measures:
        return []
    earlier_index = [list(before_columns).index(columns[i]) for i in shared]
    earlier = {tuple(row[i] for i in earlier_index): row for row in before_rows}
    index = next((i for i in measures if columns[i] in before_columns), None)
    if index is None:
        return []
    before_index = list(before_columns).index(columns[index])
    found = []
    for row in rows:
        old = earlier.get(tuple(row[i] for i in shared))
        if old is None or not is_number(old[before_index]) or not is_number(row[index]):
            continue
        before, now = old[before_index], row[index]
        gap = _rounded(abs(now - before))
        direction = "up" if now > before else "down" if now < before else "unchanged"
        name = " · ".join(str(row[i]) for i in shared)
        unit = _unit(columns[index])
        found.append(
            Fact(
                f"{name}: {readable(columns[index])} is {now} here and was {before} for the "
                f"question: {asked} ({direction} {gap}{unit})"
                if gap
                else f"{name}: {readable(columns[index])} is {now}, as it was for the question: "
                f"{asked}",
                (now, before, gap) if gap else (now,),
            )
        )
        if len(found) >= MAX_ALIGNED:
            break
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


def shape(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    """What kind of result this is, so that its reply is worded to fit."""
    if not rows:
        return "no rows"
    measures, labels = split_columns(columns, rows)
    if len(rows) == 1:
        if parts(columns, rows):
            return "one row of shares that add up to a whole"
        return "a single figure" if len(measures) <= 1 else "one row of several figures"
    if runs_over_time(columns, rows, labels):
        return "a series over time"
    return "two rows to compare" if len(rows) == 2 else "a ranking or list of rows"


def _cells(columns: Sequence[str], row: Sequence[Any]) -> str:
    pieces = []
    for column, cell in zip(columns, row, strict=False):
        if is_number(cell):
            value = f"{cell:,}" if isinstance(cell, int) else f"{_rounded(float(cell)):,}"
            value += " percent" if is_percent(column) else ""
        else:
            value = "none" if cell is None else str(cell)
        pieces.append(f"{readable(column)}: {value}")
    return "; ".join(pieces)


def plain_statement(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    """A result said without a model: its cells with their columns, nothing added.

    Used when the written summary did not pass the checks. The cells are the only source, so it
    cannot hold a figure that is not in the result. A longer result gives its first and last row.
    Empty when there are no rows or more than four columns.
    """
    if not rows or not 0 < len(columns) <= 4:
        return ""
    if len(rows) == 1:
        return f"The result is {_cells(columns, rows[0])}."
    return (
        f"The result has {len(rows)} rows. It starts with {_cells(columns, rows[0])} "
        f"and ends with {_cells(columns, rows[-1])}."
    )
