"""Saved conversations, in a local SQLite file.

A conversation is a list of turns. A turn holds what was typed, the assistant's side of it
("chat"), the answers of one or more setups to the question it stands for, and answers under
other readings of its terms, asked for one at a time, and the reader's thumbs up or down.
"""

import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aeroverse.errors import DataError, ValidationError

TITLE_CHARS = 60
SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
    saved INTEGER NOT NULL DEFAULT 0, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    question TEXT NOT NULL, chat TEXT);
CREATE TABLE IF NOT EXISTS answers (
    turn_id INTEGER NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
    setup TEXT NOT NULL, model TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (turn_id, setup, model));
CREATE TABLE IF NOT EXISTS readings (
    turn_id INTEGER NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
    reading TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (turn_id, reading));
CREATE TABLE IF NOT EXISTS feedback (
    turn_id INTEGER PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,
    verdict TEXT NOT NULL CHECK (verdict IN ('up', 'down')), note TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS replies (
    turn_id INTEGER NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
    key TEXT NOT NULL, PRIMARY KEY (turn_id, key));
"""


class NotFound(ValidationError):
    """No conversation or turn with that id."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def _read(chat: str | None) -> dict[str, Any] | None:
    return None if chat is None else json.loads(chat)


class History:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._open() as db:
            db.executescript(SCHEMA)
            # A history written before there was a chat gains the column.
            if "chat" not in {row["name"] for row in db.execute("PRAGMA table_info(turns)")}:
                db.execute("ALTER TABLE turns ADD COLUMN chat TEXT")

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        """One connection per operation, so that requests on different threads never share one."""
        try:
            db = sqlite3.connect(self.path, timeout=10)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA secure_delete = ON")  # deleted text is overwritten
            try:
                with db:  # commits, or rolls back on an error
                    yield db
            finally:
                db.close()
        except sqlite3.Error as exc:
            raise DataError(f"history file {self.path} cannot be used: {exc}") from exc

    def add_turn(self, question: str, conversation_id: int | None = None) -> tuple[int, int]:
        """Append a question, starting a conversation when none is given."""
        with self._open() as db:
            if conversation_id is None:
                title = " ".join(question.split())
                if len(title) > TITLE_CHARS:
                    title = f"{title[: TITLE_CHARS - 1].rstrip()}…"
                conversation_id = db.execute(
                    "INSERT INTO conversations (title, updated) VALUES (?, ?)", (title, _now())
                ).lastrowid
            else:
                self._require(db, conversation_id)
                self._touch(db, conversation_id)
            turn_id = db.execute(
                "INSERT INTO turns (conversation_id, question) VALUES (?, ?)",
                (conversation_id, question),
            ).lastrowid
        return conversation_id, turn_id

    def turn(self, turn_id: int) -> dict[str, Any]:
        with self._open() as db:
            row = db.execute(
                "SELECT id, conversation_id, question, chat FROM turns WHERE id = ?", (turn_id,)
            ).fetchone()
        if row is None:
            raise NotFound(f"no question with id {turn_id}")
        return {**dict(row), "chat": _read(row["chat"])}

    def has_turn(self, turn_id: int) -> bool:
        with self._open() as db:
            return db.execute("SELECT 1 FROM turns WHERE id = ?", (turn_id,)).fetchone() is not None

    def add_reply(self, turn_id: int, key: str) -> None:
        """Note that a turn depends on the stored model reply ``key``."""
        with self._open() as db:
            if db.execute("SELECT 1 FROM turns WHERE id = ?", (turn_id,)).fetchone() is None:
                raise NotFound(f"no question with id {turn_id}")
            db.execute("INSERT OR IGNORE INTO replies VALUES (?, ?)", (turn_id, key))

    def replies_only_of(self, conversation_id: int) -> list[str]:
        """Stored replies that no other conversation depends on."""
        with self._open() as db:
            self._require(db, conversation_id)
            rows = db.execute(
                "SELECT r.key FROM replies r JOIN turns t ON t.id = r.turn_id "
                "GROUP BY r.key HAVING min(t.conversation_id) = ? AND max(t.conversation_id) = ?",
                (conversation_id, conversation_id),
            ).fetchall()
        return [row["key"] for row in rows]

    def unused(self, keys: Iterable[str]) -> list[str]:
        """Those of ``keys`` that no turn depends on."""
        with self._open() as db:
            query = "SELECT 1 FROM replies WHERE key = ?"
            return [key for key in keys if db.execute(query, (key,)).fetchone() is None]

    def question(self, turn_id: int) -> str:
        """The question a turn stands for: the rewritten one, if the chat rewrote it."""
        turn = self.turn(turn_id)
        return (turn["chat"] or {}).get("question") or turn["question"]

    def set_chat(self, turn_id: int, chat: dict[str, Any]) -> None:
        with self._open() as db:
            changed = db.execute(
                "UPDATE turns SET chat = ? WHERE id = ?", (json.dumps(chat), turn_id)
            ).rowcount
        if not changed:
            raise NotFound(f"no question with id {turn_id}")

    def add_answer(self, turn_id: int, payload: dict[str, Any]) -> None:
        """Store an answer, replacing an earlier one of the same setup and model."""
        with self._open() as db:
            row = db.execute(
                "SELECT conversation_id FROM turns WHERE id = ?", (turn_id,)
            ).fetchone()
            if row is None:
                raise NotFound(f"no question with id {turn_id}")
            db.execute(
                "INSERT OR REPLACE INTO answers VALUES (?, ?, ?, ?)",
                (turn_id, payload["setup"], payload["model"], json.dumps(payload)),
            )
            self._touch(db, row["conversation_id"])

    def add_reading(self, turn_id: int, reading: str, payload: dict[str, Any]) -> None:
        """Store the answer under another reading, replacing an earlier one of that reading."""
        with self._open() as db:
            row = db.execute(
                "SELECT conversation_id FROM turns WHERE id = ?", (turn_id,)
            ).fetchone()
            if row is None:
                raise NotFound(f"no question with id {turn_id}")
            db.execute(
                "INSERT OR REPLACE INTO readings VALUES (?, ?, ?)",
                (turn_id, reading, json.dumps(payload)),
            )
            self._touch(db, row["conversation_id"])

    def set_feedback(self, turn_id: int, verdict: str | None, note: str = "") -> None:
        """Keep a thumbs up or down on a reply, with a note; ``None`` takes it back."""
        with self._open() as db:
            if db.execute("SELECT 1 FROM turns WHERE id = ?", (turn_id,)).fetchone() is None:
                raise NotFound(f"no question with id {turn_id}")
            db.execute("DELETE FROM feedback WHERE turn_id = ?", (turn_id,))
            if verdict is not None:
                db.execute(
                    "INSERT INTO feedback VALUES (?, ?, ?, ?)", (turn_id, verdict, note, _now())
                )

    def answer_of(self, turn_id: int, setup: str, model: str) -> dict[str, Any] | None:
        with self._open() as db:
            row = db.execute(
                "SELECT payload FROM answers WHERE turn_id = ? AND setup = ? AND model = ?",
                (turn_id, setup, model),
            ).fetchone()
        return None if row is None else json.loads(row["payload"])

    def conversations(self) -> list[dict[str, Any]]:
        """All conversations, the most recently used first."""
        with self._open() as db:
            rows = db.execute(
                "SELECT id, title, saved, updated FROM conversations ORDER BY updated DESC, id DESC"
            ).fetchall()
        return [{**dict(row), "saved": bool(row["saved"])} for row in rows]

    def conversation(self, conversation_id: int) -> dict[str, Any]:
        with self._open() as db:
            found = self._require(db, conversation_id)
            turns = db.execute(
                "SELECT id, question, chat FROM turns WHERE conversation_id = ? ORDER BY id",
                (conversation_id,),
            ).fetchall()
            answers = db.execute(
                "SELECT a.turn_id, a.payload FROM answers a JOIN turns t ON t.id = a.turn_id "
                "WHERE t.conversation_id = ? ORDER BY a.setup, a.model",
                (conversation_id,),
            ).fetchall()
            readings = db.execute(
                "SELECT r.turn_id, r.reading, r.payload FROM readings r "
                "JOIN turns t ON t.id = r.turn_id WHERE t.conversation_id = ? ORDER BY r.rowid",
                (conversation_id,),
            ).fetchall()
            feedback = db.execute(
                "SELECT f.turn_id, f.verdict, f.note FROM feedback f "
                "JOIN turns t ON t.id = f.turn_id WHERE t.conversation_id = ?",
                (conversation_id,),
            ).fetchall()
        given = {
            row["turn_id"]: {"verdict": row["verdict"], "note": row["note"]} for row in feedback
        }
        by_turn: dict[int, list] = {}
        for row in answers:
            by_turn.setdefault(row["turn_id"], []).append(json.loads(row["payload"]))
        read: dict[int, list] = {}
        for row in readings:
            read.setdefault(row["turn_id"], []).append(
                {"reading": row["reading"], "answer": json.loads(row["payload"])}
            )
        return {
            "id": found["id"],
            "title": found["title"],
            "saved": bool(found["saved"]),
            "turns": [
                {
                    **dict(turn),
                    "chat": _read(turn["chat"]),
                    "answers": by_turn.get(turn["id"], []),
                    "readings": read.get(turn["id"], []),
                    "feedback": given.get(turn["id"]),
                }
                for turn in turns
            ],
        }

    def update(
        self, conversation_id: int, *, title: str | None = None, saved: bool | None = None
    ) -> None:
        with self._open() as db:
            self._require(db, conversation_id)
            if title is not None:
                db.execute(
                    "UPDATE conversations SET title = ? WHERE id = ?", (title, conversation_id)
                )
            if saved is not None:
                db.execute(
                    "UPDATE conversations SET saved = ? WHERE id = ?", (saved, conversation_id)
                )

    def delete(self, conversation_id: int) -> None:
        with self._open() as db:
            self._require(db, conversation_id)
            db.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))

    @staticmethod
    def _require(db: sqlite3.Connection, conversation_id: int) -> sqlite3.Row:
        row = db.execute(
            "SELECT id, title, saved FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
        if row is None:
            raise NotFound(f"no conversation with id {conversation_id}")
        return row

    @staticmethod
    def _touch(db: sqlite3.Connection, conversation_id: int) -> None:
        db.execute("UPDATE conversations SET updated = ? WHERE id = ?", (_now(), conversation_id))
