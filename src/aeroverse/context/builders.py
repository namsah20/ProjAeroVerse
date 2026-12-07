"""Context builders, one per experiment setup. This is the only code that differs between runs."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from aeroverse.config import Setup
from aeroverse.errors import ValidationError
from aeroverse.evalx.questions import Question
from aeroverse.layer.retriever import retrieve
from aeroverse.layer.spec import Dimension, Entry, JoinPath, Layer, Metric, Rule, TableEntry
from aeroverse.marts.schema import Schema
from aeroverse.pipeline.coverage import listed

PROMPTS = Path(__file__).parent / "prompts"
CHARS_PER_TOKEN = 4  # rough; the exact input count of a call comes back with the reply


class Asking(Protocol):
    """All a builder reads from a question. Reference answers never enter a context."""

    question: str


@dataclass(frozen=True)
class Asked:
    """A question typed by hand, with no reference answer."""

    question: str


@dataclass(frozen=True)
class Resources:
    """Everything the builders may draw on, loaded once at startup."""

    schema: Schema
    notes: dict[str, dict[str, str]]
    layers: dict[Setup, Layer]  # the layer behind C, D-raw, D-reviewed and F
    examples: tuple[Question, ...]  # development questions used as few-shot examples
    retrieval_threshold: float
    retrieval_max_entries: int
    years: tuple[int, ...]  # the calendar years the data holds, for setup E's guidance


@dataclass(frozen=True)
class Context:
    setup: Setup
    text: str
    join_paths: frozenset[frozenset[str]] | None = None  # set when the validator checks joins
    entry_ids: tuple[str, ...] = ()  # layer entries that are in the text

    @property
    def token_count(self) -> int:
        """Estimated size of the context in tokens."""
        return -(-len(self.text) // CHARS_PER_TOKEN)

    @property
    def used_ids(self) -> tuple[str, ...]:
        return self.entry_ids


@dataclass(frozen=True)
class Prompt:
    system: str
    user: str


def system_prompt(refusal: bool = False) -> str:
    name = "system_refusal.txt" if refusal else "system.txt"
    return (PROMPTS / name).read_text(encoding="utf-8")


def render_prompt(context: Context, question: str, refusal: bool = False) -> Prompt:
    return Prompt(system_prompt(refusal), f"{context.text}\n\nQuestion: {question}")


def schema_block(schema: Schema) -> str:
    lines = ["DATABASE SCHEMA (DuckDB)"]
    for table in schema.values():
        columns = ", ".join(f"{name} {kind}" for name, kind in table.columns)
        lines.append(f"{table.name}({columns})")
    return "\n".join(lines)


def annotated_schema_block(schema: Schema, notes: dict[str, dict[str, str]]) -> str:
    lines = ["DATABASE SCHEMA (DuckDB) WITH COLUMN NOTES"]
    for table in schema.values():
        about = notes.get(table.name, {})
        lines.append(f"\nTable {table.name}: {about.get('', '')}")
        lines += [f"- {name} {kind}: {about.get(name, '')}" for name, kind in table.columns]
    return "\n".join(lines)


def _structured_entry(entry: Entry) -> list[str]:
    lines = [f"- name: {entry.name}"]
    if entry.synonyms:
        lines.append(f"  also called: {', '.join(entry.synonyms)}")
    lines.append(f"  definition: {entry.description}")
    match entry:
        case TableEntry():
            lines.append(f"  table: {entry.table}")
            lines += [f"    {entry.table}.{c}: {meaning}" for c, meaning in entry.columns.items()]
        case Metric():
            lines.append(f"  sql: {entry.expression}")
            if entry.null_handling:
                lines.append(f"  null handling: {entry.null_handling}")
        case Dimension():
            lines.append(f"  sql: {entry.expression}")
        case Rule() if entry.condition:
            lines.append(f"  sql condition: {entry.condition}")
        case JoinPath():
            lines.append(f"  on: {entry.left} = {entry.right}")
    return lines


def structured_layer(layer: Layer) -> str:
    sections = [
        ("business entities", layer.tables),
        ("metrics", layer.metrics),
        ("dimensions", layer.dimensions),
        ("join paths (join tables only in these ways)", layer.joins),
        ("business rules", layer.rules),
    ]
    lines = ["SEMANTIC LAYER (the agreed definitions; follow them exactly)"]
    for title, entries in sections:
        if entries:
            lines.append(f"\n{title}:")
            for entry in entries:
                lines += _structured_entry(entry)
    return "\n".join(lines)


def _sentence(text: str) -> str:
    return text if text.endswith(".") else f"{text}."


def _prose_entry(entry: Entry) -> str:
    title = entry.name.replace("_", " ").capitalize()
    also = f" (also called {', '.join(entry.synonyms)})" if entry.synonyms else ""
    parts = [f"{title}{also}: {_sentence(entry.description)}"]
    match entry:
        case TableEntry():
            parts.append(f"It is stored in the table {entry.table}.")
            parts += [
                f"{entry.table}.{c} is the {meaning}." for c, meaning in entry.columns.items()
            ]
        case Metric():
            parts.append(f"It is computed as {entry.expression}.")
            if entry.null_handling:
                parts.append(_sentence(entry.null_handling))
        case Dimension():
            parts.append(f"It is given by {entry.expression}.")
        case Rule() if entry.condition:
            parts.append(f"In SQL this is {entry.condition}.")
        case JoinPath():
            parts.append(f"The tables join where {entry.left} equals {entry.right}.")
    return " ".join(parts)


def prose_layer(layer: Layer) -> str:
    """The same information as the layer, as running text without structure."""
    text = " ".join(_prose_entry(entry) for entry in layer.entries())
    return f"BACKGROUND ON HOW THIS BUSINESS DEFINES THINGS\n{text}"


def _with_schema(resources: Resources, *blocks: str) -> str:
    return "\n\n".join([schema_block(resources.schema), *blocks])


def _layer_for(setup: Setup, resources: Resources) -> Layer:
    if setup not in resources.layers:
        raise ValidationError(f"setup {setup} needs a layer that was not loaded")
    return resources.layers[setup]


def bare_schema(question: Asking, resources: Resources) -> Context:
    return Context(Setup.A, _with_schema(resources))


def column_notes(question: Asking, resources: Resources) -> Context:
    return Context(Setup.B, annotated_schema_block(resources.schema, resources.notes))


def _layer_slice(setup: Setup) -> Callable[[Asking, Resources], Context]:
    def build(question: Asking, resources: Resources) -> Context:
        layer = _layer_for(setup, resources)
        chosen = retrieve(
            layer,
            question.question,
            threshold=resources.retrieval_threshold,
            max_entries=resources.retrieval_max_entries,
        )
        text = _with_schema(resources, structured_layer(chosen))
        ids = tuple(entry.name for entry in chosen.entries())
        return Context(setup, text, join_paths=layer.join_pairs() or None, entry_ids=ids)

    return build


def strong_prompt(question: Asking, resources: Resources) -> Context:
    # A question is never shown its own answer when the development set is being run.
    examples = [e for e in resources.examples if e.question != question.question]
    shown = "\n\n".join(f"Question: {e.question}\nSQL: {e.reference_sql}" for e in examples)
    guidance = (PROMPTS / "strong.md").read_text(encoding="utf-8").strip()
    guidance = guidance.replace("{years}", listed(resources.years))
    schema = annotated_schema_block(resources.schema, resources.notes)
    return Context(Setup.E, f"{guidance}\n\n{schema}\n\nWORKED EXAMPLES\n{shown}")


def prose_definitions(question: Asking, resources: Resources) -> Context:
    layer = _layer_for(Setup.F, resources)
    ids = tuple(entry.name for entry in layer.entries())
    return Context(Setup.F, _with_schema(resources, prose_layer(layer)), entry_ids=ids)


BUILDERS: dict[Setup, Callable[[Asking, Resources], Context]] = {
    Setup.A: bare_schema,
    Setup.B: column_notes,
    Setup.C: _layer_slice(Setup.C),
    Setup.D_RAW: _layer_slice(Setup.D_RAW),
    Setup.D_REVIEWED: _layer_slice(Setup.D_REVIEWED),
    Setup.E: strong_prompt,
    Setup.F: prose_definitions,
}


def build(question: str, setup: Setup, resources: Resources) -> Context:
    """The context of ``setup`` for a question given as text."""
    return BUILDERS[setup](Asked(question), resources)
