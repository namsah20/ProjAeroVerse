"""Answer questions for the web interface, and remember them."""

import dataclasses
from typing import Any

from aeroverse.config import AnsweringConfig, RunConfig, Setup, WebConfig
from aeroverse.context.resources import load_resources
from aeroverse.errors import ValidationError
from aeroverse.evalx.figures import LABELS
from aeroverse.evalx.questions import load_questions
from aeroverse.layer.spec import Entry, Layer
from aeroverse.llm.client import LLMClient, has_api_key
from aeroverse.logging import get_logger
from aeroverse.pipeline.answer import answer
from aeroverse.web.charts import chart_for, plain
from aeroverse.web.history import History

log = get_logger(__name__)

ABOUT = {
    Setup.A: "Tables, columns and types only.",
    Setup.B: "The schema with a note on every table and column.",
    Setup.C: "A slice of the curated semantic layer, picked by the retriever.",
    Setup.D_RAW: "A slice of the layer a model drafted, before review.",
    Setup.D_REVIEWED: "A slice of the drafted layer after the logged fixes.",
    Setup.E: "Engineered instructions and worked examples, no layer.",
    Setup.F: "The whole curated layer rewritten as plain prose.",
}


def settings(config: RunConfig) -> WebConfig:
    if config.web is None:
        raise ValidationError("the run config has no web section")
    return config.web


class WebService:
    def __init__(self, config: RunConfig, client: LLMClient) -> None:
        self.config = config
        self.web = settings(config)
        self.client = client
        # Loaded once: an invalid layer or a missing database fails at startup.
        self.resources = load_resources(config)
        self.history = History(self.web.history_file)
        by_id = {q.id: q for q in load_questions(config.paths.dev_questions_file)}
        missing = [i for i in self.web.suggestion_ids if i not in by_id]
        if missing:
            raise ValidationError(f"suggestion ids not in the development set: {missing}")
        self.suggestions = [by_id[i].question for i in self.web.suggestion_ids]

    def status(self) -> dict[str, Any]:
        return {
            "run": self.config.name,
            "setups": [
                {"id": s.value, "label": " ".join(LABELS[s.value].split()[1:]), "about": ABOUT[s]}
                for s in self.config.experiment.setups
            ],
            "models": list(self.config.llm.models),
            "spent_usd": round(self.client.spent_usd, 4),
            "budget_usd": self.config.llm.budget_usd,
            "key_present": has_api_key(),
            "max_question_chars": self.web.max_question_chars,
            "suggestions": self.suggestions,
        }

    def add_turn(self, question: str, conversation_id: int | None) -> dict[str, Any]:
        question = question.strip()
        if not question:
            raise ValidationError("type a question first")
        if len(question) > self.web.max_question_chars:
            raise ValidationError(
                f"a question can be at most {self.web.max_question_chars} characters"
            )
        conversation_id, turn_id = self.history.add_turn(question, conversation_id)
        return {"conversation_id": conversation_id, "turn_id": turn_id, "question": question}

    def answer_turn(
        self,
        turn_id: int,
        setup: Setup,
        model: str,
        *,
        refusal: bool = False,
        check_columns: bool = False,
    ) -> dict[str, Any]:
        if setup not in self.config.experiment.setups:
            raise ValidationError(f"setup {setup.value} is not part of this run config")
        if model not in self.config.llm.models:
            raise ValidationError(f"unknown model {model!r}")
        question = self.history.question(turn_id)
        answering = AnsweringConfig(
            refusal=refusal or self.config.answering.refusal,
            check_columns=check_columns or self.config.answering.check_columns,
        )
        result = answer(
            question,
            setup,
            model,
            config=self.config.model_copy(update={"answering": answering}),
            client=self.client,
            resources=self.resources,
        )
        rows = [[plain(value) for value in row] for row in result.rows]
        payload = {
            **dataclasses.asdict(result),
            "setup": setup.value,
            "status": result.status.value,
            "columns": list(result.columns),
            "rows": rows,
            "used_ids": list(result.used_ids),
            "entries": self._entries(setup, result.used_ids),
            "chart": chart_for(result.columns, rows, self.web.chart_rows),
            "refusal_allowed": answering.refusal,
        }
        self.history.add_answer(turn_id, payload)
        return payload

    def _entries(self, setup: Setup, used: tuple[str, ...]) -> list[dict[str, Any]]:
        """What the layer entries in the context say."""
        layer = self.resources.layers.get(setup)
        if layer is None:
            return []
        by_name = {entry.name: (kind, entry) for kind, entry in entries_by_kind(layer)}
        return [describe(*by_name[name]) for name in used if name in by_name]


def entries_by_kind(layer: Layer) -> list[tuple[str, Entry]]:
    groups = (
        ("table", layer.tables),
        ("metric", layer.metrics),
        ("dimension", layer.dimensions),
        ("join", layer.joins),
        ("rule", layer.rules),
    )
    return [(kind, entry) for kind, entries in groups for entry in entries]


def describe(kind: str, entry: Entry) -> dict[str, Any]:
    """One layer entry, with the SQL it stands for under a single name."""
    fields = entry.model_dump(mode="json")
    if kind == "join":
        sql = f"{fields['left']} = {fields['right']}"
    elif kind == "table":
        sql = fields["table"]
    else:
        sql = fields.get("expression") or fields.get("condition") or ""
    return {
        "kind": kind,
        "name": entry.name,
        "description": entry.description,
        "sql": sql,
        "synonyms": list(entry.synonyms),
        "alternatives": list(entry.alternatives),
        "null_handling": fields.get("null_handling", ""),
        "always": entry.always,
        "source": entry.source,
    }
