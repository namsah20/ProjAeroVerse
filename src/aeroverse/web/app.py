"""HTTP routes. Each one checks its input and calls the service or a page function."""

import json
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import urlsplit

import pydantic
from fastapi import FastAPI, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from aeroverse.config import RunConfig, Setup
from aeroverse.errors import AeroVerseError, DataError, LLMError, ValidationError
from aeroverse.llm.client import LLMClient
from aeroverse.logging import get_logger
from aeroverse.web import pages
from aeroverse.web.history import NotFound
from aeroverse.web.service import WebService

log = get_logger(__name__)

LOCAL_HOSTS = ("127.0.0.1", "localhost")
STATUS_OF = ((NotFound, 404), (ValidationError, 400), (LLMError, 502), (DataError, 503))


class TurnRequest(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid")

    question: str
    conversation_id: int | None = None


class ChatRequest(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid")

    message: str | None = None
    conversation_id: int | None = None
    turn_id: int | None = None  # reply again to a message that got none
    setup: Setup | None = None
    model: str | None = None


class AnswerRequest(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid")

    setup: Setup
    model: str
    refusal: bool = False
    check_columns: bool = False


class ConversationUpdate(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid")

    title: str | None = pydantic.Field(default=None, min_length=1, max_length=120)
    saved: bool | None = None


def _refused(request: Request) -> JSONResponse | None:
    """Stop other web pages from using this server through the visitor's browser.

    A question can cost money, so a change is accepted only from a local page, and a body only
    as JSON, which a foreign page cannot send without the browser asking first.
    """
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return None
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).hostname not in LOCAL_HOSTS:
        return JSONResponse({"error": "requests from other sites are not accepted"}, 403)
    content = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if request.method != "DELETE" and content != "application/json":
        return JSONResponse({"error": "send the body as application/json"}, 415)
    return None


def _stream(events: Iterable[dict]) -> StreamingResponse:
    """Server-sent events, one JSON object each."""
    lines = (f"data: {json.dumps(event)}\n\n" for event in events)
    return StreamingResponse(
        lines, media_type="text/event-stream", headers={"Cache-Control": "no-store"}
    )


def create_app(config: RunConfig, client: LLMClient) -> FastAPI:
    service = WebService(config, client)
    app = FastAPI(title="AeroVerse", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(LOCAL_HOSTS))

    @app.middleware("http")
    async def local_changes_only(request: Request, call_next):
        return _refused(request) or await call_next(request)

    @app.exception_handler(AeroVerseError)
    def explain(request: Request, error: AeroVerseError) -> JSONResponse:
        code = next((code for kind, code in STATUS_OF if isinstance(error, kind)), 500)
        log.warning("web_error", extra={"path": request.url.path, "error": str(error)[:300]})
        return JSONResponse({"error": str(error), "kind": type(error).__name__}, code)

    @app.get("/api/status")
    def status() -> dict:
        return service.status()

    @app.get("/api/conversations")
    def conversations() -> list:
        return service.history.conversations()

    @app.get("/api/conversations/{conversation_id}")
    def conversation(conversation_id: int) -> dict:
        return service.history.conversation(conversation_id)

    @app.patch("/api/conversations/{conversation_id}")
    def update(conversation_id: int, change: ConversationUpdate) -> dict:
        service.history.update(conversation_id, title=change.title, saved=change.saved)
        return {"ok": True}

    @app.delete("/api/conversations/{conversation_id}")
    def delete(conversation_id: int) -> dict:
        service.history.delete(conversation_id)
        return {"ok": True}

    @app.post("/api/chat")
    def chat(sent: ChatRequest) -> StreamingResponse:
        return _stream(
            service.chat(
                sent.message,
                conversation_id=sent.conversation_id,
                turn_id=sent.turn_id,
                setup=sent.setup,
                model=sent.model,
            )
        )

    @app.post("/api/turns")
    def add_turn(turn: TurnRequest) -> dict:
        return service.add_turn(turn.question, turn.conversation_id)

    @app.post("/api/turns/{turn_id}/answers")
    def add_answer(turn_id: int, wanted: AnswerRequest) -> dict:
        return service.answer_turn(
            turn_id,
            wanted.setup,
            wanted.model,
            refusal=wanted.refusal,
            check_columns=wanted.check_columns,
        )

    @app.get("/api/layers")
    def layers() -> list:
        return pages.layers(config, service.resources.schema)

    @app.get("/api/quality")
    def quality() -> dict:
        return pages.quality(config)

    @app.get("/api/evaluation")
    def evaluation() -> dict:
        return pages.evaluation(config)

    @app.get("/api/evaluation/questions")
    def questions() -> list:
        return pages.questions(config)

    @app.get("/api/evaluation/questions/{question_id}")
    def question(question_id: str, model: str) -> dict:
        return pages.question(config, question_id, model)

    _serve_frontend(app, service.web.frontend_dir)
    return app


def _serve_frontend(app: FastAPI, directory: Path) -> None:
    if (directory / "index.html").exists():
        app.mount("/", StaticFiles(directory=directory, html=True), name="frontend")
        return

    @app.get("/")
    def missing() -> PlainTextResponse:
        return PlainTextResponse(
            f"The API is running, but the pages are not built ({directory}). Run `make web`.", 503
        )
