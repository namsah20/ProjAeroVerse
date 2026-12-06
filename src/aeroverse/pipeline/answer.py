"""Answer one question: context, model, validator (with a retry), executor."""

import json
import time
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import NamedTuple

from aeroverse.config import AnsweringConfig, LimitsConfig, RunConfig, Setup
from aeroverse.context.builders import Context, Resources, build, render_prompt
from aeroverse.context.resources import load_resources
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
    REFUSED = "refused"  # the model said the data cannot answer the question


# The reply asked for when refusal is allowed.
REPLY_SCHEMA = json.dumps(
    {
        "type": "object",
        "properties": {
            "sql": {"type": "string"},
            "reading_used": {"type": "string"},
            "refuse": {"type": "boolean"},
            "reason": {"type": "string"},
        },
        "required": ["sql", "reading_used", "refuse", "reason"],
    }
)


@dataclass(frozen=True)
class Answer:
    status: Status
    sql: str = ""
    reading: str = ""
    result: QueryResult | None = None
    error: str = ""
    attempts: int = 0  # how many queries the model proposed
    calls: tuple[LLMResponse, ...] = ()
    refusal: str = ""  # why the model refused
    model_seconds: float = 0.0  # getting replies; close to zero when they come from the cache
    check_seconds: float = 0.0  # validating and running the SQL


class Reply(NamedTuple):
    sql: str
    reading: str
    refusal: str = ""


def _sql_of(value: dict) -> str:
    sql = value.get("sql")
    if not isinstance(sql, str) or not sql.strip():
        raise ValueError('the object needs a non-empty string field "sql"')
    return sql.strip()


def _parse_reply(value: dict) -> Reply:
    return Reply(_sql_of(value), str(value.get("reading", "")))


def _parse_reply_with_refusal(value: dict) -> Reply:
    refuse = value.get("refuse")
    if not isinstance(refuse, bool):
        raise ValueError('the object needs a boolean field "refuse"')
    reading = str(value.get("reading_used", ""))
    if not refuse:
        return Reply(_sql_of(value), reading)
    reason = str(value.get("reason", "")).strip()
    if not reason:
        raise ValueError('a refusal needs a non-empty string field "reason"')
    return Reply("", reading, reason)


def first_request(
    question: str, context: Context, *, model: str, repeat: int, answering: AnsweringConfig
) -> LLMRequest:
    """The request that opens the answering of a question, before any retry."""
    prompt = render_prompt(context, question, answering.refusal)
    return LLMRequest(
        model=model,
        system=prompt.system,
        prompt=prompt.user,
        repeat=repeat,
        response_schema=REPLY_SCHEMA if answering.refusal else "",
    )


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
    answering: AnsweringConfig | None = None,
) -> Answer:
    """Never raises for a wrong answer. Infrastructure failures raise LLMError."""
    answering = answering or AnsweringConfig()
    opening = first_request(question, context, model=model, repeat=repeat, answering=answering)
    request = opening
    parse = _parse_reply_with_refusal if answering.refusal else _parse_reply
    calls: list[LLMResponse] = []
    spent = {"model": 0.0, "check": 0.0}
    answer = Answer(Status.BAD_SQL)

    def finished(result: Answer) -> Answer:
        return replace(
            result,
            calls=tuple(calls),
            model_seconds=spent["model"],
            check_seconds=spent["check"],
        )

    for attempt in range(1, limits.sql_retries + 2):
        started = time.perf_counter()
        try:
            reply, responses = generate_json(client, request, parse)
        except LLMError as exc:
            if exc.infrastructure or exc.fatal:
                raise
            spent["model"] += time.perf_counter() - started
            calls += exc.responses
            return finished(Answer(Status.MALFORMED, error=str(exc), attempts=attempt))
        replied = time.perf_counter()
        spent["model"] += replied - started
        calls += responses
        if reply.refusal:
            return finished(
                Answer(
                    Status.REFUSED, reading=reply.reading, refusal=reply.refusal, attempts=attempt
                )
            )
        try:
            validate_sql(
                reply.sql, schema, context.join_paths, check_columns=answering.check_columns
            )
            result = execute_query(
                database,
                reply.sql,
                timeout_seconds=limits.query_timeout_seconds,
                row_limit=limits.row_limit,
                memory_limit_mb=limits.memory_limit_mb,
                max_result_chars=limits.max_result_chars,
            )
        except ValidationError as exc:
            spent["check"] += time.perf_counter() - replied
            answer = Answer(
                Status.BAD_SQL, reply.sql, reply.reading, error=str(exc), attempts=attempt
            )
            request = replace(
                request,
                prompt=(
                    f"{opening.prompt}\n\nYour previous query was rejected."
                    f"\nQuery:\n{reply.sql}\n"
                    f"Error: {str(exc)[:1500]}\nReply with a corrected JSON object."
                ),
            )
            continue
        spent["check"] += time.perf_counter() - replied
        return finished(Answer(Status.OK, reply.sql, reply.reading, result, attempts=attempt))
    return finished(answer)


@dataclass(frozen=True)
class Result:
    """Everything about one answered question."""

    question: str
    setup: Setup
    model: str
    status: Status
    sql: str
    reading: str
    refusal: str
    error: str
    attempts: int
    columns: tuple[str, ...]
    rows: tuple[tuple, ...]
    truncated: bool
    context_tokens: int  # estimated
    used_ids: tuple[str, ...]  # layer entries in the context
    input_tokens: int
    output_tokens: int
    thought_tokens: int
    cost_usd: float
    cached: bool  # True when no reply had to be paid for now
    context_seconds: float
    model_seconds: float
    check_seconds: float
    total_seconds: float


def answer(
    question: str,
    setup: Setup,
    model: str,
    *,
    config: RunConfig,
    client: LLMClient,
    resources: Resources | None = None,
    repeat: int = 1,
) -> Result:
    """Answer ``question`` under ``setup``. A refusal is a result; an unreachable model raises."""
    resources = resources or load_resources(config, (setup,))
    started = time.perf_counter()
    context = build(question, setup, resources)
    built = time.perf_counter()
    outcome = answer_question(
        question,
        context,
        client=client,
        model=model,
        repeat=repeat,
        schema=resources.schema,
        database=config.paths.database,
        limits=config.limits,
        answering=config.answering,
    )
    finished = time.perf_counter()
    table = outcome.result
    calls = outcome.calls
    return Result(
        question=question,
        setup=setup,
        model=model,
        status=outcome.status,
        sql=outcome.sql,
        reading=outcome.reading,
        refusal=outcome.refusal,
        error=outcome.error,
        attempts=outcome.attempts,
        columns=table.columns if table else (),
        rows=table.rows if table else (),
        truncated=bool(table and table.truncated),
        context_tokens=context.token_count,
        used_ids=context.used_ids,
        input_tokens=sum(c.input_tokens for c in calls),
        output_tokens=sum(c.output_tokens for c in calls),
        thought_tokens=sum(c.thought_tokens for c in calls),
        cost_usd=sum(c.cost_usd for c in calls if not c.cached),
        cached=all(c.cached for c in calls),
        context_seconds=built - started,
        model_seconds=outcome.model_seconds,
        check_seconds=outcome.check_seconds,
        total_seconds=finished - started,
    )
