import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from factories import REPO, FakeBTS, flight_row, warehouse_config, warehouse_files
from fakes import FakeModel
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from aeroverse import cli
from aeroverse.config import RunConfig, load_config
from aeroverse.errors import DataError, ValidationError
from aeroverse.ingest.download import download_all
from aeroverse.ingest.load import ingest
from aeroverse.llm.archive import pack_cache
from aeroverse.llm.cache import ResponseCache, SideCache
from aeroverse.llm.client import (
    LLMClient,
    LLMRequest,
    TransportError,
    build_client,
    has_api_key,
)
from aeroverse.marts.build import build_marts
from aeroverse.pipeline.columns import plain
from aeroverse.web import server, service
from aeroverse.web.app import create_app
from aeroverse.web.charts import chart_for
from aeroverse.web.history import History, NotFound

MODEL = "gemini-3.8-flash"
COUNT = json.dumps({"reading": "all flights", "sql": "SELECT count(*) AS flights FROM fact_flight"})


@pytest.fixture(scope="module")
def warehouse(tmp_path_factory: pytest.TempPathFactory) -> RunConfig:
    directory = tmp_path_factory.mktemp("web")
    config = warehouse_config(directory)
    files = warehouse_files(
        [flight_row(month=1, day=day) for day in (1, 2, 3)], [flight_row(month=2)]
    )
    download_all(config, fetcher=FakeBTS(files), sleep=lambda _: None)
    ingest(config)
    build_marts(config)
    return config


def configured(base: RunConfig, tmp_path: Path, frontend: str = "none") -> RunConfig:
    raw = base.model_dump(mode="json")
    (tmp_path / "dev.yaml").write_text(
        yaml.safe_dump(
            {
                "questions": [
                    {
                        "id": "D001",
                        "category": "simple",
                        "question": "How many flights were there in 2025?",
                        "reference_sql": "SELECT count(*) FROM fact_flight",
                    }
                ]
            }
        )
    )
    raw["paths"].update(
        questions_file=str(tmp_path / "dev.yaml"),
        dev_questions_file=str(tmp_path / "dev.yaml"),
        results_dir=str(tmp_path / "results"),
        cache_dir=str(tmp_path / "cache"),
        adhoc_cache_dir=str(tmp_path / "adhoc"),
        cache_archive=None,
        curated_layer_dir=str(REPO / "layers/curated"),
        drafted_layer_dir=str(REPO / "layers/drafted"),
        reviewed_layer_dir=str(REPO / "layers/reviewed"),
        contracts_dir=str(REPO / "contracts"),
    )
    raw["experiment"].update(setups=["A", "C", "D-raw"], fewshot_ids=[], freeze_tag=None)
    raw["web"] = {
        "history_file": str(tmp_path / "web" / "history.sqlite"),
        "frontend_dir": str(tmp_path / frontend),
        "suggestion_ids": ["D001"],
        "max_question_chars": 80,
        "chat": {"setup": "C", "model": MODEL, "helper_model": "gemini-3.5-flash-lite"},
    }
    path = tmp_path / "web.yaml"
    path.write_text(yaml.safe_dump(raw))
    return load_config(path)


def client_for(config: RunConfig, model: FakeModel) -> LLMClient:
    cache = SideCache(config.paths.cache_dir, config.paths.adhoc_cache_dir)
    return LLMClient(config.llm, cache, model, sleep=lambda _: None)


def browser(config: RunConfig, model: FakeModel) -> TestClient:
    return TestClient(create_app(config, client_for(config, model)), base_url="http://localhost")


def ask(web: TestClient, question: str, setup: str = "C", **options: object) -> dict:
    turn = web.post("/api/turns", json={"question": question}).json()
    reply = web.post(
        f"/api/turns/{turn['turn_id']}/answers",
        json={"setup": setup, "model": MODEL, **options},
    )
    return {**turn, "status_code": reply.status_code, "answer": reply.json()}


def test_a_question_is_answered_drawn_and_remembered(
    warehouse: RunConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "has_api_key", lambda: False)
    config = configured(warehouse, tmp_path)
    web = browser(config, FakeModel(COUNT))
    asked = ask(web, "How many flights were scheduled?")
    answer = asked["answer"]
    assert (answer["status"], answer["rows"], answer["columns"]) == ("ok", [[4]], ["flights"])
    assert answer["chart"]["kind"] == "tiles"
    assert answer["entries"] and {"name", "kind", "sql", "description"} <= set(answer["entries"][0])
    assert answer["cached"] is False and answer["cost_usd"] > 0

    other = web.post(
        f"/api/turns/{asked['turn_id']}/answers", json={"setup": "A", "model": MODEL}
    ).json()
    assert other["entries"] == []
    saved = web.get(f"/api/conversations/{asked['conversation_id']}").json()
    assert saved["title"] == "How many flights were scheduled?"
    assert [a["setup"] for a in saved["turns"][0]["answers"]] == ["A", "C"]

    status = web.get("/api/status").json()
    assert [s["id"] for s in status["setups"]] == ["A", "C", "D-raw"]
    assert status["suggestions"] == ["How many flights were there in 2025?"]
    assert status["spent_usd"] > 0 and status["key_present"] is False
    assert status["years"] == sorted({year for year, _ in config.source.months()})
    assert status["months"] == [list(month) for month in sorted(config.source.months())]


def test_typed_questions_stay_out_of_the_published_cache(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    config = configured(warehouse, tmp_path)
    model = FakeModel(COUNT)
    web = browser(config, model)
    first, second = ask(web, "How many flights?"), ask(web, "How many flights?")
    assert len(model.requests) == 1 and second["answer"]["cached"] is True
    assert first["conversation_id"] != second["conversation_id"]
    assert not list(config.paths.cache_dir.glob("*/*.json"))
    assert len(list(config.paths.adhoc_cache_dir.glob("*/*.json"))) == 1
    with pytest.raises(DataError, match="no cached replies"):
        pack_cache(config.paths.cache_dir, tmp_path / "archive.tar.gz")
    # The money is counted against the one budget.
    assert ResponseCache(config.paths.cache_dir).spent_usd() > 0


def test_a_published_reply_is_replayed_without_a_call(tmp_path: Path) -> None:
    main = ResponseCache(tmp_path / "main")
    main.put("ab" * 32, {"value": 1})
    layered = SideCache(tmp_path / "main", tmp_path / "side")
    assert layered.get("ab" * 32) == {"value": 1}
    layered.put("cd" * 32, {"value": 2})
    assert main.get("cd" * 32) is None and layered.get("cd" * 32) == {"value": 2}


def test_conversations_can_be_continued_saved_renamed_and_deleted(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    web = browser(configured(warehouse, tmp_path), FakeModel(COUNT))
    first = ask(web, "How many flights?")
    identifier = first["conversation_id"]
    web.post("/api/turns", json={"question": "And again?", "conversation_id": identifier})
    change = {"saved": True, "title": "Counts"}
    assert web.patch(f"/api/conversations/{identifier}", json=change).is_success
    listed = web.get("/api/conversations").json()
    assert [(c["title"], c["saved"]) for c in listed] == [("Counts", True)]
    assert len(web.get(f"/api/conversations/{identifier}").json()["turns"]) == 2
    assert web.request("DELETE", f"/api/conversations/{identifier}").json() == {"ok": True}
    assert web.get(f"/api/conversations/{identifier}").status_code == 404


@pytest.mark.parametrize(
    ("path", "body", "code", "message"),
    [
        ("/api/turns", {"question": "   "}, 400, "type a question"),
        ("/api/turns", {"question": "x" * 81}, 400, "at most 80"),
        ("/api/turns", {"question": "ok?", "conversation_id": 99}, 404, "no conversation"),
        ("/api/turns/99/answers", {"setup": "C", "model": MODEL}, 404, "no question"),
        ("/api/turns/1/answers", {"setup": "E", "model": MODEL}, 400, "not part of this run"),
        ("/api/turns/1/answers", {"setup": "C", "model": "other"}, 400, "not offered here"),
    ],
)
def test_bad_requests_say_what_is_wrong(
    warehouse: RunConfig, tmp_path: Path, path: str, body: dict, code: int, message: str
) -> None:
    web = browser(configured(warehouse, tmp_path), FakeModel(COUNT))
    web.post("/api/turns", json={"question": "How many?"})
    reply = web.post(path, json=body)
    assert reply.status_code == code
    assert message in reply.json()["error"]


def test_an_unreachable_model_is_reported_not_scored(warehouse: RunConfig, tmp_path: Path) -> None:
    web = browser(configured(warehouse, tmp_path), FakeModel(TransportError("403 bad key", 403)))
    asked = ask(web, "How many flights?")
    assert asked["status_code"] == 502
    assert "rejected" in asked["answer"]["error"]


def test_other_sites_cannot_ask(warehouse: RunConfig, tmp_path: Path) -> None:
    model = FakeModel(COUNT)
    web = browser(configured(warehouse, tmp_path), model)
    body = json.dumps({"question": "How many?"})
    foreign = web.post(
        "/api/turns",
        content=body,
        headers={"content-type": "application/json", "origin": "https://example.org"},
    )
    assert foreign.status_code == 403
    form = web.post("/api/turns", content=body, headers={"content-type": "text/plain"})
    assert form.status_code == 415
    assert web.get("/api/status", headers={"host": "example.org"}).status_code == 400
    local = web.post(
        "/api/turns",
        content=body,
        headers={"content-type": "application/json", "origin": "http://127.0.0.1:5173"},
    )
    assert local.status_code == 200
    assert model.requests == []


def test_layer_and_quality_pages(warehouse: RunConfig, tmp_path: Path) -> None:
    web = browser(configured(warehouse, tmp_path), FakeModel(COUNT))
    layers = web.get("/api/layers").json()
    assert [layer["setup"] for layer in layers] == ["C", "D-raw"]
    entries = {e["name"]: e for e in layers[0]["entries"]}
    assert entries["on_time_rate"]["kind"] == "metric" and entries["on_time_rate"]["sql"]
    quality = web.get("/api/quality").json()
    total = quality["groups"][-1]
    assert (total["name"], total["quarantined"]) == ("all", 0)
    assert total["rows_in"] == total["passed"] > 0
    checks = {r["name"]: r["check"] for c in quality["contracts"] for r in c["rules"]}
    assert "listed in the airlines lookup" in checks["known_airline_id"]
    assert checks["exact_duplicate"] == "no two rows share the whole row"
    assert "flight_date" in checks["duplicate_flight_key"]
    months = quality["months"]
    assert [(m["year"], m["month"]) for m in months] == [(2025, 1), (2025, 2)]
    [year] = [g for g in quality["groups"] if g["name"] == "flights 2025"]
    assert sum(m["loaded"] for m in months) == year["passed"]
    assert quality["crosscheck"] is None  # not run on this data


def test_evaluation_pages_show_the_report(
    warehouse: RunConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = configured(warehouse, tmp_path)
    web = browser(config, FakeModel(COUNT))
    assert web.get("/api/evaluation").status_code == 404
    assert web.get("/api/evaluation/questions").status_code == 404
    assert web.get(f"/api/evaluation/questions/D001?model={MODEL}").status_code == 404
    assert web.get(f"/api/evaluation/questions/D999?model={MODEL}").status_code == 404

    scripted = client_for(config, FakeModel(COUNT))
    monkeypatch.setattr(cli, "build_client", lambda *_: scripted)
    for command in ("experiment", "report"):
        result = CliRunner().invoke(cli.app, [command, "--config", str(tmp_path / "web.yaml")])
        assert result.exit_code == 0, result.output
    shown = web.get("/api/evaluation").json()
    assert shown["questions"] == 1 and shown["accuracy"][0]["execution_accuracy"] == 1.0
    listed = web.get("/api/evaluation/questions").json()
    assert listed[0]["scores"][MODEL]["C"] == 1.0
    detail = web.get(f"/api/evaluation/questions/D001?model={MODEL}").json()
    assert detail["reference_sql"] and {a["setup"] for a in detail["answers"]} == {
        "A",
        "C",
        "D-raw",
    }


def test_the_evaluation_pages_show_another_run_and_the_ablation(
    warehouse: RunConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = configured(warehouse, tmp_path)
    scripted = client_for(config, FakeModel(COUNT))
    monkeypatch.setattr(cli, "build_client", lambda *_: scripted)
    for command in ("experiment", "report"):
        result = CliRunner().invoke(cli.app, [command, "--config", str(tmp_path / "web.yaml")])
        assert result.exit_code == 0, result.output
    results = config.paths.results_dir
    # A second run with its own question file, read from the config stored beside its results.
    other_questions = tmp_path / "other.yaml"
    other_questions.write_text(
        (tmp_path / "dev.yaml").read_text().replace("D001", "T001"), encoding="utf-8"
    )
    stored = yaml.safe_load((results / config.name / "config.yaml").read_text())
    stored["name"] = "other"
    stored["paths"]["questions_file"] = str(other_questions)
    (results / "other").mkdir()
    for name in ("accuracy", "comparisons", "categories"):
        (results / "other" / f"{name}.csv").write_text(
            (results / config.name / f"{name}.csv").read_text()
        )
    (results / "other" / "config.yaml").write_text(yaml.safe_dump(stored))
    (results / "other.jsonl").write_text(
        (results / f"{config.name}.jsonl").read_text().replace("D001", "T001")
    )
    # The ablation's model comes from the config stored beside one variant's results.
    (results / config.name / "ablation.csv").write_text(
        "variant,questions,accuracy,difference,ci_low,ci_high,only_full,only_variant,p_value,p_holm\n"
        "full,1,1.0,,,,,,,\nno_rules,1,0.0,-1.0,-1.0,-1.0,1,0,1.0,1.0\n"
    )
    (results / f"{config.name}-ablation-no_rules").mkdir()
    (results / f"{config.name}-ablation-no_rules" / "config.yaml").write_text(
        (results / config.name / "config.yaml").read_text()
    )
    assert config.web is not None
    both = config.model_copy(
        update={"web": config.web.model_copy(update={"other_runs": {"other": "A harder set."}})}
    )
    web = browser(both, FakeModel(COUNT))

    main = web.get("/api/evaluation").json()
    assert main["run"] == config.name and main["about"].startswith("The published run")
    assert [r["name"] for r in main["runs"]] == [config.name, "other"]
    assert [r["variant"] for r in main["ablation"]] == ["full", "no_rules"]
    assert main["ablation"][1]["removes"].startswith("the business rules")
    assert main["ablation_model"] == MODEL

    other = web.get("/api/evaluation?run=other").json()
    assert other["run"] == "other" and other["about"] == "A harder set."
    assert other["ablation"] == [] and other["ablation_model"] is None
    assert [q["id"] for q in web.get("/api/evaluation/questions?run=other").json()] == ["T001"]
    assert web.get(f"/api/evaluation/questions/T001?model={MODEL}&run=other").status_code == 200
    # The main run's questions are not the other run's.
    assert web.get(f"/api/evaluation/questions/T001?model={MODEL}").status_code == 404

    assert web.get("/api/evaluation?run=elsewhere").status_code == 404
    (results / "other" / "config.yaml").unlink()
    assert web.get("/api/evaluation/questions?run=other").status_code == 404
    (results / "other" / "config.yaml").write_text("name: other\n")
    assert web.get("/api/evaluation/questions?run=other").status_code == 503


def test_a_config_on_newer_data_shows_the_results_of_the_named_run(
    warehouse: RunConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = configured(warehouse, tmp_path)
    scripted = client_for(config, FakeModel(COUNT))
    monkeypatch.setattr(cli, "build_client", lambda *_: scripted)
    for command in ("experiment", "report"):
        result = CliRunner().invoke(cli.app, [command, "--config", str(tmp_path / "web.yaml")])
        assert result.exit_code == 0, result.output
    assert config.web is not None
    later = config.model_copy(
        update={
            "name": "later",
            "web": config.web.model_copy(update={"results_run": config.name}),
        }
    )
    web = browser(later, FakeModel(COUNT))
    assert web.get("/api/evaluation").json()["run"] == config.name
    assert web.get("/api/evaluation/questions").json()[0]["id"] == "D001"
    assert web.get(f"/api/evaluation/questions/D001?model={MODEL}").status_code == 200
    # Without the setting a config shows the results of its own name, and there are none.
    own = later.model_copy(update={"web": config.web.model_copy(update={"results_run": None})})
    assert browser(own, FakeModel(COUNT)).get("/api/evaluation").status_code == 404


def test_missing_manifest_and_pages(warehouse: RunConfig, tmp_path: Path) -> None:
    config = configured(warehouse, tmp_path)
    moved = config.model_copy(
        update={"paths": config.paths.model_copy(update={"parquet_dir": tmp_path / "nothing"})}
    )
    web = browser(moved, FakeModel(COUNT))
    assert web.get("/api/quality").status_code == 503
    root = web.get("/")
    assert root.status_code == 503 and "make web" in root.text


def test_built_pages_are_served(warehouse: RunConfig, tmp_path: Path) -> None:
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "index.html").write_text("<title>AeroVerse</title>")
    web = browser(configured(warehouse, tmp_path, "dist"), FakeModel(COUNT))
    assert "AeroVerse" in web.get("/").text


def test_startup_fails_on_a_wrong_config(warehouse: RunConfig, tmp_path: Path) -> None:
    config = configured(warehouse, tmp_path)
    for web in (None, config.web.model_copy(update={"suggestion_ids": ("D009",)})):
        broken = config.model_copy(update={"web": web})
        with pytest.raises(ValidationError):
            create_app(broken, client_for(config, FakeModel(COUNT)))


def test_serve_listens_on_this_machine_only(warehouse: RunConfig, tmp_path: Path) -> None:
    config = configured(warehouse, tmp_path)
    started: dict = {}
    said: list[str] = []
    server.serve(
        config,
        client=client_for(config, FakeModel(COUNT)),
        run=lambda app, **options: started.update(options),
        announce=said.append,
    )
    assert started["host"] == "127.0.0.1" and "http://127.0.0.1:8765" in said[0]


def test_serving_the_network_needs_the_public_name(warehouse: RunConfig, tmp_path: Path) -> None:
    config = configured(warehouse, tmp_path)
    online = config.model_copy(update={"web": config.web.model_copy(update={"host": "0.0.0.0"})})
    started: dict = {}
    said: list[str] = []
    with pytest.raises(ValidationError, match=r"web\.host 0\.0\.0\.0.*--public-host"):
        server.serve(online, client=client_for(config, FakeModel(COUNT)), run=started.update)
    assert started == {}
    server.serve(
        online,
        client=client_for(config, FakeModel(COUNT)),
        run=lambda app, **options: started.update(options),
        announce=said.append,
        public_hosts=[" Demo.Example ", "demo.example", ""],
    )
    assert started["host"] == "0.0.0.0"
    assert said[0].split()[-1].startswith("https://demo.example/api/session?token=")
    assert server.public_names(("a.example",), ("A.example", "b.example")) == (
        "a.example",
        "b.example",
    )


def test_only_the_live_models_can_be_called(warehouse: RunConfig, tmp_path: Path) -> None:
    config = configured(warehouse, tmp_path)
    lite = "gemini-3.5-flash-lite"
    chat = config.web.chat.model_copy(update={"model": lite})
    web_config = config.web.model_copy(
        update={"live_models": (lite,), "chat": chat, "notice": ("A demo.",)}
    )
    both = config.llm.model_copy(update={"models": (MODEL, lite)})
    model = FakeModel(COUNT)
    web = browser(config.model_copy(update={"web": web_config, "llm": both}), model)
    shown = web.get("/api/status").json()
    assert (shown["models"], shown["notice"]) == ([lite], ["A demo."])
    turn = web.post("/api/turns", json={"question": "How many flights?"}).json()
    refused = web.post(f"/api/turns/{turn['turn_id']}/answers", json={"setup": "C", "model": MODEL})
    assert refused.status_code == 400 and "not offered here" in refused.json()["error"]
    assert model.requests == []
    taken = web.post(f"/api/turns/{turn['turn_id']}/answers", json={"setup": "C", "model": lite})
    assert taken.status_code == 200 and {r.model for r in model.requests} == {lite}


def test_the_real_client_can_keep_typed_questions_apart(tmp_path: Path) -> None:
    config = load_config(REPO / "configs/final.yaml")
    client = build_client(config.llm, tmp_path / "cache", None, tmp_path / "adhoc")
    assert isinstance(client.cache, SideCache)
    assert client.has_reply(LLMRequest(model=MODEL, system="s", prompt="p")) is False


def test_key_presence_is_told_without_the_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert has_api_key(tmp_path / ".env") is False
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    assert has_api_key(tmp_path / ".env") is True


def test_web_command_reports_a_missing_section(tmp_path: Path) -> None:
    warehouse_config(tmp_path)
    result = CliRunner().invoke(cli.app, ["web", "--config", str(tmp_path / "run.yaml")])
    assert result.exit_code == 1 and "no web section" in result.output


def test_history_of_a_damaged_file(tmp_path: Path) -> None:
    (tmp_path / "bad.sqlite").write_text("not a database, but long enough to be read as one" * 20)
    with pytest.raises(DataError, match="cannot be used"):
        History(tmp_path / "bad.sqlite")
    history = History(tmp_path / "good.sqlite")
    with pytest.raises(NotFound):
        history.add_answer(1, {"setup": "A", "model": MODEL})
    identifier, _ = history.add_turn("a very long question " * 10)
    assert history.conversation(identifier)["title"].endswith("…")


@pytest.mark.parametrize(
    ("columns", "rows", "kind"),
    [
        (["flights"], [[3]], "tiles"),
        (["carrier_name", "rate"], [["A", 1.5], ["B", 2.5]], "bar"),
        (["month", "flights"], [[1, 5], [2, 7], [3, 6]], "line"),
        (["month", "flights"], [[1, 5], [2, 7]], "bar"),
        (["month", "flights"], [[2, 7], [1, 5], [3, 6]], "bar"),
        (["origin_airport_id", "flights"], [[1, 5], [2, 7]], "bar"),
        (["carrier_name"], [["A"], ["B"]], None),
        (["flights", "late"], [[3, 1], [4, 2]], None),
        (["name"], [["A"]], "tiles-none"),
        (["flights"], [], None),
    ],
)
def test_chart_choice_follows_the_shape(columns: list, rows: list, kind: str | None) -> None:
    chart = chart_for(columns, rows, max_bars=25)
    assert (chart["kind"] if chart else None) == (None if kind == "tiles-none" else kind)


def test_shares_of_a_whole_are_drawn_as_parts() -> None:
    columns = ["carrier_delay_pct", "weather_delay_pct", "late_aircraft_delay_pct"]
    chart = chart_for(columns, [[40, 9.5, 50.5]], max_bars=25)
    assert chart["kind"] == "bar" and chart["categories"][1] == "weather delay"
    assert chart["measures"][0]["values"] == [40, 9.5, 50.5]
    assert chart_for(columns, [[40, 9.5, 20]], max_bars=25)["kind"] == "tiles"
    assert chart_for(columns[:2], [[40, 60]], max_bars=25)["kind"] == "tiles"
    years = chart_for(["year", *columns], [[2008, 40, 10, 50], [2025, 30, 5, 65]], max_bars=25)
    assert years["kind"] == "parts"
    assert [s["name"] for s in years["series"]] == ["2008", "2025"]
    assert years["series"][1]["values"] == [30, 5, 65]
    assert chart_for(columns, [[40, 10, 50], [30, 5, 65]], max_bars=25) is None


def test_long_rankings_are_clipped_and_values_made_plain() -> None:
    chart = chart_for(["airport", "cancel_rate"], [[f"X{i}", i] for i in range(40)], max_bars=10)
    assert chart["clipped"] and len(chart["categories"]) == 10
    assert chart["measures"][0]["percent"]
    assert plain(Decimal("1.25")) == 1.25
    assert plain(date(2025, 1, 2)) == "2025-01-02"
    assert plain(float("inf")) == "inf"
    assert plain(b"x") == "b'x'"
