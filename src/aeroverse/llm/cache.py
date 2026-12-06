"""Disk cache for model responses, plus the ledger of money actually spent.

A cache entry is keyed by everything that can change a reply, including the repeat
number, so repeats are separate calls while a rerun of the same repeat costs nothing.
"""

import hashlib
import json
import threading
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

LEDGER = "spend.jsonl"


def cache_key(request: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()


class ResponseCache:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self._lock = threading.Lock()

    def _path(self, key: str) -> Path:
        return self.directory / key[:2] / f"{key}.json"

    def get(self, key: str) -> dict[str, Any] | None:
        try:
            return json.loads(self._path(key).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None  # missing, or cut off by an interrupted run

    def put(self, key: str, entry: Mapping[str, Any]) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(f".{threading.get_ident()}.tmp")
        temporary.write_text(json.dumps(entry, indent=1), encoding="utf-8")
        temporary.replace(path)

    def remove(self, key: str) -> bool:
        """Delete one entry; True if there was one."""
        try:
            self._path(key).unlink()
        except FileNotFoundError:
            return False
        return True

    def forget(self, keys: Iterable[str]) -> int:
        """Delete replies kept for one person's questions. This cache holds none: its
        entries are what makes a run repeatable, so nothing is removed.
        """
        return 0

    def spent_usd(self) -> float:
        ledger = self.directory / LEDGER
        if not ledger.exists():
            return 0.0
        text = ledger.read_text(encoding="utf-8")
        # Another process may be writing: a line counts once it is complete.
        lines = text[: text.rfind("\n") + 1].splitlines()
        return sum(json.loads(line)["cost_usd"] for line in lines if line.strip())

    def record_spend(self, key: str, model: str, cost_usd: float) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"key": key, "model": model, "cost_usd": cost_usd})
        with self._lock, (self.directory / LEDGER).open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


class LedgerOnlyCache(ResponseCache):
    """Never replays or stores a reply, but counts its cost in the same ledger.

    For measurements that need a fresh call and must stay under the same budget cap.
    """

    def get(self, key: str) -> dict[str, Any] | None:
        return None

    def put(self, key: str, entry: Mapping[str, Any]) -> None:
        return None


class SideCache(ResponseCache):
    """Replays the main cache, but stores new replies in a directory of their own.

    For questions typed by hand: they stay out of the archive of the published runs, while
    their cost goes to the same ledger and counts against the same cap.
    """

    def __init__(self, directory: Path, side: Path) -> None:
        super().__init__(directory)
        self._side = ResponseCache(side)

    def get(self, key: str) -> dict[str, Any] | None:
        return super().get(key) or self._side.get(key)

    def put(self, key: str, entry: Mapping[str, Any]) -> None:
        self._side.put(key, entry)

    def forget(self, keys: Iterable[str]) -> int:
        """Delete these replies from the side directory. The main cache is not touched."""
        return sum(self._side.remove(key) for key in keys)
