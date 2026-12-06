"""Review a drafted layer by hand, with every change logged.

``start_review`` makes a working copy of the draft and an empty log. A person edits the copy and
adds a log row for each fix. ``apply_review`` checks that the changes and the log agree, writes
the reviewed layer with ``source: reviewed`` on changed and added entries, and summarises the log.
"""

import csv
from collections import Counter
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

import pydantic
import yaml

from aeroverse.config import RunConfig
from aeroverse.errors import ValidationError
from aeroverse.layer.loader import build_layer, layer_files
from aeroverse.layer.spec import SECTIONS
from aeroverse.marts.schema import Schema, read_schema

REVIEWED_FILE = "layer.yaml"
# First line of every reviewed layer written here; no other layer is ever overwritten.
MARKER = "# Written by `aeroverse review-apply`."


class FixCategory(StrEnum):
    WRONG_DEFINITION = "wrong definition"
    MISSING_ENTRY = "missing entry"
    WRONG_JOIN = "wrong join"
    WRONG_DEFAULT = "wrong default"


class Fix(pydantic.BaseModel):
    """One row of the review log."""

    model_config = pydantic.ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    entry_id: str = pydantic.Field(min_length=1)
    what_was_wrong: str = pydantic.Field(min_length=1)
    fix: str = pydantic.Field(min_length=1)
    minutes_spent: float = pydantic.Field(ge=0)
    category: FixCategory

    @pydantic.field_validator("category", mode="before")
    @classmethod
    def _spelling(cls, value: object) -> object:
        return " ".join(str(value).replace("_", " ").lower().split())


LOG_COLUMNS = tuple(Fix.model_fields)


@dataclass(frozen=True)
class ReviewReport:
    layer: Path
    summary: Path
    changed: tuple[str, ...]
    added: tuple[str, ...]
    removed: tuple[str, ...]
    fixes: int
    minutes: float


def _places(config: RunConfig) -> tuple[Path, Path]:
    copy, record = config.paths.review_copy_dir, config.paths.review_log_file
    if copy is None or record is None:
        raise ValidationError("the run config sets no paths.review_copy_dir and review_log_file")
    return copy, record


def _with_source(document: Any) -> Any:
    """Give entries a person added the source field they need not write."""
    if not isinstance(document, dict):
        return document
    return {
        section: [{"source": "drafted", **i} if isinstance(i, dict) else i for i in items]
        if isinstance(items, list)
        else items
        for section, items in document.items()
    }


def _documents(directory: Path, schema: Schema) -> dict[Path, Any]:
    files = layer_files(directory)
    if not files:
        raise ValidationError(f"there is no layer in {directory}")
    try:
        documents = {
            file: _with_source(yaml.safe_load(file.read_text(encoding="utf-8"))) for file in files
        }
    except (OSError, yaml.YAMLError) as exc:
        raise ValidationError(f"cannot read the layer in {directory}: {exc}") from exc
    build_layer(documents, schema)  # names file, entry and field of anything invalid
    return documents


def _entries(documents: dict[Path, Any]) -> dict[str, tuple[str, dict]]:
    """name -> (section, entry as written)."""
    return {
        item["name"]: (section, item)
        for document in documents.values()
        for section, items in document.items()
        for item in items
    }


def _meaning(section: str, item: dict) -> tuple[str, dict]:
    """What an entry says, whatever its layout or recorded source."""
    return section, SECTIONS[section].model_validate(item).model_dump(exclude={"source"})


def start_review(config: RunConfig) -> tuple[Path, Path]:
    """Copy the draft for editing and create the log. Existing work is never replaced."""
    copy, record = _places(config)
    if layer_files(copy):
        raise ValidationError(f"{copy} already holds a working copy; edit that one")
    drafted = layer_files(config.paths.drafted_layer_dir)
    if not drafted:
        raise ValidationError(f"there is no draft in {config.paths.drafted_layer_dir}")
    copy.mkdir(parents=True, exist_ok=True)
    for file in drafted:
        lines = file.read_text(encoding="utf-8").splitlines(keepends=True)
        body = "".join(line for line in lines if not line.startswith("#"))
        header = (
            f"# Working copy for review. Edit it, record every fix in {record},\n"
            "# then run `aeroverse review-apply`. Leave the source fields as they are.\n"
        )
        (copy / file.name).write_text(header + body, encoding="utf-8")
    if not record.exists():
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(",".join(LOG_COLUMNS) + "\n", encoding="utf-8")
    return copy, record


def read_log(path: Path) -> tuple[Fix, ...]:
    try:
        with path.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            header = tuple(reader.fieldnames or ())
            rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise ValidationError(f"cannot read the review log {path}: {exc}") from exc
    if header != LOG_COLUMNS:
        raise ValidationError(f"{path} must have the columns {','.join(LOG_COLUMNS)}")
    fixes, problems = [], []
    for number, row in enumerate(rows, start=2):
        try:
            fixes.append(Fix.model_validate(row))
        except pydantic.ValidationError as exc:
            first = exc.errors()[0]
            problems.append(f"line {number}, {'.'.join(map(str, first['loc']))}: {first['msg']}")
    if problems:
        raise ValidationError(f"invalid review log {path}: {'; '.join(problems[:10])}")
    return tuple(fixes)


def _summarise(
    fixes: tuple[Fix, ...], changed: list[str], added: list[str], removed: list[str], kept: int
) -> str:
    counts = Counter(f.category for f in fixes)
    lines = [
        "# Review of the drafted layer",
        "",
        f"- Fixes logged: {len(fixes)}; minutes spent: {sum(f.minutes_spent for f in fixes):g}",
        f"- Entries changed: {len(changed)}; added: {len(added)}; removed: {len(removed)}; "
        f"unchanged: {kept}",
        "",
        "| Category | Fixes | Minutes |",
        "| --- | --- | --- |",
    ]
    for category in FixCategory:
        minutes = sum(f.minutes_spent for f in fixes if f.category is category)
        lines.append(f"| {category} | {counts[category]} | {minutes:g} |")
    lines += ["", "| Entry | Category | What was wrong | Fix | Minutes |", "|" + " --- |" * 5]
    for f in fixes:
        cells = (f.entry_id, f.category, f.what_was_wrong, f.fix, f"{f.minutes_spent:g}")
        lines.append("| " + " | ".join(str(c).replace("|", "\\|") for c in cells) + " |")
    return "\n".join(lines) + "\n"


def apply_review(config: RunConfig) -> ReviewReport:
    """Write the reviewed layer from the working copy, if its changes and the log agree."""
    copy, record = _places(config)
    schema = read_schema(config.paths.database)
    drafted = _entries(_documents(config.paths.drafted_layer_dir, schema))
    documents = _documents(copy, schema)
    edited = _entries(documents)
    fixes = read_log(record)

    added = sorted(set(edited) - set(drafted))
    removed = sorted(set(drafted) - set(edited))
    changed = sorted(
        name
        for name in set(edited) & set(drafted)
        if _meaning(*edited[name]) != _meaning(*drafted[name])
    )
    touched = {*added, *removed, *changed}
    logged = {f.entry_id for f in fixes}
    if not touched:
        raise ValidationError(f"nothing differs from the draft; edit the copy in {copy} first")
    problems = []
    if touched - logged:
        problems.append(f"changed but not logged: {', '.join(sorted(touched - logged))}")
    if logged - touched:
        problems.append(f"logged but not changed: {', '.join(sorted(logged - touched))}")
    if problems:
        raise ValidationError(f"the review log {record} does not match: {'; '.join(problems)}")

    target = config.paths.reviewed_layer_dir
    for file in layer_files(target):
        if not file.read_text(encoding="utf-8").startswith(MARKER):
            raise ValidationError(
                f"{file} was not written by review-apply and results may depend on it; "
                "set paths.reviewed_layer_dir to a new directory"
            )
    merged: dict[str, list[dict]] = {}
    for section in SECTIONS:
        items = [
            {**item, "source": "reviewed" if name in touched else "drafted"}
            for name, (where, item) in edited.items()
            if where == section
        ]
        if items:
            merged[section] = items
    target.mkdir(parents=True, exist_ok=True)
    for file in layer_files(target):
        file.unlink()
    reviewed = target / REVIEWED_FILE
    header = f"{MARKER}\n# From the working copy in {copy}; every change is listed in {record}.\n"
    body = yaml.safe_dump(merged, sort_keys=False, width=100, allow_unicode=True)
    reviewed.write_text(header + body, encoding="utf-8")
    summary = record.with_name(f"{record.stem}_summary.md")
    kept = len(set(edited) - touched)
    summary.write_text(_summarise(fixes, changed, added, removed, kept), encoding="utf-8")
    return ReviewReport(
        reviewed,
        summary,
        tuple(changed),
        tuple(added),
        tuple(removed),
        len(fixes),
        sum(f.minutes_spent for f in fixes),
    )
