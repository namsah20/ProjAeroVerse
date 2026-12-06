"""Run the experiment grid and write one JSON line per (question, setup, model, repeat).

The order is repeat by repeat and question by question, so a run stopped part-way (budget,
quota, interrupt) still compares all setups and models on the same questions. Rerunning
replays cached replies and only pays for what is missing.
"""

import json
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

import yaml

from aeroverse.config import RunConfig, Setup
from aeroverse.context.builders import BUILDERS, Context, Resources
from aeroverse.context.resources import layer_directory, load_resources
from aeroverse.errors import DataError, LLMError, ValidationError
from aeroverse.evalx.metrics import exact_match, execution_match
from aeroverse.evalx.questions import Question, file_hash, load_questions
from aeroverse.layer.loader import layer_hash
from aeroverse.llm.cache import cache_key
from aeroverse.llm.client import CHARS_PER_TOKEN, LLMClient, LLMRequest
from aeroverse.logging import get_logger
from aeroverse.marts.build import state_file
from aeroverse.pipeline.answer import Answer, Status, answer_question, first_request
from aeroverse.pipeline.executor import QueryResult, execute_query

log = get_logger(__name__)

# This many unreachable-model failures in a row means something is broken.
MAX_CONSECUTIVE_FAILURES = 15


@dataclass(frozen=True)
class Job:
    repeat: int
    question: Question
    setup: Setup
    model: str


# Output tokens assumed for a call when no earlier run says how long its replies were.
ASSUMED_OUTPUT_TOKENS = 400


@dataclass(frozen=True)
class RunSummary:
    path: Path
    records: int
    planned: int
    statuses: dict[str, int]
    spent_usd: float
    reused: int = 0  # taken from the earlier results file because their reply is not cached


@dataclass(frozen=True)
class RunPlan:
    """What a run would do, worked out without calling a model."""

    answers: int
    reused: int  # already in the results file, with no cached reply
    cached: int  # replayed from the cache
    calls: int  # distinct first requests that would be sent
    estimated_usd: float  # first requests only, no retries or repairs
    ceiling_usd: float  # the same calls if every reply used the output limit
    spent_usd: float
    budget_usd: float


def _git(*arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *arguments], capture_output=True, check=False)


def git_state() -> tuple[str, bool]:
    head = _git("rev-parse", "HEAD")
    changes = _git("status", "--porcelain", "--untracked-files=no")
    commit = head.stdout.decode().strip() if head.returncode == 0 else "unknown"
    return commit, bool(changes.stdout.strip())


def check_frozen(config: RunConfig) -> None:
    """A run with a freeze tag may only use the question file exactly as tagged."""
    tag = config.experiment.freeze_tag
    if tag is None:
        return
    path = config.paths.questions_file
    tagged = _git("show", f"{tag}:{path.as_posix()}")
    if tagged.returncode != 0:
        raise ValidationError(
            f"{path} is not frozen: git tag {tag!r} does not exist or lacks the file. "
            f"Review the questions, then run: git tag {tag}"
        )
    if tagged.stdout != path.read_bytes():
        raise ValidationError(f"{path} differs from its frozen version at tag {tag!r}")


def plan_jobs(config: RunConfig, questions: tuple[Question, ...]) -> list[Job]:
    return [
        Job(repeat, question, setup, model)
        for repeat in range(1, config.experiment.repeats + 1)
        for question in questions
        for setup in config.experiment.setups
        for model in config.llm.models
    ]


def _run_reference(config: RunConfig, question: Question, sql: str) -> QueryResult:
    try:
        return execute_query(
            config.paths.database,
            sql,
            timeout_seconds=config.limits.query_timeout_seconds,
            row_limit=config.limits.row_limit,
            memory_limit_mb=config.limits.memory_limit_mb,
            max_result_chars=config.limits.max_result_chars,
        )
    except ValidationError as exc:
        raise ValidationError(f"reference SQL of {question.id} fails: {exc}") from exc


def _references(config: RunConfig, question: Question) -> tuple[QueryResult, ...]:
    """The primary reference first, then every other valid reading."""
    if question.should_refuse:
        return ()
    queries = [question.reference_sql, *(r.sql for r in question.valid_readings)]
    return tuple(_run_reference(config, question, sql) for sql in queries)


def _record(job: Job, answer: Answer, references: tuple, prompt_hash: str) -> dict:
    question = job.question
    refused = answer.status is Status.REFUSED
    matches = [
        answer.result is not None and execution_match(reference, answer.result, question.ordered)
        for reference in references
    ]
    # A question that should be refused is answered correctly only by refusing it.
    matched = refused if question.should_refuse else any(matches)
    texts = [question.reference_sql, *(r.sql for r in question.valid_readings)]
    record = {
        "question_id": question.id,
        "category": question.category.value,
        "setup": job.setup.value,
        "model": job.model,
        "repeat": job.repeat,
        "status": answer.status.value,
        "execution_match": matched,
        "exact_match": bool(answer.sql) and any(exact_match(t, answer.sql) for t in texts if t),
        "sql": answer.sql,
        "reading": answer.reading,
        "error": answer.error[:500],
        "attempts": answer.attempts,
        "calls": len(answer.calls),
        "input_tokens": sum(c.input_tokens for c in answer.calls),
        "output_tokens": sum(c.output_tokens for c in answer.calls),
        "thought_tokens": sum(c.thought_tokens for c in answer.calls),
        "cost_usd": round(sum(c.cost_usd for c in answer.calls), 8),
        "model_version": answer.calls[-1].model_version if answer.calls else "",
        "prompt_sha256": prompt_hash,
    }
    # Fields that only mean something for questions using these features.
    if question.valid_readings:
        record["strict_match"] = matches[0]  # the primary reference only
    if question.should_refuse:
        record["should_refuse"] = True
    if refused:
        record["refusal"] = answer.refusal[:500]
    return record


def results_path(config: RunConfig, limit: int | None) -> Path:
    # A limited run must never overwrite the results of the full one.
    suffix = f".limit{limit}" if limit else ""
    return config.paths.results_dir / f"{config.name}{suffix}.jsonl"


def selected_results(config: RunConfig, limit: int | None) -> tuple[Path, int | None]:
    """The results file and question limit that a command-line limit stands for."""
    limit = limit or config.experiment.question_limit
    suffix = limit if limit != config.experiment.question_limit else None
    return results_path(config, suffix), limit


def _write(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    records.sort(key=lambda r: (r["repeat"], r["question_id"], r["setup"], r["model"]))
    temporary = path.with_suffix(".jsonl.tmp")
    temporary.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    temporary.replace(path)


@dataclass(frozen=True)
class _Prepared:
    """Everything fixed before the first job: shared by a run and its dry run."""

    path: Path
    jobs: list[Job]
    resources: Resources
    provenance: dict
    layer_hashes: dict[str, str]
    earlier: dict[tuple, dict]  # records of a previous run, by job


def _job_key(record: dict) -> tuple:
    return (record["question_id"], record["setup"], record["model"], record["repeat"])


def _earlier(path: Path) -> dict[tuple, dict]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        return {_job_key(r): r for r in map(json.loads, lines)}
    except OSError:
        return {}
    except (ValueError, KeyError, TypeError) as exc:
        raise DataError(f"results file {path} is damaged; move it away to rerun: {exc}") from exc


def _prepare(config: RunConfig, limit: int | None) -> _Prepared:
    check_frozen(config)
    path, limit = selected_results(config, limit)
    questions = load_questions(config.paths.questions_file)
    if not questions:
        raise ValidationError(f"no questions in {config.paths.questions_file}")
    resources = load_resources(config)
    commit, dirty = git_state()
    try:
        data = json.loads(state_file(config.paths.database).read_text())["fingerprint"]
    except (OSError, ValueError, KeyError) as exc:
        raise DataError("the marts have no build record; rebuild them") from exc
    provenance = {
        "run": config.name,
        "git_commit": commit,
        "git_dirty": dirty,
        "questions_sha256": file_hash(config.paths.questions_file),
        "data_fingerprint": data,
    }
    layer_hashes = {
        setup.value: layer_hash(directory)
        for setup in config.experiment.setups
        if (directory := layer_directory(config, setup))
    }
    jobs = plan_jobs(config, questions[:limit])
    return _Prepared(path, jobs, resources, provenance, layer_hashes, _earlier(path))


def _request(config: RunConfig, job: Job, context: Context) -> LLMRequest:
    return first_request(
        job.question.question,
        context,
        model=job.model,
        repeat=job.repeat,
        answering=config.answering,
    )


def _reusable(prepared: _Prepared, client: LLMClient, job: Job, request: LLMRequest) -> dict | None:
    """The earlier record of ``job``, if it answers the same request and only it can.

    A reply that is still cached is scored again instead, so a replay never keeps old scores.
    """
    key = (job.question.id, job.setup.value, job.model, job.repeat)
    record = prepared.earlier.get(key)
    if record is None or client.has_reply(request):
        return None
    expected = {
        "request_sha256": client.key(request),
        "questions_sha256": prepared.provenance["questions_sha256"],
        "data_fingerprint": prepared.provenance["data_fingerprint"],
        "layer_sha256": prepared.layer_hashes.get(job.setup.value, ""),
    }
    same = all(record.get(name) == value for name, value in expected.items())
    return record if same and record["status"] != Status.INFRASTRUCTURE.value else None


def _sort_jobs(prepared: _Prepared, config: RunConfig, client: LLMClient):
    """Split the jobs into earlier records to keep and (job, context, request) still to do."""
    kept, pending = [], []
    for job in prepared.jobs:
        context = BUILDERS[job.setup](job.question, prepared.resources)
        request = _request(config, job, context)
        record = _reusable(prepared, client, job, request)
        if record is None:
            pending.append((job, context, request))
        else:
            kept.append(record)
    return kept, pending


def plan_run(config: RunConfig, client: LLMClient, *, limit: int | None = None) -> RunPlan:
    """Count the calls a run would make and estimate their cost. Calls nothing."""
    prepared = _prepare(config, limit)
    kept, pending = _sort_jobs(prepared, config, client)
    lengths: dict[tuple, list[int]] = {}
    for record in prepared.earlier.values():
        calls = record.get("calls") or 0
        if calls:
            key = (record["model"], record["setup"])
            lengths.setdefault(key, []).append(record["output_tokens"] // calls)
    to_send = {}
    cached = 0
    for job, _, request in pending:
        if client.has_reply(request):
            cached += 1
        else:
            to_send[client.key(request)] = (job, request)
    estimate = ceiling = 0.0
    for job, request in to_send.values():
        size = (len(request.system) + len(request.prompt)) // CHARS_PER_TOKEN
        seen = lengths.get((job.model, job.setup.value))
        output = sum(seen) // len(seen) if seen else ASSUMED_OUTPUT_TOKENS
        estimate += client.cost(job.model, size, output)
        ceiling += client.cost(job.model, size, config.llm.max_output_tokens)
    return RunPlan(
        answers=len(prepared.jobs),
        reused=len(kept),
        cached=cached,
        calls=len(to_send),
        estimated_usd=estimate,
        ceiling_usd=ceiling,
        spent_usd=client.spent_usd,
        budget_usd=config.llm.budget_usd,
    )


def describe(plan: RunPlan) -> str:
    left = plan.budget_usd - plan.spent_usd
    return (
        f"dry run: {plan.answers} answers; {plan.reused} kept from the results file, "
        f"{plan.cached} replayed from the cache, {plan.calls} calls to make\n"
        f"estimated cost ${plan.estimated_usd:.2f} (ceiling ${plan.ceiling_usd:.2f}), "
        f"without retries or repairs; ${left:.2f} left of ${plan.budget_usd:.2f}"
    )


def _save_config(config: RunConfig, path: Path, commit: str) -> None:
    """Keep the settings of a run beside its results."""
    target = path.with_suffix("") / "config.yaml"
    target.parent.mkdir(parents=True, exist_ok=True)
    body = yaml.safe_dump(config.model_dump(mode="json"), sort_keys=False, width=1000)
    target.write_text(f"# The config of this run, at commit {commit}.\n{body}", encoding="utf-8")


def run_experiment(config: RunConfig, client: LLMClient, *, limit: int | None = None) -> RunSummary:
    prepared = _prepare(config, limit)
    path, resources = prepared.path, prepared.resources
    questions = {job.question.id: job.question for job in prepared.jobs}
    references = {i: _references(config, question) for i, question in questions.items()}
    kept, pending = _sort_jobs(prepared, config, client)
    _save_config(config, path, prepared.provenance["git_commit"])
    if kept:
        log.info("results_reused", extra={"records": len(kept), "file": path})

    def work(job: Job, context: Context, request: LLMRequest) -> dict:
        digest = cache_key({"system": request.system, "prompt": request.prompt})
        try:
            answer = answer_question(
                job.question.question,
                context,
                client=client,
                model=job.model,
                repeat=job.repeat,
                schema=resources.schema,
                database=config.paths.database,
                limits=config.limits,
                answering=config.answering,
            )
        except LLMError as exc:
            if exc.fatal:
                raise
            answer = Answer(Status.INFRASTRUCTURE, error=str(exc))
        record = _record(job, answer, references[job.question.id], digest)
        return {
            **record,
            **prepared.provenance,
            "request_sha256": client.key(request),
            "layer_sha256": prepared.layer_hashes.get(job.setup.value, ""),
            "entry_ids": list(context.entry_ids),
        }

    records: list[dict] = list(kept)
    failures = 0
    abort: LLMError | None = None
    with ThreadPoolExecutor(max_workers=config.llm.workers) as pool:
        futures = [pool.submit(work, *item) for item in pending]
        try:
            for future in as_completed(futures):
                if future.cancelled():
                    continue
                try:
                    record = future.result()
                except LLMError as exc:
                    abort = abort or exc
                else:
                    records.append(record)
                    unreachable = record["status"] == Status.INFRASTRUCTURE.value
                    failures = failures + 1 if unreachable else 0
                    if failures >= MAX_CONSECUTIVE_FAILURES:
                        abort = abort or LLMError(
                            f"{failures} model calls in a row failed: {record['error']}",
                            infrastructure=True,
                            fatal=True,
                        )
                    if len(records) % 100 == 0:
                        log.info(
                            "progress",
                            extra={
                                "done": len(records),
                                "of": len(prepared.jobs),
                                "spent_usd": round(client.spent_usd, 3),
                            },
                        )
                if abort:
                    for pending in futures:
                        pending.cancel()
        finally:
            for pending in futures:
                pending.cancel()
            _write(path, records)
    if abort:
        raise LLMError(
            f"run stopped after {len(records)} of {len(prepared.jobs)} answers (saved to {path}; "
            f"rerun to resume): {abort}",
            infrastructure=True,
            fatal=True,
        )
    statuses = dict(Counter(r["status"] for r in records))
    return RunSummary(
        path, len(records), len(prepared.jobs), statuses, client.spent_usd, reused=len(kept)
    )
