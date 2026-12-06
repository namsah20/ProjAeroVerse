"""The chat trial: scripted conversations, the counts over their replies and what is written."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from factories import REPO
from fakes import FakeModel
from test_chat import ALL, heard, told
from test_web import client_for, configured, warehouse
from typer.testing import CliRunner

from aeroverse import cli
from aeroverse.chat.narrate import PLAIN, WITHHELD
from aeroverse.chat.trial import (
    Script,
    Trial,
    TurnRecord,
    chosen_scripts,
    load_scripts,
    measure,
    render,
    run_chat_trial,
    run_script,
    run_trial,
    write_trial,
)
from aeroverse.config import RunConfig, load_config
from aeroverse.context.resources import load_resources
from aeroverse.errors import DataError, ValidationError

__all__ = ["warehouse"]  # the module fixture of test_web

SCRIPTS = REPO / "questions/chat_trial.yaml"


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def data(script: str, index: int, text: str, **more: object) -> TurnRecord:
    base: dict[str, object] = {
        "script": script,
        "index": index,
        "message": f"message {script}{index}",
        "kind": "data",
        "question": f"question {script}{index}",
        "status": "ok",
        "columns": ("airline", "rate"),
        "rows": (("Delta", 81.5),),
        "text": text,
    }
    return TurnRecord(**{**base, **more})  # type: ignore[arg-type]


def trial_of(records: list[TurnRecord], scripts: tuple[Script, ...] = ()) -> Trial:
    return Trial("t", "C", "primary", "helper", tuple(records), 0.0123, scripts)


# The script file ------------------------------------------------------------------------------


def test_the_shipped_scripts_load_and_keep_clear_of_the_test_questions() -> None:
    config = load_config(REPO / "configs/extended.yaml")
    scripts = chosen_scripts(config)
    assert len(scripts) >= 20
    assert len({s.id for s in scripts}) == len(scripts)
    assert {s.expect for s in scripts if s.group} <= {"paraphrase", "same"}
    assert len(chosen_scripts(config, limit=3)) == 3


def test_a_script_close_to_a_test_question_is_refused(tmp_path: Path) -> None:
    path = write(
        tmp_path / "s.yaml",
        "scripts:\n  - {id: A1, title: One, messages: ['Which airlines were late in 2025?']}\n",
    )
    assert load_scripts(path, ["How many airports are there?"])[0].id == "A1"
    with pytest.raises(ValidationError, match="too close to a test question"):
        load_scripts(path, ["Which airlines were late in 2025?"])


def test_a_script_file_that_is_wrong_is_refused_with_its_name(tmp_path: Path) -> None:
    twice = write(
        tmp_path / "twice.yaml",
        "scripts:\n  - {id: A1, title: One, messages: [hi]}\n"
        "  - {id: A1, title: Two, messages: [there]}\n",
    )
    with pytest.raises(ValidationError, match="repeated script ids A1"):
        load_scripts(twice)
    for name, text in {
        "empty.yaml": "scripts:\n  - {id: A1, title: One, messages: []}\n",
        "extra.yaml": "scripts:\n  - {id: A1, title: One, messages: [hi], color: red}\n",
        "expect.yaml": "scripts:\n  - {id: A1, title: One, messages: [hi], expect: maybe}\n",
        "nokey.yaml": "other: 1\n",
        "broken.yaml": "scripts: [\n",
    }.items():
        path = write(tmp_path / name, text)
        with pytest.raises(ValidationError, match=name):
            load_scripts(path)
    with pytest.raises(ValidationError, match=r"missing\.yaml"):
        load_scripts(tmp_path / "missing.yaml")


# The counts -----------------------------------------------------------------------------------


def test_the_habits_are_counted_by_fixed_rules() -> None:
    gap = ("only part of the winter is loaded",)
    records = [
        data("S1", 1, "Delta led the field at 81.5 percent.", followups=("Why is that?", "Who?")),
        data(
            "S1",
            2,
            "Delta led the field again.",  # the same opening as the turn before
            followups=("why is that", "What about 2024?"),
            notes=gap,
        ),
        data("S1", 3, "", note=WITHHELD),
        data("S1", 4, "The result is rate: 81.5.", note=PLAIN),
        data("S2", 1, "It is worth noting that Delta led at 81.5.", notes=gap),
        data("S3", 1, "Delta had 81.5 percent only for part of the year.", notes=gap),
        TurnRecord("S3", 2, "boom", "error", error="no database"),
    ]
    habits = measure(trial_of(records))
    assert (habits.turns, habits.data_replies, habits.errors) == (7, 4, 1)
    assert habits.withheld == pytest.approx(33.3)  # two of six data replies
    assert habits.same_opening_as_before == 25.0
    assert habits.stock_phrase == 25.0
    assert habits.repeated_followup == 25.0  # "why is that" was suggested one turn before
    assert habits.gap_turns == 3 and habits.mentions_gap == pytest.approx(33.3)
    assert habits.mean_followups == 1.0
    assert habits.mean_words and habits.mean_words > 4


def test_replies_that_claim_background_are_counted() -> None:
    records = [
        data("S1", 1, "Delta, a hub carrier, led."),
        data("S2", 1, "Delta led.", insights=("Boston is its focus city.",)),
        data("S3", 1, "United followed."),
        data("S4", 1, "Frontier trailed."),
    ]
    assert measure(trial_of(records)).background == 50.0


def test_follow_ups_offered_in_three_conversations_count_as_stock() -> None:
    same = ("What about the cancellation rate?",)
    records = [data(f"S{i}", 1, f"Reply number {i} is here.", followups=same) for i in range(3)]
    records.append(data("S9", 1, "A last reply.", followups=("Which month was worst?",)))
    assert measure(trial_of(records)).stock_followup == 75.0


def test_paraphrases_and_repeats_are_compared_by_figures_and_by_text() -> None:
    scripts = (
        Script(id="P1", title="Words one", messages=("a",), group="p", expect="paraphrase"),
        Script(id="P2", title="Words two", messages=("b",), group="p", expect="paraphrase"),
        Script(id="Q1", title="Other one", messages=("c",), group="q", expect="paraphrase"),
        Script(id="Q2", title="Other two", messages=("d",), group="q", expect="paraphrase"),
        Script(id="R1", title="Again one", messages=("e",), group="r", expect="same"),
        Script(id="R2", title="Again two", messages=("f",), group="r", expect="same"),
        Script(id="N1", title="Alone", messages=("g",)),
    )
    records = [
        data("P1", 1, "One."),
        data("P2", 1, "Two.", rows=(("Delta", 81.50),)),  # same figures
        data("Q1", 1, "Three."),
        data("Q2", 1, "Four.", rows=(("Delta", 70.0),)),  # other figures
        data("R1", 1, "Same words."),
        data("R2", 1, "Same words."),
        data("N1", 1, "Alone."),
    ]
    habits = measure(trial_of(records, scripts))
    assert habits.paraphrases_agree == 50.0
    assert habits.repeats_identical == 100.0
    other = [*records[:5], data("R2", 1, "Other words.")]
    assert measure(trial_of(other, scripts)).repeats_identical == 0.0


def test_a_trial_with_nothing_to_count_has_no_shares() -> None:
    habits = measure(trial_of([]))
    assert (habits.turns, habits.data_replies, habits.withheld) == (0, 0, None)
    assert habits.mean_words is None and habits.mean_followups is None
    only_talk = measure(trial_of([TurnRecord("S1", 1, "hi", "talk", text="Hello.")]))
    assert only_talk.data_replies == 0 and only_talk.stock_phrase is None


# What is written ------------------------------------------------------------------------------


def test_the_transcript_names_what_was_understood_read_and_withheld() -> None:
    scripts = (Script(id="S1", title="A short talk", messages=("a", "b", "c")),)
    records = [
        data(
            "S1",
            1,
            "Delta led.",
            message="Who led?",
            question="Which airline led in 2025?",
            reading="on-time rate",
            insights=("Frontier trailed.",),
            followups=("And 2024?",),
            notes=("2025 is partly loaded",),
        ),
        data("S1", 2, "", note=WITHHELD),
        TurnRecord("S1", 3, "oops", "error", error="database is down"),
    ]
    text = render(trial_of(records, scripts), measure(trial_of(records, scripts)))
    assert text.startswith("# Chat trial: t")
    assert "SQL written by primary; messages read by helper; replies worded by helper." in text
    assert "## S1: A short talk" in text
    assert "- Understood as: Which airline led in 2025?" in text
    assert "- Read as: on-time rate" in text and "- First row of 1: Delta, 81.5" in text
    assert "- Notes on the data: 2025 is partly loaded" in text
    assert "- Reply: Delta led." in text and "- Insight: Frontier trailed." in text
    assert "- Next: And 2024?" in text
    assert f"- ({WITHHELD})" in text
    assert "- Error: database is down" in text
    assert "| Data replies whose wording was left out by the checks | 50.0% |" in text
    assert "| Names the gap when the data lacks part of the time asked | 0.0% (of 1) |" in text


def test_the_counts_and_the_transcripts_are_written_to_a_folder(tmp_path: Path) -> None:
    records = [data("S1", 1, "Delta led.")]
    habits, target = write_trial(trial_of(records), tmp_path / "out")
    assert target == tmp_path / "out/t.md" and target.read_text().startswith("# Chat trial: t")
    lines = (tmp_path / "out/t.jsonl").read_text().splitlines()
    assert [json.loads(line)["text"] for line in lines] == ["Delta led."]
    assert habits.data_replies == 1


# A run ----------------------------------------------------------------------------------------


def test_a_script_goes_through_the_chat_and_keeps_what_each_step_gave(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    config = configured(warehouse, tmp_path)
    assert config.web is not None
    script = Script(id="S1", title="One message", messages=("How many flights?",))
    reply = told("There were 4 flights.", (), ("Which airline flew most?",))
    client = client_for(config, FakeModel(heard("q"), ALL, reply))
    (record,) = run_script(
        script,
        setup=config.web.chat.setup,
        model=config.web.chat.model,
        config=config,
        client=client,
        resources=load_resources(config),
    )
    assert (record.kind, record.status, record.text) == ("data", "ok", "There were 4 flights.")
    assert record.followups == ("Which airline flew most?",) and record.rows
    assert record.question and record.reading and record.columns


def test_an_error_ends_only_its_message_and_a_silent_chat_is_an_error(
    warehouse: RunConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = configured(warehouse, tmp_path)
    assert config.web is not None
    calls: list[str] = []

    def converse(message: str, *args: object, **kwargs: object) -> Iterator[object]:
        calls.append(message)
        if message == "first":
            raise DataError("the database is gone")
        return iter(())  # no reply at all

    monkeypatch.setattr("aeroverse.chat.trial.converse", converse)
    script = Script(id="S1", title="Two messages", messages=("first", "second"))
    first, second = run_script(
        script,
        setup=config.web.chat.setup,
        model="m",
        config=config,
        client=client_for(config, FakeModel()),
        resources=load_resources(config),
    )
    assert calls == ["first", "second"]
    assert (first.kind, first.error) == ("error", "the database is gone")
    assert (second.kind, second.error) == ("error", "no reply")


def test_a_trial_over_a_limited_set_of_scripts_is_run_and_written(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    config = configured(warehouse, tmp_path)
    reply = told("There were 4 flights.")
    client = client_for(config, FakeModel(heard("q"), ALL, reply))
    trial, habits, target = run_chat_trial(config, label="smoke", limit=1, client=client)
    assert target == config.paths.results_dir / config.name / "chat_trial/smoke.md"
    assert target.is_file() and target.with_suffix(".jsonl").is_file()
    assert len(trial.scripts) == 1 and habits.turns == len(trial.scripts[0].messages)
    assert trial.setup == config.web.chat.setup.value  # type: ignore[union-attr]
    assert trial.writer_model == config.web.chat.writer  # type: ignore[union-attr]


def test_a_config_without_a_web_section_cannot_run_a_trial(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    bare = configured(warehouse, tmp_path).model_copy(update={"web": None})
    script = Script(id="S1", title="Only one", messages=("hi",))
    with pytest.raises(ValidationError, match="no web section"):
        chosen_scripts(bare)
    client = client_for(bare, FakeModel())
    resources = load_resources(bare)
    with pytest.raises(ValidationError, match="no web section"):
        run_trial([script], label="x", config=bare, client=client, resources=resources)
    with pytest.raises(ValidationError, match="no web section"):
        run_script(
            script,
            setup=configured(warehouse, tmp_path).web.chat.setup,  # type: ignore[union-attr]
            model="m",
            config=bare,
            client=client,
            resources=resources,
        )


def test_the_command_counts_the_conversations_without_a_call() -> None:
    config = str(REPO / "configs/extended.yaml")
    result = CliRunner().invoke(cli.app, ["chat-trial", "--config", config, "--dry-run"])
    assert result.exit_code == 0, result.output
    assert result.output.startswith("dry run: ") and " conversations, " in result.output
    limited = CliRunner().invoke(
        cli.app, ["chat-trial", "--config", config, "--dry-run", "--limit", "2"]
    )
    assert limited.output.startswith("dry run: 2 conversations, ")
