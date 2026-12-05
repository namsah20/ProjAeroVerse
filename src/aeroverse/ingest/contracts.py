"""Run YAML data-quality contracts in DuckDB and quarantine bad rows.

A contract declares typed columns, row rules (SQL expressions that must be TRUE), reference
rules (codes that must appear in a trusted lookup table) and uniqueness rules. Rows breaking
an "error" rule are quarantined; "warn" rules only count.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Literal

import duckdb
import pydantic
import yaml

from aeroverse.errors import DataError


class ColumnType(StrEnum):
    TEXT = "text"
    DATE = "date"
    INTEGER = "integer"
    DOUBLE = "double"
    FLAG = "flag"


class Severity(StrEnum):
    ERROR = "error"
    WARN = "warn"


class _Strict(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid", frozen=True)


class ColumnSpec(_Strict):
    name: str = pydantic.Field(pattern=r"^[a-z][a-z0-9_]*$")
    source: str
    type: ColumnType
    required: bool = False


class RowRule(_Strict):
    name: str
    expr: str
    severity: Severity = Severity.ERROR


class ReferenceRule(_Strict):
    """A non-empty value of ``column`` must be a code of the lookup table ``lookup``."""

    name: str
    column: str
    lookup: str = pydantic.Field(pattern=r"^[a-z][a-z0-9_]*$")
    severity: Severity = Severity.ERROR


class UniqueRule(_Strict):
    name: str
    columns: tuple[str, ...] | None = None  # None means every declared column
    severity: Severity = Severity.ERROR


class Contract(_Strict):
    name: str
    encoding: Literal["utf-8", "latin-1"] = "utf-8"
    min_rows: int = pydantic.Field(ge=0)
    max_quarantine_fraction: float = pydantic.Field(ge=0, le=1)
    columns: tuple[ColumnSpec, ...] = pydantic.Field(min_length=1)
    row_rules: tuple[RowRule, ...] = ()
    reference_rules: tuple[ReferenceRule, ...] = ()
    unique_rules: tuple[UniqueRule, ...] = ()

    @property
    def lookups_needed(self) -> tuple[str, ...]:
        return tuple(sorted({rule.lookup for rule in self.reference_rules}))

    @pydantic.model_validator(mode="after")
    def _consistent(self) -> "Contract":
        columns = [column.name for column in self.columns]
        every = (*self.row_rules, *self.reference_rules, *self.unique_rules)
        rules = [rule.name for rule in every]
        for label, names in (("column", columns), ("rule", rules)):
            repeated = sorted({name for name in names if names.count(name) > 1})
            if repeated:
                raise ValueError(f"duplicate {label} names: {', '.join(repeated)}")
        for rule in self.reference_rules:
            if rule.column not in columns:
                raise ValueError(f"rule {rule.name} uses unknown columns: {rule.column}")
        for rule in self.unique_rules:
            unknown = sorted(set(rule.columns or ()) - set(columns))
            if unknown:
                raise ValueError(f"rule {rule.name} uses unknown columns: {', '.join(unknown)}")
        return self


@dataclass(frozen=True)
class ContractResult:
    rows_read: int
    rows_loaded: int
    rows_quarantined: int
    errors: dict[str, int]
    warnings: dict[str, int]


def load_contract(path: Path) -> Contract:
    try:
        return Contract.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError, pydantic.ValidationError) as exc:
        raise DataError(f"invalid data contract {path}: {exc}") from exc


def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def quote_literal(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _typed_expression(column: ColumnSpec) -> str:
    text = f"nullif(trim(r.{quote_ident(column.source)}), '')"
    number = f"try_cast({text} AS DOUBLE)"
    match column.type:
        case ColumnType.TEXT:
            return text
        case ColumnType.DATE:
            return f"try_cast({text} AS DATE)"
        case ColumnType.DOUBLE:
            return number
        case ColumnType.INTEGER:
            # "129.00" is an integer; "129.50" is a bad value, not something to round.
            return f"CASE WHEN {number} = trunc({number}) THEN try_cast({number} AS INTEGER) END"
        case ColumnType.FLAG:
            return f"CASE {number} WHEN 1 THEN true WHEN 0 THEN false END"


def _type_checks(column: ColumnSpec) -> list[str]:
    text = f"nullif(trim(r.{quote_ident(column.source)}), '')"
    typed = _typed_expression(column)
    checks = [
        f"CASE WHEN {text} IS NOT NULL AND ({typed}) IS NULL "
        f"THEN {quote_literal('cast:' + column.name)} END"
    ]
    if column.required:
        reason = quote_literal(f"required:{column.name}")
        checks.append(f"CASE WHEN {text} IS NULL THEN {reason} END")
    return checks


def _reasons(expressions: list[str]) -> str:
    """Join the non-NULL reason expressions into a ';'-separated string ('' when clean)."""
    return f"concat_ws(';', {', '.join(expressions)})" if expressions else "''"


def _rule_checks(rules: tuple[RowRule, ...], severity: Severity) -> list[str]:
    checks = []
    for rule in rules:
        if rule.severity is severity:
            reason = quote_literal(f"rule:{rule.name}")
            checks.append(f"CASE WHEN NOT coalesce(({rule.expr}), false) THEN {reason} END")
    return checks


def _as_row_rule(rule: ReferenceRule, references: Mapping[str, str]) -> RowRule:
    if rule.lookup not in references:
        raise DataError(f"rule {rule.name} needs the lookup {rule.lookup!r}, which was not loaded")
    column = quote_ident(rule.column)
    expr = (
        f"{column} IS NULL OR CAST({column} AS VARCHAR) IN "
        f"(SELECT code FROM {quote_ident(references[rule.lookup])})"
    )
    return RowRule(name=rule.name, expr=expr, severity=rule.severity)


def _count_reasons(con: duckdb.DuckDBPyConnection, column: str) -> dict[str, int]:
    rows = con.execute(
        f"SELECT reason, count(*) FROM (SELECT unnest(string_split({column}, ';')) AS reason "
        f"FROM staged WHERE {column} <> '') GROUP BY reason ORDER BY reason"
    ).fetchall()
    return dict(rows)


def apply_contract(
    con: duckdb.DuckDBPyConnection,
    contract: Contract,
    raw_table: str,
    constants: Mapping[str, int] | None = None,
    references: Mapping[str, str] | None = None,
) -> ContractResult:
    """Check ``raw_table`` (all text) and create the temporary table ``staged``.

    ``staged`` holds the typed columns, ``_row`` (the raw rowid) and ``_errors``,
    which is empty for rows that may be loaded. ``references`` maps a lookup name to a table
    with a ``code`` column.
    """
    present = {row[0].lower() for row in con.execute(f"DESCRIBE {raw_table}").fetchall()}
    missing = [c.source for c in contract.columns if c.source.lower() not in present]
    if missing:
        raise DataError(f"contract {contract.name}: source columns missing: {', '.join(missing)}")

    selected = [f"{_typed_expression(c)} AS {quote_ident(c.name)}" for c in contract.columns]
    selected += [f"{int(value)} AS {quote_ident(k)}" for k, value in (constants or {}).items()]
    type_checks = [check for c in contract.columns for check in _type_checks(c)]
    con.execute(
        f"CREATE OR REPLACE TEMP TABLE typed AS SELECT r.rowid AS _row, {', '.join(selected)}, "
        f"{_reasons(type_checks)} AS _type_errors FROM {raw_table} AS r"
    )

    row_rules = (
        *contract.row_rules,
        *(_as_row_rule(rule, references or {}) for rule in contract.reference_rules),
    )
    for rule in row_rules:
        try:
            con.execute(f"SELECT CAST(({rule.expr}) AS BOOLEAN) FROM typed LIMIT 0")
        except duckdb.Error as exc:
            raise DataError(f"contract {contract.name}, rule {rule.name}: {exc}") from exc

    errors = ["nullif(_type_errors, '')", *_rule_checks(row_rules, Severity.ERROR)]
    warnings = _rule_checks(row_rules, Severity.WARN)
    con.execute(
        f"CREATE OR REPLACE TEMP TABLE staged AS SELECT * EXCLUDE (_type_errors), "
        f"{_reasons(errors)} AS _errors, {_reasons(warnings)} AS _warnings FROM typed"
    )
    con.execute("DROP TABLE typed")

    warning_counts: dict[str, int] = {}
    for rule in contract.unique_rules:
        names = rule.columns or tuple(c.name for c in contract.columns)
        keys = ", ".join(quote_ident(name) for name in names)
        if rule.severity is Severity.ERROR:
            # Keep the first occurrence among otherwise clean rows; quarantine the rest.
            con.execute(
                f"UPDATE staged SET _errors = {quote_literal('unique:' + rule.name)} "
                f"WHERE _row IN (SELECT _row FROM (SELECT _row, row_number() OVER "
                f"(PARTITION BY {keys} ORDER BY _row) AS n FROM staged WHERE _errors = '') "
                f"WHERE n > 1)"
            )
        else:
            (count,) = con.execute(
                f"SELECT count(*) FROM (SELECT count(*) OVER (PARTITION BY {keys}) AS n "
                f"FROM staged WHERE _errors = '') WHERE n > 1"
            ).fetchone()
            if count:
                warning_counts[f"unique:{rule.name}"] = count

    read, quarantined = con.execute(
        "SELECT count(*), count(*) FILTER (WHERE _errors <> '') FROM staged"
    ).fetchone()
    return ContractResult(
        rows_read=read,
        rows_loaded=read - quarantined,
        rows_quarantined=quarantined,
        errors=_count_reasons(con, "_errors"),
        warnings={**_count_reasons(con, "_warnings"), **warning_counts},
    )


def enforce(contract: Contract, result: ContractResult, label: str, parse_rejects: int = 0) -> None:
    """Fail the whole load when a file is too small or too dirty to trust."""
    total = result.rows_read + parse_rejects
    bad = result.rows_quarantined + parse_rejects
    worst = sorted(result.errors.items(), key=lambda item: -item[1])[:5]
    detail = ", ".join(f"{name}={count}" for name, count in worst) or "none"
    if total and bad / total > contract.max_quarantine_fraction:
        raise DataError(
            f"{label}: {bad} of {total} rows are bad ({bad / total:.2%}), above the contract limit "
            f"of {contract.max_quarantine_fraction:.2%}; unparseable lines={parse_rejects}; "
            f"top reasons: {detail}"
        )
    if result.rows_loaded < contract.min_rows:
        raise DataError(
            f"{label}: only {result.rows_loaded} good rows, contract requires {contract.min_rows}; "
            f"top reasons: {detail}"
        )
