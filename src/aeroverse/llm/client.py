"""Thin Gemini client: cache, retries, budget cap. The only place the API key is read."""

import json
import os
import re
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from aeroverse.config import LLMConfig
from aeroverse.errors import LLMError
from aeroverse.llm.archive import restore_cache
from aeroverse.llm.cache import ResponseCache, SideCache, cache_key
from aeroverse.logging import get_logger

log = get_logger(__name__)

KEY_NAME = "GEMINI_API_KEY"
RETRYABLE = frozenset({408, 429, 500, 502, 503, 504})
# Rough characters per token, used only to estimate a call before it is made.
CHARS_PER_TOKEN = 3
JSON_REPLY = "application/json"
# A project without billing gets a number of calls a day; the quota id of the 429 names it.
DAILY_QUOTA = "PerDay"
DAILY_QUOTA_SPENT = (
    "the model's free allowance for today is used up; it renews at midnight Pacific time. "
    "Questions asked before still have their answers"
)


@dataclass(frozen=True)
class LLMRequest:
    model: str
    system: str
    prompt: str
    repeat: int = 1
    response_schema: str = ""  # JSON Schema the reply must follow, if any
    mime_type: str = JSON_REPLY  # "text/plain" for replies that are not JSON


@dataclass(frozen=True)
class RawReply:
    """What a transport returns for one successful call."""

    text: str
    model_version: str
    input_tokens: int
    output_tokens: int  # includes thinking tokens, which are billed as output
    thought_tokens: int = 0


@dataclass(frozen=True)
class LLMResponse:
    text: str
    model_version: str
    input_tokens: int
    output_tokens: int
    thought_tokens: int
    cost_usd: float
    cached: bool


class TransportError(Exception):
    """A call that did not produce a reply. ``code`` is the HTTP status, if there was one."""

    def __init__(self, message: str, code: int | None = None, *, daily_quota: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.daily_quota = daily_quota  # waiting minutes will not help: it renews tomorrow


Transport = Callable[[LLMRequest, LLMConfig], RawReply]


def read_api_key(env_file: Path = Path(".env")) -> str:
    key = os.environ.get(KEY_NAME, "").strip()
    if not key and env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            name, separator, value = line.partition("=")
            if separator and name.strip() == KEY_NAME:
                key = value.strip().strip("\"'")
    if not key:
        raise LLMError(f"{KEY_NAME} is not set; copy .env.example to .env", fatal=True)
    return key


def has_api_key(env_file: Path = Path(".env")) -> bool:
    """Whether new calls can be made. The key itself never leaves this module."""
    try:
        read_api_key(env_file)
    except LLMError:
        return False
    return True


def gemini_transport(env_file: Path = Path(".env")) -> Transport:
    """Build the real transport. The SDK and the key are only touched on the first call."""
    lock = threading.Lock()
    clients: list[Any] = []

    def send(request: LLMRequest, config: LLMConfig) -> RawReply:
        from google import genai
        from google.genai import errors, types

        with lock:
            if not clients:
                options = types.HttpOptions(timeout=int(config.request_timeout_seconds * 1000))
                clients.append(genai.Client(api_key=read_api_key(env_file), http_options=options))
        schema = json.loads(request.response_schema) if request.response_schema else None
        generation = types.GenerateContentConfig(
            system_instruction=request.system,
            temperature=config.temperature,
            max_output_tokens=config.max_output_tokens,
            response_mime_type=request.mime_type,
            response_json_schema=schema,
            thinking_config=types.ThinkingConfig(thinking_level=config.thinking_level),
        )
        try:
            reply = clients[0].models.generate_content(
                model=request.model, contents=request.prompt, config=generation
            )
        except errors.APIError as exc:
            daily = exc.code == 429 and DAILY_QUOTA in json.dumps(exc.details, default=str)
            raise TransportError(
                f"{exc.code}: {exc.message}", code=exc.code, daily_quota=daily
            ) from exc
        except Exception as exc:  # network layer of a third-party SDK
            raise TransportError(f"{type(exc).__name__}: {exc}") from exc
        usage = reply.usage_metadata
        thoughts = (usage and usage.thoughts_token_count) or 0
        return RawReply(
            text=reply.text or "",
            model_version=reply.model_version or "",
            input_tokens=(usage and usage.prompt_token_count) or 0,
            output_tokens=((usage and usage.candidates_token_count) or 0) + thoughts,
            thought_tokens=thoughts,
        )

    return send


def served_by_requested_model(requested: str, served: str) -> bool:
    """True when ``served`` is the requested model, optionally with a version suffix."""
    served = served.removeprefix("models/")
    return re.fullmatch(re.escape(requested) + r"(-\d[\w.-]*)?", served) is not None


class LLMClient:
    def __init__(
        self,
        config: LLMConfig,
        cache: ResponseCache,
        transport: Transport,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config
        self.cache = cache
        self._transport = transport
        self._sleep = sleep
        self._lock = threading.Lock()
        self._reserved = 0.0
        self._in_flight: dict[str, threading.Lock] = {}

    @property
    def spent_usd(self) -> float:
        """Read from the ledger each time: another process may have spent since."""
        return self.cache.spent_usd()

    def key(self, request: LLMRequest) -> str:
        """The cache key: everything that can change the reply."""
        settings = {
            "temperature": self.config.temperature,
            "thinking_level": self.config.thinking_level,
            "max_output_tokens": self.config.max_output_tokens,
        }
        described = asdict(request)
        # Keys of requests that leave these at their defaults stay as they were.
        if not request.response_schema:
            del described["response_schema"]
        if request.mime_type == JSON_REPLY:
            del described["mime_type"]
        return cache_key({**described, **settings})

    def forget(self, keys: Iterable[str]) -> int:
        """Delete stored replies to typed questions; see ``ResponseCache.forget``."""
        return self.cache.forget(keys)

    def has_reply(self, request: LLMRequest) -> bool:
        """True when ``request`` is answered from the cache, without a call."""
        return self.cache.get(self.key(request)) is not None

    def cost(self, model: str, input_tokens: int, output_tokens: int) -> float:
        price = self.config.pricing[model]
        return (
            input_tokens * price.input_usd_per_million
            + output_tokens * price.output_usd_per_million
        ) / 1_000_000

    def _reserve(self, request: LLMRequest) -> float:
        """Set aside the worst-case cost of a call, refusing it if the cap could be passed."""
        input_tokens = (len(request.system) + len(request.prompt)) // CHARS_PER_TOKEN
        worst = self.cost(request.model, input_tokens, self.config.max_output_tokens)
        with self._lock:
            spent = self.cache.spent_usd()
            if spent + self._reserved + worst > self.config.budget_usd:
                raise LLMError(
                    f"budget cap reached: ${spent:.2f} spent of "
                    f"${self.config.budget_usd:.2f}; raise llm.budget_usd to continue",
                    infrastructure=True,
                    fatal=True,
                )
            self._reserved += worst
        return worst

    def _send(self, request: LLMRequest) -> RawReply:
        attempts = self.config.max_retries + 1
        for attempt in range(1, attempts + 1):
            try:
                return self._transport(request, self.config)
            except TransportError as exc:
                retryable = (exc.code is None or exc.code in RETRYABLE) and not exc.daily_quota
                log.warning(
                    "llm_call_failed",
                    extra={
                        "model": request.model,
                        "attempt": attempt,
                        "of": attempts,
                        "retrying": retryable and attempt < attempts,
                        "error": str(exc)[:300],
                    },
                )
                if exc.daily_quota:
                    raise LLMError(DAILY_QUOTA_SPENT, infrastructure=True, fatal=True) from exc
                if not retryable:
                    # A rejected request or key fails the same way every time.
                    raise LLMError(
                        f"model call rejected: {exc}", infrastructure=True, fatal=True
                    ) from exc
                if attempt == attempts:
                    raise LLMError(
                        f"model call failed after {attempts} attempts: {exc}", infrastructure=True
                    ) from exc
                self._sleep(self.config.initial_backoff_seconds * 2 ** (attempt - 1))
        raise AssertionError("unreachable")

    def generate(self, request: LLMRequest) -> LLMResponse:
        """Return the reply to ``request``, calling the model only if it is not cached."""
        key = self.key(request)
        # Identical requests wait for the first one. Otherwise two workers would each get
        # their own reply, the cache would keep one, and a replay would not match the run.
        with self._lock:
            flight = self._in_flight.setdefault(key, threading.Lock())
        with flight:
            return self._cached_or_called(key, request)

    def _cached_or_called(self, key: str, request: LLMRequest) -> LLMResponse:
        entry = self.cache.get(key)
        if entry is not None:
            return LLMResponse(**entry["response"], cached=True)

        reserved = self._reserve(request)
        try:
            reply = self._send(request)
            cost = self.cost(request.model, reply.input_tokens, reply.output_tokens)
            self.cache.record_spend(key, request.model, cost)
        finally:
            with self._lock:
                self._reserved -= reserved

        if not served_by_requested_model(request.model, reply.model_version):
            log.error(
                "llm_wrong_model",
                extra={"model": request.model, "answered_by": reply.model_version},
            )
            raise LLMError(
                f"asked for {request.model} but {reply.model_version!r} answered; "
                "update the model id in the run config",
                infrastructure=True,
                fatal=True,
            )
        response = {**asdict(reply), "cost_usd": cost}
        self.cache.put(key, {"request": asdict(request), "response": response})
        return LLMResponse(**response, cached=False)


def parse_json_object(text: str) -> dict[str, Any]:
    """Parse a reply that should be one JSON object, tolerating a Markdown fence."""
    body = text.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", body, flags=re.DOTALL)
    if fenced:
        body = fenced.group(1)
    value = json.loads(body)
    if not isinstance(value, dict):
        raise ValueError("the reply is JSON but not an object")
    return value


def generate_checked(
    client: LLMClient,
    request: LLMRequest,
    check: Callable[[str], Any],
    *,
    repairs: int,
    noun: str,
    instruction: str,
) -> tuple[Any, list[LLMResponse]]:
    """Get a reply that passes ``check``, allowing ``repairs`` further attempts.

    ``check`` turns the reply text into a result or raises ValueError. Raises LLMError
    (not an infrastructure failure) when the model never produces a usable reply.
    """
    responses: list[LLMResponse] = []
    current = request
    for attempt in range(repairs + 1):
        response = client.generate(current)
        responses.append(response)
        try:
            return check(response.text), responses
        except ValueError as exc:
            problem = str(exc)
            log.warning(
                "llm_malformed_reply", extra={"attempt": attempt + 1, "error": problem[:300]}
            )
            # Numbered from the second repair on, so that a model repeating itself is asked
            # again instead of being answered from the cache.
            number = f"This is repair attempt {attempt + 1}. " if attempt else ""
            current = replace(
                request,
                prompt=(
                    f"{request.prompt}\n\nYour previous reply could not be used: {problem[:500]}\n"
                    f"Previous reply:\n{response.text[:2000]}\n{number}{instruction}"
                ),
            )
    error = LLMError(f"no usable {noun} after repair: {problem[:300]}")
    error.responses = responses
    raise error


def generate_json(
    client: LLMClient, request: LLMRequest, check: Callable[[dict[str, Any]], Any]
) -> tuple[Any, list[LLMResponse]]:
    """``generate_checked`` for a reply that is one JSON object."""
    return generate_checked(
        client,
        request,
        lambda text: check(parse_json_object(text)),
        repairs=client.config.json_repair_attempts,
        noun="JSON",
        instruction="Reply again with only the JSON object.",
    )


def build_client(
    config: LLMConfig, cache_dir: Path, archive: Path | None = None, side_dir: Path | None = None
) -> LLMClient:
    """The real client. ``archive`` first fills the cache with committed replies; with a
    ``side_dir``, new replies are stored there instead of in the cache.
    """
    if archive is not None:
        restore_cache(archive, cache_dir)
    cache = ResponseCache(cache_dir) if side_dir is None else SideCache(cache_dir, side_dir)
    return LLMClient(config, cache, gemini_transport())


def probe(client: LLMClient) -> list[tuple[str, LLMResponse]]:
    """One tiny real call per configured model, to check access, model ids and token use."""
    request = {"system": "Reply with a JSON object only.", "prompt": 'Return {"ok": true}.'}
    return [
        (model, client.generate(LLMRequest(model=model, **request)))
        for model in client.config.models
    ]
