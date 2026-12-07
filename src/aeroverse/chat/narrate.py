"""Word a result for the reader, and keep the wording only if its figures hold up."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from aeroverse.chat.facts import (
    changes,
    facts,
    known_numbers,
    plain_statement,
    shape,
    unsupported,
)
from aeroverse.chat.understand import Exchange, instructions
from aeroverse.chat.wording import (
    background_claims,
    column_names,
    new_ones,
    opening,
    stock_phrases,
)
from aeroverse.errors import LLMError
from aeroverse.layer.spec import Layer, Metric
from aeroverse.llm.client import LLMClient, LLMRequest, LLMResponse, generate_json

MAX_INSIGHTS = 2
MAX_FOLLOWUPS = 3
MAX_ANSWER_WORDS = 80  # the prompt asks for 60
EARLIER_TURNS = 3  # earlier replies shown, so that the next one does not repeat them
WITHHELD = (
    "I left out the written summary: the model's text did not pass the check against the result."
)
PLAIN = (
    "The model's summary did not pass the check against the result, so this is the plain result."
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


def other_readings(layer: Layer | None, used: Sequence[str]) -> list[str]:
    """What each metric in the context is taken over, and the readings the layer set aside."""
    if layer is None:
        return []
    found = []
    for entry in layer.metrics:
        if entry.name not in used or not isinstance(entry, Metric):
            continue
        over = f"taken over: {entry.denominator}" if entry.denominator else ""
        others = "; ".join(entry.alternatives)
        if others:
            others = f"other readings: {others}"
        if over or others:
            found.append(f"{entry.name}: " + ". ".join(filter(None, [over, others])))
    return found


def _strings(value: Any, field: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f'"{field}" must be a list of strings')
    return [item.strip() for item in value if item.strip()]


def _earlier(earlier: Sequence[Exchange]) -> list[str]:
    lines = []
    said_before = [turn for turn in earlier if turn.reply.strip()]
    for turn in said_before[-EARLIER_TURNS:]:
        asked = turn.question or turn.message
        said = " ".join([turn.reply, *turn.insights]).strip()
        if said:
            lines.append(f"- Asked: {asked}\n  Replied: {said}")
    return lines


def narrate(
    question: str,
    reading: str,
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    *,
    truncated: bool,
    leading: bool = False,
    meanings: Sequence[str],
    before: Exchange | None = None,
    earlier: Sequence[Exchange] = (),
    cautions: Sequence[str] = (),
    readings: Sequence[str] = (),
    client: LLMClient,
    model: str,
    years: Sequence[int],
    max_rows: int,
) -> Narration:
    """``rows`` must already be plain values. A summary that fails is left out, never guessed.

    ``before`` is the earlier result this question follows up on, for comparison. ``earlier`` are
    the turns so far: what was said is not said again, and what was asked is not suggested again.
    ``cautions`` are gaps in the data for this question that the reply must name. ``leading``
    says the rows are only the first ones of a longer ranking, so they add up to no whole.
    """
    computed = facts(columns, rows, truncated=truncated or leading)
    if before is not None:
        computed += changes(before.question, before.columns, before.rows, columns, rows)
    shown = rows[:max_rows]
    parts = [
        f"Question: {question}",
        f"Read as: {reading or 'not stated'}",
        f"Shape of the result: {shape(columns, rows)}",
        f"Result columns: {', '.join(columns)}",
        *(json.dumps(list(row)) for row in shown),
        f"{len(rows)} rows in the result" + (", cut off at the row limit." if truncated else "."),
    ]
    if len(shown) < len(rows):
        parts.append(f"Only the first {len(shown)} rows are shown above.")
    if leading:
        parts.append(
            "These are only the leading rows of a longer ranking: they add up to no whole, so say "
            "nothing about their total or the share of any of them."
        )
    if computed:
        parts.append("Computed facts:\n" + "\n".join(f"- {f.text}" for f in computed))
    if cautions:
        parts.append(
            "Cautions (name them in the answer):\n" + "\n".join(f"- {c}" for c in cautions)
        )
    if meanings:
        parts.append("What the terms mean:\n" + "\n".join(f"- {m}" for m in meanings))
    if readings:
        parts.append("Other readings of the terms:\n" + "\n".join(f"- {r}" for r in readings))
    said = _earlier(earlier)
    if said:
        parts.append("Already said in this conversation:\n" + "\n".join(said))
    asked = [
        text for turn in earlier for text in (turn.message, turn.question, *turn.followups) if text
    ]
    texts = [question, reading, *meanings, *cautions, *(str(year) for year in years)]
    # Figures an earlier reply of this conversation gave were checked against their own result.
    texts += [turn.reply for turn in earlier if turn.reply]
    if before is not None:
        texts.append(before.question)
    known = known_numbers(rows, texts)
    known += [float(value) for fact in computed for value in fact.values]
    known.append(float(len(rows)))
    openings = {opening(turn.reply) for turn in earlier if turn.reply}
    # A repeated opening is asked to change on the first try only: a style rule must not be the
    # reason that a reply is withheld, since there is one repair and a content rule may need it.
    tries = 0

    def check(value: dict[str, Any]) -> tuple[str, list[str], list[str]]:
        nonlocal tries
        tries += 1
        answer = value.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError('"answer" must be a non-empty string')
        answer = answer.strip()
        insights = _strings(value.get("insights"), "insights")
        followups = _strings(value.get("followups"), "followups")
        written = " \n".join([answer, *insights])
        invented = unsupported(written, known, row_count=len(rows))
        if invented:
            raise ValueError(
                f"these figures are not in the result: {', '.join(invented)}. Quote only "
                "figures from the rows and the computed facts"
            )
        if names := column_names(" ".join([written, *followups])):
            raise ValueError(f"write {', '.join(names)} as plain words, as a person would say it")
        if stock := stock_phrases(written):
            raise ValueError(f"leave out the stock phrase {stock[0]!r} and say the point")
        if claims := background_claims(written):
            raise ValueError(
                f"leave out {claims[0]!r}: the result does not say it, so add no background"
            )
        if len(answer.split()) > MAX_ANSWER_WORDS:
            raise ValueError(f"the answer is longer than {MAX_ANSWER_WORDS} words; shorten it")
        if opening(answer) in openings and tries == 1:
            raise ValueError(
                f"the answer opens with {opening(answer)!r} like an earlier reply; "
                "start with something that fits this question"
            )
        # An insight that says the answer again, or another insight, is dropped, not repaired.
        insights = new_ones(insights, [answer])[:MAX_INSIGHTS]
        # A follow-up is a question, but it must not smuggle in a figure, nor ask what was asked.
        followups = [f for f in followups if not unsupported(f, known, row_count=100)]
        followups = new_ones(followups, asked)
        return answer, insights, followups[:MAX_FOLLOWUPS]

    request = LLMRequest(
        model=model,
        system=instructions("narrate.txt", years),
        prompt="\n".join(parts),
        response_schema=REPLY_SCHEMA,
    )
    try:
        (answer, insights, followups), calls = generate_json(client, request, check)
    except LLMError as exc:
        calls = tuple(getattr(exc, "responses", ()))
        if exc.infrastructure:
            return Narration(note=UNREACHABLE, calls=calls)
        plain = plain_statement(columns, rows)
        return Narration(plain, note=PLAIN if plain else WITHHELD, calls=calls)
    return Narration(answer, tuple(insights), tuple(followups), calls=tuple(calls))
