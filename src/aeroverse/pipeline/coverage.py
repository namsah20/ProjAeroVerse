"""Say when a question asks about time the data does not fully hold.

The loaded months come from the run config. A query over a period that is only partly loaded
runs without complaint and returns a plausible number, so the person asking has to be told.
Winter of year Y is December of Y-1 with January and February of Y, as the business rules
define it. The notes are shown beside an answer and are never sent to the model.
"""

import calendar
import re
from collections.abc import Iterable, Sequence

# A number in this range counts as a year, unless the words around it say it is a quantity.
YEAR = re.compile(
    r"(?<!than )(?<!least )(?<!most )(?<![\d.,$-])\b(19[89]\d|20\d\d)\b"
    r"(?![.,]\d)(?!\s*(?:minutes|miles))"
)
RANGE = re.compile(r"\b(?:from|between)\s+(\d{4})\s+(?:to|and|through|until)\s+(\d{4})\b")
SINCE = re.compile(r"\bsince\s+(\d{4})\b")
WINTER = re.compile(r"\bwinters?\b")


def listed(items: Sequence[object]) -> str:
    """Items as said aloud: \"a, b and c\"."""
    words = [str(item) for item in items]
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def _named(months: Iterable[tuple[int, int]]) -> str:
    return listed([f"{calendar.month_name[month]} {year}" for year, month in months])


def _winter(year: int) -> list[tuple[int, int]]:
    return [(year - 1, 12), (year, 1), (year, 2)]


def _winter_note(year: int, loaded: set[tuple[int, int]]) -> str | None:
    present = [m for m in _winter(year) if m in loaded]
    missing = [m for m in _winter(year) if m not in loaded]
    if not missing:
        return None
    if not present:
        return f"Winter {year} is not in the data."
    return (
        f"Winter {year} is only partly loaded: {_named(missing)} "
        f"{'is' if len(missing) == 1 else 'are'} not in the data, so the figures cover only "
        f"{_named(present)}."
    )


def coverage_notes(question: str, months: Iterable[tuple[int, int]]) -> tuple[str, ...]:
    """Notes on what the question asks for and the loaded ``(year, month)`` pairs lack."""
    loaded = set(months)
    if not loaded:
        return ()
    text = " ".join(question.lower().split())
    held = sorted({year for year, _ in loaded})
    named = sorted({int(year) for year in YEAR.findall(text)})
    winter = bool(WINTER.search(text))
    notes = []
    if winter:
        # A December belongs to the winter of the year after it.
        reached = {y for year in held for y in (year, year + 1)}
        asked = named or sorted(y for y in reached if any(m in loaded for m in _winter(y)))
        notes += [note for year in asked if (note := _winter_note(year, loaded))]
    # A winter that is not loaded at all has had its note; the year need not be repeated.
    absent = [year for year in named if year not in held and not winter]
    if absent:
        notes.append(
            f"The data holds no flights for {listed(absent)}; the loaded years are {listed(held)}."
        )
    spans = [(int(a), int(b)) for a, b in RANGE.findall(text)]
    spans += [(int(a), held[-1]) for a in SINCE.findall(text)]
    if any(year not in held for a, b in spans for year in range(a + 1, b)):
        notes.append(
            f"Only {listed(held)} are loaded; the other years in that range are not counted."
        )
    return tuple(notes)
