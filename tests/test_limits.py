"""Limits on the memory a query takes and the size of its result."""

from pathlib import Path

import duckdb
import pytest
from factories import warehouse_config

from aeroverse.config import RunConfig
from aeroverse.errors import ValidationError
from aeroverse.pipeline.executor import execute_query


@pytest.fixture
def config(tmp_path: Path) -> RunConfig:
    config = warehouse_config(tmp_path)
    duckdb.connect(str(config.paths.database)).close()
    return config


def test_a_huge_value_is_refused(config: RunConfig) -> None:
    def run(sql: str):
        return execute_query(
            config.paths.database, sql, timeout_seconds=10, row_limit=10, max_result_chars=1000
        )

    assert run("SELECT repeat('x', 1000) AS ok").rows
    with pytest.raises(ValidationError, match="more than 1000 characters"):
        run("SELECT repeat('x', 1001)")
    with pytest.raises(ValidationError, match="characters"):
        run("SELECT list_value(repeat('x', 600), repeat('y', 600))")


def test_a_query_cannot_take_more_than_its_memory(config: RunConfig) -> None:
    heavy = "SELECT list(range::VARCHAR || repeat('x', 100)) FROM range(5000000)"
    with pytest.raises(ValidationError, match="query failed"):
        execute_query(
            config.paths.database, heavy, timeout_seconds=30, row_limit=10, memory_limit_mb=100
        )
