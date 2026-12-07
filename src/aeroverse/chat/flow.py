"""One message of a conversation, step by step: understand, look up, word the result."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from aeroverse.chat.narrate import definitions, narrate, other_readings
from aeroverse.chat.understand import Exchange, understand
from aeroverse.chat.widen import measure_names, widen
from aeroverse.config import AnsweringConfig, ChatConfig, RunConfig, Setup
from aeroverse.context.builders import Resources
from aeroverse.llm.client import LLMClient, LLMResponse
from aeroverse.pipeline.answer import Result, Status, answer
from aeroverse.pipeline.columns import plain
from aeroverse.pipeline.coverage import coverage_notes

NOTHING_FOUND = "Nothing in the data matched that question."
REFUSED = "I can't answer that from this data."
FAILED = (
    "I couldn't turn that into a query that runs. Try naming the year, airline or airport, "
    "or asking for one measure at a time."
)


@dataclass(frozen=True)
class Step:
    name: str  # "understanding", "querying" or "writing"


@dataclass(frozen=True)
class Understood:
    question: str
    rewritten: bool  # the question differs from what was typed


@dataclass(frozen=True)
class Answered:
    result: Result
    widened_from: str = ""  # the query as the model wrote it, when the chat ran a wider one


@dataclass(frozen=True)
class Reply:
    """The assistant's side of one turn."""

    kind: str  # "data" or "talk"
    question: str
    rewritten: bool
    text: str
    insights: tuple[str, ...] = ()
    followups: tuple[str, ...] = ()
    note: str = ""
    cost_usd: float = 0.0  # of reading the message and wording the reply, not of the query


Event = Step | Understood | Answered | Reply


def data_years(config: RunConfig) -> list[int]:
    years: set[int] = set()
    for period in config.source.periods:
        years.update(range(int(period.start[:4]), int(period.end[:4]) + 1))
    return sorted(years)


def _paid(calls: Sequence[LLMResponse]) -> float:
    return sum(call.cost_usd for call in calls if not call.cached)


def _same(first: str, second: str) -> bool:
    return " ".join(first.lower().split()) == " ".join(second.lower().split())


def converse(
    message: str,
    history: Sequence[Exchange],
    *,
    setup: Setup,
    model: str,
    chat: ChatConfig,
    config: RunConfig,
    client: LLMClient,
    resources: Resources,
) -> Iterator[Event]:
    """Yield each step as it happens; the last event is the Reply.

    Raises LLMError when the model cannot be reached before there is anything to show.
    """
    years = data_years(config)
    yield Step("understanding")
    recent = list(history)[-chat.history_turns :] if chat.history_turns else []
    heard = understand(message, recent, client=client, model=chat.helper_model, years=years)
    if heard.kind == "talk":
        yield Reply("talk", "", False, heard.reply, cost_usd=_paid(heard.calls))
        return

    rewritten = not _same(heard.question, message)
    yield Understood(heard.question, rewritten)
    yield Step("querying")
    answering = AnsweringConfig(refusal=chat.refusal, check_columns=config.answering.check_columns)
    result = answer(
        heard.question,
        setup,
        model,
        config=config.model_copy(update={"answering": answering}),
        client=client,
        resources=resources,
    )
    # A pick by a measure is run again with the measure and the runners-up, to show the figure.
    wider = widen(
        result,
        names=measure_names(resources.layers.get(setup)),
        database=config.paths.database,
        limits=config.limits,
    )
    if wider is not None:
        yield Answered(wider, widened_from=result.sql)
        result = wider
    else:
        yield Answered(result)
    leading = wider is not None

    def reply(text: str, **more: object) -> Reply:
        more.setdefault("note", heard.note)
        more.setdefault("cost_usd", _paid(heard.calls))
        return Reply("data", heard.question, rewritten, text, **more)

    if result.status is Status.REFUSED:
        yield reply(f"{REFUSED} {result.refusal}")
    elif result.status is not Status.OK:
        yield reply(FAILED)
    elif all(cell is None for row in result.rows for cell in row):
        yield reply(NOTHING_FOUND)
    else:
        yield Step("writing")
        # A rewritten question follows up on the conversation, so its result can be compared.
        before = recent[-1] if rewritten and recent and recent[-1].rows else None
        told = narrate(
            heard.question,
            result.reading,
            result.columns,
            [[plain(cell) for cell in row] for row in result.rows],
            truncated=result.truncated,
            leading=leading,
            meanings=definitions(resources.layers.get(setup), result.used_ids),
            before=before,
            earlier=recent,
            cautions=coverage_notes(heard.question, config.source.months()),
            readings=other_readings(resources.layers.get(setup), result.used_ids),
            client=client,
            model=chat.writer,
            years=years,
            max_rows=chat.narrate_rows,
        )
        yield reply(
            told.text,
            insights=told.insights,
            followups=told.followups,
            note=" ".join(filter(None, [heard.note, told.note])),
            cost_usd=_paid((*heard.calls, *told.calls)),
        )
