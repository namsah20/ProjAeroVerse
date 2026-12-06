"""Measure how long one answer takes, with fresh model calls.

The experiment replays cached replies, so it cannot time the model. This times a small grid of
development questions once each, one call at a time. Replies are neither replayed nor cached;
their cost goes to the same spend ledger, under the same budget cap. Timings depend on the
machine, the network and the day, so they are a dated record, not a reproducible result.
"""

import json
import platform
import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from aeroverse.config import LLMConfig, RunConfig
from aeroverse.context.builders import BUILDERS, render_prompt
from aeroverse.context.resources import load_resources
from aeroverse.errors import LLMError, ValidationError
from aeroverse.evalx.questions import Question, load_questions
from aeroverse.evalx.runner import git_state
from aeroverse.llm.cache import LedgerOnlyCache, cache_key
from aeroverse.llm.client import LLMClient, LLMRequest, RawReply, Transport, probe
from aeroverse.logging import get_logger
from aeroverse.pipeline.answer import answer_question
from aeroverse.pipeline.executor import execute_query

log = get_logger(__name__)

Clock = Callable[[], float]


class Stopwatch:
    """Wraps the transport and the retry sleep, so model time and waiting can be told apart."""

    def __init__(
        self,
        transport: Transport,
        sleep: Callable[[float], None] = time.sleep,
        clock: Clock = time.perf_counter,
    ) -> None:
        self._transport = transport
        self._sleep = sleep
        self.clock = clock
        self.reset()

    def reset(self) -> None:
        self.replied = 0.0  # seconds in calls that returned a reply
        self.failed = 0.0  # seconds in calls that did not
        self.waited = 0.0  # seconds backing off between attempts
        self.failures = 0

    def send(self, request: LLMRequest, config: LLMConfig) -> RawReply:
        start = self.clock()
        try:
            reply = self._transport(request, config)
        except Exception:
            self.failed += self.clock() - start
            self.failures += 1
            raise
        self.replied += self.clock() - start
        return reply

    def sleep(self, seconds: float) -> None:
        start = self.clock()
        self._sleep(seconds)
        self.waited += self.clock() - start


@dataclass(frozen=True)
class LatencySummary:
    path: Path
    report: Path
    measured: int
    reused: int
    failed: int
    spent_usd: float


def _questions(config: RunConfig, limit: int | None) -> list[Question]:
    if config.latency is None:
        raise ValidationError("the run config has no latency section")
    by_id = {q.id: q for q in load_questions(config.paths.dev_questions_file)}
    missing = [i for i in config.latency.question_ids if i not in by_id]
    if missing:
        raise ValidationError(f"latency ids not in the development set: {', '.join(missing)}")
    return [by_id[i] for i in config.latency.question_ids][:limit]


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    try:
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    except ValueError as exc:
        raise ValidationError(f"{path} is damaged: {exc}") from exc


def _write(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    temporary.replace(path)


def _identity(record: dict) -> tuple:
    return (record["question_id"], record["setup"], record["model"], record["prompt_sha256"])


def run_latency(
    config: RunConfig,
    transport: Transport,
    *,
    limit: int | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Clock = time.perf_counter,
) -> LatencySummary:
    """Time every (question, setup, model) not timed yet. A rerun makes no calls."""
    questions = _questions(config, limit)
    resources = load_resources(config)
    directory = config.paths.results_dir / config.name
    path = directory / "latency.jsonl"
    records = _read(path)
    done = {_identity(r) for r in records}

    pending = []
    reused = 0
    for question in questions:
        for setup in config.experiment.setups:
            context = BUILDERS[setup](question, resources)
            prompt = render_prompt(context, question.question, config.answering.refusal)
            digest = cache_key({"system": prompt.system, "prompt": prompt.user})
            for model in config.llm.models:
                if (question.id, setup.value, model, digest) in done:
                    reused += 1
                else:
                    pending.append((question, setup, model, digest))

    watch = Stopwatch(transport, sleep, clock)
    client = LLMClient(
        config.llm, LedgerOnlyCache(config.paths.cache_dir), watch.send, sleep=watch.sleep
    )
    commit, dirty = git_state()
    machine = f"{platform.system()} {platform.machine()}"
    failed = 0
    if pending:
        probe(client)  # opens the connection, so the first timed call does not pay for it
        for question in questions:  # warms the file cache, so no setup pays for a cold read
            execute_query(
                config.paths.database,
                question.reference_sql,
                timeout_seconds=config.limits.query_timeout_seconds,
                row_limit=config.limits.row_limit,
                memory_limit_mb=config.limits.memory_limit_mb,
            )
    for question, setup, model, digest in pending:
        watch.reset()
        start = clock()
        context = BUILDERS[setup](question, resources)
        render_prompt(context, question.question, config.answering.refusal)
        built = clock()
        try:
            answer = answer_question(
                question.question,
                context,
                client=client,
                model=model,
                repeat=1,
                schema=resources.schema,
                database=config.paths.database,
                limits=config.limits,
                answering=config.answering,
            )
        except LLMError as exc:
            if exc.fatal:
                raise
            failed += 1
            log.warning("latency_skipped", extra={"question": question.id, "error": str(exc)})
            continue
        elapsed = clock() - built
        local = max(elapsed - watch.replied - watch.failed - watch.waited, 0.0)
        records.append(
            {
                "question_id": question.id,
                "category": question.category.value,
                "setup": setup.value,
                "model": model,
                "status": answer.status.value,
                "context_ms": round((built - start) * 1000, 3),
                "model_ms": round(watch.replied * 1000, 1),
                "local_ms": round(local * 1000, 1),
                "total_ms": round((built - start + watch.replied + local) * 1000, 1),
                "model_calls": len(answer.calls),
                "failed_attempts": watch.failures,
                "input_tokens": sum(c.input_tokens for c in answer.calls),
                "output_tokens": sum(c.output_tokens for c in answer.calls),
                "thought_tokens": sum(c.thought_tokens for c in answer.calls),
                "cost_usd": round(sum(c.cost_usd for c in answer.calls), 8),
                "model_version": answer.calls[-1].model_version if answer.calls else "",
                "prompt_sha256": digest,
                "git_commit": commit,
                "git_dirty": dirty,
                "machine": machine,
                "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
            }
        )
        _write(path, records)  # after every call, so an interrupted run loses nothing paid for

    if not records:
        raise LLMError("no answer could be timed", infrastructure=True)
    report = directory / "latency.md"
    report.write_text(render(config, records), encoding="utf-8")
    return LatencySummary(path, report, len(pending) - failed, reused, failed, client.spent_usd)


def render(config: RunConfig, records: list[dict]) -> str:
    def middle(rows: list[dict], field: str) -> float:
        return statistics.median(r[field] for r in rows)

    dates = sorted({r["measured_at"][:10] for r in records})
    commits = ", ".join(sorted({r["git_commit"][:7] for r in records}))
    machines = ", ".join(sorted({r["machine"] for r in records}))
    lines = [
        f"# Latency: {config.name}",
        "",
        f"Time per answer on development questions, one fresh call at a time, measured "
        f"{' and '.join(dates)} on {machines} at commit {commits}. Timings depend on the machine, "
        f"the network and the service on that day. They are not part of the accuracy results.",
        "",
        "Context: building the prompt. Model: waiting for replies, including any repair or retry "
        "call. Check and run: validating and executing the SQL, with a warm file cache. Waits "
        "after failed attempts are left out.",
        "",
        "| Model | Setup | Answers | Median total (s) | Slowest (s) | Median model (s) "
        "| Median context (ms) | Median check and run (ms) | Median input tokens | Calls "
        "| Failed attempts |",
        "|" + " --- |" * 11,
    ]
    for model in config.llm.models:
        for setup in config.experiment.setups:
            rows = [r for r in records if r["model"] == model and r["setup"] == setup.value]
            if not rows:
                continue
            lines.append(
                f"| {model} | {setup.value} | {len(rows)} "
                f"| {middle(rows, 'total_ms') / 1000:.2f} "
                f"| {max(r['total_ms'] for r in rows) / 1000:.2f} "
                f"| {middle(rows, 'model_ms') / 1000:.2f} "
                f"| {middle(rows, 'context_ms'):.1f} "
                f"| {middle(rows, 'local_ms'):.0f} "
                f"| {middle(rows, 'input_tokens'):.0f} "
                f"| {sum(r['model_calls'] for r in rows)} "
                f"| {sum(r['failed_attempts'] for r in rows)} |"
            )
    cost = sum(r["cost_usd"] for r in records)
    lines += ["", f"Answers timed: {len(records)}. Cost of these answers: ${cost:.4f}.", ""]
    return "\n".join(lines)
