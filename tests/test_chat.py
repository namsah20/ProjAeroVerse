import json
import sqlite3
from pathlib import Path

import pytest
import yaml
from fakes import FakeModel
from fastapi.testclient import TestClient
from test_web import COUNT, MODEL, browser, client_for, configured, warehouse

from aeroverse.chat.facts import changes, facts, known_numbers, parts, unsupported
from aeroverse.chat.flow import FAILED, NOTHING_FOUND, REFUSED, data_years
from aeroverse.chat.narrate import PLAIN, UNREACHABLE, definitions
from aeroverse.chat.understand import AS_WRITTEN, Exchange, instructions, transcript
from aeroverse.config import RunConfig, Setup, load_config
from aeroverse.errors import ValidationError
from aeroverse.llm.client import TransportError
from aeroverse.web.app import create_app
from aeroverse.web.history import History

__all__ = ["warehouse"]  # the module fixture of test_web

HELPER = "gemini-3.5-flash-lite"
BY_MONTH = "SELECT month(flight_date) AS month, count(*) AS flights FROM fact_flight "
NEVER = TransportError("403 bad key", 403)


def heard(question: str) -> str:
    return json.dumps({"kind": "data", "question": question, "reply": ""})


def talk(reply: str) -> str:
    return json.dumps({"kind": "talk", "question": "", "reply": reply})


def query(sql: str, reading: str = "all flights") -> str:
    return json.dumps({"reading_used": reading, "sql": sql, "refuse": False, "reason": ""})


def told(answer: str, insights: tuple = (), followups: tuple = ()) -> str:
    return json.dumps({"answer": answer, "insights": insights, "followups": followups})


REFUSAL = json.dumps(
    {"reading_used": "fares", "sql": "", "refuse": True, "reason": "No column holds fares."}
)
ALL = query("SELECT count(*) AS flights FROM fact_flight")


def say(web: TestClient, message: str | None, **options: object) -> list[dict]:
    reply = web.post("/api/chat", json={"message": message, **options})
    assert reply.status_code == 200, reply.text
    assert reply.headers["content-type"].startswith("text/event-stream")
    return [json.loads(line[6:]) for line in reply.text.split("\n\n") if line]


def of(events: list[dict], kind: str) -> dict:
    return next(event for event in events if event["type"] == kind)


def test_a_conversation_carries_over_what_a_follow_up_relies_on(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    model = FakeModel(
        heard("something the first message does not need"),
        ALL,
        told(
            "There were 4 flights.",
            ("All 4 are in the data.", ""),
            ("And in 2025 by month?", "Was it 99.5%?"),
        ),
        heard("How many flights were there in February 2025?"),
        query("SELECT count(*) AS flights FROM fact_flight WHERE month(flight_date) = 2"),
        told("February 2025 had 1 flight."),
    )
    web = browser(configured(warehouse, tmp_path), model)
    first = say(web, "How many flights were there?")
    assert [e["type"] for e in first] == [
        "started",
        "step",
        "understood",
        "step",
        "answer",
        "step",
        "reply",
        "done",
    ]
    # With nothing earlier to refer to, the pipeline gets exactly what was typed.
    assert of(first, "understood") == {
        "type": "understood",
        "question": "How many flights were there?",
        "rewritten": False,
    }
    reply = of(first, "reply")["chat"]
    assert reply["text"] == "There were 4 flights."
    assert reply["insights"] == ["All 4 are in the data."]
    assert reply["followups"] == ["And in 2025 by month?"]  # the invented figure is dropped
    assert (reply["setup"], reply["model"], reply["note"]) == ("C", MODEL, "")
    assert reply["cost_usd"] > 0
    assert [r.model for r in model.requests] == [HELPER, MODEL, HELPER]
    assert "refuse" in model.requests[1].response_schema

    identifier = of(first, "started")["conversation_id"]
    second = say(web, "and in February?", conversation_id=identifier)
    understanding, writing = model.requests[3], model.requests[4]
    assert "User: How many flights were there?" in understanding.prompt
    assert "Result columns: flights\n  [4]" in understanding.prompt
    assert "Assistant: There were 4 flights." in understanding.prompt
    assert writing.prompt.endswith("Question: How many flights were there in February 2025?")
    assert of(second, "understood")["rewritten"] is True
    assert of(second, "answer")["answer"]["rows"] == [[1]]
    # The follow-up's wording is given the difference from the earlier figure, ready computed.
    assert "flights here is 3 lower than the 4 found earlier (75%)" in model.requests[5].prompt

    saved = web.get(f"/api/conversations/{identifier}").json()["turns"]
    assert [t["question"] for t in saved] == ["How many flights were there?", "and in February?"]
    assert saved[1]["chat"]["question"] == "How many flights were there in February 2025?"
    # Another setup is asked the rewritten question, not the fragment.
    compared = web.post(
        f"/api/turns/{saved[1]['id']}/answers", json={"setup": "A", "model": MODEL, "refusal": True}
    ).json()
    assert compared["question"] == "How many flights were there in February 2025?"


def test_small_talk_runs_no_query(warehouse: RunConfig, tmp_path: Path) -> None:
    model = FakeModel(talk("Hello. Ask me about delays or cancellations in 2025."))
    web = browser(configured(warehouse, tmp_path), model)
    events = say(web, "hi there")
    assert [e["type"] for e in events] == ["started", "step", "reply", "done"]
    reply = of(events, "reply")["chat"]
    assert reply["kind"] == "talk" and reply["text"].startswith("Hello")
    assert len(model.requests) == 1


def test_talk_may_not_invent_figures(warehouse: RunConfig, tmp_path: Path) -> None:
    model = FakeModel(talk("There are 900 airlines."), talk("Ask me about airlines."))
    web = browser(configured(warehouse, tmp_path), model)
    assert of(say(web, "hello"), "reply")["chat"]["text"] == "Ask me about airlines."
    assert "900" in model.requests[1].prompt


def test_a_summary_with_invented_figures_is_replaced_by_the_plain_result(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    model = FakeModel(heard("q"), ALL, told("There were 5 flights."))
    web = browser(configured(warehouse, tmp_path), model)
    events = say(web, "How many flights?")
    reply = of(events, "reply")["chat"]
    assert (reply["text"], reply["note"]) == ("The result is flights: 4.", PLAIN)
    assert of(events, "answer")["answer"]["rows"] == [[4]]
    assert len(model.requests) == 4 and "these figures are not in the result: 5" in (
        model.requests[3].prompt
    )


def test_the_result_survives_a_summary_that_cannot_be_had(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    web = browser(configured(warehouse, tmp_path), FakeModel(heard("q"), ALL, NEVER))
    events = say(web, "How many flights?")
    assert of(events, "reply")["chat"]["note"] == UNREACHABLE
    assert of(events, "answer")["answer"]["status"] == "ok"


def test_an_unreadable_follow_up_is_taken_as_written(warehouse: RunConfig, tmp_path: Path) -> None:
    model = FakeModel("no", "no", ALL, told("There were 4 flights."))
    web = browser(configured(warehouse, tmp_path), model)
    events = say(web, "How many flights?")
    assert of(events, "understood")["question"] == "How many flights?"
    assert of(events, "reply")["chat"]["note"] == AS_WRITTEN


@pytest.mark.parametrize(
    ("replies", "text"),
    [
        ((REFUSAL,), f"{REFUSED} No column holds fares."),
        ((query("SELECT nothing FROM nowhere"),), FAILED),
        ((query(BY_MONTH + "WHERE false GROUP BY 1"),), NOTHING_FOUND),
        ((query("SELECT sum(distance) AS miles FROM fact_flight WHERE false"),), NOTHING_FOUND),
    ],
)
def test_nothing_to_word_is_said_without_a_model(
    warehouse: RunConfig, tmp_path: Path, replies: tuple, text: str
) -> None:
    model = FakeModel(heard("q"), *replies)
    web = browser(configured(warehouse, tmp_path), model)
    events = say(web, "What did a ticket cost?")
    assert of(events, "reply")["chat"]["text"] == text
    assert HELPER not in [r.model for r in model.requests[1:]]


def test_a_message_that_got_no_reply_can_be_sent_again(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    config = configured(warehouse, tmp_path)
    down = browser(config, FakeModel(NEVER))
    failed = say(down, "How many flights?")
    assert [e["type"] for e in failed] == ["started", "step", "error", "done"]
    assert "rejected" in of(failed, "error")["error"]
    turn = of(failed, "started")["turn_id"]
    identifier = of(failed, "started")["conversation_id"]
    assert down.get(f"/api/conversations/{identifier}").json()["turns"][0]["chat"] is None

    web = browser(config, FakeModel(heard("q"), ALL, told("There were 4 flights.")))
    again = say(web, None, turn_id=turn)
    assert of(again, "started") == {
        "type": "started",
        "conversation_id": identifier,
        "turn_id": turn,
    }
    assert len(web.get(f"/api/conversations/{identifier}").json()["turns"]) == 1
    refused = web.post("/api/chat", json={"turn_id": turn})
    assert refused.status_code == 400 and "already has a reply" in refused.json()["error"]


def test_a_query_that_cannot_be_asked_keeps_the_rewritten_question(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    web = browser(configured(warehouse, tmp_path), FakeModel(heard("q"), NEVER))
    events = say(web, "How many flights?")
    assert [e["type"] for e in events][-3:] == ["step", "error", "done"]
    identifier = of(events, "started")["conversation_id"]
    chat = web.get(f"/api/conversations/{identifier}").json()["turns"][0]["chat"]
    assert (chat["question"], chat["text"]) == ("How many flights?", "")


@pytest.mark.parametrize(
    ("body", "code", "message"),
    [
        ({"message": "  "}, 400, "type a question"),
        ({}, 400, "type a question"),
        ({"message": "x" * 81}, 400, "at most 80"),
        ({"message": "ok?", "setup": "E"}, 400, "not part of this run"),
        ({"message": "ok?", "model": "other"}, 400, "not offered here"),
        ({"message": "ok?", "conversation_id": 99}, 404, "no conversation"),
        ({"turn_id": 99}, 404, "no question"),
    ],
)
def test_bad_chat_requests_are_refused_before_anything_streams(
    warehouse: RunConfig, tmp_path: Path, body: dict, code: int, message: str
) -> None:
    model = FakeModel(COUNT)
    reply = browser(configured(warehouse, tmp_path), model).post("/api/chat", json=body)
    assert reply.status_code == code and message in reply.json()["error"]
    assert model.requests == []


def test_the_chat_settings_are_checked(warehouse: RunConfig, tmp_path: Path) -> None:
    config = configured(warehouse, tmp_path)
    assert data_years(config) == [2025]
    assert browser(config, FakeModel(COUNT)).get("/api/status").json()["chat"] == {
        "setup": "C",
        "model": MODEL,
    }
    outside = config.web.chat.model_copy(update={"setup": Setup.E})
    broken = config.model_copy(update={"web": config.web.model_copy(update={"chat": outside})})
    with pytest.raises(ValidationError, match="not a run setup"):
        create_app(broken, client_for(config, FakeModel(COUNT)))
    for field, wanted in (("model", "not one of llm.models"), ("helper_model", "no pricing")):
        raw = config.model_dump(mode="json")
        raw["web"]["chat"][field] = "unknown"
        (tmp_path / "bad.yaml").write_text(yaml.safe_dump(raw))
        with pytest.raises(ValidationError, match=wanted):
            load_config(tmp_path / "bad.yaml")


def test_a_history_from_before_the_chat_is_kept(tmp_path: Path) -> None:
    path = tmp_path / "history.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript(
            "CREATE TABLE conversations (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "title TEXT NOT NULL, saved INTEGER NOT NULL DEFAULT 0, updated TEXT NOT NULL);"
            "CREATE TABLE turns (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "conversation_id INTEGER NOT NULL, question TEXT NOT NULL);"
            "INSERT INTO conversations (title, updated) VALUES ('old', 'x');"
            "INSERT INTO turns (conversation_id, question) VALUES (1, 'old question');"
        )
    history = History(path)
    assert history.conversation(1)["turns"][0]["chat"] is None
    history.set_chat(1, {"kind": "talk", "text": "hello"})
    assert History(path).turn(1)["chat"]["text"] == "hello"
    with pytest.raises(ValidationError, match="no question"):
        history.set_chat(9, {})


def test_facts_are_computed_from_the_rows() -> None:
    by_month = facts(["month", "flights"], [[1, 100], [2, 150]], truncated=False)
    assert [f.text for f in by_month] == [
        "highest flights: 150 (2)",
        "lowest flights: 100 (1)",
        "gap between highest and lowest flights: 50",
        "the highest flights is 1.5 times the lowest",
        "change in flights from 1 to 2: 50 (50%)",
        "sum of flights over these 2 rows: 250",
    ]
    rates = facts(["airline", "on_time_rate"], [["A", 80], ["B", 75.5]], truncated=False)
    assert "gap between highest and lowest on-time rate: 4.5 percentage points" in [
        f.text for f in rates
    ]
    assert not any(f.text.startswith("sum") for f in rates)
    cut = facts(["airline", "flights"], [["A", 8], ["B", 7]], truncated=True)
    assert not any(f.text.startswith("sum") for f in cut)
    rising = facts(["year", "cancel_rate"], [[2008, 2.0], [2025, 1.5]], truncated=False)
    assert "change in cancel rate from 2008 to 2025: -0.5 percentage points" in [
        f.text for f in rising
    ]
    assert facts(["flights"], [[3]], truncated=False) == []
    assert facts(["flights", "late"], [[3, None], [4, None]], truncated=False)[0].text == (
        "highest flights: 4 (row 2)"
    )


def test_a_ranking_gets_a_runner_up_a_ratio_and_shares() -> None:
    rows = [["A", 100000, 80.0], ["B", 50000, 75.5], ["C", 12, 60.0], ["D", 900, 70.0]]
    text = [f.text for f in facts(["airline", "flights", "on_time_rate"], rows, truncated=False)]
    assert "second highest flights: 50000 (B), 50000 behind the highest (A)" in text
    assert "A makes up 66.26% of the sum of flights over these rows" in text
    assert "the top 3 together make up 99.99% of that sum" in text
    assert not any("times the lowest" in t for t in text)  # 8,333 times says nothing
    assert (
        "second highest on-time rate: 75.5 (B), 4.5 percentage points behind the highest (A)"
        in text
    )
    # No share of a sum for rates, none for months, and none when the rows were cut off.
    assert not any("makes up" in t and "on-time" in t for t in text)
    months = [
        f.text for f in facts(["month", "flights"], [[1, 5], [2, 9], [3, 7]], truncated=False)
    ]
    assert not any("makes up" in t for t in months)
    assert "sum of flights over these 3 rows: 21" in months
    cut = [f.text for f in facts(["airline", "flights"], rows, truncated=True)]
    assert not any("makes up" in t or t.startswith("sum") for t in cut)


def test_a_series_says_where_it_went_last() -> None:
    rising = [
        f.text for f in facts(["month", "delay"], [[1, 10], [2, 14], [3, 20]], truncated=False)
    ]
    assert "the latest step, from 2 to 3, rose by 6" in rising
    falling = [
        f.text for f in facts(["month", "delay"], [[1, 10], [2, 14], [3, 9]], truncated=False)
    ]
    assert "the latest step, from 2 to 3, fell by 5" in falling
    flat = [f.text for f in facts(["month", "delay"], [[1, 10], [2, 14], [3, 14]], truncated=False)]
    assert "the latest step, from 2 to 3, held at 14" in flat
    two = [f.text for f in facts(["month", "delay"], [[1, 10], [2, 14]], truncated=False)]
    assert not any("latest step" in t for t in two)


def test_a_rate_on_very_few_flights_is_flagged() -> None:
    rows = [["A", 5000, 80.0], ["B", 3000, 70.0], ["C", 12, 100.0]]
    text = [f.text for f in facts(["airline", "flights", "on_time_rate"], rows, truncated=False)]
    thin = [t for t in text if "thin base" in t]
    assert thin == [
        "C rests on only 12 flights, against 5000 for the largest, so its on-time rate of "
        "100.0 is a thin base"
    ]
    even = [["A", 5000, 80.0], ["B", 3000, 70.0], ["C", 2500, 60.0]]
    assert not any(
        "thin base" in f.text
        for f in facts(["airline", "flights", "on_time_rate"], even, truncated=False)
    )
    two = [["A", 5000, 80.0], ["C", 12, 100.0]]
    assert not any(
        "thin base" in f.text
        for f in facts(["airline", "flights", "on_time_rate"], two, truncated=False)
    )


def test_shares_of_a_whole_are_ranked() -> None:
    columns = ["carrier_share", "weather_share", "nas_share", "late_aircraft_share"]
    text = [f.text for f in parts(columns, [[30.0, 10.0, 20.0, 40.0]])]
    assert text == [
        "largest part: late aircraft share, 40.0",
        "smallest part: weather share, 10.0",
        "the two largest parts together: 70",
    ]
    assert parts(columns, [[30.0, 10.0, 20.0, 10.0]]) == []  # they do not add up to a whole
    assert parts(columns, [[30.0, 10.0, 20.0, 40.0], [1, 2, 3, 4]]) == []
    assert parts(["a_share", "b_share"], [[60.0, 40.0]]) == []


def test_several_rows_are_compared_with_the_earlier_result_by_their_labels() -> None:
    before = (["airline", "on_time_rate"], [["A", 80.0], ["B", 70.0], ["Z", 50.0]])
    found = changes(
        "What was it before?",
        *before,
        ["airline", "on_time_rate"],
        [["A", 78.0], ["B", 72.0], ["C", 60.0]],
    )
    assert [f.text for f in found] == [
        "A: on-time rate is 78.0 here and was 80.0 for the question: What was it before? "
        "(down 2 percentage points)",
        "B: on-time rate is 72.0 here and was 70.0 for the question: What was it before? "
        "(up 2 percentage points)",
    ]
    assert found[0].values == (78.0, 80.0, 2)
    same = changes("Q?", *before, ["airline", "on_time_rate"], [["A", 80.0], ["B", 70.0]])
    assert same[0].text == "A: on-time rate is 80.0, as it was for the question: Q?"
    assert changes("Q?", *before, ["airport", "on_time_rate"], [["A", 1.0], ["B", 2.0]]) == []
    assert changes("Q?", *before, ["airline", "flights"], [["A", 1], ["B", 2]]) == []
    assert changes("Q?", *before, ["on_time_rate"], [[1.0], [2.0]]) == []


@pytest.mark.parametrize(
    ("text", "missing"),
    [
        ("The rate was 76.32%.", []),
        ("The rate was about 76%.", []),
        ("The rate was 77%.", ["77"]),
        ("The rate was 76.3 percent, so it fell by 2.1 points.", []),
        ("About 1.2 million flights, or 1,204,317.", []),
        ("About 1.3 million flights.", ["1.3 million"]),
        ("The top 2 of B6, 9E and the 3rd airline in December 2025.", []),
        ("The other 2 flights.", []),
        ("There were 7 airlines.", ["7"]),
        ("Delta flew 12k flights.", ["12k"]),
    ],
)
def test_only_figures_in_the_result_may_be_quoted(text: str, missing: list) -> None:
    known = known_numbers([["DL", 76.32, -2.1, 1204317, "2025-12-01"]], [])
    assert unsupported(text, known, row_count=2) == missing


def test_a_small_number_with_a_unit_is_not_a_count_of_rows() -> None:
    assert unsupported("2 airlines were above 2%.", [], row_count=2) == ["2"]


def test_a_figure_is_compared_with_the_earlier_one_of_the_same_name() -> None:
    rose = changes("in 2025?", ["name", "rate"], [["X", 72.09]], ["rate"], [[79.3]])
    assert [f.text for f in rose] == [
        "rate here is 7.21 percentage points higher than the 72.09 found earlier "
        "for the question: in 2025?"
    ]
    assert "from the 4 found earlier (0%)" in changes("q", ["n"], [[4]], ["n"], [[4]])[0].text
    assert changes("q", ["n"], [[4], [5]], ["n"], [[4]]) == []
    assert changes("q", ["other"], [[4]], ["n"], [[4]]) == []
    assert changes("q", ["n"], [[None]], ["n"], [[4]]) == []


def test_what_the_model_is_shown() -> None:
    assert "for\n2008, 2024 and 2025." in instructions("understand.txt", [2008, 2024, 2025])
    rows = tuple((n,) for n in range(12))
    shown = transcript([Exchange("hi", reply="Hello."), Exchange("count", "q", "r", ("n",), rows)])
    assert shown.startswith("User: hi\nAssistant: Hello.\nUser: count\nLooked up: q\nRead as: r")
    assert shown.endswith("and 2 more rows")
    assert definitions(None, ("on_time_rate",)) == []
