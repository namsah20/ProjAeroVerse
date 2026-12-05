"""Check generated SQL before it runs: one query, known tables and, with a layer, legal joins."""

import sqlglot
from sqlglot import expressions as exp
from sqlglot.optimizer.scope import Scope, traverse_scope

from aeroverse.errors import ValidationError
from aeroverse.marts.schema import Schema

JoinPaths = frozenset[frozenset[str]]


def _parse(sql: str) -> exp.Query:
    try:
        statements = [s for s in sqlglot.parse(sql, dialect="duckdb") if s is not None]
    except sqlglot.errors.SqlglotError as exc:
        raise ValidationError(f"SQL does not parse: {str(exc).splitlines()[0]}") from exc
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        raise ValidationError("the reply must be exactly one SELECT statement")
    return statements[0]


def _check_tables(query: exp.Query, schema: Schema) -> None:
    local = {cte.alias_or_name.lower() for cte in query.find_all(exp.CTE)}
    for table in query.find_all(exp.Table):
        name = table.name.lower()
        if name in local and not table.db:
            continue
        if name not in schema:
            shown = name or table.sql(dialect="duckdb")
            raise ValidationError(f"unknown table {shown!r}; available: {', '.join(schema)}")


def _base_tables(scope: Scope, schema: Schema) -> dict[str, str]:
    return {
        alias.lower(): source.name.lower()
        for alias, source in scope.sources.items()
        if isinstance(source, exp.Table) and source.name.lower() in schema
    }


def _resolve(column: exp.Column, tables: dict[str, str], schema: Schema) -> str | None:
    """Return "table.column" when the column certainly belongs to a base table."""
    name = column.name.lower()
    if column.table:
        table = tables.get(column.table.lower())
        return f"{table}.{name}" if table else None
    owners = {t for t in tables.values() if name in schema[t].column_names}
    return f"{owners.pop()}.{name}" if len(owners) == 1 else None


def _reject(left: str, right: str, paths: JoinPaths) -> None:
    legal = "; ".join(sorted(" = ".join(sorted(pair)) for pair in paths))
    raise ValidationError(f"{left} = {right} is not a legal join path. Legal paths: {legal}")


def _check_joins(query: exp.Query, schema: Schema, paths: JoinPaths) -> None:
    for scope in traverse_scope(query):
        select = scope.expression
        if not isinstance(select, exp.Select):
            continue
        tables = _base_tables(scope, schema)
        joins = select.args.get("joins") or []
        conditions = [join.args.get("on") for join in joins]
        where = select.args.get("where")
        conditions.append(where.this if where else None)
        for condition in filter(None, conditions):
            for equality in condition.find_all(exp.EQ):
                sides = (equality.this, equality.expression)
                if not all(isinstance(side, exp.Column) for side in sides):
                    continue
                left, right = (_resolve(side, tables, schema) for side in sides)
                if not left or not right or left.split(".")[0] == right.split(".")[0]:
                    continue
                if frozenset((left, right)) not in paths:
                    _reject(left, right, paths)
        for join in joins:
            joined = join.this.name.lower() if isinstance(join.this, exp.Table) else ""
            for identifier in join.args.get("using") or []:
                column = f"{joined}.{identifier.name.lower()}"
                others = {f"{t}.{identifier.name.lower()}" for t in tables.values() if t != joined}
                legal = any(frozenset((column, other)) in paths for other in others)
                if joined in schema and others and not legal:
                    _reject(column, sorted(others)[0], paths)


def validate_sql(sql: str, schema: Schema, join_paths: JoinPaths | None = None) -> None:
    """Raise ValidationError with a message the model can act on."""
    query = _parse(sql)
    _check_tables(query, schema)
    if join_paths is not None:
        _check_joins(query, schema, join_paths)
