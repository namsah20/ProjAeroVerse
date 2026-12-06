"""A one-page load report: rows in, quarantined per rule, passed."""

from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any


def _total(records: Iterable[Mapping[str, Any]], field: str) -> int:
    return sum(record[field] for record in records)


def _by_rule(records: Iterable[Mapping[str, Any]], field: str) -> Counter:
    counts: Counter = Counter()
    for record in records:
        counts.update(record[field])
    return counts


def _rule_table(title: str, counts: Mapping[str, int]) -> list[str]:
    if not counts:
        return ["", f"## {title}", "", "None."]
    rows = [f"| {rule} | {count:,} |" for rule, count in sorted(counts.items())]
    return ["", f"## {title}", "", "| Rule | Rows |", "| --- | --- |", *rows]


def summarise(datasets: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Totals per group of datasets and per rule. ``datasets`` is the manifest's mapping."""
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for name, record in sorted(datasets.items()):
        parts = name.split("/")
        label = f"flights {parts[1].removeprefix('year=')}" if parts[0] == "flights" else name
        groups.setdefault(label, []).append(record)
    totals = []
    for label, records in [*groups.items(), ("all", list(datasets.values()))]:
        passed = _total(records, "rows_loaded")
        bad = _total(records, "rows_quarantined") + _total(records, "parse_rejects")
        totals.append(
            {
                "name": label,
                "files": len(records),
                "rows_in": passed + bad,
                "quarantined": bad,
                "passed": passed,
            }
        )
    errors = _by_rule(datasets.values(), "errors")
    rejects = _total(datasets.values(), "parse_rejects")
    if rejects:
        errors["unparseable line"] = rejects
    warnings = _by_rule(datasets.values(), "warnings")
    return {
        "groups": totals,
        "errors": dict(sorted(errors.items())),
        "warnings": dict(sorted(warnings.items())),
    }


def render_load_report(datasets: Mapping[str, Mapping[str, Any]]) -> str:
    """``datasets`` maps a dataset name to its record, as stored in the manifest."""
    summary = summarise(datasets)
    lines = [
        "# Load report",
        "",
        "A row breaking an error rule is quarantined; a row breaking a warning rule is kept. A "
        "row can break several rules, so the counts per rule can add to more than the rows.",
        "",
        "| Dataset | Files | Rows in | Quarantined | Passed |",
        "| --- | --- | --- | --- | --- |",
    ]
    for group in summary["groups"]:
        lines.append(
            f"| {group['name']} | {group['files']} | {group['rows_in']:,} "
            f"| {group['quarantined']:,} | {group['passed']:,} |"
        )
    lines += _rule_table("Quarantined rows per rule", summary["errors"])
    lines += _rule_table("Warnings per rule (rows kept)", summary["warnings"])
    return "\n".join(lines) + "\n"
