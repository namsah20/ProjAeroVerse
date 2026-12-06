"""Prove the harness works end to end without a model: run, resume and report with a script.

The scripted model knows the reference answers of one question file and gets some wrong on
purpose, so correct answers, wrong results, broken SQL and refusals all pass through. Its
results go to ``<run>-fake`` and its replies to a throwaway cache, so it can never mix with
real replies, real results or the spend ledger.
"""

import json
import tempfile
from dataclasses import dataclass
from pathlib import Path

from aeroverse.config import LLMConfig, RunConfig
from aeroverse.errors import ValidationError
from aeroverse.evalx.questions import Question, load_questions
from aeroverse.evalx.report import build_report
from aeroverse.evalx.runner import run_experiment, selected_results
from aeroverse.llm.cache import ResponseCache
from aeroverse.llm.client import LLMClient, LLMRequest, RawReply

WRONG = "SELECT -1 AS wrong_on_purpose"
BROKEN = "SELECT broken_on_purpose FROM nowhere"


class ScriptedModel:
    """A transport that answers by the position of the question in its file.

    Of every ten questions the second gets a wrong result, the fourth broken SQL and the sixth
    a refusal it should not give. A question that should be refused is refused when the run
    allows it.
    """

    def __init__(self, questions: tuple[Question, ...]) -> None:
        self.questions = {q.question: (position % 10, q) for position, q in enumerate(questions)}
        self.calls = 0

    def __call__(self, request: LLMRequest, config: LLMConfig) -> RawReply:
        self.calls += 1
        asked = request.prompt.split("\nQuestion: ")[-1].split("\n")[0]
        if asked not in self.questions:
            raise ValidationError(f"the scripted model does not know the question: {asked}")
        position, question = self.questions[asked]
        refusals = bool(request.response_schema)
        sql, reason = question.reference_sql, ""
        if question.should_refuse:
            sql, reason = ("", "not in the data") if refusals else (WRONG, "")
        elif position == 1:
            sql = WRONG
        elif position == 3:
            sql = BROKEN
        elif position == 5 and refusals:
            sql, reason = "", "refused on purpose"
        reply = {"sql": sql, "reading": "scripted"}
        if refusals:
            reply = {"sql": sql, "reading_used": "scripted", "refuse": bool(reason)}
            reply["reason"] = reason
        return RawReply(json.dumps(reply), request.model, len(request.prompt) // 4, 50)


@dataclass(frozen=True)
class HarnessSummary:
    results: Path
    report: Path
    records: int
    planned: int
    statuses: dict[str, int]
    matches: int
    calls: int
    calls_on_rerun: int


def check_harness(config: RunConfig, *, limit: int | None = None) -> HarnessSummary:
    """Run the grid, run it again, and build the report, all with the scripted model."""
    with tempfile.TemporaryDirectory() as temporary:
        paths = config.paths.model_copy(
            update={"cache_dir": Path(temporary), "cache_archive": None}
        )
        config = config.model_copy(
            update={
                "name": f"{config.name}-fake",
                "paths": paths,
                "experiment": config.experiment.model_copy(update={"freeze_tag": None}),
            }
        )
        selected_results(config, limit)[0].unlink(missing_ok=True)  # never resume an old script
        model = ScriptedModel(load_questions(config.paths.questions_file))

        def run():
            client = LLMClient(config.llm, ResponseCache(paths.cache_dir), model)
            return run_experiment(config, client, limit=limit)

        first = run()
        calls = model.calls
        run()
        report = build_report(config, limit=limit)
    records = [json.loads(line) for line in first.path.read_text(encoding="utf-8").splitlines()]
    return HarnessSummary(
        results=first.path,
        report=report.directory / "summary.md",
        records=first.records,
        planned=first.planned,
        statuses=first.statuses,
        matches=sum(r["execution_match"] for r in records),
        calls=calls,
        calls_on_rerun=model.calls - calls,
    )
