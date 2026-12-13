"""What keeps other web pages and other programs away from the server.

On a laptop the server listens on the loopback address only, but two others can still reach it:
a page open in the same browser, and a program running on the same machine. Online (see
docs/deploy.md) anyone can reach it. A question can cost money, so all of them are kept out.

- Only the local host names, and the public names the site is given, are served; a change is
  accepted only from a page of those names.
- The API needs a session cookie, set by opening the link the server prints when it starts. The
  link stays the same from one start to the next, kept in a file only its owner can read, until
  a new session is asked for.
- Changes that can cost money are limited in number per minute.
- A request body is refused as soon as it is larger than anything the pages send.
- Responses forbid framing and loading anything from elsewhere.
- Online, the session cookie is sent over HTTPS only.
"""

import os
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import FastAPI, Query, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

LOCAL_HOSTS = ("127.0.0.1", "localhost")
COOKIE = "aeroverse_session"
SESSION_PATH = "/api/session"
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
        "form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}
NO_SESSION = (
    "This browser has no session. Open the full link you were given, the one ending in "
    "?token=..., or on your own machine the link the server printed when it started (`make web`)."
)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def session_token(path: Path, *, renew: bool = False) -> str:
    """The token kept in ``path``; a new one when there is none yet or ``renew`` asks for it."""
    if not renew and path.is_file():
        kept = path.read_text(encoding="utf-8").strip()
        if len(kept) >= 32:
            return kept
    token = new_token()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as file:
        file.write(token)
    return token


def _matches(given: str, token: str) -> bool:
    return secrets.compare_digest(given.encode(), token.encode())


class RateLimit:
    """At most ``per_minute`` actions in any sixty seconds."""

    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.per_minute = per_minute
        self._clock = clock
        self._taken: deque[float] = deque()
        self._lock = threading.Lock()

    def wait(self) -> float:
        """Take a place and return 0, or return the seconds until one is free."""
        with self._lock:
            now = self._clock()
            while self._taken and now - self._taken[0] >= 60:
                self._taken.popleft()
            if len(self._taken) >= self.per_minute:
                return 60 - (now - self._taken[0])
            self._taken.append(now)
            return 0.0


class BodyLimit:
    """Answer 413 to a body over ``max_bytes``, reading no more of it than that."""

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = dict(scope["headers"]).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > self.max_bytes:
            await self._refuse(scope, receive, send)
            return
        # A body sent in pieces declares no length, so it is counted as it arrives.
        held: list[Message] = []
        size = 0
        while True:
            message = await receive()
            held.append(message)
            size += len(message.get("body", b""))
            if size > self.max_bytes:
                await self._refuse(scope, receive, send)
                return
            if message["type"] != "http.request" or not message.get("more_body"):
                break

        async def replay() -> Message:
            return held.pop(0) if held else await receive()

        await self.app(scope, replay, send)

    async def _refuse(self, scope: Scope, receive: Receive, send: Send) -> None:
        reply = JSONResponse({"error": f"a request can be at most {self.max_bytes} bytes"}, 413)
        await reply(scope, receive, send)


def _foreign(request: Request, hosts: tuple[str, ...]) -> JSONResponse | None:
    """A change is accepted only from a page of ``hosts``, and a body only as JSON, which a
    foreign page cannot send without the browser asking first.
    """
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).hostname not in hosts:
        return JSONResponse({"error": "requests from other sites are not accepted"}, 403)
    content = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if request.method != "DELETE" and content != "application/json":
        return JSONResponse({"error": "send the body as application/json"}, 415)
    return None


def _refusal(
    request: Request, token: str, limit: RateLimit, hosts: tuple[str, ...]
) -> JSONResponse | None:
    changes = request.method not in ("GET", "HEAD", "OPTIONS")
    if changes and (refused := _foreign(request, hosts)):
        return refused
    path = request.url.path
    guarded = bool(token) and path.startswith("/api/") and path != SESSION_PATH
    if guarded and not _matches(request.cookies.get(COOKIE, ""), token):
        return JSONResponse({"error": NO_SESSION}, 401)
    # Every POST can lead to a model call.
    if request.method == "POST" and (seconds := limit.wait()):
        return JSONResponse(
            {"error": f"too many requests; try again in {int(seconds) + 1} seconds"},
            429,
            headers={"Retry-After": str(int(seconds) + 1)},
        )
    return None


def secure(
    app: FastAPI,
    *,
    token: str,
    requests_per_minute: int,
    max_body_bytes: int,
    public_hosts: tuple[str, ...] = (),
) -> None:
    """Put every protection around ``app``. An empty ``token`` asks for no session.

    ``public_hosts`` are the names the site is reached by online, through an HTTPS proxy.
    """
    limit = RateLimit(requests_per_minute)
    hosts = (*LOCAL_HOSTS, *public_hosts)

    if token:

        @app.get(SESSION_PATH)
        def session(given: Annotated[str, Query(alias="token")] = "") -> Response:
            if not _matches(given, token):
                return JSONResponse({"error": NO_SESSION}, 401)
            reply = RedirectResponse("/", status_code=303)
            reply.set_cookie(
                COOKIE,
                token,
                httponly=True,
                samesite="strict",
                path="/",
                secure=bool(public_hosts),
            )
            return reply

    # Middleware added later wraps what was added before, so the first added runs last.
    @app.middleware("http")
    async def guard(request: Request, call_next):
        return _refusal(request, token, limit, hosts) or await call_next(request)

    app.add_middleware(BodyLimit, max_bytes=max_body_bytes)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(hosts))

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response
