import io
import json
import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from aeroverse.logging import ROOT_LOGGER, configure_logging, get_logger


@pytest.fixture(autouse=True)
def _restore_logger() -> Iterator[None]:
    logger = logging.getLogger(ROOT_LOGGER)
    handlers, level, propagate = list(logger.handlers), logger.level, logger.propagate
    yield
    logger.handlers, logger.propagate = handlers, propagate
    logger.setLevel(level)


def _lines(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_log_line_is_json_with_extra_fields() -> None:
    stream = io.StringIO()
    configure_logging(stream=stream)
    get_logger("ingest").info("loaded", extra={"rows": 10, "path": Path("data/raw")})
    (line,) = _lines(stream)
    assert line["event"] == "loaded"
    assert line["level"] == "INFO"
    assert line["logger"] == "aeroverse.ingest"
    assert line["rows"] == 10
    assert line["path"] == str(Path("data/raw"))
    assert line["time"].endswith("+00:00")


def test_extra_fields_cannot_overwrite_core_keys() -> None:
    stream = io.StringIO()
    configure_logging(stream=stream)
    get_logger("x").warning("real", extra={"event": "spoofed", "level": "DEBUG"})
    (line,) = _lines(stream)
    assert (line["event"], line["level"]) == ("real", "WARNING")


def test_exception_is_included() -> None:
    stream = io.StringIO()
    configure_logging(stream=stream)
    try:
        raise KeyError("carrier")
    except KeyError:
        get_logger("aeroverse.marts").exception("failed")
    (line,) = _lines(stream)
    assert "KeyError" in line["exception"]


def test_configuring_twice_does_not_duplicate_lines() -> None:
    first, second = io.StringIO(), io.StringIO()
    configure_logging(stream=first)
    configure_logging(level="WARNING", stream=second)
    log = get_logger(ROOT_LOGGER)
    log.info("hidden")
    log.warning("shown")
    assert first.getvalue() == ""
    assert [line["event"] for line in _lines(second)] == ["shown"]
