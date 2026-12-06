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

from aeroverse.config import RunConfig, Setup
from aeroverse.context.builders import BUILDERS, Resources, render_prompt
from aeroverse.errors import DataError, LLMError, ValidationError
from aeroverse.evalx.metrics import exact_match, execution_match
from aeroverse.evalx.questions import Question, file_hash, load_questions
from aeroverse.layer.loader import layer_hash, load_layer
from aeroverse.llm.cache import cache_key
from aeroverse.llm.client import LLMClient
from aeroverse.logging import get_logger
from aeroverse.marts.build import state_file
from aeroverse.marts.schema import read_column_notes, read_schema
from aeroverse.pipeline.answer import Answer, Status, answer_question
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


@dataclass(frozen=True)
class RunSummary:
    path: Path
    records: int
    planned: int
    statuses: dict[str, int]
    spent_usd: float


def layer_directory(config: RunConfig, setup: Setup) -> Path | None:
    return {
        Setup.C: config.paths.curated_layer_dir,
        Setup.F: config.paths.curated_layer_dir,
        Setup.D_RAW: config.paths.drafted_layer_dir,
        Setup.D_REVIEWED: config.paths.reviewed_layer_dir,
    }.get(setup)


def load_resources(config: RunConfig) -> Resources:
    """Load everything the context builders need, failing at startup on any invalid layer."""
    schema = read_schema(config.paths.database)
    layers = {}
    for setup in config.experiment.setups:
        directory = layer_directory(config, setup)
        if directory is not None:
            layers[setup] = load_layer(directory, schema)
    examples = ()
    if Setup.E in config.experiment.setups:
        by_id = {q.id: q for q in load_questions(config.paths.dev_questions_file)}
        missing = [i for i in config.experiment.fewshot_ids if i not in by_id]
        if missing:
            raise ValidationError(f"few-shot ids not in the development set: {', '.join(missing)}")
        examples = tuple(by_id[i] for i in config.experiment.fewshot_ids)
    return Resources(
        schema,
        read_column_notes(),
        layers,
        examples,
        config.retrieval.threshold,
        config.retrieval.max_entries,
    )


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


def _reference(config: RunConfig, question: Question) -> QueryResult:
    try:
        return execute_query(
            config.paths.database,
            question.reference_sql,
            timeout_seconds=config.limits.query_timeout_seconds,
            row_limit=config.limits.row_limit,
        )
    except ValidationError as exc:
        raise ValidationError(f"reference SQL of {question.id} fails: {exc}") from exc


def _record(job: Job, answer: Answer, reference: QueryResult, prompt_hash: str) -> dict:
    question = job.question
    matched = answer.result is not None and execution_match(
        reference, answer.result, question.ordered
    )
    return {
        "question_id": question.id,
        "category": question.category.value,
        "setup": job.setup.value,
        "model": job.model,
        "repeat": job.repeat,
        "status": answer.status.value,
        "execution_match": matched,
        "exact_match": bool(answer.sql) and exact_match(question.reference_sql, answer.sql),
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


def run_experiment(config: RunConfig, client: LLMClient, *, limit: int | None = None) -> RunSummary:
    check_frozen(config)
    path, limit = selected_results(config, limit)
    questions = load_questions(config.paths.questions_file)
    if not questions:
        raise ValidationError(f"no questions in {config.paths.questions_file}")
    questions = questions[:limit]
    resources = load_resources(config)
    references = {q.id: _reference(config, q) for q in questions}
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

    def work(job: Job) -> dict:
        context = BUILDERS[job.setup](job.question, resources)
        prompt = render_prompt(context, job.question.question, config.answering.refusal)
        digest = cache_key({"system": prompt.system, "prompt": prompt.user})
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
        if answer.refusal:
            record["refusal"] = answer.refusal[:500]
        return {
            **record,
            **provenance,
            "layer_sha256": layer_hashes.get(job.setup.value, ""),
            "entry_ids": list(context.entry_ids),
        }

    jobs = plan_jobs(config, questions)
    records: list[dict] = []
    failures = 0
    abort: LLMError | None = None
    with ThreadPoolExecutor(max_workers=config.llm.workers) as pool:
        futures = [pool.submit(work, job) for job in jobs]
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
                                "of": len(jobs),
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
            f"run stopped after {len(records)} of {len(jobs)} answers (saved to {path}; "
            f"rerun to resume): {abort}",
            infrastructure=True,
            fatal=True,
        )
    statuses = dict(Counter(r["status"] for r in records))
    return RunSummary(path, len(records), len(jobs), statuses, client.spent_usd)
