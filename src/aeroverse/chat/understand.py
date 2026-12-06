"""Read a message against the conversation: a question for the data, or just talk."""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aeroverse.chat.facts import known_numbers, unsupported
from aeroverse.errors import LLMError
from aeroverse.llm.client import LLMClient, LLMRequest, LLMResponse, generate_json

PROMPTS = Path(__file__).parent / "prompts"
MAX_QUESTION_CHARS = 1000
MAX_PAST_ROWS = 10  # of each earlier result, enough to resolve "the second one"
AS_WRITTEN = "I read your message on its own, without the earlier turns."

WHY = re.compile(r"\bwhy\b", re.IGNORECASE)
REPLY_SCHEMA = json.dumps(
    {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": ["data", "talk"]},
            "question": {"type": "string"},
            "reply": {"type": "string"},
        },
        "required": ["kind", "question", "reply"],
    }
)


@dataclass(frozen=True)
class Exchange:
    """One earlier turn, as much of it as the next message may rely on."""

    message: str
    question: str = ""  # the standalone question, when data was looked up
    reading: str = ""
    columns: tuple[str, ...] = ()
    rows: tuple[tuple, ...] = ()
    reply: str = ""
    insights: tuple[str, ...] = ()
    followups: tuple[str, ...] = ()  # the questions the reply suggested


@dataclass(frozen=True)
class Understanding:
    kind: str  # "data" or "talk"
    question: str = ""
    reply: str = ""
    note: str = ""
    calls: tuple[LLMResponse, ...] = ()


def instructions(name: str, years: Sequence[int]) -> str:
    listed = [str(year) for year in years]
    spoken = f"{', '.join(listed[:-1])} and {listed[-1]}" if len(listed) > 1 else listed[0]
    return (PROMPTS / name).read_text(encoding="utf-8").replace("{years}", spoken)


def transcript(history: Sequence[Exchange]) -> str:
    lines = []
    for turn in history:
        lines.append(f"User: {turn.message}")
        if turn.question:
            lines.append(f"Looked up: {turn.question}")
        if turn.reading:
            lines.append(f"Read as: {turn.reading}")
        if turn.columns:
            lines.append(f"Result columns: {', '.join(turn.columns)}")
            lines += [f"  {json.dumps(list(row))}" for row in turn.rows[:MAX_PAST_ROWS]]
            if len(turn.rows) > MAX_PAST_ROWS:
                lines.append(f"  and {len(turn.rows) - MAX_PAST_ROWS} more rows")
        if turn.reply:
            lines.append(f"Assistant: {turn.reply}")
    return "\n".join(lines)


def understand(
    message: str,
    history: Sequence[Exchange],
    *,
    client: LLMClient,
    model: str,
    years: Sequence[int],
) -> Understanding:
    """Raises LLMError only when the model cannot be reached."""
    system = instructions("understand.txt", years)
    earlier = transcript(history)
    prompt = f"Newest message: {message}"
    if earlier:
        prompt = f"The conversation so far:\n{earlier}\n\n{prompt}"
    # A reply in conversation may repeat only figures that were already on the screen.
    known = known_numbers((), [system, prompt])

    def check(value: dict[str, Any]) -> tuple[str, str]:
        kind = value.get("kind")
        if kind not in ("data", "talk"):
            raise ValueError('"kind" must be "data" or "talk"')
        field = "question" if kind == "data" else "reply"
        text = value.get(field)
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f'"{field}" must be a non-empty string')
        if kind == "data" and len(text) > MAX_QUESTION_CHARS:
            raise ValueError(f'"question" is longer than {MAX_QUESTION_CHARS} characters')
        if kind == "data" and WHY.search(text):
            raise ValueError(
                'the question must not ask "why": ask for the breakdown by cause or the '
                "comparison that would show it, or answer in talk if no new data is needed"
            )
        if kind == "talk" and (invented := unsupported(text, known)):
            raise ValueError(f"the reply quotes figures not seen before: {', '.join(invented)}")
        return kind, text.strip()

    request = LLMRequest(model=model, system=system, prompt=prompt, response_schema=REPLY_SCHEMA)
    try:
        (kind, text), calls = generate_json(client, request, check)
    except LLMError as exc:
        if exc.infrastructure or exc.fatal:
            raise
        return Understanding("data", message, note=AS_WRITTEN, calls=tuple(exc.responses))
    if kind == "talk":
        return Understanding("talk", reply=text, calls=tuple(calls))
    # With nothing earlier to refer to, the pipeline gets exactly what was typed.
    return Understanding("data", text if history else message, calls=tuple(calls))
