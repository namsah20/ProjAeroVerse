"""How well the retriever picked the layer's dimensions.

A dimension of a layer that stands for exactly one column is needed by a question when the
reference query reads that column anywhere but in a join condition. It was retrieved when its
id is among the entries sent to the model. This needs no hand labelling, but it covers only
dimensions: metrics and business rules are not scored.

Descriptive only. The retriever must not be tuned on what this shows for test questions.
"""

from collections.abc import Iterable, Mapping

import pandas as pd
import sqlglot
from sqlglot import expressions as exp
from sqlglot.optimizer.scope import traverse_scope

from aeroverse.evalx.questions import Question
from aeroverse.layer.spec import Layer
from aeroverse.marts.schema import Schema


def _column_of(expression: str) -> str | None:
    """``table.column`` when the expression is one column and nothing else."""
    try:
        tree = sqlglot.parse_one(expression, dialect="duckdb")
    except sqlglot.errors.SqlglotError:
        return None
    if isinstance(tree, exp.Column) and tree.table:
        return f"{tree.table}.{tree.name}".lower()
    return None


def dimension_columns(layer: Layer) -> dict[str, str]:
    """``{dimension id: table.column}`` for the dimensions that stand for one column."""
    found = {entry.name: _column_of(entry.expression) for entry in layer.dimensions}
    return {name: column for name, column in found.items() if column}


def columns_read(sql: str, schema: Schema) -> set[str]:
    """Every ``table.column`` the query reads outside its join conditions."""
    try:
        query = sqlglot.parse_one(sql.strip().rstrip(";"), dialect="duckdb")
        scopes = list(traverse_scope(query))
    except sqlglot.errors.SqlglotError:
        return set()
    read = set()
    for scope in scopes:
        tables = {
            alias.lower(): source.name.lower()
            for alias, source in scope.sources.items()
            if isinstance(source, exp.Table) and source.name.lower() in schema
        }
        for column in scope.columns:
            if column.find_ancestor(exp.Join):
                continue
            name = column.name.lower()
            if column.table:
                owner = tables.get(column.table.lower())
            else:
                owners = {t for t in tables.values() if name in schema[t].column_names}
                owner = owners.pop() if len(owners) == 1 else None
            if owner:
                read.add(f"{owner}.{name}")
    return read


def score(needed: set[str], retrieved: set[str]) -> dict[str, float | None]:
    """Recall is empty when nothing is needed, precision when nothing was retrieved."""
    hit = len(needed & retrieved)
    return {
        "recall": hit / len(needed) if needed else None,
        "precision": hit / len(retrieved) if retrieved else None,
        "complete": float(needed <= retrieved) if needed else None,
    }


def retrieval_table(
    records: Iterable[dict],
    questions: Iterable[Question],
    layers: Mapping[str, Layer],
    schema: Schema,
    models: tuple[str, ...],
) -> pd.DataFrame:
    """One row per model and retrieving setup; ``layers`` maps each such setup to its layer.

    Recall, precision and ``complete`` are means over questions. The two accuracies split the
    questions that need a dimension into those where all were retrieved and those where one
    was missed.
    """
    reads = {q.id: columns_read(q.reference_sql, schema) for q in questions if q.reference_sql}
    dimensions = {setup: dimension_columns(layer) for setup, layer in layers.items()}
    answers = []
    for record in records:
        setup, question = record["setup"], record["question_id"]
        entries = record.get("entry_ids")
        if setup not in layers or question not in reads or not isinstance(entries, (list, tuple)):
            continue
        defined = dimensions[setup]
        needed = {name for name, column in defined.items() if column in reads[question]}
        retrieved = set(entries) & set(defined)
        answers.append(
            {"model": record["model"], "setup": setup, "question_id": question}
            | score(needed, retrieved)
            | {"matched": float(record["execution_match"])}
        )
    if not answers:
        return pd.DataFrame()
    frame = pd.DataFrame(answers)
    per_question = frame.groupby(["model", "setup", "question_id"])[
        ["recall", "precision", "complete", "matched"]
    ].mean()
    rows = []
    for model in models:
        for setup in layers:
            if (model, setup) not in per_question.index.droplevel("question_id"):
                continue
            part = per_question.loc[model, setup]
            whole = part[part["complete"] == 1]
            missed = part[part["complete"] == 0]
            rows.append(
                {
                    "model": model,
                    "setup": setup,
                    "needing": int(part["recall"].notna().sum()),
                    "recall": part["recall"].mean(),
                    "precision": part["precision"].mean(),
                    "complete": part["complete"].mean(),
                    "questions_complete": len(whole),
                    "accuracy_complete": whole["matched"].mean(),
                    "questions_missed": len(missed),
                    "accuracy_missed": missed["matched"].mean(),
                }
            )
    return pd.DataFrame(rows)
