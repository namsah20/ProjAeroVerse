"""Run the web interface: on this machine, or online behind an HTTPS proxy."""

from collections.abc import Callable, Sequence
from typing import Any

import uvicorn

from aeroverse.config import RunConfig
from aeroverse.errors import ValidationError
from aeroverse.llm.client import LLMClient, build_client
from aeroverse.web.app import create_app
from aeroverse.web.security import SESSION_PATH, session_token
from aeroverse.web.service import settings

ALL_ADDRESSES = "0.0.0.0"


def public_names(configured: Sequence[str], given: Sequence[str]) -> tuple[str, ...]:
    """The names the site is reached by online, each once, in lower case."""
    names = (name.strip().lower() for name in (*configured, *given))
    return tuple(dict.fromkeys(name for name in names if name))


def serve(
    config: RunConfig,
    *,
    client: LLMClient | None = None,
    run: Callable[..., Any] = uvicorn.run,
    announce: Callable[[str], Any] = print,
    new_session: bool = False,
    public_hosts: Sequence[str] = (),
) -> None:
    """Block until interrupted.

    With ``web.host`` on the loopback address it is reachable from this machine only. Online it
    listens on every address of its container, where only the proxy in front of it can reach
    it; ``public_hosts`` (added to ``web.public_hosts``) are the names visitors use.

    The session link is kept beside the history file, so one link keeps working across starts;
    ``new_session`` replaces it, and every browser must then open the new link.
    """
    web = settings(config)
    hosts = public_names(web.public_hosts, public_hosts)
    if web.host == ALL_ADDRESSES and not hosts:
        raise ValidationError(
            "web.host 0.0.0.0 serves the network, so the site's public name must be given: "
            "web.public_hosts or --public-host"
        )
    client = client or build_client(
        config.llm,
        config.paths.cache_dir,
        config.paths.cache_archive,
        config.paths.adhoc_cache_dir,
    )
    token = session_token(web.history_file.with_suffix(".session"), renew=new_session)
    app = create_app(config, client, token=token, public_hosts=hosts)
    query = f"{SESSION_PATH}?token={token}"
    address = f"https://{hosts[0]}{query}" if hosts else f"http://{web.host}:{web.port}{query}"
    announce(f"Open AeroVerse with this link (stop with Ctrl+C):\n{address}")
    run(app, host=web.host, port=web.port, log_level="warning")
