"""Pick the slice of a layer that a question needs. Deterministic: fuzzy word matching only."""

import re

from rapidfuzz import fuzz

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


def _matches(entry: Entry, question: list[str], threshold: float) -> bool:
    phrases = (entry.name.replace("_", " "), *entry.synonyms)
    return any(_phrase_matches(phrase, question, threshold) for phrase in phrases)


def _tables_used(entry: Entry) -> set[str]:
    if isinstance(entry, TableEntry):
        return {entry.table}
    texts = [getattr(entry, name, "") for name in ("expression", "condition", "left", "right")]
    return {table for text in texts for table in SQL_REFERENCE.findall(text)}


def retrieve(layer: Layer, question: str, *, threshold: float) -> Layer:
    """Return matched entries, what they require, and the join paths to their tables."""
    words = _words(question)
    by_name = {entry.name: entry for entry in layer.entries()}
    chosen = {
        entry.name
        for entry in layer.entries()
        if entry.always or (not isinstance(entry, JoinPath) and _matches(entry, words, threshold))
    }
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

    def keep(entries: tuple) -> tuple:
        return tuple(entry for entry in entries if entry.name in chosen)

    return Layer(
        tables=keep(layer.tables),
        metrics=keep(layer.metrics),
        dimensions=keep(layer.dimensions),
        joins=keep(layer.joins),
        rules=keep(layer.rules),
    )
