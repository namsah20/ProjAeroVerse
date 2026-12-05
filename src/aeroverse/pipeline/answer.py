"""Answer one question: context, model, validator (with a retry), executor."""

from dataclasses import dataclass, replace
from enum import StrEnum

from aeroverse.config import LimitsConfig
from aeroverse.context.builders import Context, render_prompt
from aeroverse.errors import LLMError, ValidationError
from aeroverse.llm.client import LLMClient, LLMRequest, LLMResponse, generate_json
from aeroverse.marts.schema import Schema
from aeroverse.pipeline.executor import QueryResult, execute_query
from aeroverse.pipeline.validator import validate_sql


class Status(StrEnum):
    OK = "ok"
    BAD_SQL = "bad_sql"  # still invalid or failing after the retry
    MALFORMED = "malformed"  # no usable JSON after the repair
    INFRASTRUCTURE = "infrastructure"  # the model could not be reached: not a wrong answer


@dataclass(frozen=True)
class Answer:
    status: Status
    sql: str = ""
    reading: str = ""
    result: QueryResult | None = None
    error: str = ""
    attempts: int = 0  # how many queries the model proposed
    calls: tuple[LLMResponse, ...] = ()


def _parse_reply(value: dict) -> tuple[str, str]:
    sql = value.get("sql")
    if not isinstance(sql, str) or not sql.strip():
        raise ValueError('the object needs a non-empty string field "sql"')
    return sql.strip(), str(value.get("reading", ""))


def answer_question(
    question: str,
    context: Context,
    *,
    client: LLMClient,
    model: str,
    repeat: int,
    schema: Schema,
    database,
    limits: LimitsConfig,
) -> Answer:
    """Never raises for a wrong answer. Infrastructure failures raise LLMError."""
    prompt = render_prompt(context, question)
    request = LLMRequest(model=model, system=prompt.system, prompt=prompt.user, repeat=repeat)
    calls: list[LLMResponse] = []
    answer = Answer(Status.BAD_SQL)
    for attempt in range(1, limits.sql_retries + 2):
        try:
            (sql, reading), responses = generate_json(client, request, _parse_reply)
        except LLMError as exc:
            if exc.infrastructure or exc.fatal:
                raise
            calls += exc.responses
            return Answer(Status.MALFORMED, error=str(exc), attempts=attempt, calls=tuple(calls))
        calls += responses
        try:
            validate_sql(sql, schema, context.join_paths)
            result = execute_query(
                database,
                sql,
                timeout_seconds=limits.query_timeout_seconds,
                row_limit=limits.row_limit,
            )
        except ValidationError as exc:
            answer = Answer(Status.BAD_SQL, sql, reading, error=str(exc), attempts=attempt)
            request = replace(
                request,
                prompt=(
                    f"{prompt.user}\n\nYour previous query was rejected.\nQuery:\n{sql}\n"
                    f"Error: {str(exc)[:1500]}\nReply with a corrected JSON object."
                ),
            )
            continue
        return Answer(Status.OK, sql, reading, result, attempts=attempt, calls=tuple(calls))
    return replace(answer, calls=tuple(calls))
