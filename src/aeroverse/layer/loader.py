"""Load and validate layer YAML. Any problem names the file, the entry and the field."""

import hashlib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pydantic
import sqlglot
import yaml
from sqlglot import expressions as exp

from aeroverse.errors import LayerError
from aeroverse.layer.spec import (
    SECTIONS,
    Dimension,
    Entry,
    JoinPath,
    Layer,
    Metric,
    Rule,
    TableEntry,
)
from aeroverse.marts.schema import Schema


def _check_column(reference: str, schema: Schema, where: Mapping[str, Any]) -> None:
    table, _, column = reference.partition(".")
    if table not in schema:
        raise LayerError(f"unknown table {table!r}", **where)
    if column not in schema[table].column_names:
        raise LayerError(f"unknown column {reference!r}", **where)


def _check_sql(sql: str, schema: Schema, where: Mapping[str, Any]) -> None:
    """The SQL must parse, and every column in it must be written as table.column."""
    try:
        tree = sqlglot.parse_one(sql, dialect="duckdb")
    except sqlglot.errors.SqlglotError as exc:
        raise LayerError(f"SQL does not parse: {str(exc).splitlines()[0]}", **where) from exc
    for column in tree.find_all(exp.Column):
        if not column.table:
            raise LayerError(f"column {column.name!r} must be written as table.column", **where)
        _check_column(f"{column.table}.{column.name}", schema, where)


def _check_entry(entry: Entry, schema: Schema, file: Path) -> None:
    def where(field: str) -> dict[str, Any]:
        return {"file": file, "entry": entry.name, "field": field}

    match entry:
        case TableEntry():
            if entry.table not in schema:
                raise LayerError(f"unknown table {entry.table!r}", **where("table"))
            for column in entry.columns:
                _check_column(f"{entry.table}.{column}", schema, where("columns"))
        case Metric() | Dimension():
            _check_sql(entry.expression, schema, where("expression"))
        case JoinPath():
            _check_column(entry.left, schema, where("left"))
            _check_column(entry.right, schema, where("right"))
        case Rule() if entry.condition:
            _check_sql(entry.condition, schema, where("condition"))


def build_layer(documents: Mapping[Path, Any], schema: Schema) -> Layer:
    """Validate parsed documents (file path -> content) and merge them into one layer."""
    sections: dict[str, list[Entry]] = {name: [] for name in SECTIONS}
    origin: dict[str, Path] = {}
    for file, document in documents.items():
        if not isinstance(document, dict):
            raise LayerError("the file must hold a mapping of sections", file=file)
        for section, items in document.items():
            if section not in SECTIONS:
                raise LayerError(f"unknown section {section!r}", file=file, field=str(section))
            if not isinstance(items, list):
                raise LayerError("a section must be a list", file=file, field=section)
            for position, item in enumerate(items):
                label = item.get("name") if isinstance(item, dict) else None
                label = str(label or f"{section}[{position}]")
                try:
                    entry = SECTIONS[section].model_validate(item)
                except pydantic.ValidationError as exc:
                    first = exc.errors()[0]
                    field = ".".join(map(str, first["loc"])) or section
                    raise LayerError(first["msg"], file=file, entry=label, field=field) from exc
                if entry.name in origin:
                    raise LayerError(
                        f"name already used in {origin[entry.name]}",
                        file=file,
                        entry=entry.name,
                        field="name",
                    )
                _check_entry(entry, schema, file)
                origin[entry.name] = file
                sections[section].append(entry)
    layer = Layer(**{name: tuple(items) for name, items in sections.items()})
    for entry in layer.entries():
        for required in entry.requires:
            if required not in origin:
                raise LayerError(
                    f"requires unknown entry {required!r}",
                    file=origin[entry.name],
                    entry=entry.name,
                    field="requires",
                )
    if not layer.entries():
        raise LayerError("the layer has no entries", file=next(iter(documents), None))
    return layer


def layer_files(directory: Path) -> list[Path]:
    return sorted(directory.glob("*.yaml"))


def load_layer(directory: Path, schema: Schema) -> Layer:
    files = layer_files(directory)
    if not files:
        raise LayerError("no layer YAML files found", file=directory)
    documents = {}
    for file in files:
        try:
            documents[file] = yaml.safe_load(file.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise LayerError(f"cannot read YAML: {exc}", file=file) from exc
    return build_layer(documents, schema)


def layer_hash(directory: Path) -> str:
    digest = hashlib.sha256()
    for file in layer_files(directory):
        digest.update(file.name.encode() + b"\0" + file.read_bytes())
    return digest.hexdigest()
