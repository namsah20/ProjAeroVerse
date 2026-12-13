"""What the local app and the repository keep out, and what a deleted chat takes with it."""

import asyncio
import gzip
import subprocess
from pathlib import Path

import pytest
from factories import make_config
from fakes import FakeModel
from fastapi.testclient import TestClient
from test_chat import ALL, heard, say, told
from test_web import COUNT, MODEL, ask, browser, client_for, configured, warehouse
from typer.testing import CliRunner

from aeroverse import cli
from aeroverse.config import RunConfig
from aeroverse.errors import LLMError, ValidationError
from aeroverse.llm.cache import ResponseCache, SideCache
from aeroverse.llm.client import LLMClient, LLMRequest
from aeroverse.marts.schema import Table
from aeroverse.pipeline.validator import validate_sql
from aeroverse.secretscan import PATTERNS, check, scan_files
from aeroverse.web import server
from aeroverse.web.app import create_app
from aeroverse.web.history import History, NotFound
from aeroverse.web.security import COOKIE, SECURITY_HEADERS, BodyLimit, RateLimit

__all__ = ["warehouse"]  # the module fixture of test_web

TOKEN = "t" * 43


def guarded(config: RunConfig, model: FakeModel, **web: object) -> TestClient:
    if web:
        config = config.model_copy(update={"web": config.web.model_copy(update=web)})
    app = create_app(config, client_for(config, model), token=TOKEN)
    return TestClient(app, base_url="http://localhost", follow_redirects=False)


def stored(directory: Path) -> list[Path]:
    return list(directory.glob("*/*.json"))


def test_every_response_forbids_framing_and_outside_content(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    web = browser(configured(warehouse, tmp_path), FakeModel(COUNT))
    responses = [
        web.get("/api/status"),
        web.get("/"),
        web.post("/api/turns", content="x", headers={"content-type": "text/plain"}),
        web.get("/api/status", headers={"host": "evil.example"}),
    ]
    assert [r.status_code for r in responses] == [200, 503, 415, 400]
    for response in responses:
        for name, value in SECURITY_HEADERS.items():
            assert response.headers[name] == value
    assert "frame-ancestors 'none'" in SECURITY_HEADERS["Content-Security-Policy"]


def test_the_api_needs_the_session_the_printed_link_opens(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    model = FakeModel(COUNT)
    web = guarded(configured(warehouse, tmp_path), model)
    assert web.get("/api/status").status_code == 401
    refused = web.post("/api/chat", json={"message": "How many flights?"})
    assert refused.status_code == 401 and "?token=" in refused.json()["error"]
    for wrong in ("", "?token=wrong", "?token=%C3%A9"):
        assert web.get(f"/api/session{wrong}").status_code == 401
    assert COOKIE not in web.cookies

    opened = web.get(f"/api/session?token={TOKEN}")
    assert (opened.status_code, opened.headers["location"]) == (303, "/")
    flags = opened.headers["set-cookie"].lower()
    assert "httponly" in flags and "samesite=strict" in flags
    assert web.get("/api/status").status_code == 200
    web.cookies.clear()
    stale = {"cookie": f"{COOKIE}=left-from-an-earlier-start"}
    assert web.get("/api/conversations", headers=stale).status_code == 401
    assert model.requests == []


def test_the_server_prints_a_link_that_works(warehouse: RunConfig, tmp_path: Path) -> None:
    config = configured(warehouse, tmp_path)
    apps: list = []
    said: list[str] = []
    for renew in (False, False, True):
        server.serve(
            config,
            client=client_for(config, FakeModel(COUNT)),
            run=lambda app, **options: apps.append(app),
            announce=said.append,
            new_session=renew,
        )
    first, again, renewed = (message.split()[-1] for message in said)
    assert first == again != renewed  # the same link after a restart, until a new one is asked for
    kept = config.web.history_file.with_suffix(".session")
    assert kept.stat().st_mode & 0o777 == 0o600
    web = TestClient(apps[2], base_url="http://127.0.0.1:8765", follow_redirects=False)
    assert web.get(first).status_code == 401
    assert web.get(renewed).status_code == 303
    assert web.get("/api/status").status_code == 200


def test_online_the_public_name_is_served_and_the_cookie_needs_https(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    config = configured(warehouse, tmp_path)
    app = create_app(
        config, client_for(config, FakeModel(COUNT)), token=TOKEN, public_hosts=("demo.example",)
    )
    web = TestClient(app, base_url="https://demo.example", follow_redirects=False)
    assert web.get("/api/status").status_code == 401
    opened = web.get(f"/api/session?token={TOKEN}")
    assert opened.status_code == 303 and "secure" in opened.headers["set-cookie"].lower()
    assert web.get("/api/status").status_code == 200
    assert web.get("/api/status", headers={"host": "evil.example"}).status_code == 400
    own = {"origin": "https://demo.example"}
    assert web.post("/api/turns", json={"question": "How many?"}, headers=own).status_code == 200
    other = {"origin": "https://evil.example"}
    refused = web.post("/api/turns", json={"question": "How many?"}, headers=other)
    assert refused.status_code == 403

    local = guarded(config, FakeModel(COUNT))
    kept_local = local.get(f"/api/session?token={TOKEN}")
    assert "secure" not in kept_local.headers["set-cookie"].lower()  # http on this machine


def test_the_rate_limit_frees_places_as_time_passes() -> None:
    now = [0.0]
    limit = RateLimit(2, clock=lambda: now[0])
    assert (limit.wait(), limit.wait()) == (0.0, 0.0)
    now[0] = 15.0
    assert limit.wait() == 45.0
    now[0] = 60.0
    assert limit.wait() == 0.0


def test_too_many_questions_are_turned_away(warehouse: RunConfig, tmp_path: Path) -> None:
    model = FakeModel(COUNT)
    web = guarded(configured(warehouse, tmp_path), model, requests_per_minute=2)
    for _ in range(5):  # strangers use up nobody's allowance
        assert web.post("/api/turns", json={"question": "How many?"}).status_code == 401
    web.get(f"/api/session?token={TOKEN}")
    codes = [web.post("/api/turns", json={"question": "How many?"}) for _ in range(3)]
    assert [r.status_code for r in codes] == [200, 200, 429]
    assert int(codes[-1].headers["retry-after"]) > 0
    assert web.get("/api/conversations").status_code == 200  # reading is not limited


def test_a_large_body_is_refused(warehouse: RunConfig, tmp_path: Path) -> None:
    model = FakeModel(COUNT)
    web = browser(configured(warehouse, tmp_path), model)
    huge = web.post("/api/chat", json={"message": "x" * 100_000})
    assert huge.status_code == 413 and "at most 32768 bytes" in huge.json()["error"]
    assert web.get("/api/conversations").json() == [] and model.requests == []


def through_limit(messages: list[dict], max_bytes: int = 10) -> tuple[list, list, int]:
    """Send ``messages`` through a BodyLimit: what the app read, what was sent, reads made."""
    read: list = []
    sent: list = []
    waiting = list(messages)

    async def app(scope, receive, send) -> None:
        while True:
            message = await receive()
            read.append(message)
            if not message.get("more_body"):
                break

    async def receive() -> dict:
        return waiting.pop(0)

    async def send(message: dict) -> None:
        sent.append(message)

    scope = {"type": "http", "headers": []}
    asyncio.run(BodyLimit(app, max_bytes)(scope, receive, send))
    return read, sent, len(messages) - len(waiting)


def piece(body: bytes, more: bool) -> dict:
    return {"type": "http.request", "body": body, "more_body": more}


def test_a_body_in_pieces_is_counted_as_it_arrives() -> None:
    read, sent, taken = through_limit([piece(b"123456", True)] * 50)
    assert read == [] and sent[0]["status"] == 413 and taken == 2
    whole = [piece(b"1234", True), piece(b"56", False)]
    read, sent, _ = through_limit(whole)
    assert read == whole and sent == []
    gone = [{"type": "http.disconnect"}]
    assert through_limit(gone)[0] == gone


def test_deleting_a_chat_deletes_the_replies_that_hold_its_text(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    config = configured(warehouse, tmp_path)
    model = FakeModel(heard("How many flights?"), ALL, told("There were 4 flights."))
    web = browser(config, model)
    typed = "How many flights did my private note mention?"
    events = say(web, typed)
    adhoc = config.paths.adhoc_cache_dir
    assert any(typed in path.read_text() for path in stored(adhoc))
    web.delete(f"/api/conversations/{events[0]['conversation_id']}")
    assert stored(adhoc) == []
    assert typed.encode() not in config.web.history_file.read_bytes()
    assert ResponseCache(config.paths.cache_dir).spent_usd() > 0  # the money stays counted


def test_a_reply_two_chats_share_goes_with_the_last_of_them(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    config = configured(warehouse, tmp_path)
    web = browser(config, FakeModel(COUNT))
    first, second = ask(web, "How many flights?"), ask(web, "How many flights?")
    web.delete(f"/api/conversations/{first['conversation_id']}")
    assert len(stored(config.paths.adhoc_cache_dir)) == 1
    web.delete(f"/api/conversations/{second['conversation_id']}")
    assert stored(config.paths.adhoc_cache_dir) == []
    assert web.delete("/api/conversations/99").status_code == 404


def test_a_chat_deleted_while_the_model_answers_leaves_nothing(
    warehouse: RunConfig, tmp_path: Path
) -> None:
    config = configured(warehouse, tmp_path)

    def delete_first(request: LLMRequest) -> str:
        History(config.web.history_file).delete(1)
        return heard("How many flights were there?")

    model = FakeModel(delete_first)
    events = say(browser(config, model), "How many flights were there?")
    assert events[-2]["type"] == "error" and len(model.requests) == 1
    assert stored(config.paths.adhoc_cache_dir) == []


def test_published_replies_are_never_forgotten(tmp_path: Path) -> None:
    key = "ab" * 32
    published = ResponseCache(tmp_path / "main")
    published.put(key, {"value": 1})
    assert published.forget([key]) == 0
    layered = SideCache(tmp_path / "main", tmp_path / "side")
    layered.put("cd" * 32, {"value": 2})
    assert layered.forget([key, "cd" * 32, "ef" * 32]) == 1
    assert published.get(key) == {"value": 1} and layered.get("cd" * 32) is None
    with pytest.raises(NotFound):
        History(tmp_path / "history.sqlite").add_reply(1, key)


def test_the_cap_counts_what_another_process_spent(tmp_path: Path) -> None:
    settings = make_config(tmp_path).llm
    request = LLMRequest(model=MODEL, system="s", prompt="question")
    model = FakeModel("{}")

    def client(budget: float) -> LLMClient:
        changed = settings.model_copy(update={"budget_usd": budget})
        return LLMClient(changed, ResponseCache(tmp_path / "cache"), model, sleep=lambda _: None)

    worst = client(1.0).cost(MODEL, 2, settings.max_output_tokens)
    one, other = client(worst + 0.001), client(worst + 0.001)
    one.generate(request)  # costs 0.0015, so a second worst case no longer fits
    assert other.spent_usd == one.spent_usd > 0.001
    with pytest.raises(LLMError, match="budget cap reached"):
        other.generate(LLMRequest(model=MODEL, system="s", prompt="another"))
    assert len(model.requests) == 1
    ledger = tmp_path / "cache" / "spend.jsonl"
    ledger.write_text(ledger.read_text() + '{"cost_usd": 5')  # being written by someone else
    assert other.spent_usd == one.spent_usd


SCHEMA = {"fact_flight": Table("fact_flight", (("flight_date", "DATE"),))}


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT current_setting('temp_directory')",
        "SELECT CURRENT_SETTING('secret_directory')",
        "SELECT main.current_setting('temp_directory')",
        "SELECT system.main.current_setting('temp_directory')",
        "SELECT 'temp_directory'.current_setting()",
        "SELECT \"current_setting\"('temp_directory')",
        "SELECT (SELECT current_setting('temp_directory')) FROM fact_flight",
        "WITH s AS (SELECT getvariable('x') AS v) SELECT v FROM s",
    ],
)
def test_the_database_settings_cannot_be_read(sql: str) -> None:
    with pytest.raises(ValidationError, match="is not allowed"):
        validate_sql(sql, SCHEMA)


# Built here from parts, so that this file holds nothing that looks like a secret.
FAKES = {
    "Google API key": "AIza" + "x" * 35,
    "Google auth key": "AQ." + "x" * 40,
    "filled-in GEMINI_API_KEY": "GEMINI_API_KEY=" + "x" * 30,
    "GitHub token": "ghp_" + "x" * 36,
    "AWS access key": "AKIA" + "X" * 16,
    "private key": "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
}


def test_each_kind_of_secret_is_found_and_never_shown(tmp_path: Path) -> None:
    assert set(FAKES) == set(PATTERNS)
    for number, (kind, value) in enumerate(FAKES.items()):
        path = tmp_path / f"{number}.txt"
        path.write_text(f"first line\nvalue: {value}\n")
        (finding,) = scan_files([path])
        assert (finding.kind, finding.place) == (kind, f"{path}:2")
        assert value not in str(finding)
    packed = tmp_path / "replies.gz"
    packed.write_bytes(gzip.compress(FAKES["Google API key"].encode()))
    assert scan_files([packed])
    (tmp_path / "broken.gz").write_bytes(b"not compressed")
    example = tmp_path / ".env.example"
    example.write_text("GEMINI_API_KEY=\n")
    assert scan_files([tmp_path / "broken.gz", example, tmp_path / "missing"]) == []


def git(root: Path, *arguments: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", *identity, *arguments], cwd=root, check=True, capture_output=True)


def test_a_key_removed_later_is_still_found_in_the_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ValidationError, match="git ls-files failed"):
        check(tmp_path)
    git(tmp_path, "init", "--quiet")
    notes = tmp_path / "notes.txt"
    notes.write_text(FAKES["Google API key"])
    git(tmp_path, "add", "notes.txt")
    git(tmp_path, "commit", "--quiet", "--no-verify", "-m", "add")
    with pytest.raises(ValidationError, match=r"notes\.txt:1"):
        check(tmp_path)
    notes.write_text("removed")
    git(tmp_path, "commit", "--quiet", "--no-verify", "-am", "remove")
    assert check(tmp_path) == 1
    with pytest.raises(ValidationError, match=r"commit [0-9a-f]+: Google API key") as caught:
        check(tmp_path, history=True)
    assert FAKES["Google API key"] not in str(caught.value)

    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    clean = runner.invoke(cli.app, ["secrets", "notes.txt"])
    assert clean.exit_code == 0 and "none found in 1 files" in clean.output
    failed = runner.invoke(cli.app, ["secrets", "--history"])
    assert failed.exit_code == 1 and "possible secrets" in failed.output
