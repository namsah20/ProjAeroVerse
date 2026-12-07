"""Run the web interface on this machine."""

from collections.abc import Callable
from typing import Any

import uvicorn

from aeroverse.config import RunConfig
from aeroverse.llm.client import LLMClient, build_client
from aeroverse.web.app import create_app
from aeroverse.web.security import SESSION_PATH, session_token
from aeroverse.web.service import settings


def serve(
    config: RunConfig,
    *,
    client: LLMClient | None = None,
    run: Callable[..., Any] = uvicorn.run,
    announce: Callable[[str], Any] = print,
    new_session: bool = False,
) -> None:
    """Block until interrupted. It listens on the loopback address only.

    The session link is kept beside the history file, so one link keeps working across starts;
    ``new_session`` replaces it, and every browser must then open the new link.
    """
    web = settings(config)
    client = client or build_client(
        config.llm,
        config.paths.cache_dir,
        config.paths.cache_archive,
        config.paths.adhoc_cache_dir,
    )
    token = session_token(web.history_file.with_suffix(".session"), renew=new_session)
    app = create_app(config, client, token=token)
    address = f"http://{web.host}:{web.port}{SESSION_PATH}?token={token}"
    announce(f"Open AeroVerse with this link (stop with Ctrl+C):\n{address}")
    run(app, host=web.host, port=web.port, log_level="warning")
