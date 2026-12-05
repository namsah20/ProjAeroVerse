import tarfile
from pathlib import Path

import pytest
from factories import make_config
from typer.testing import CliRunner

from aeroverse import cli
from aeroverse.errors import DataError, ValidationError
from aeroverse.llm.archive import pack, pack_cache, restore_cache
from aeroverse.llm.cache import ResponseCache, cache_key
from aeroverse.llm.client import build_client

KEYS = [cache_key({"n": n}) for n in range(3)]


def filled(directory: Path) -> ResponseCache:
    cache = ResponseCache(directory)
    for n, key in enumerate(KEYS):
        cache.put(key, {"response": {"text": str(n)}})
    cache.record_spend(KEYS[0], "m", 1.5)
    return cache


def test_round_trip_leaves_the_ledger_behind_and_keeps_existing_entries(tmp_path: Path) -> None:
    filled(tmp_path / "a")
    archive = tmp_path / "out" / "cache.tar.gz"
    assert pack_cache(tmp_path / "a", archive) == 3

    target = ResponseCache(tmp_path / "b")
    target.put(KEYS[0], {"response": {"text": "mine"}})
    assert restore_cache(archive, tmp_path / "b") == 2
    assert target.get(KEYS[0]) == {"response": {"text": "mine"}}
    assert target.get(KEYS[2]) == {"response": {"text": "2"}}
    assert target.spent_usd() == 0.0
    assert restore_cache(archive, tmp_path / "b") == 0


def test_the_same_cache_gives_the_same_bytes(tmp_path: Path) -> None:
    filled(tmp_path / "a")
    pack_cache(tmp_path / "a", tmp_path / "one.tar.gz")
    first = (tmp_path / "one.tar.gz").read_bytes()
    filled(tmp_path / "a")  # rewritten files, new modification times
    pack_cache(tmp_path / "a", tmp_path / "two.tar.gz")
    assert (tmp_path / "two.tar.gz").read_bytes() == first


def test_missing_archive_is_not_an_error(tmp_path: Path) -> None:
    assert restore_cache(tmp_path / "none.tar.gz", tmp_path / "b") == 0


def test_nothing_to_pack(tmp_path: Path) -> None:
    with pytest.raises(DataError, match="no cached replies"):
        pack_cache(tmp_path, tmp_path / "x.tar.gz")


@pytest.mark.parametrize("name", ["../escape.json", "ab/not-a-hash.json", "spend.jsonl"])
def test_unexpected_names_are_refused(tmp_path: Path, name: str) -> None:
    (tmp_path / "payload").write_text("{}")
    with tarfile.open(tmp_path / "bad.tar.gz", "w:gz") as tar:
        tar.add(tmp_path / "payload", arcname=name)
    with pytest.raises(DataError, match="unexpected entry"):
        restore_cache(tmp_path / "bad.tar.gz", tmp_path / "cache")
    assert not (tmp_path / "escape.json").exists()


def test_damaged_archive(tmp_path: Path) -> None:
    (tmp_path / "bad.tar.gz").write_bytes(b"not an archive")
    with pytest.raises(DataError, match="cannot restore"):
        restore_cache(tmp_path / "bad.tar.gz", tmp_path / "cache")


def test_pack_command_and_client_restore(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    filled(config.paths.cache_dir)
    result = CliRunner().invoke(cli.app, ["pack-cache", "--config", str(tmp_path / "run.yaml")])
    assert result.exit_code == 0, result.output
    assert "pack-cache: 3 replies" in result.output
    client = build_client(config.llm, tmp_path / "fresh", config.paths.cache_archive)
    assert client.cache.get(KEYS[1]) == {"response": {"text": "1"}}


def test_a_config_without_an_archive_cannot_pack(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    paths = config.paths.model_copy(update={"cache_archive": None})
    with pytest.raises(ValidationError, match="cache_archive"):
        pack(config.model_copy(update={"paths": paths}))
