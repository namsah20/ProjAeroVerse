"""Pick the slice of a layer that a question needs. Deterministic: fuzzy word matching only."""

import re

from rapidfuzz import fuzz

from aeroverse.errors import LayerError
from aeroverse.layer.spec import Entry, JoinPath, Layer, TableEntry

STOPWORDS = frozenset({"a", "an", "and", "in", "is", "of", "on", "or", "the", "to", "by", "for"})
SQL_REFERENCE = re.compile(r"\b((?:fact|dim)_\w+)\.\w+")


def _words(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    # A crude singular form is enough to match "delays" with "delay".
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words]


def _phrase_matches(phrase: str, question: list[str], threshold: float) -> bool:
    """True when every meaningful word of the phrase has a close match in the question."""
    wanted = [w for w in _words(phrase) if w not in STOPWORDS] or _words(phrase)
    if not wanted:
        return False
    for word in wanted:
        if len(word) <= 3:
            found = word in question  # fuzzy matching is meaningless for very short words
        else:
            found = any(fuzz.ratio(word, other) >= threshold for other in question)
        if not found:
            return False
    return True


def _specificity(entry: Entry, question: list[str], threshold: float) -> int:
    """Words in the longest phrase of the entry that the question matches; 0 for no match."""
    phrases = (entry.name.replace("_", " "), *entry.synonyms)
    return max(
        (len(_words(p)) for p in phrases if _phrase_matches(p, question, threshold)), default=0
    )


def _tables_used(entry: Entry) -> set[str]:
    if isinstance(entry, TableEntry):
        return {entry.table}
    texts = [getattr(entry, name, "") for name in ("expression", "condition", "left", "right")]
    return {table for text in texts for table in SQL_REFERENCE.findall(text)}


def _closure(layer: Layer, names: set[str]) -> set[str]:
    """The entries, everything they require, and the join paths to the tables they use."""
    by_name = {entry.name: entry for entry in layer.entries()}
    chosen = set(names)
    pending = list(chosen)
    while pending:
        for required in by_name[pending.pop()].requires:
            if required not in chosen:
                chosen.add(required)
                pending.append(required)
    tables = {table for name in chosen for table in _tables_used(by_name[name])}
    for join in layer.joins:
        ends = {join.left.split(".")[0], join.right.split(".")[0]}
        if ends - {"fact_flight"} <= tables:
            chosen.add(join.name)
    return chosen


def retrieve(layer: Layer, question: str, *, threshold: float, max_entries: int) -> Layer:
    """Return the slice of the layer that the question needs, at most ``max_entries`` long.

    Standing entries are always included. If the matches do not all fit, they are added from
    the most specific match to the least, each with everything it requires or not at all.
    """
    words = _words(question)
    standing = {entry.name for entry in layer.entries() if entry.always}
    matches = [
        (score, position, entry.name)
        for position, entry in enumerate(layer.entries())
        if not isinstance(entry, JoinPath) and (score := _specificity(entry, words, threshold))
    ]
    chosen = _closure(layer, standing | {name for _, _, name in matches})
    if len(chosen) > max_entries:
        chosen = _closure(layer, standing)
        if len(chosen) > max_entries:
            raise LayerError(
                f"the standing entries alone are {len(chosen)}, more than the retrieval "
                f"limit of {max_entries}"
            )
        for _, _, name in sorted(matches, key=lambda m: (-m[0], m[1])):
            larger = _closure(layer, chosen | {name})
            if len(larger) <= max_entries:
                chosen = larger

    def keep(entries: tuple) -> tuple:
        return tuple(entry for entry in entries if entry.name in chosen)

    return Layer(
        tables=keep(layer.tables),
        metrics=keep(layer.metrics),
        dimensions=keep(layer.dimensions),
        joins=keep(layer.joins),
        rules=keep(layer.rules),
    )
