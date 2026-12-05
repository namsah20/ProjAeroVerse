"""Pydantic specification of the semantic layer.

An entry's ``name`` is its id and its ``description`` is the one default reading.
``alternatives``, ``source`` and ``denominator`` document the layer for its reviewers; they
are never shown to the model.
"""

from typing import Literal

import pydantic


class _Strict(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid", frozen=True)


class Entry(_Strict):
    name: str = pydantic.Field(pattern=r"^[a-z][a-z0-9_]*$")
    description: str = pydantic.Field(min_length=1)
    synonyms: tuple[str, ...] = ()
    requires: tuple[str, ...] = ()  # entries that must accompany this one
    always: bool = False  # included whatever the question says
    alternatives: tuple[str, ...] = ()  # other valid readings that were not chosen
    source: Literal["curated", "drafted", "reviewed"]


class TableEntry(Entry):
    """How a business entity maps to a physical table."""

    table: str
    columns: dict[str, str] = pydantic.Field(default_factory=dict)  # column -> meaning


class Metric(Entry):
    expression: str = pydantic.Field(min_length=1)  # aggregate SQL over table.column
    null_handling: str = ""
    denominator: str = ""


class Dimension(Entry):
    expression: str = pydantic.Field(min_length=1)  # row-level SQL over table.column


class JoinPath(Entry):
    left: str = pydantic.Field(pattern=r"^\w+\.\w+$")
    right: str = pydantic.Field(pattern=r"^\w+\.\w+$")


class Rule(Entry):
    condition: str = ""  # optional SQL that applies the rule


SECTIONS: dict[str, type[Entry]] = {
    "tables": TableEntry,
    "metrics": Metric,
    "dimensions": Dimension,
    "joins": JoinPath,
    "rules": Rule,
}


class Layer(_Strict):
    tables: tuple[TableEntry, ...] = ()
    metrics: tuple[Metric, ...] = ()
    dimensions: tuple[Dimension, ...] = ()
    joins: tuple[JoinPath, ...] = ()
    rules: tuple[Rule, ...] = ()

    def entries(self) -> tuple[Entry, ...]:
        return (*self.tables, *self.metrics, *self.dimensions, *self.joins, *self.rules)

    def join_pairs(self) -> frozenset[frozenset[str]]:
        return frozenset(frozenset((join.left, join.right)) for join in self.joins)
