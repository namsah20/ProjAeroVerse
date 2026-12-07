"""Show the figure behind a pick, and the ones that came next.

Asked "which airline had the most cancellations?", a query often returns the name alone: it orders
by the measure and keeps one row, so the reply cannot give the figure. When a query has that
shape, the chat runs it again with the measure selected and a few more rows kept. The picked row
must come first again, or the result stands as it was. Only the chat does this; the experiment
scores the query the model wrote.
"""

import dataclasses
from collections.abc import Mapping
from pathlib import Path

import sqlglot
from sqlglot import exp

from aeroverse.config import LimitsConfig
from aeroverse.errors import ValidationError
from aeroverse.layer.spec import Layer
from aeroverse.logging import get_logger
from aeroverse.pipeline.answer import Result, Status
from aeroverse.pipeline.executor import execute_query

log = get_logger(__name__)

RUNNERS_UP = 5  # rows kept when one was asked for
MOST_KEPT = 10  # a longer list is left as it is


def _key(sql: str) -> str:
    return exp.maybe_parse(sql, dialect="duckdb").sql(dialect="duckdb").lower()


def measure_names(layer: Layer | None) -> dict[str, str]:
    """The layer's metric names by their SQL, to name a measure the way the layer does."""
    if layer is None:
        return {}
    names = {}
    for metric in layer.metrics:
        try:
            names[_key(metric.expression)] = metric.name
        except sqlglot.errors.ParseError:
            continue
    return names


def widened_sql(sql: str, names: Mapping[str, str] | None = None) -> str | None:
    """``sql`` with its ordering measure selected and more rows kept, if it picks by a measure."""
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.ParseError:
        return None
    if not isinstance(tree, exp.Select):
        return None
    limit = tree.args.get("limit")
    order = tree.args.get("order")
    if limit is None or order is None or not isinstance(limit.expression, exp.Literal):
        return None
    try:
        kept = int(limit.expression.this)
    except ValueError:
        return None
    if not 1 <= kept <= MOST_KEPT:
        return None
    if any(projection.find(exp.AggFunc) for projection in tree.expressions):
        return None  # the figure is already there
    measures = [o.this for o in order.expressions if o.this.find(exp.AggFunc)]
    if not measures:
        return None
    taken = {p.alias_or_name for p in tree.expressions}
    for measure in measures:
        name = (names or {}).get(measure.sql(dialect="duckdb").lower())
        if name is None:
            name = "flights" if isinstance(measure, exp.Count) else "value"
        while name in taken:
            name += "_"
        taken.add(name)
        tree = tree.select(exp.alias_(measure.copy(), name), copy=False)
    tree.set("limit", exp.Limit(expression=exp.Literal.number(RUNNERS_UP if kept == 1 else kept)))
    return tree.sql(dialect="duckdb")


def widen(
    result: Result, *, names: Mapping[str, str], database: Path, limits: LimitsConfig
) -> Result | None:
    """The result with its figure and runners-up, or None when it has nothing to add."""
    if result.status is not Status.OK or not result.rows or not result.sql:
        return None
    sql = widened_sql(result.sql, names)
    if sql is None:
        return None
    try:
        found = execute_query(
            database,
            sql,
            timeout_seconds=limits.query_timeout_seconds,
            row_limit=limits.row_limit,
            memory_limit_mb=limits.memory_limit_mb,
            max_result_chars=limits.max_result_chars,
        )
    except ValidationError as exc:
        log.info("widen_failed", extra={"error": str(exc)[:200]})
        return None
    shown = len(result.columns)
    if not found.rows or tuple(found.rows[0][:shown]) != tuple(result.rows[0]):
        return None  # a tie or a different order: the picked row must stay first
    return dataclasses.replace(
        result, sql=sql, columns=found.columns, rows=found.rows, truncated=found.truncated
    )
