"""Run the web interface on this machine."""

from collections.abc import Callable
from typing import Any

import uvicorn

from aeroverse.config import RunConfig
from aeroverse.llm.client import LLMClient, build_client
from aeroverse.web.app import create_app
from aeroverse.web.service import settings


def serve(
    config: RunConfig,
    *,
    client: LLMClient | None = None,
    run: Callable[..., Any] = uvicorn.run,
    announce: Callable[[str], Any] = print,
) -> None:
    """Block until interrupted. It listens on the loopback address only."""
    web = settings(config)
    client = client or build_client(
        config.llm,
        config.paths.cache_dir,
        config.paths.cache_archive,
        config.paths.adhoc_cache_dir,
    )
    app = create_app(config, client)
    announce(f"AeroVerse is at http://{web.host}:{web.port} (stop with Ctrl+C)")
    run(app, host=web.host, port=web.port, log_level="warning")
