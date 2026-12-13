import sys
import threading
import time
import types as pytypes
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from factories import make_config
from fakes import FakeModel

from aeroverse.config import LLMConfig
from aeroverse.errors import LLMError
from aeroverse.llm.cache import ResponseCache, cache_key
from aeroverse.llm.client import (
    LLMClient,
    LLMRequest,
    TransportError,
    gemini_transport,
    generate_json,
    read_api_key,
    served_by_requested_model,
)

MODEL = "gemini-3.8-flash"
REQUEST = LLMRequest(model=MODEL, system="s", prompt="question")


@pytest.fixture
def settings(tmp_path: Path) -> LLMConfig:
    return make_config(tmp_path).llm


def _client(tmp_path: Path, settings: LLMConfig, model: FakeModel, **changes: object) -> LLMClient:
    return LLMClient(
        settings.model_copy(update=changes),
        ResponseCache(tmp_path / "cache"),
        model,
        sleep=lambda _: None,
    )


def test_replies_are_cached_and_money_is_counted_once(tmp_path: Path, settings: LLMConfig) -> None:
    model = FakeModel('{"a": 1}')
    client = _client(tmp_path, settings, model)
    first, second = client.generate(REQUEST), client.generate(REQUEST)
    assert (first.cached, second.cached) == (False, True)
    assert second.text == first.text
    assert len(model.requests) == 1
    expected = (1000 * 0.75 + 200 * 3.75) / 1e6
    assert client.spent_usd == pytest.approx(expected)
    assert _client(tmp_path, settings, model).spent_usd == pytest.approx(expected)


def test_identical_requests_in_flight_share_one_call(tmp_path: Path, settings: LLMConfig) -> None:
    release = threading.Event()

    def slow(_: LLMRequest) -> str:
        release.wait(timeout=5)
        return "{}"

    model = FakeModel(slow)
    client = _client(tmp_path, settings, model)
    request = LLMRequest(model="gemini-3.8-flash", system="s", prompt="p")
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(client.generate, request) for _ in range(4)]
        time.sleep(0.2)  # let every worker reach the client before the first reply arrives
        release.set()
        replies = [future.result() for future in futures]
    assert len(model.requests) == 1
    assert sorted(reply.cached for reply in replies) == [False, True, True, True]


def test_each_repeat_is_its_own_call(tmp_path: Path, settings: LLMConfig) -> None:
    model = FakeModel('{"a": 1}')
    client = _client(tmp_path, settings, model)
    for repeat in (1, 2, 3):
        client.generate(LLMRequest(model=MODEL, system="s", prompt="q", repeat=repeat))
    assert len(model.requests) == 3


def test_changing_a_setting_misses_the_cache(tmp_path: Path, settings: LLMConfig) -> None:
    model = FakeModel('{"a": 1}')
    _client(tmp_path, settings, model).generate(REQUEST)
    _client(tmp_path, settings, model, thinking_level="high").generate(REQUEST)
    assert len(model.requests) == 2


def test_budget_cap_refuses_the_call(tmp_path: Path, settings: LLMConfig) -> None:
    model = FakeModel('{"a": 1}')
    client = _client(tmp_path, settings, model, budget_usd=0.001)
    with pytest.raises(LLMError, match="budget cap") as info:
        client.generate(REQUEST)
    assert info.value.fatal and model.requests == []


def test_rate_limits_back_off_then_count_as_infrastructure(
    tmp_path: Path, settings: LLMConfig
) -> None:
    waits: list[float] = []
    model = FakeModel(TransportError("429", 429), '{"a": 1}')
    client = LLMClient(settings, ResponseCache(tmp_path / "c"), model, sleep=waits.append)
    assert client.generate(REQUEST).text == '{"a": 1}'
    assert waits == [2.0]

    always = FakeModel(*[TransportError("429", 429)] * 9)
    client = _client(tmp_path, settings, always, max_retries=2)
    with pytest.raises(LLMError, match="after 3 attempts") as info:
        client.generate(LLMRequest(model=MODEL, system="s", prompt="other"))
    assert info.value.infrastructure and not info.value.fatal
    assert client.spent_usd == 0  # calls that fail are not billed


def test_a_spent_daily_allowance_is_not_retried(tmp_path: Path, settings: LLMConfig) -> None:
    waits: list[float] = []
    spent = TransportError("429: You exceeded your current quota", 429, daily_quota=True)
    model = FakeModel(spent, '{"a": 1}')
    client = LLMClient(settings, ResponseCache(tmp_path / "c"), model, sleep=waits.append)
    with pytest.raises(LLMError, match="free allowance for today is used up") as info:
        client.generate(REQUEST)
    assert info.value.infrastructure and info.value.fatal
    assert len(model.requests) == 1 and waits == []
    assert client.spent_usd == 0


def test_a_reply_schema_changes_the_key_only_when_given(
    tmp_path: Path, settings: LLMConfig
) -> None:
    client = _client(tmp_path, settings, FakeModel("{}"))
    plain = LLMRequest(model=MODEL, system="s", prompt="p")
    # The key of a request without a schema is the one the published cache was written with.
    published = cache_key(
        {
            "model": MODEL,
            "system": "s",
            "prompt": "p",
            "repeat": 1,
            "temperature": settings.temperature,
            "thinking_level": settings.thinking_level,
            "max_output_tokens": settings.max_output_tokens,
        }
    )
    assert client.key(plain) == published
    assert client.key(LLMRequest(MODEL, "s", "p", response_schema="{}")) != published
    assert client.key(LLMRequest(MODEL, "s", "p", mime_type="text/plain")) != published


def test_every_failed_call_is_logged(
    tmp_path: Path, settings: LLMConfig, caplog: pytest.LogCaptureFixture
) -> None:
    model = FakeModel(TransportError("503", 503))
    client = _client(tmp_path, settings, model, max_retries=1)
    with pytest.raises(LLMError):
        client.generate(REQUEST)
    rejected = _client(tmp_path, settings, FakeModel(TransportError("403 bad key", 403)))
    with pytest.raises(LLMError):
        rejected.generate(LLMRequest(model=MODEL, system="s", prompt="another"))
    logged = [r for r in caplog.records if r.getMessage() == "llm_call_failed"]
    assert [(r.attempt, r.retrying) for r in logged] == [(1, True), (2, False), (1, False)]


def test_rejected_requests_are_fatal_and_not_retried(tmp_path: Path, settings: LLMConfig) -> None:
    model = FakeModel(TransportError("403 bad key", 403))
    with pytest.raises(LLMError, match="rejected") as info:
        _client(tmp_path, settings, model).generate(REQUEST)
    assert info.value.fatal and len(model.requests) == 1


def test_a_different_model_answering_stops_the_run(tmp_path: Path, settings: LLMConfig) -> None:
    model = FakeModel('{"a": 1}', served="gemini-3.5-flash-lite")
    client = _client(tmp_path, settings, model)
    with pytest.raises(LLMError, match="answered") as info:
        client.generate(REQUEST)
    assert info.value.fatal
    assert client.cache.get(client.key(REQUEST)) is None
    assert client.spent_usd > 0  # the call was still billed


@pytest.mark.parametrize(
    ("requested", "served", "ok"),
    [
        ("gemini-3.8-flash", "gemini-3.8-flash", True),
        ("gemini-3.8-flash", "models/gemini-3.8-flash-001", True),
        ("gemini-3.5-flash-lite", "gemini-3.5-flash-lite-07-2026", True),
        ("gemini-3.5-flash", "gemini-3.5-flash-lite", False),
        ("gemini-3.8-flash", "gemini-3.6-flash", False),
        ("gemini-3.8-flash", "", False),
    ],
)
def test_served_model_check(requested: str, served: str, ok: bool) -> None:
    assert served_by_requested_model(requested, served) is ok


def _field(value: dict) -> str:
    if "sql" not in value:
        raise ValueError("missing sql")
    return value["sql"]


def test_malformed_json_gets_one_repair(tmp_path: Path, settings: LLMConfig) -> None:
    model = FakeModel("not json", '```json\n{"sql": "select 1"}\n```')
    result, responses = generate_json(_client(tmp_path, settings, model), REQUEST, _field)
    assert result == "select 1"
    assert len(responses) == 2
    assert "could not be used" in model.requests[1].prompt


def test_repair_failure_is_not_an_infrastructure_error(tmp_path: Path, settings: LLMConfig) -> None:
    model = FakeModel("[1]", '{"other": 1}')
    with pytest.raises(LLMError, match="no usable JSON") as info:
        generate_json(_client(tmp_path, settings, model), REQUEST, _field)
    assert not info.value.infrastructure
    assert len(info.value.responses) == 2


def test_api_key_comes_from_environment_or_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = tmp_path / ".env"
    with pytest.raises(LLMError, match="not set"):
        read_api_key(env)
    env.write_text("# comment\nGEMINI_API_KEY='from-file'\n")
    assert read_api_key(env) == "from-file"
    monkeypatch.setenv("GEMINI_API_KEY", "from-environment")
    assert read_api_key(env) == "from-environment"


def test_gemini_transport_maps_the_sdk_reply(
    tmp_path: Path, settings: LLMConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from google import genai
    from google.genai import errors

    env = tmp_path / ".env"
    env.write_text("GEMINI_API_KEY=test-key\n")
    seen: dict = {}

    class Models:
        def generate_content(self, **kwargs: object) -> object:
            seen.update(kwargs)
            if kwargs["contents"] == "fail":
                raise errors.APIError(429, {"error": {"message": "slow down"}})
            if kwargs["contents"] == "spent":
                violation = {"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}
                details = [{"@type": "QuotaFailure", "violations": [violation]}]
                raise errors.APIError(429, {"error": {"message": "quota", "details": details}})
            if kwargs["contents"] == "drop":
                raise ConnectionResetError("gone")
            usage = pytypes.SimpleNamespace(
                prompt_token_count=11, candidates_token_count=5, thoughts_token_count=7
            )
            return pytypes.SimpleNamespace(text="{}", model_version=MODEL, usage_metadata=usage)

    monkeypatch.setattr(genai, "Client", lambda **_: pytypes.SimpleNamespace(models=Models()))
    send = gemini_transport(env)
    reply = send(REQUEST, settings)
    assert (reply.input_tokens, reply.output_tokens, reply.thought_tokens) == (11, 12, 7)
    assert seen["config"].temperature == 0.0
    assert seen["config"].response_mime_type == "application/json"
    assert seen["config"].response_json_schema is None
    send(
        LLMRequest(model=MODEL, system="s", prompt="p", response_schema='{"type": "object"}'),
        settings,
    )
    assert seen["config"].response_json_schema == {"type": "object"}
    send(LLMRequest(model=MODEL, system="s", prompt="p", mime_type="text/plain"), settings)
    assert seen["config"].response_mime_type == "text/plain"
    for prompt, code, daily in (("fail", 429, False), ("drop", None, False), ("spent", 429, True)):
        with pytest.raises(TransportError) as info:
            send(LLMRequest(model=MODEL, system="s", prompt=prompt), settings)
        assert (info.value.code, info.value.daily_quota) == (code, daily)
    assert "google.genai" in sys.modules
