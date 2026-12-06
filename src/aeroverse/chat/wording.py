"""Fixed rules about how a reply reads: stock phrases, openings and repeated questions.

The same rules check a reply while it is written and count the habits of a whole conversation in
``trial``, so that what is measured is what is enforced.
"""

import re
from collections.abc import Iterable, Sequence

from rapidfuzz import fuzz

OPENING_WORDS = 3
SIMILAR = 85  # of 100: two sentences this alike count as the same
# Openers and fillers that make replies sound alike. Lower case; matched inside the text.
STOCK_PHRASES = (
    "based on the data",
    "according to the data",
    "the data shows",
    "the data indicates",
    "the data reveals",
    "it's worth noting",
    "it is worth noting",
    "worth noting",
    "interestingly",
    "it's important to note",
    "as an ai",
    "great question",
    "certainly",
)
# Background about airlines or airports that no result shows: a reply may not claim it.
BACKGROUND = re.compile(r"\b(?:hubs?|focus cit(?:y|ies)|headquarter\w*|home base|flagship)\b")
# A column name left in a sentence: words joined by underscores.
COLUMN_NAME = re.compile(r"\b[a-z]+(?:_[a-z0-9]+)+\b")


def normal(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def opening(text: str, words: int = OPENING_WORDS) -> str:
    return " ".join(re.findall(r"[a-z0-9']+", text.lower())[:words])


def stock_phrases(text: str) -> list[str]:
    lowered = text.lower()
    return [phrase for phrase in STOCK_PHRASES if phrase in lowered]


def background_claims(text: str) -> list[str]:
    """Words that bring in what the data does not hold, such as calling an airport a hub."""
    return sorted(set(BACKGROUND.findall(text.lower())))


def column_names(text: str) -> list[str]:
    return sorted(set(COLUMN_NAME.findall(text)))


def alike(first: str, second: str) -> bool:
    return fuzz.token_sort_ratio(normal(first), normal(second)) >= SIMILAR


def new_ones(items: Iterable[str], seen: Sequence[str]) -> list[str]:
    """The ``items`` that neither repeat something in ``seen`` nor each other, in order."""
    kept: list[str] = []
    for item in items:
        if not any(alike(item, other) for other in [*seen, *kept]):
            kept.append(item)
    return kept
