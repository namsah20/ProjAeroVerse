"""Hold the conversations of the web interface, and remember them."""

import dataclasses
from collections.abc import Iterator
from typing import Any

from aeroverse.chat.flow import Answered, Reply, Step, Understood, converse
from aeroverse.chat.understand import Exchange
from aeroverse.chat.widen import measure_names, widen
from aeroverse.config import AnsweringConfig, RunConfig, Setup, WebConfig
from aeroverse.context.resources import load_resources
from aeroverse.errors import AeroVerseError, ValidationError
from aeroverse.evalx.figures import LABELS
from aeroverse.evalx.questions import load_questions
from aeroverse.layer.spec import Entry, Layer
from aeroverse.llm.client import LLMClient, has_api_key
from aeroverse.logging import get_logger
from aeroverse.pipeline.answer import Result, answer
from aeroverse.pipeline.columns import plain
from aeroverse.pipeline.coverage import coverage_notes
from aeroverse.web.charts import chart_for
from aeroverse.web.history import History
from aeroverse.web.replies import TurnClient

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
        if self.web.chat.setup not in config.experiment.setups:
            raise ValidationError(f"web.chat.setup {self.web.chat.setup.value} is not a run setup")
        by_id = {q.id: q for q in load_questions(config.paths.dev_questions_file)}
        missing = [i for i in self.web.suggestion_ids if i not in by_id]
        if missing:
            raise ValidationError(f"suggestion ids not in the development set: {missing}")
        self.suggestions = [by_id[i].question for i in self.web.suggestion_ids]
        # The models a visitor can have called; the evaluation pages still show every model.
        self.live_models = self.web.live_models or self.config.llm.models

    def status(self) -> dict[str, Any]:
        return {
            "run": self.config.name,
            "setups": [
                {"id": s.value, "label": " ".join(LABELS[s.value].split()[1:]), "about": ABOUT[s]}
                for s in self.config.experiment.setups
            ],
            "models": list(self.live_models),
            "notice": list(self.web.notice),
            "spent_usd": round(self.client.spent_usd, 4),
            "budget_usd": self.config.llm.budget_usd,
            "key_present": has_api_key(),
            "max_question_chars": self.web.max_question_chars,
            "suggestions": self.suggestions,
            "chat": {"setup": self.web.chat.setup.value, "model": self.web.chat.model},
            "years": sorted({year for year, _ in self.config.source.months()}),
            "months": [list(month) for month in sorted(self.config.source.months())],
        }

    def _checked(self, question: str) -> str:
        question = question.strip()
        if not question:
            raise ValidationError("type a question first")
        if len(question) > self.web.max_question_chars:
            raise ValidationError(
                f"a question can be at most {self.web.max_question_chars} characters"
            )
        return question

    def _offered(self, setup: Setup, model: str) -> None:
        if setup not in self.config.experiment.setups:
            raise ValidationError(f"setup {setup.value} is not part of this run config")
        if model not in self.live_models:
            raise ValidationError(f"model {model!r} is not offered here")

    def add_turn(self, question: str, conversation_id: int | None) -> dict[str, Any]:
        question = self._checked(question)
        conversation_id, turn_id = self.history.add_turn(question, conversation_id)
        return {"conversation_id": conversation_id, "turn_id": turn_id, "question": question}

    def delete(self, conversation_id: int) -> None:
        """Remove a conversation and the stored model replies that hold its text."""
        # The replies go first: if that fails, the conversation is still there to delete again.
        removed = self.client.forget(self.history.replies_only_of(conversation_id))
        self.history.delete(conversation_id)
        log.info("chat_deleted", extra={"conversation": conversation_id, "replies": removed})

    def answer_turn(
        self,
        turn_id: int,
        setup: Setup,
        model: str,
        *,
        refusal: bool = False,
        check_columns: bool = False,
    ) -> dict[str, Any]:
        self._offered(setup, model)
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
            client=TurnClient(self.client, self.history, turn_id),
            resources=self.resources,
        )
        return self._remember(turn_id, result, answering.refusal)

    def read_again(self, turn_id: int, reading: str) -> dict[str, Any]:
        """The chat's question answered under another reading the layer offered for its answer.

        Only a reading the layer set aside for an entry of that answer is accepted, so nothing
        else can be added to the question.
        """
        chat = self.history.turn(turn_id)["chat"] or {}
        if chat.get("insights") is None:
            raise ValidationError("this message has no finished reply to read again")
        setup, model = Setup(chat["setup"]), chat["model"]
        main = self.history.answer_of(turn_id, setup.value, model)
        wanted = _bare(reading)
        if main is None or wanted not in offered_readings(main["entries"]):
            raise ValidationError("that is not one of the readings offered for this answer")
        answering = AnsweringConfig(
            refusal=self.web.chat.refusal, check_columns=self.config.answering.check_columns
        )
        result = answer(
            f"{chat['question']} Read it this way: {wanted}.",
            setup,
            model,
            config=self.config.model_copy(update={"answering": answering}),
            client=TurnClient(self.client, self.history, turn_id),
            resources=self.resources,
        )
        wider = widen(
            result,
            names=measure_names(self.resources.layers.get(setup)),
            database=self.config.paths.database,
            limits=self.config.limits,
        )
        payload = self._payload(wider or result, answering.refusal, result.sql if wider else "")
        self.history.add_reading(turn_id, wanted, payload)
        return {"reading": wanted, "answer": payload}

    def chat(
        self,
        message: str | None,
        *,
        conversation_id: int | None = None,
        turn_id: int | None = None,
        setup: Setup | None = None,
        model: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Reply to a new message, or again to the unanswered turn ``turn_id``.

        What is wrong with the request raises here; what goes wrong while replying is the
        last event but one.
        """
        setup = setup or self.web.chat.setup
        model = model or self.web.chat.model
        self._offered(setup, model)
        if turn_id is None:
            message = self._checked(message or "")
            conversation_id, turn_id = self.history.add_turn(message, conversation_id)
        else:
            turn = self.history.turn(turn_id)
            if (turn["chat"] or {}).get("text"):
                raise ValidationError("this message already has a reply")
            message, conversation_id = turn["question"], turn["conversation_id"]
        earlier = self._exchanges(conversation_id, turn_id)
        return self._replying(message, earlier, conversation_id, turn_id, setup, model)

    def _replying(
        self,
        message: str,
        earlier: list[Exchange],
        conversation_id: int,
        turn_id: int,
        setup: Setup,
        model: str,
    ) -> Iterator[dict[str, Any]]:
        yield {"type": "started", "conversation_id": conversation_id, "turn_id": turn_id}
        said = {"setup": setup.value, "model": model}
        events = converse(
            message,
            earlier,
            setup=setup,
            model=model,
            chat=self.web.chat,
            config=self.config,
            client=TurnClient(self.client, self.history, turn_id),
            resources=self.resources,
        )
        try:
            for event in events:
                if isinstance(event, Step):
                    yield {"type": "step", "step": event.name}
                elif isinstance(event, Understood):
                    asked = {"question": event.question, "rewritten": event.rewritten}
                    # Saved at once, so that a reply stopped half way keeps its question.
                    self.history.set_chat(turn_id, {**said, **asked, "kind": "data", "text": ""})
                    yield {"type": "understood", **asked}
                elif isinstance(event, Answered):
                    payload = self._remember(
                        turn_id, event.result, self.web.chat.refusal, event.widened_from
                    )
                    yield {"type": "answer", "answer": payload}
                elif isinstance(event, Reply):
                    reply = {**said, **dataclasses.asdict(event)}
                    self.history.set_chat(turn_id, reply)
                    yield {"type": "reply", "chat": reply}
        except AeroVerseError as exc:
            log.warning("chat_error", extra={"turn": turn_id, "error": str(exc)[:300]})
            yield {"type": "error", "error": str(exc)}
        yield {"type": "done"}

    def _exchanges(self, conversation_id: int, before: int) -> list[Exchange]:
        """The earlier turns that got a reply, as the next message may rely on them."""
        found = []
        for turn in self.history.conversation(conversation_id)["turns"]:
            chat = turn["chat"]
            if turn["id"] >= before or not chat:
                continue
            answered = next(
                (
                    a
                    for a in turn["answers"]
                    if (a["setup"], a["model"]) == (chat["setup"], chat["model"])
                ),
                {},
            )
            found.append(
                Exchange(
                    message=turn["question"],
                    question=chat.get("question", ""),
                    reading=answered.get("reading", ""),
                    columns=tuple(answered.get("columns", ())),
                    rows=tuple(tuple(row) for row in answered.get("rows", ())),
                    reply=chat.get("text", ""),
                    insights=tuple(chat.get("insights") or ()),
                    followups=tuple(chat.get("followups") or ()),
                )
            )
        return found

    def _remember(
        self, turn_id: int, result: Result, refusal: bool, widened_from: str = ""
    ) -> dict[str, Any]:
        payload = self._payload(result, refusal, widened_from)
        self.history.add_answer(turn_id, payload)
        return payload

    def _payload(self, result: Result, refusal: bool, widened_from: str) -> dict[str, Any]:
        rows = [[plain(value) for value in row] for row in result.rows]
        return {
            **dataclasses.asdict(result),
            "setup": result.setup.value,
            "status": result.status.value,
            "columns": list(result.columns),
            "rows": rows,
            "used_ids": list(result.used_ids),
            "entries": self._entries(result.setup, result.used_ids),
            "chart": chart_for(result.columns, rows, self.web.chart_rows),
            "notes": list(coverage_notes(result.question, self.config.source.months())),
            "refusal_allowed": refusal,
            "widened_from": widened_from,
        }

    def _entries(self, setup: Setup, used: tuple[str, ...]) -> list[dict[str, Any]]:
        """What the layer entries in the context say."""
        layer = self.resources.layers.get(setup)
        if layer is None:
            return []
        by_name = {entry.name: (kind, entry) for kind, entry in entries_by_kind(layer)}
        return [describe(*by_name[name]) for name in used if name in by_name]


def _bare(reading: str) -> str:
    return reading.strip().rstrip(".").strip()


def offered_readings(entries: list[dict[str, Any]]) -> list[str]:
    """The readings set aside for the metrics and the rules (not those applied to every question)
    of an answer, as the chat offers them."""
    found = [
        _bare(alternative)
        for entry in entries
        if entry["kind"] == "metric" or (entry["kind"] == "rule" and not entry["always"])
        for alternative in entry["alternatives"]
    ]
    return [reading for reading in dict.fromkeys(found) if reading]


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
