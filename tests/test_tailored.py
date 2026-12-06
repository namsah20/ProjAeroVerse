"""Replies that fit their own result: what the wording step is given and what it must pass."""

import json
from pathlib import Path

import pytest
import yaml
from factories import REPO
from fakes import FakeModel
from test_chat import ALL, HELPER, heard, query, told
from test_web import MODEL, browser, client_for, configured, warehouse

from aeroverse.chat.facts import plain_statement, shape
from aeroverse.chat.flow import converse
from aeroverse.chat.narrate import (
    PLAIN,
    UNREACHABLE,
    WITHHELD,
    Narration,
    narrate,
    other_readings,
)
from aeroverse.chat.understand import Exchange, instructions, understand
from aeroverse.chat.wording import (
    alike,
    background_claims,
    column_names,
    new_ones,
    opening,
    stock_phrases,
)
from aeroverse.config import RunConfig, load_config
from aeroverse.context.resources import load_resources
from aeroverse.errors import ValidationError
from aeroverse.layer.spec import Layer, Metric
from aeroverse.llm.cache import ResponseCache
from aeroverse.llm.client import LLMClient, TransportError

__all__ = ["warehouse"]  # the module fixture of test_web

RANKING = (["airline", "on_time_rate"], [["Delta", 81.5], ["United", 79.0], ["Frontier", 61.2]])


def word(model: FakeModel, tmp_path: Path, **more: object) -> Narration:
    columns, rows = more.pop("result", RANKING)  # type: ignore[misc]
    client = LLMClient(
        load_config(REPO / "configs/final.yaml").llm,
        ResponseCache(tmp_path / "cache"),
        model,
        sleep=lambda _: None,
    )
    return narrate(
        "Which airline was best?",
        "on-time arrivals of completed flights",
        columns,
        rows,
        truncated=False,
        meanings=(),
        client=client,
        model=HELPER,
        years=[2024, 2025],
        max_rows=40,
        **more,  # type: ignore[arg-type]
    )


GOOD = told(
    "Delta led at 81.5 percent, 2.5 points ahead of United.",
    ("Frontier trailed at 61.2 percent.",),
    ("Which airline cancelled the most?", "What were Delta's main causes of delay?"),
)


def test_the_wording_is_given_the_shape_the_cautions_and_what_was_said(tmp_path: Path) -> None:
    model = FakeModel(GOOD)
    earlier = [
        Exchange(
            message="How many flights did Delta operate?",
            question="How many flights did Delta operate in 2025?",
            reply="Delta operated 900 flights in 2025.",
            insights=("That is 3 a day.",),
            followups=("Which airline operated the most flights?",),
        )
    ]
    word(
        model,
        tmp_path,
        earlier=earlier,
        cautions=["Winter 2025 is only partly loaded: December 2024 is not in the data."],
        readings=[
            "on_time_rate: taken over: completed flights. other readings: share of all flights"
        ],
    )
    prompt = model.requests[0].prompt
    assert "Shape of the result: a ranking or list of rows" in prompt
    assert "Cautions (name them in the answer):\n- Winter 2025 is only partly loaded" in prompt
    assert "Other readings of the terms:\n- on_time_rate: taken over: completed flights" in prompt
    assert "Asked: How many flights did Delta operate in 2025?" in prompt
    assert "Replied: Delta operated 900 flights in 2025. That is 3 a day." in prompt
    assert "second highest on-time rate: 79.0 (United), 2.5 percentage points behind" in prompt
    computed = prompt.split("Computed facts:")[1].split("Cautions")[0]
    assert "on-time rate" in computed and "on_time_rate" not in computed


def test_nothing_about_the_conversation_is_added_when_there_is_none(tmp_path: Path) -> None:
    model = FakeModel(GOOD)
    word(model, tmp_path)
    prompt = model.requests[0].prompt
    for heading in ("Cautions", "Other readings", "Already said"):
        assert heading not in prompt


def test_a_good_reply_comes_through_whole(tmp_path: Path) -> None:
    told_ = word(FakeModel(GOOD), tmp_path)
    assert told_.text.startswith("Delta led at 81.5 percent")
    assert told_.insights == ("Frontier trailed at 61.2 percent.",)
    assert len(told_.followups) == 2


@pytest.mark.parametrize(
    ("bad", "fragment"),
    [
        (told("Delta's on_time_rate was 81.5 percent."), "on_time_rate as plain words"),
        (
            told("Delta led at 81.5 percent.", ("The on_time_rate gap is 2.5 points.",)),
            "plain words",
        ),
        (told("Based on the data, Delta led at 81.5 percent."), "stock phrase 'based on the data'"),
        (told("Delta led.", ("It's worth noting that United had 79.0.",)), "stock phrase"),
        (told("Delta led at 81.5 percent. " + "Very " * 90 + "good."), "longer than 80 words"),
        (told("Delta led at 81.5 percent.", (), ("Is it 55% for Delta?",)), None),
    ],
)
def test_wording_that_breaks_a_rule_is_asked_for_again(
    tmp_path: Path, bad: str, fragment: str | None
) -> None:
    model = FakeModel(bad, GOOD)
    told_ = word(model, tmp_path)
    if fragment is None:  # a follow-up with an invented figure is dropped, not repaired
        assert len(model.requests) == 1 and told_.followups == ()
        return
    assert len(model.requests) == 2
    assert fragment in model.requests[1].prompt
    assert told_.text.startswith("Delta led at 81.5 percent, 2.5 points ahead")


def test_an_answer_may_not_open_like_an_earlier_one(tmp_path: Path) -> None:
    earlier = [Exchange(message="m", reply="Delta led the pack in 2024.")]
    model = FakeModel(
        told("Delta led the pack at 81.5 percent."), told("In 2025 Delta led at 81.5 percent.")
    )
    told_ = word(model, tmp_path, earlier=earlier)
    assert len(model.requests) == 2
    assert "opens with 'delta led the' like an earlier reply" in model.requests[1].prompt
    assert told_.text.startswith("In 2025")


def test_a_repeated_opening_is_asked_to_change_once_and_then_accepted(tmp_path: Path) -> None:
    earlier = [Exchange(message="m", reply="Delta led the pack in 2024.")]
    same = told("Delta led the pack at 81.5 percent.")
    model = FakeModel(same, same, same)
    told_ = word(model, tmp_path, earlier=earlier)
    assert len(model.requests) == 2  # one request to change it, then the reply stands
    assert told_.text == "Delta led the pack at 81.5 percent."


def test_a_style_rule_does_not_use_up_the_one_repair_a_figure_may_need(tmp_path: Path) -> None:
    earlier = [Exchange(message="m", reply="Delta led the pack in 2024.")]
    invented = told("Delta led the pack at 99.9 percent.")  # a wrong figure, and the old opening
    repaired = told("Delta led the pack at 81.5 percent.")  # the right figure, the same opening
    model = FakeModel(invented, repaired)
    told_ = word(model, tmp_path, earlier=earlier)
    assert len(model.requests) == 2 and told_.text == "Delta led the pack at 81.5 percent."


def test_a_figure_an_earlier_reply_gave_may_be_repeated(tmp_path: Path) -> None:
    earlier = [Exchange(message="m", reply="Frontier trailed at 60.0 percent.")]
    model = FakeModel(told("Frontier, at 60.0 percent, was behind Delta at 81.5."))
    told_ = word(model, tmp_path, earlier=earlier)
    assert len(model.requests) == 1
    assert "60.0" in told_.text
    stranger = FakeModel(told("Frontier, at 44.4 percent, was behind Delta at 81.5."))
    assert word(stranger, tmp_path / "other", earlier=earlier).note == PLAIN


def test_a_reply_may_not_add_background_the_result_does_not_show(tmp_path: Path) -> None:
    model = FakeModel(told("Delta, a hub carrier, led at 81.5 percent."), GOOD)
    told_ = word(model, tmp_path)
    assert len(model.requests) == 2 and "leave out 'hub'" in model.requests[1].prompt
    assert told_.text.startswith("Delta led at 81.5 percent, 2.5 points ahead")
    insight = FakeModel(
        told("Delta led at 81.5 percent.", ("JetBlue is at its focus city.",)), GOOD
    )
    assert word(insight, tmp_path / "i").insights == ("Frontier trailed at 61.2 percent.",)
    assert len(insight.requests) == 2


def test_a_reply_that_stays_against_the_rules_is_left_out_when_nothing_plain_can_be_said(
    tmp_path: Path,
) -> None:
    result = (["a", "b", "c", "d", "e"], [[1, 2, 3, 4, 5]])
    told_ = word(FakeModel(told("Certainly, Delta led at 81.5 percent.")), tmp_path, result=result)
    assert (told_.text, told_.note) == ("", WITHHELD)


def test_a_result_is_stated_plainly_when_the_wording_cannot_pass(tmp_path: Path) -> None:
    result = (["cancelled_flights"], [[11799]])
    told_ = word(
        FakeModel(told("Southwest cancelled 1.3 million flights.")), tmp_path, result=result
    )
    assert told_.text == "The result is cancelled flights: 11,799."
    assert told_.note == PLAIN and not told_.insights and not told_.followups
    many = word(FakeModel(told("Certainly, Delta led at 81.5 percent.")), tmp_path / "m")
    assert many.note == PLAIN and many.text.startswith("The result has 3 rows. It starts with")


@pytest.mark.parametrize(
    ("columns", "rows", "expected"),
    [
        (["n"], [[1234567]], "The result is n: 1,234,567."),
        (
            ["carrier_name", "on_time_rate"],
            [["Delta", 82.7412]],
            "The result is carrier name: Delta; on-time rate: 82.74 percent.",
        ),
        (["airline", "cancels"], [[None, 3]], "The result is airline: none; cancels: 3."),
        (
            ["a", "b"],
            [["x", 1], ["y", 2], ["z", 3]],
            "The result has 3 rows. It starts with a: x; b: 1 and ends with a: z; b: 3.",
        ),
        (["a", "b", "c", "d", "e"], [[1, 2, 3, 4, 5]], ""),
        (["a"], [], ""),
    ],
)
def test_a_plain_statement_holds_only_the_cells(columns: list, rows: list, expected: str) -> None:
    assert plain_statement(columns, rows) == expected


def test_a_model_that_cannot_be_reached_is_said_to_be_unreachable(tmp_path: Path) -> None:
    told_ = word(FakeModel(TransportError("403 bad key", 403)), tmp_path)
    assert (told_.text, told_.note) == ("", UNREACHABLE)


def test_an_insight_that_says_the_answer_again_or_another_insight_is_dropped(
    tmp_path: Path,
) -> None:
    reply = told(
        "Delta led at 81.5 percent, 2.5 points ahead of United.",
        (
            "Delta led at 81.5 percent, 2.5 points ahead of United.",
            "Frontier trailed at 61.2 percent.",
            "Frontier trailed at 61.2 percent!",
        ),
        (),
    )
    assert word(FakeModel(reply), tmp_path).insights == ("Frontier trailed at 61.2 percent.",)


def test_a_follow_up_that_was_asked_or_suggested_before_is_not_suggested_again(
    tmp_path: Path,
) -> None:
    earlier = [
        Exchange(
            message="Which airline cancelled the most?",
            question="Which airline cancelled the most flights in 2025?",
            reply="Frontier.",
            followups=("What were Delta's main causes of delay?",),
        )
    ]
    reply = told(
        "Delta led at 81.5 percent.",
        (),
        (
            "Which airline cancelled the most?",
            "What were Delta's main causes of delay?",
            "How did United's on-time rate change since 2024?",
            "How did United's on-time rate change since 2024??",
            "What was Frontier's on-time rate in 2024?",
        ),
    )
    found = word(FakeModel(reply), tmp_path, earlier=earlier).followups
    assert found == (
        "How did United's on-time rate change since 2024?",
        "What was Frontier's on-time rate in 2024?",
    )


def test_only_the_last_turns_are_shown_and_only_those_with_a_reply(tmp_path: Path) -> None:
    earlier = [
        Exchange(message=f"m{i}", question=f"q{i}", reply=f"reply number {i}") for i in range(6)
    ] + [Exchange(message="no reply here")]
    model = FakeModel(GOOD)
    word(model, tmp_path, earlier=earlier)
    prompt = model.requests[0].prompt
    assert "reply number 5" in prompt and "reply number 3" in prompt
    assert "reply number 2" not in prompt and "no reply here" not in prompt.split("Said")[0]


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        ((["flights"], [[3]]), "a single figure"),
        ((["a", "b"], [[3, 4]]), "one row of several figures"),
        ((["x_share", "y_share", "z_share"], [[50.0, 30.0, 20.0]]), "one row of shares"),
        ((["month", "flights"], [[1, 5], [2, 6], [3, 7]]), "a series over time"),
        ((["airline", "flights"], [["A", 5], ["B", 6]]), "two rows to compare"),
        ((["airline", "flights"], [["A", 5], ["B", 6], ["C", 7]]), "a ranking or list of rows"),
        ((["flights"], []), "no rows"),
    ],
)
def test_the_shape_of_a_result(result: tuple, expected: str) -> None:
    assert shape(*result).startswith(expected)


def test_curated_metrics_are_read_for_their_denominators_and_alternatives() -> None:
    layer = Layer(
        metrics=(
            Metric(
                name="on_time_rate",
                description="Share of completed flights that arrived on time.",
                expression="avg(x)",
                denominator="completed flights",
                alternatives=("On-time arrivals as a share of all scheduled flights.",),
                source="curated",
            ),
            Metric(
                name="scheduled_flights",
                description="Every row.",
                expression="count(*)",
                source="curated",
            ),
        )
    )
    found = other_readings(layer, ["on_time_rate", "scheduled_flights", "unused"])
    assert found == [
        "on_time_rate: taken over: completed flights. other readings: On-time arrivals as a "
        "share of all scheduled flights."
    ]


def test_wording_rules() -> None:
    assert opening("Delta, led the field!") == "delta led the"
    assert stock_phrases("Certainly. It's worth noting this.") == [
        "it's worth noting",
        "worth noting",
        "certainly",
    ]
    assert stock_phrases("Delta led.") == []
    assert background_claims("The major Boston Hub carrier, at its focus city.") == [
        "focus city",
        "hub",
    ]
    assert background_claims("Delta led the ranking, and the hubbub died down.") == []
    assert column_names("the on_time_rate and flights per day, not fact_flight") == [
        "fact_flight",
        "on_time_rate",
    ]
    assert alike("Which airline cancelled the most?", "which airline cancelled the most")
    assert not alike("Which airline cancelled the most?", "Which airport had the most delays?")
    assert new_ones(["a b c", "a b c.", "d e f", "x y z"], ["D e f."]) == ["a b c", "x y z"]


# What the reading step is told ---------------------------------------------------------------


def test_a_question_that_asks_why_is_sent_back_to_be_a_breakdown(tmp_path: Path) -> None:
    model = FakeModel(
        heard("Why did the cancellation rate change between 2024 and 2025?"),
        heard("What were the reasons for cancellation in 2024 and in 2025, as shares?"),
    )
    client = LLMClient(
        load_config(REPO / "configs/final.yaml").llm,
        ResponseCache(tmp_path / "cache"),
        model,
        sleep=lambda _: None,
    )
    earlier = [Exchange(message="Cancellation rate in 2024?", question="q", reply="1.36 percent.")]
    result = understand(
        "Why did it change?", earlier, client=client, model=HELPER, years=[2024, 2025]
    )
    assert result.question.startswith("What were the reasons for cancellation")
    assert 'must not ask "why"' in model.requests[1].prompt


def test_the_reading_prompt_names_the_why_rule() -> None:
    text = instructions("understand.txt", [2025])
    assert 'never put\n  the word "why" in the question' in text
    assert 'answer in "talk"' in text


# The whole conversation ----------------------------------------------------------------------


def test_a_partly_loaded_winter_is_named_to_the_wording_step(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    model = FakeModel(
        heard("What was the on-time rate in winter 2025?"),
        ALL,
        told("There were 4 flights."),
    )
    web = browser(configured(warehouse, tmp_path), model)
    web.post("/api/chat", json={"message": "What was the on-time rate in winter 2025?"})
    prompt = model.requests[2].prompt
    assert "Cautions (name them in the answer):" in prompt
    assert "Winter 2025 is only partly loaded: December 2024 is not in the data" in prompt
    assert [r.model for r in model.requests] == [HELPER, MODEL, HELPER]


def test_a_later_reply_is_told_what_the_earlier_ones_said_and_suggested(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    config = configured(warehouse, tmp_path)
    model = FakeModel(
        heard("How many flights were there?"),
        ALL,
        told("There were 4 flights.", (), ("Which month had the most flights?",)),
        heard("How many flights were there in February 2025?"),
        query("SELECT count(*) AS flights FROM fact_flight WHERE month(flight_date) = 2"),
        told("February 2025 had 1 flight.", (), ("Which month had the most flights?",)),
    )
    web = browser(config, model)
    first = web.post("/api/chat", json={"message": "How many flights were there?"}).text
    identifier = json.loads(first.split("\n\n")[0][6:])["conversation_id"]
    web.post("/api/chat", json={"message": "and in February?", "conversation_id": identifier})
    prompt = model.requests[5].prompt
    assert "Already said in this conversation:" in prompt
    assert "Replied: There were 4 flights." in prompt
    # The suggestion made after the first answer is not made again after the second.
    saved = web.get(f"/api/conversations/{identifier}").json()["turns"]
    assert saved[0]["chat"]["followups"] == ["Which month had the most flights?"]
    assert saved[1]["chat"]["followups"] == []


def test_the_writer_model_words_the_replies_when_one_is_chosen(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    config = configured(warehouse, tmp_path)
    assert config.web is not None
    chat = config.web.chat.model_copy(update={"writer_model": MODEL})
    assert chat.writer == MODEL and config.web.chat.writer == HELPER
    config = config.model_copy(update={"web": config.web.model_copy(update={"chat": chat})})
    model = FakeModel(heard("How many flights were there?"), ALL, told("There were 4 flights."))
    browser(config, model).post("/api/chat", json={"message": "How many flights were there?"})
    assert [r.model for r in model.requests] == [HELPER, MODEL, MODEL]


def test_a_writer_model_without_a_price_is_refused(warehouse: RunConfig, tmp_path: Path) -> None:
    config = configured(warehouse, tmp_path)
    assert config.web is not None
    raw = config.model_dump(mode="json")
    raw["web"]["chat"]["writer_model"] = "gemini-unknown"
    path = tmp_path / "bad.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ValidationError, match="writer_model"):
        load_config(path)


def test_converse_is_the_same_generator_the_web_app_uses(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    config = configured(warehouse, tmp_path)
    assert config.web is not None
    events = list(
        converse(
            "How many flights were there?",
            [],
            setup=config.web.chat.setup,
            model=MODEL,
            chat=config.web.chat,
            config=config,
            client=client_for(config, FakeModel(heard("q"), ALL, GOOD)),
            resources=load_resources(config),
        )
    )
    assert [type(e).__name__ for e in events] == [
        "Step",
        "Understood",
        "Step",
        "Answered",
        "Step",
        "Reply",
    ]
