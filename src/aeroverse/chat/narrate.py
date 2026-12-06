"""Word a result for the reader, and keep the wording only if its figures hold up."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from aeroverse.chat.facts import changes, facts, known_numbers, unsupported
from aeroverse.chat.understand import Exchange, instructions
from aeroverse.errors import LLMError
from aeroverse.layer.spec import Layer
from aeroverse.llm.client import LLMClient, LLMRequest, LLMResponse, generate_json

MAX_INSIGHTS = 2
MAX_FOLLOWUPS = 3
WITHHELD = (
    "I left out the written summary: the model's text did not pass the check against the result."
)
UNREACHABLE = "The written summary is missing because the model could not be reached."

REPLY_SCHEMA = json.dumps(
    {
        "type": "object",
        "properties": {
            "answer": {"type": "string"},
            "insights": {"type": "array", "items": {"type": "string"}},
            "followups": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["answer", "insights", "followups"],
    }
)


@dataclass(frozen=True)
class Narration:
    text: str = ""
    insights: tuple[str, ...] = ()
    followups: tuple[str, ...] = ()
    note: str = ""
    calls: tuple[LLMResponse, ...] = ()


def definitions(layer: Layer | None, used: Sequence[str]) -> list[str]:
    """What the metrics, dimensions and rules in the context mean."""
    if layer is None:
        return []
    entries = (*layer.metrics, *layer.dimensions, *layer.rules)
    return [f"{e.name}: {e.description}" for e in entries if e.name in used]


def _strings(value: Any, field: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f'"{field}" must be a list of strings')
    return [item.strip() for item in value if item.strip()]


def narrate(
    question: str,
    reading: str,
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    *,
    truncated: bool,
    meanings: Sequence[str],
    before: Exchange | None = None,
    client: LLMClient,
    model: str,
    years: Sequence[int],
    max_rows: int,
) -> Narration:
    """``rows`` must already be plain values. A summary that fails is left out, never guessed.

    ``before`` is the earlier result this question follows up on, for comparison.
    """
    computed = facts(columns, rows, truncated=truncated)
    if before is not None:
        computed += changes(before.question, before.columns, before.rows, columns, rows)
    shown = rows[:max_rows]
    parts = [
        f"Question: {question}",
        f"Read as: {reading or 'not stated'}",
        f"Result columns: {', '.join(columns)}",
        *(json.dumps(list(row)) for row in shown),
        f"{len(rows)} rows in the result" + (", cut off at the row limit." if truncated else "."),
    ]
    if len(shown) < len(rows):
        parts.append(f"Only the first {len(shown)} rows are shown above.")
    if computed:
        parts.append("Computed facts:\n" + "\n".join(f"- {f.text}" for f in computed))
    if meanings:
        parts.append("What the terms mean:\n" + "\n".join(f"- {m}" for m in meanings))
    texts = [question, reading, *meanings, *(str(year) for year in years)]
    if before is not None:
        texts.append(before.question)
    known = known_numbers(rows, texts)
    known += [float(value) for fact in computed for value in fact.values]
    known.append(float(len(rows)))

    def check(value: dict[str, Any]) -> tuple[str, list[str], list[str]]:
        answer = value.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError('"answer" must be a non-empty string')
        insights = _strings(value.get("insights"), "insights")[:MAX_INSIGHTS]
        followups = _strings(value.get("followups"), "followups")
        invented = unsupported(" \n".join([answer, *insights]), known, row_count=len(rows))
        if invented:
            raise ValueError(
                f"these figures are not in the result: {', '.join(invented)}. Quote only "
                "figures from the rows and the computed facts"
            )
        # A follow-up is a question, but it must not smuggle in a figure either.
        followups = [f for f in followups if not unsupported(f, known, row_count=100)]
        return answer.strip(), insights, followups[:MAX_FOLLOWUPS]

    request = LLMRequest(
        model=model,
        system=instructions("narrate.txt", years),
        prompt="\n".join(parts),
        response_schema=REPLY_SCHEMA,
    )
    try:
        (answer, insights, followups), calls = generate_json(client, request, check)
    except LLMError as exc:
        note = UNREACHABLE if exc.infrastructure else WITHHELD
        return Narration(note=note, calls=tuple(getattr(exc, "responses", ())))
    return Narration(answer, tuple(insights), tuple(followups), calls=tuple(calls))
