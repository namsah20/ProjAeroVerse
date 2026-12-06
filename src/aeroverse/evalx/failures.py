"""Label why each wrong answer is wrong, by rule where the queries show it.

The rules compare what the two queries select, not how they are written: temporal conditions
are run against the calendar and airline or airport conditions against their dimension, so
``year(flight_date) = 2025`` and ``dim_date.year = 2025`` are the same window.

- wrong time window: different dates are selected
- wrong join: the airport is reached through the other end of the flight (origin instead of
  destination, or both), or along a path the semantic layer does not allow
- wrong entity: a different set of airlines or airports is selected
- wrong denominator: a rate or average leaves out different cancelled or diverted flights

They are heuristics. An answer none of them explains is flagged for labelling by hand, and a
label set by hand always wins.
"""

import csv
import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import duckdb
import sqlglot
from sqlglot import expressions as exp
from sqlglot.optimizer.scope import traverse_scope

from aeroverse.config import RunConfig
from aeroverse.errors import DataError
from aeroverse.evalx.questions import Question
from aeroverse.layer.loader import load_layer
from aeroverse.marts.schema import Schema, read_schema
from aeroverse.pipeline.answer import Status
from aeroverse.pipeline.validator import JoinPaths


class Label(StrEnum):
    INVALID_SQL = "invalid_sql"
    UNNECESSARY_REFUSAL = "unnecessary_refusal"
    MISSED_REFUSAL = "missed_refusal"
    WRONG_TIME_WINDOW = "wrong_time_window"
    WRONG_JOIN = "wrong_join"
    WRONG_ENTITY = "wrong_entity"
    WRONG_DENOMINATOR = "wrong_denominator"
    MANUAL = "needs_manual_label"


# When several rules fire, the first of these is the label; all of them are listed.
PRECEDENCE = (
    Label.WRONG_TIME_WINDOW,
    Label.WRONG_JOIN,
    Label.WRONG_ENTITY,
    Label.WRONG_DENOMINATOR,
)
KEYS = {"time": "flight_date", "carrier": "carrier_key"}
DIMENSIONS = {"time": "dim_date", "carrier": "dim_carrier"}
AIRPORT_ROLES = {"origin_airport_id": "origin", "dest_airport_id": "destination"}
# Columns that are always NULL for cancelled and diverted flights, so that averaging or
# counting them leaves those out. Departure delay is not one: some cancelled flights have one.
NULL_FOR = {
    "arr_delay": {"cancelled", "diverted"},
    "arr_del15": {"cancelled", "diverted"},
}


@dataclass(frozen=True)
class Selection:
    """What a query restricts itself to. None means a dimension is not restricted."""

    time: frozenset | None
    carrier: frozenset | None
    origin: frozenset | None
    destination: frozenset | None
    airport_roles: frozenset[str]  # which fact keys the airport dimension is joined through
    illegal_join: bool
    population: frozenset[str] | None  # flights left out of a rate or average; None for neither
    unread: frozenset[str] = frozenset()  # dimensions with a condition that could not be read


def _conjuncts(node: exp.Expression | None) -> list[exp.Expression]:
    if node is None:
        return []
    if isinstance(node, exp.Paren):
        return _conjuncts(node.this)
    if isinstance(node, exp.And):
        return _conjuncts(node.this) + _conjuncts(node.expression)
    return [node]


def _keeps_out(condition: exp.Expression) -> bool:
    """Whether a condition on a flag keeps flagged flights out (NOT x, x = false, x = 0)."""
    if isinstance(condition, exp.Not):
        return not isinstance(condition.this, exp.Is)
    if isinstance(condition, exp.Column):
        return False
    other = condition.args.get("expression")
    if isinstance(other, exp.Boolean):
        false = other.this is False
    elif isinstance(other, exp.Literal):
        false = other.this == "0"
    else:
        return False
    if isinstance(condition, (exp.EQ, exp.Is)):
        return false
    return isinstance(condition, exp.NEQ) and not false


def _requires_value(condition: exp.Expression) -> bool:
    """Whether a condition is ``x IS NOT NULL``."""
    return (
        isinstance(condition, exp.Not)
        and isinstance(condition.this, exp.Is)
        and isinstance(condition.this.expression, exp.Null)
    )


def _inside_subquery(node: exp.Expression, condition: exp.Expression) -> bool:
    while node is not condition and node.parent is not None:
        node = node.parent
        if isinstance(node, exp.Query) and node is not condition:
            return True
    return False


def _both(first: dict, second: dict) -> dict:
    """Restrictions that hold together."""
    merged = dict(first)
    for role, rows in second.items():
        merged[role] = merged[role] & rows if role in merged else rows
    return merged


def _used(select: exp.Select, aliases: dict[str, str]) -> set[str]:
    """The airport roles whose columns a query reads anywhere but in a join condition."""
    return {
        aliases[column.table.lower()]
        for column in select.find_all(exp.Column)
        if column.table.lower() in aliases and not column.find_ancestor(exp.Join)
    }


class Analyser:
    """Reads selections out of queries, using the dimensions of one database."""

    def __init__(self, database: Path, schema: Schema, join_paths: JoinPaths) -> None:
        if not database.exists():
            raise DataError(f"database {database} does not exist; run the marts step first")
        self.schema = schema
        self.join_paths = join_paths
        self._con = duckdb.connect(str(database), read_only=True)
        self._cache: dict[tuple[str, str], frozenset | None] = {}

    def close(self) -> None:
        self._con.close()

    def _keys(self, role: str) -> tuple[str, str]:
        return DIMENSIONS.get(role, "dim_airport"), KEYS.get(role, "airport_id")

    def _rows(self, role: str, condition: exp.Expression) -> frozenset | None:
        """The keys of a dimension that satisfy ``condition``; None if it cannot be run."""
        bare = condition.copy()
        for column in list(bare.find_all(exp.Column)):
            if _inside_subquery(column, bare):
                continue
            column.set("table", None)
            if role in AIRPORT_ROLES.values() and column.name.lower() in AIRPORT_ROLES:
                column.set("this", exp.to_identifier("airport_id"))
        table, key = self._keys(role)
        return self._query(f"SELECT {key} FROM {table} WHERE {bare.sql(dialect='duckdb')}")

    def _query(self, sql: str) -> frozenset | None:
        if sql not in self._cache:
            try:
                self._cache[sql] = frozenset(row[0] for row in self._con.execute(sql).fetchall())
            except duckdb.Error:
                self._cache[sql] = None
        return self._cache[sql]

    def _all(self, role: str) -> frozenset:
        table, key = self._keys(role)
        return self._query(f"SELECT {key} FROM {table}") or frozenset()

    def _column(self, column: exp.Column, tables: dict[str, str]) -> tuple[str, str, str] | None:
        """(alias, table, column) when the column certainly belongs to a mart table."""
        name = column.name.lower()
        if column.table:
            alias = column.table.lower()
            return (alias, tables[alias], name) if alias in tables else None
        owners = [(a, t) for a, t in tables.items() if name in self.schema[t].column_names]
        if len({t for _, t in owners}) != 1:
            return None
        return (*owners[0], name)

    def _column_role(
        self, column: exp.Column, tables: dict[str, str], airports: dict[str, str]
    ) -> str | None:
        found = self._column(column, tables)
        if found is None:
            return None
        alias, table, name = found
        if table == "dim_date" or (table == "fact_flight" and name == "flight_date"):
            return "time"
        if table == "dim_carrier" or (table == "fact_flight" and name == "carrier_key"):
            return "carrier"
        if table == "fact_flight":
            return AIRPORT_ROLES.get(name)
        return airports.get(alias) if table == "dim_airport" else None

    def _restriction(
        self, condition: exp.Expression, tables: dict[str, str], airports: dict[str, str]
    ) -> tuple[dict[str, frozenset], set[str]]:
        """The keys a condition keeps in each dimension, and the dimensions it hides."""
        if isinstance(condition, exp.Paren):
            return self._restriction(condition.this, tables, airports)
        roles = [
            self._column_role(column, tables, airports)
            for column in condition.find_all(exp.Column)
            if not _inside_subquery(column, condition)
        ]
        if roles and None not in roles and len(set(roles)) == 1:
            rows = self._rows(roles[0], condition)
            return ({roles[0]: rows}, set()) if rows is not None else ({}, {roles[0]})
        if isinstance(condition, (exp.And, exp.Or)):
            left, hidden = self._restriction(condition.this, tables, airports)
            right, more = self._restriction(condition.expression, tables, airports)
            hidden |= more
            if isinstance(condition, exp.And):
                return _both(left, right), hidden
            # Either branch may hold, so only a dimension both restrict stays restricted.
            hidden |= set(left) ^ set(right)
            return {role: left[role] | right[role] for role in set(left) & set(right)}, hidden
        return {}, {role for role in roles if role}

    def _joins(self, select: exp.Select, tables: dict[str, str]) -> tuple[dict[str, str], bool]:
        """Airport aliases by the fact key they join through, and whether a join is illegal."""
        airports, illegal = {}, False
        conditions = [join.args.get("on") for join in select.args.get("joins") or []]
        where = select.args.get("where")
        conditions.append(where.this if where else None)
        for condition in filter(None, conditions):
            for equality in condition.find_all(exp.EQ):
                sides = (equality.this, equality.expression)
                if not all(isinstance(side, exp.Column) for side in sides):
                    continue
                left, right = (self._column(side, tables) for side in sides)
                if not left or not right or left[1] == right[1]:
                    continue
                pair = frozenset((f"{left[1]}.{left[2]}", f"{right[1]}.{right[2]}"))
                illegal = illegal or (bool(self.join_paths) and pair not in self.join_paths)
                for one, other in ((left, right), (right, left)):
                    if one[1] == "dim_airport" and other[2] in AIRPORT_ROLES:
                        airports[one[0]] = AIRPORT_ROLES[other[2]]
        return airports, illegal

    def _population(
        self, query: exp.Expression, wheres: Iterable[exp.Expression]
    ) -> frozenset[str] | None:
        """Which of cancelled and diverted flights a rate or an average leaves out."""
        divisions = list(query.find_all(exp.Div))
        averages = list(query.find_all(exp.Avg))
        if divisions:
            parts = [divisions[0].expression]
        elif averages:
            parts = [
                averages[0].parent if isinstance(averages[0].parent, exp.Filter) else averages[0]
            ]
        else:
            return None
        excluded: set[str] = set()
        conditions = list(wheres)
        for part in parts:
            for node in part.find_all(exp.Filter):
                conditions += _conjuncts(node.expression.this)
            if isinstance(part, exp.Filter):
                conditions += _conjuncts(part.expression.this)
            counted = part.this if isinstance(part, exp.Filter) else part
            for aggregate in (counted, *counted.find_all(exp.Count, exp.Avg)):
                if isinstance(aggregate, (exp.Count, exp.Avg)):
                    for column in aggregate.this.find_all(exp.Column) if aggregate.this else ():
                        if not aggregate.this.find(exp.Case):
                            excluded |= NULL_FOR.get(column.name.lower(), set())
        for condition in conditions:
            keeps_out, requires_value = _keeps_out(condition), _requires_value(condition)
            for column in condition.find_all(exp.Column):
                name = column.name.lower()
                if name in ("cancelled", "diverted") and keeps_out:
                    excluded.add(name)
                elif name in NULL_FOR and requires_value:
                    excluded |= NULL_FOR[name]
        return frozenset(excluded)

    def selection(self, sql: str) -> Selection | None:
        try:
            query = sqlglot.parse_one(sql.strip().rstrip(";"), dialect="duckdb")
            scopes = list(traverse_scope(query))
        except sqlglot.errors.SqlglotError:
            return None
        found: dict[str, frozenset] = {}
        unread: set[str] = set()
        roles_joined: set[str] = set()
        illegal = False
        wheres: list[exp.Expression] = []
        for scope in scopes:
            select = scope.expression
            if not isinstance(select, exp.Select):
                continue
            if scope.is_subquery and select.find_ancestor(exp.Where, exp.Join):
                continue  # read as part of the condition that uses it
            tables = {
                alias.lower(): source.name.lower()
                for alias, source in scope.sources.items()
                if isinstance(source, exp.Table) and source.name.lower() in self.schema
            }
            airports, bad = self._joins(select, tables)
            illegal = illegal or bad
            roles_joined |= _used(select, airports)
            where = select.args.get("where")
            base = _conjuncts(where.this if where else None)
            wheres += base
            inner = [
                node.expression.this
                for node in select.find_all(exp.Filter)
                if node.find_ancestor(exp.Select) is select
            ]
            inner += [
                branch.this
                for case in select.find_all(exp.Case)
                if case.find_ancestor(exp.Select) is select
                for branch in case.args.get("ifs") or []
            ]
            narrowed: dict[str, frozenset] = {}
            for condition in base:
                kept, hidden = self._restriction(condition, tables, airports)
                narrowed = _both(narrowed, kept)
                unread |= hidden
            # Conditions inside aggregates are alternatives: together they widen, not narrow.
            alternatives: dict[str, frozenset] = {}
            for condition in inner:
                kept, hidden = self._restriction(condition, tables, airports)
                unread |= hidden
                for role, rows in kept.items():
                    alternatives[role] = alternatives.get(role, frozenset()) | rows
            for role, rows in _both(narrowed, alternatives).items():
                found[role] = found.get(role, frozenset()) | rows
        sets = {role: rows for role, rows in found.items() if not rows >= self._all(role)}
        return Selection(
            time=sets.get("time"),
            carrier=sets.get("carrier"),
            origin=sets.get("origin"),
            destination=sets.get("destination"),
            airport_roles=frozenset(roles_joined),
            illegal_join=illegal,
            population=self._population(query, wheres),
            unread=frozenset(unread),
        )

    def _dates(self, selected: frozenset | None) -> frozenset:
        return self._all("time") if selected is None else selected

    def _carriers(self, selected: frozenset | None, dates: frozenset) -> frozenset | None:
        """Only airlines that flew within the window can make a difference."""
        if selected is None or not dates:
            return selected
        flew = self._query(
            "SELECT carrier_key FROM dim_carrier WHERE first_flight_date <= "
            f"DATE '{max(dates)}' AND last_flight_date >= DATE '{min(dates)}'"
        )
        return selected & (flew or frozenset())

    def signals(self, reference: str, predicted: str) -> tuple[Label, ...]:
        """Every rule that explains how ``predicted`` selects something else."""
        wanted, got = self.selection(reference), self.selection(predicted)
        if wanted is None or got is None:
            return ()
        unread = wanted.unread | got.unread
        fired = []
        window = self._dates(wanted.time)
        if "time" not in unread and window != self._dates(got.time):
            fired.append(Label.WRONG_TIME_WINDOW)
        swapped = bool(wanted.airport_roles and got.airport_roles) and (
            wanted.airport_roles != got.airport_roles
        )
        crossed = (
            wanted.origin is not None and wanted.origin == got.destination != got.origin
        ) or (
            wanted.destination is not None and wanted.destination == got.origin != got.destination
        )
        if got.illegal_join or swapped or crossed:
            fired.append(Label.WRONG_JOIN)
        airlines = "carrier" not in unread and (
            self._carriers(wanted.carrier, window) != self._carriers(got.carrier, window)
        )
        places = any(
            getattr(wanted, role) != getattr(got, role)
            for role in AIRPORT_ROLES.values()
            if role not in unread
        )
        if airlines or (places and not (swapped or crossed)):
            fired.append(Label.WRONG_ENTITY)
        rates = wanted.population is not None and got.population is not None
        if rates and wanted.population != got.population:
            fired.append(Label.WRONG_DENOMINATOR)
        return tuple(label for label in PRECEDENCE if label in fired)


def sql_digest(sql: str) -> str:
    return hashlib.sha256(sql.encode()).hexdigest()[:12]


def load_manual_labels(path: Path | None) -> dict[tuple[str, str], str]:
    """Labels set by hand, keyed by question and the digest of the query it labels."""
    if path is None:
        return {}
    needed = ("question_id", "sql_sha", "manual_label")
    try:
        with path.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            missing = set(needed) - set(reader.fieldnames or ())
            rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise DataError(f"cannot read the manual labels in {path}: {exc}") from exc
    if missing:
        raise DataError(f"{path} lacks the columns {', '.join(sorted(missing))}")
    return {
        (row["question_id"], row["sql_sha"]): row["manual_label"].strip()
        for row in rows
        if (row["manual_label"] or "").strip()
    }


FIELDS = (
    "model",
    "setup",
    "question_id",
    "category",
    "repeat",
    "rule_label",
    "manual_label",
    "label",
    "signals",
    "sql_sha",
    "sql",
)


def label_run(
    config: RunConfig, records: Iterable[dict], questions: Iterable[Question]
) -> list[dict] | None:
    """Label one run's wrong answers; None when there is no database to read dimensions from."""
    database = config.paths.database
    if not database.exists():
        return None
    schema = read_schema(database)
    join_paths = load_layer(config.paths.curated_layer_dir, schema).join_pairs()
    manual = load_manual_labels(config.paths.manual_labels_file)
    analyser = Analyser(database, schema, join_paths)
    try:
        return label_failures(records, {q.id: q for q in questions}, analyser, manual)
    finally:
        analyser.close()


def label_failures(
    records: Iterable[dict],
    questions: dict[str, Question],
    analyser: Analyser,
    manual: dict[tuple[str, str], str] | None = None,
) -> list[dict]:
    """One row for every wrong answer among ``records``."""
    manual = manual or {}
    rows = []
    for record in records:
        if record["status"] == Status.INFRASTRUCTURE.value or record["execution_match"]:
            continue
        question = questions[record["question_id"]]
        status = record["status"]
        signals: tuple[Label, ...] = ()
        sql = record.get("sql")
        sql = sql if isinstance(sql, str) else ""
        if status == Status.REFUSED.value:
            label = Label.UNNECESSARY_REFUSAL
        elif question.should_refuse:
            label = Label.MISSED_REFUSAL
        elif status in (Status.BAD_SQL.value, Status.MALFORMED.value):
            label = Label.INVALID_SQL
        else:
            signals = analyser.signals(question.reference_sql, sql)
            label = signals[0] if signals else Label.MANUAL
        row = {
            "model": record["model"],
            "setup": record["setup"],
            "question_id": record["question_id"],
            "category": record["category"],
            "repeat": record["repeat"],
            "rule_label": label.value,
            "signals": " ".join(s.value for s in signals),
            "sql_sha": sql_digest(sql),
            "sql": " ".join(sql.split()),
        }
        by_hand = manual.get((row["question_id"], row["sql_sha"]))
        row["manual_label"] = by_hand or ""
        row["label"] = by_hand or label.value
        rows.append(row)
    return sorted(rows, key=lambda r: (r["model"], r["setup"], r["question_id"], r["repeat"]))
