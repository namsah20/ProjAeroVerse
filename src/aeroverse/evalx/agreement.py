"""Why exact match and execution match disagree.

For every answer that returned the right rows, the generated query is compared with the
reference query twice over. First the two texts are brought closer step by step: formatting,
then names (output and table aliases), then the order of conditions and joins. Then the
clauses of the two queries are compared, to say where they still differ.

Both parts are descriptive. Nothing here changes a score.
"""

from collections.abc import Iterable

import pandas as pd
import sqlglot
from sqlglot import expressions as exp
from sqlglot.optimizer.qualify import qualify

from aeroverse.evalx.metrics import canonical_sql
from aeroverse.evalx.questions import Question
from aeroverse.marts.schema import Schema

# How far the two texts are brought together before they are compared. Each step adds to the
# one before it, so the shares can only grow.
STEPS = ("same_text", "same_but_names", "same_but_order")
# Where two queries that return the same rows can still differ. One pair may differ in several.
DIFFERENCES = (
    "other_tables",  # a different set of tables is read
    "other_select",  # an output is computed differently, such as count(x) for count(*)
    "other_filters",  # a condition is written differently, added or left out
    "other_grouping",
    "other_ordering",  # ORDER BY or LIMIT
    "other_shape",  # a different number of SELECTs: a CTE or subquery on one side only
    "calendar_join",  # one reads dim_date where the other applies date functions
    "count_form",  # one counts rows with count(*), the other counts a column
    "pattern_match",  # one matches a name with LIKE or ILIKE, the other does not
)
AIRPORT_KEYS = {"origin_airport_id": "origin_airport", "dest_airport_id": "dest_airport"}


def _parse(sql: str) -> exp.Expression | None:
    try:
        return sqlglot.parse_one(sql.strip().rstrip(";"), dialect="duckdb")
    except sqlglot.errors.SqlglotError:
        return None


def _airport_aliases(tree: exp.Expression) -> dict[str, str]:
    """Name each airport alias after the flight key it is joined on."""
    names = {}
    for equality in tree.find_all(exp.EQ):
        sides = (equality.this, equality.expression)
        if not all(isinstance(side, exp.Column) for side in sides):
            continue
        for one, other in (sides, sides[::-1]):
            role = AIRPORT_KEYS.get(other.name.lower())
            if role and one.name.lower() == "airport_id":
                names[one.table.lower()] = role
    return names


def _rename(tree: exp.Expression, schema: Schema) -> exp.Expression:
    """Resolve columns to their tables and give every table and output a standard name."""
    columns = {name: dict(table.columns) for name, table in schema.items()}
    try:
        tree = qualify(
            tree.copy(),
            schema=columns,
            dialect="duckdb",
            validate_qualify_columns=False,
            quote_identifiers=False,
            identify=False,
        )
    except sqlglot.errors.SqlglotError:
        return tree
    roles = _airport_aliases(tree)
    names: dict[str, str] = {}
    used: dict[str, int] = {}
    for table in tree.find_all(exp.Table):
        if table.name.lower() not in schema:
            continue
        alias = table.alias_or_name.lower()
        base = roles.get(alias, table.name.lower())
        used[base] = used.get(base, 0) + 1
        names[alias] = base if used[base] == 1 else f"{base}_{used[base]}"
        table.set("alias", exp.TableAlias(this=exp.to_identifier(names[alias])))
    for column in tree.find_all(exp.Column):
        if column.table.lower() in names:
            column.set("table", exp.to_identifier(names[column.table.lower()]))
    for select in tree.find_all(exp.Select):
        outputs = {
            item.alias.lower(): item.this
            for item in select.expressions
            if isinstance(item, exp.Alias)
        }
        order = select.args.get("order")
        for column in list(order.find_all(exp.Column)) if order else ():
            if not column.table and column.name.lower() in outputs:
                column.replace(outputs[column.name.lower()].copy())
        # Outputs of an inner SELECT are read by name outside it, so only the last one loses them.
        if select.parent is None:
            select.set(
                "expressions",
                [item.this if isinstance(item, exp.Alias) else item for item in select.expressions],
            )
    return tree


def _text(node: exp.Expression) -> str:
    return node.sql(dialect="duckdb", normalize=True, comments=False).lower()


def _conditions(node: exp.Expression | None) -> list[exp.Expression]:
    if node is None:
        return []
    if isinstance(node, exp.Paren):
        return _conditions(node.this)
    if isinstance(node, exp.And):
        return _conditions(node.this) + _conditions(node.expression)
    return [node]


def _equality_sorted(node: exp.Expression) -> exp.Expression:
    for equality in node.find_all(exp.EQ):
        left, right = equality.this, equality.expression
        columns = isinstance(left, exp.Column) and isinstance(right, exp.Column)
        if columns and _text(left) > _text(right):
            equality.set("this", right.copy())
            equality.set("expression", left.copy())
    return node


def _reorder(tree: exp.Expression) -> exp.Expression:
    """Put AND conditions, joins and the two sides of a column equality in a fixed order."""
    tree = _equality_sorted(tree.copy())
    for select in tree.find_all(exp.Select):
        where = select.args.get("where")
        if where:
            parts = sorted(_conditions(where.this), key=_text)
            where.set("this", exp.and_(*(part.copy() for part in parts), dialect="duckdb"))
        joins = select.args.get("joins")
        if joins:
            for join in joins:
                if join.args.get("kind") == "INNER":
                    join.set("kind", None)
            select.set("joins", sorted(joins, key=_text))
    return tree


def _clauses(tree: exp.Expression, schema: Schema) -> dict[str, object]:
    selects = list(tree.find_all(exp.Select))
    outer = tree if isinstance(tree, exp.Select) else selects[0]
    conditions = []
    for select in selects:
        where = select.args.get("where")
        conditions += [_text(part) for part in _conditions(where.this if where else None)]
    order = outer.args.get("order")
    limit = outer.args.get("limit")
    group = outer.args.get("group")
    tables = {t.name.lower() for t in tree.find_all(exp.Table) if t.name.lower() in schema}
    return {
        "other_tables": tables,
        "other_select": sorted(
            _text(item.this if isinstance(item, exp.Alias) else item) for item in outer.expressions
        ),
        "other_filters": sorted(conditions),
        "other_grouping": sorted(_text(item) for item in group.expressions) if group else [],
        "other_ordering": (_text(order) if order else "", _text(limit) if limit else ""),
        "other_shape": len(selects),
        "calendar_join": "dim_date" in tables,
        "count_form": any(isinstance(node.this, exp.Star) for node in tree.find_all(exp.Count)),
        "pattern_match": any(tree.find_all(exp.Like, exp.ILike)),
    }


def compare(reference: str, predicted: str, schema: Schema) -> dict[str, bool]:
    """Which steps make the two texts equal, and where their clauses differ."""
    same = canonical_sql(reference) == canonical_sql(predicted)
    result = {STEPS[0]: same} | dict.fromkeys(STEPS[1:], same) | dict.fromkeys(DIFFERENCES, False)
    wanted, got = _parse(reference), _parse(predicted)
    if same or wanted is None or got is None:
        return result
    wanted, got = _rename(wanted, schema), _rename(got, schema)
    result["same_but_names"] = _text(wanted) == _text(got)
    wanted, got = _reorder(wanted), _reorder(got)
    result["same_but_order"] = result["same_but_names"] or _text(wanted) == _text(got)
    if not result["same_but_order"]:
        first, second = _clauses(wanted, schema), _clauses(got, schema)
        result |= {name: first[name] != second[name] for name in DIFFERENCES}
    return result


def agreement_table(
    records: Iterable[dict],
    questions: Iterable[Question],
    schema: Schema,
    models: tuple[str, ...],
    setups: tuple[str, ...],
) -> pd.DataFrame:
    """One row per model and setup over the answers that returned the right rows.

    Every column but ``correct`` is a share of those answers.
    """
    references = {q.id: q.reference_sql for q in questions}
    seen: dict[tuple[str, str], dict[str, bool]] = {}
    found: dict[tuple[str, str], list[dict[str, bool]]] = {}
    for record in records:
        sql, reference = record.get("sql"), references.get(record["question_id"])
        if not record["execution_match"] or not isinstance(sql, str) or not sql or not reference:
            continue
        key = (record["question_id"], sql)
        if key not in seen:
            seen[key] = compare(reference, sql, schema)
        found.setdefault((record["model"], record["setup"]), []).append(seen[key])
    rows = []
    for model in models:
        for setup in setups:
            pairs = found.get((model, setup))
            if pairs:
                shares = {
                    name: sum(pair[name] for pair in pairs) / len(pairs)
                    for name in (*STEPS, *DIFFERENCES)
                }
                rows.append({"model": model, "setup": setup, "correct": len(pairs)} | shares)
    return pd.DataFrame(rows)
