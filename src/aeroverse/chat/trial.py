"""Run scripted conversations through the chat and measure how its replies read.

A script is a short conversation: the messages one person types in a row. Each goes through the
same ``converse`` the web app uses, with the history of the script so far. What comes back is
written down and measured with fixed rules: does a reply open like an earlier one, does it use a
stock phrase, does it suggest a question that was already asked, does it mention a gap in the
data when there is one, and do different wordings of one question give the same figures. The rules
cannot judge whether a reply is good; they count the habits that make a chat feel canned. The
transcripts are written beside the counts so that a person can read them.

The scripts are written by hand and kept apart from the test questions: a message that comes
close to one of them is refused, so that nothing here can be tuned on the frozen set.
"""

import json
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import pydantic
import yaml
from rapidfuzz import fuzz

from aeroverse.chat.flow import Answered, Reply, Understood, converse
from aeroverse.chat.narrate import PLAIN, UNREACHABLE, WITHHELD
from aeroverse.chat.understand import Exchange
from aeroverse.chat.wording import alike, background_claims, normal, opening, stock_phrases
from aeroverse.config import RunConfig, Setup
from aeroverse.context.builders import Resources
from aeroverse.context.resources import load_resources
from aeroverse.errors import AeroVerseError, ValidationError
from aeroverse.evalx.questions import load_questions
from aeroverse.llm.client import LLMClient, build_client
from aeroverse.logging import get_logger
from aeroverse.pipeline.columns import plain
from aeroverse.pipeline.coverage import coverage_notes

log = get_logger(__name__)

TOO_CLOSE_TO_A_TEST_QUESTION = 85
# Words with which a reply tells that part of the asked time or data is missing.
GAP_WORDS = ("only", "partly", "partial", "not in the data", "no flights", "incomplete", "missing")


class _Strict(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid", frozen=True)


class Script(_Strict):
    id: str = pydantic.Field(pattern=r"^[A-Za-z0-9_-]+$")
    title: str = pydantic.Field(min_length=3)
    messages: tuple[str, ...] = pydantic.Field(min_length=1)
    # Scripts with one group ask the same thing in different words, or the same words again.
    group: str | None = None
    # "paraphrase": the first data turns must give the same figures; "same": the same replies.
    expect: str | None = pydantic.Field(default=None, pattern=r"^(paraphrase|same)$")


def load_scripts(path: Path, forbidden: Iterable[str] = ()) -> list[Script]:
    """Read the scripts and refuse any that repeats a test question or reuses an id."""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        scripts = [Script.model_validate(item) for item in raw["scripts"]]
    except (OSError, yaml.YAMLError, KeyError, TypeError, pydantic.ValidationError) as exc:
        raise ValidationError(f"invalid conversation scripts {path}: {exc}") from exc
    repeated = sorted(k for k, n in Counter(s.id for s in scripts).items() if n > 1)
    if repeated:
        raise ValidationError(f"{path}: repeated script ids {', '.join(repeated)}")
    held = list(forbidden)
    for script in scripts:
        for message in script.messages:
            for question in held:
                if fuzz.token_sort_ratio(message, question) >= TOO_CLOSE_TO_A_TEST_QUESTION:
                    raise ValidationError(
                        f"{path}: script {script.id} message {message!r} is too close to a test "
                        f"question ({question!r}); the test set is never used for tuning"
                    )
    return scripts


@dataclass(frozen=True)
class TurnRecord:
    script: str
    index: int
    message: str
    kind: str  # "data", "talk" or "error"
    question: str = ""
    reading: str = ""
    status: str = ""
    columns: tuple[str, ...] = ()
    rows: tuple[tuple[Any, ...], ...] = ()
    notes: tuple[str, ...] = ()  # what the question asks for that the data does not hold
    text: str = ""
    insights: tuple[str, ...] = ()
    followups: tuple[str, ...] = ()
    note: str = ""
    error: str = ""
    cost_usd: float = 0.0


@dataclass(frozen=True)
class Trial:
    label: str
    setup: str
    model: str
    helper_model: str
    records: tuple[TurnRecord, ...]
    spent_usd: float
    scripts: tuple[Script, ...] = field(default=())
    writer_model: str = ""


def run_script(
    script: Script,
    *,
    setup: Setup,
    model: str,
    config: RunConfig,
    client: LLMClient,
    resources: Resources,
) -> list[TurnRecord]:
    """Send the messages of one script in order. An error ends that message, not the trial."""
    if config.web is None:
        raise ValidationError("the run config has no web section, which holds the chat settings")
    chat = config.web.chat
    months = config.source.months()
    history: list[Exchange] = []
    records: list[TurnRecord] = []
    for index, message in enumerate(script.messages, start=1):
        spent = client.spent_usd
        result = None
        understood = ""
        reply: Reply | None = None
        try:
            for event in converse(
                message,
                history,
                setup=setup,
                model=model,
                chat=chat,
                config=config,
                client=client,
                resources=resources,
            ):
                if isinstance(event, Understood):
                    understood = event.question
                elif isinstance(event, Answered):
                    result = event.result
                elif isinstance(event, Reply):
                    reply = event
        except AeroVerseError as exc:
            records.append(TurnRecord(script.id, index, message, "error", error=str(exc)[:300]))
            continue
        if reply is None:
            records.append(TurnRecord(script.id, index, message, "error", error="no reply"))
            continue
        rows = tuple(tuple(plain(cell) for cell in row) for row in result.rows) if result else ()
        columns = tuple(result.columns) if result else ()
        records.append(
            TurnRecord(
                script=script.id,
                index=index,
                message=message,
                kind=reply.kind,
                question=understood or reply.question,
                reading=result.reading if result else "",
                status=result.status.value if result else "",
                columns=columns,
                rows=rows,
                notes=coverage_notes(understood, months) if understood else (),
                text=reply.text,
                insights=reply.insights,
                followups=reply.followups,
                note=reply.note,
                cost_usd=round(client.spent_usd - spent, 6),
            )
        )
        history.append(
            Exchange(
                message=message,
                question=reply.question,
                reading=result.reading if result else "",
                columns=columns,
                rows=rows,
                reply=reply.text,
                insights=reply.insights,
                followups=reply.followups,
            )
        )
    return records


def run_trial(
    scripts: Sequence[Script],
    *,
    label: str,
    config: RunConfig,
    client: LLMClient,
    resources: Resources,
) -> Trial:
    if config.web is None:
        raise ValidationError("the run config has no web section, which holds the chat settings")
    chat = config.web.chat
    start = client.spent_usd
    records: list[TurnRecord] = []
    for script in scripts:
        log.info("trial_script", extra={"script": script.id, "messages": len(script.messages)})
        records += run_script(
            script,
            setup=chat.setup,
            model=chat.model,
            config=config,
            client=client,
            resources=resources,
        )
    return Trial(
        label=label,
        setup=chat.setup.value,
        model=chat.model,
        helper_model=chat.helper_model,
        writer_model=chat.writer,
        records=tuple(records),
        spent_usd=round(client.spent_usd - start, 4),
        scripts=tuple(scripts),
    )


# What is counted ----------------------------------------------------------------------------


def said(record: TurnRecord) -> str:
    return " ".join([record.text, *record.insights])


@dataclass(frozen=True)
class Habits:
    """Counts over the replies of a trial. Shares are in percent, ``None`` when nothing counts."""

    turns: int
    data_replies: int
    errors: int
    withheld: float | None  # data replies whose wording was left out by the checks
    same_opening_as_before: float | None  # opens like an earlier reply of the same conversation
    distinct_openings: float | None  # different openings among all data replies
    stock_phrase: float | None  # replies with a stock phrase
    background: float | None  # replies that claim what the data does not hold (a hub, say)
    repeated_followup: float | None  # follow-ups that ask what was asked before
    stock_followup: float | None  # follow-ups offered after 3 or more different questions
    mentions_gap: float | None  # replies to questions with a gap in the data that name it
    gap_turns: int
    paraphrases_agree: float | None  # groups of paraphrases that give the same figures
    repeats_identical: float | None  # groups asked twice that gave the same reply
    mean_followups: float | None
    mean_words: float | None


def _share(hits: int, of: int) -> float | None:
    return round(100 * hits / of, 1) if of else None


def _figures(record: TurnRecord) -> list[Any]:
    return [
        [round(cell, 2) if isinstance(cell, float) else cell for cell in row] for row in record.rows
    ]


def measure(trial: Trial) -> Habits:
    records = trial.records
    answered = [r for r in records if r.kind == "data"]  # every data reply, written or not
    data = [r for r in answered if r.text and r.note != PLAIN]  # worded by the model
    by_script: dict[str, list[TurnRecord]] = {}
    for record in records:
        by_script.setdefault(record.script, []).append(record)

    same_opening = 0
    follow_total = 0
    repeated_follow = 0
    follow_in_scripts: dict[str, set[str]] = {}
    for turns in by_script.values():
        asked: list[str] = []
        openings: list[str] = []
        suggested: list[str] = []
        for record in turns:
            if record.kind == "error":
                continue
            if record.text and record.kind == "data":
                if opening(record.text) in openings:
                    same_opening += 1
                openings.append(opening(record.text))
            for follow in record.followups:
                follow_total += 1
                if any(alike(follow, earlier) for earlier in [*asked, *suggested]):
                    repeated_follow += 1
                follow_in_scripts.setdefault(normal(follow), set()).add(record.script)
            suggested += list(record.followups)
            asked += [record.message, record.question]

    stock_followups = sum(
        1
        for turn in records
        for follow in turn.followups
        if len(follow_in_scripts[normal(follow)]) >= 3
    )
    with_gap = [r for r in data if r.notes]
    mentioned = sum(1 for r in with_gap if any(w in said(r).lower() for w in GAP_WORDS))

    groups: dict[str, list[Script]] = {}
    for script in trial.scripts:
        if script.group:
            groups.setdefault(script.group, []).append(script)
    agree = total_paraphrase = identical = total_same = 0
    for members in groups.values():
        first = [
            next((r for r in by_script.get(s.id, []) if r.kind == "data" and r.rows), None)
            for s in members
        ]
        if members[0].expect == "paraphrase" and all(first):
            total_paraphrase += 1
            agree += all(_figures(r) == _figures(first[0]) for r in first[1:])  # type: ignore[arg-type]
        if members[0].expect == "same":
            total_same += 1
            texts = [tuple(r.text for r in by_script.get(s.id, [])) for s in members]
            identical += all(t == texts[0] for t in texts[1:])

    data_replies = len(data)
    return Habits(
        turns=len(records),
        data_replies=data_replies,
        errors=sum(r.kind == "error" for r in records),
        withheld=_share(
            sum(r.note in (WITHHELD, UNREACHABLE, PLAIN) for r in answered), len(answered)
        ),
        same_opening_as_before=_share(same_opening, data_replies),
        distinct_openings=_share(len({opening(r.text) for r in data}), data_replies),
        stock_phrase=_share(sum(bool(stock_phrases(said(r))) for r in data), data_replies),
        background=_share(sum(bool(background_claims(said(r))) for r in data), data_replies),
        repeated_followup=_share(repeated_follow, follow_total),
        stock_followup=_share(stock_followups, follow_total),
        mentions_gap=_share(mentioned, len(with_gap)),
        gap_turns=len(with_gap),
        paraphrases_agree=_share(agree, total_paraphrase),
        repeats_identical=_share(identical, total_same),
        mean_followups=(
            round(sum(len(r.followups) for r in data) / data_replies, 2) if data_replies else None
        ),
        mean_words=(
            round(sum(len(said(r).split()) for r in data) / data_replies, 1)
            if data_replies
            else None
        ),
    )


# What is written ----------------------------------------------------------------------------

HABIT_LABELS = (
    ("data_replies", "Replies with a written answer", ""),
    ("errors", "Messages that ended in an error", ""),
    ("withheld", "Data replies whose wording was left out by the checks", "%"),
    ("same_opening_as_before", "Opens like an earlier reply of the conversation", "%"),
    ("distinct_openings", "Different openings among all replies", "%"),
    ("stock_phrase", "Uses a stock phrase", "%"),
    ("background", "Claims background the data does not hold", "%"),
    ("repeated_followup", "Follow-ups that ask what was asked before", "%"),
    ("stock_followup", "Follow-ups offered in 3 or more conversations", "%"),
    ("mentions_gap", "Names the gap when the data lacks part of the time asked", "%"),
    ("paraphrases_agree", "Paraphrases that give the same figures", "%"),
    ("repeats_identical", "Repeated questions that give the same reply", "%"),
    ("mean_followups", "Follow-ups per reply", ""),
    ("mean_words", "Words per reply, with insights", ""),
)


def habits_table(habits: Habits) -> list[str]:
    lines = ["| What | Value |", "| --- | --- |"]
    for name, text, unit in HABIT_LABELS:
        value = getattr(habits, name)
        shown = "n/a" if value is None else f"{value}{unit}"
        if name == "mentions_gap":
            shown += f" (of {habits.gap_turns})"
        lines.append(f"| {text} | {shown} |")
    return lines


def render(trial: Trial, habits: Habits) -> str:
    lines = [
        f"# Chat trial: {trial.label}",
        "",
        f"Setup {trial.setup}; SQL written by {trial.model}; messages read by "
        f"{trial.helper_model}; replies worded by {trial.writer_model or trial.helper_model}. "
        f"{len(trial.scripts)} conversations, {habits.turns} messages. "
        f"Spent now: ${trial.spent_usd:.4f}.",
        "",
        *habits_table(habits),
        "",
        "The counts are fixed rules over the replies; they say nothing about whether a reply is "
        "right or good. Read the transcripts below for that.",
    ]
    titles = {s.id: s.title for s in trial.scripts}
    current = None
    for record in trial.records:
        if record.script != current:
            current = record.script
            lines += ["", f"## {current}: {titles.get(current, '')}"]
        lines += ["", f"**{record.index}. {record.message}**"]
        if record.kind == "error":
            lines.append(f"- Error: {record.error}")
            continue
        if record.kind == "data":
            if record.question and normal(record.question) != normal(record.message):
                lines.append(f"- Understood as: {record.question}")
            if record.reading:
                lines.append(f"- Read as: {record.reading}")
            if record.rows:
                shown = ", ".join(map(str, record.rows[0]))
                lines.append(f"- First row of {len(record.rows)}: {shown}")
        lines += [f"- Notes on the data: {n}" for n in record.notes]
        lines.append(f"- Reply: {record.text}" if record.text else f"- ({record.note})")
        lines += [f"- Insight: {i}" for i in record.insights]
        lines += [f"- Next: {f}" for f in record.followups]
        if record.note and record.text:
            lines.append(f"- Note: {record.note}")
    return "\n".join(lines) + "\n"


def write_trial(trial: Trial, directory: Path) -> tuple[Habits, Path]:
    habits = measure(trial)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{trial.label}.md").write_text(render(trial, habits), encoding="utf-8")
    with (directory / f"{trial.label}.jsonl").open("w", encoding="utf-8") as handle:
        for record in trial.records:
            handle.write(json.dumps(asdict(record), ensure_ascii=False) + "\n")
    return habits, directory / f"{trial.label}.md"


def chosen_scripts(config: RunConfig, limit: int | None = None) -> list[Script]:
    """The scripts of the config, none of which may come close to a test question."""
    if config.web is None:
        raise ValidationError("the run config has no web section, which holds the chat settings")
    forbidden = [q.question for q in load_questions(config.paths.questions_file)]
    scripts = load_scripts(config.web.chat.trial_file, forbidden)
    return scripts[:limit] if limit else scripts


def run_chat_trial(
    config: RunConfig, *, label: str, limit: int | None = None, client: LLMClient | None = None
) -> tuple[Trial, Habits, Path]:
    """Run the scripts with real calls (new replies go to the side cache, as in the web app)."""
    scripts = chosen_scripts(config, limit)
    client = client or build_client(
        config.llm,
        config.paths.cache_dir,
        config.paths.cache_archive,
        config.paths.adhoc_cache_dir,
    )
    trial = run_trial(
        scripts, label=label, config=config, client=client, resources=load_resources(config)
    )
    habits, target = write_trial(trial, config.paths.results_dir / config.name / "chat_trial")
    return trial, habits, target
