import importlib
import pkgutil
import socket

import pytest

import aeroverse


def test_every_module_imports() -> None:
    names = [m.name for m in pkgutil.walk_packages(aeroverse.__path__, "aeroverse.")]
    for name in names:
        importlib.import_module(name)
    assert {"aeroverse.pipeline.validator", "aeroverse.evalx.runner"} <= set(names)


def test_network_is_blocked() -> None:
    with socket.socket() as sock, pytest.raises(RuntimeError, match="network"):
        sock.connect(("192.0.2.1", 443))
