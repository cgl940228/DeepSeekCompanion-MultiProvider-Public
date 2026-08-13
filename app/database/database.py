from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from app.config.settings import app_data_dir


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('user','assistant','system')),
    content TEXT NOT NULL,
    proactive INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, id);
CREATE TABLE IF NOT EXISTS schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('daily','once','interval')),
    time_value TEXT NOT NULL,
    prompt TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    last_fired_key TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content TEXT NOT NULL,
    keywords TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS proactive_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trigger_reason TEXT NOT NULL,
    message_id INTEGER,
    created_at TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or app_data_dir() / "companion.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.initialize()

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        with self._lock, self.connection() as con:
            con.executescript(SCHEMA)
            count = con.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
            if not count:
                stamp = now_iso()
                con.execute(
                    "INSERT INTO conversations(title, created_at, updated_at) VALUES (?, ?, ?)",
                    ("新的對話", stamp, stamp),
                )

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock, self.connection() as con:
            return list(con.execute(sql, params).fetchall())

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        with self._lock, self.connection() as con:
            cursor = con.execute(sql, params)
            return int(cursor.lastrowid or 0)

    def conversations(self) -> list[sqlite3.Row]:
        return self.query("SELECT * FROM conversations ORDER BY updated_at DESC")

    def create_conversation(self, title: str = "新的對話") -> int:
        stamp = now_iso()
        return self.execute(
            "INSERT INTO conversations(title, created_at, updated_at) VALUES (?, ?, ?)",
            (title, stamp, stamp),
        )

    def delete_conversation(self, conversation_id: int) -> None:
        self.execute("DELETE FROM conversations WHERE id=?", (conversation_id,))
        if not self.conversations():
            self.create_conversation()

    def rename_conversation(self, conversation_id: int, title: str) -> None:
        self.execute(
            "UPDATE conversations SET title=?, updated_at=? WHERE id=?",
            (title.strip() or "未命名對話", now_iso(), conversation_id),
        )

    def messages(self, conversation_id: int, limit: int | None = None) -> list[sqlite3.Row]:
        if limit:
            rows = self.query(
                "SELECT * FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT ?",
                (conversation_id, limit),
            )
            return list(reversed(rows))
        return self.query("SELECT * FROM messages WHERE conversation_id=? ORDER BY id", (conversation_id,))

    def add_message(self, conversation_id: int, role: str, content: str, proactive: bool = False) -> int:
        stamp = now_iso()
        with self._lock, self.connection() as con:
            cursor = con.execute(
                "INSERT INTO messages(conversation_id, role, content, proactive, created_at) VALUES (?, ?, ?, ?, ?)",
                (conversation_id, role, content, int(proactive), stamp),
            )
            con.execute("UPDATE conversations SET updated_at=? WHERE id=?", (stamp, conversation_id))
            if role == "user":
                count = con.execute(
                    "SELECT COUNT(*) FROM messages WHERE conversation_id=?", (conversation_id,)
                ).fetchone()[0]
                if count == 1:
                    con.execute(
                        "UPDATE conversations SET title=? WHERE id=?",
                        ((content[:30] + ("…" if len(content) > 30 else "")), conversation_id),
                    )
            return int(cursor.lastrowid)

    def clear_messages(self, conversation_id: int) -> None:
        self.execute("DELETE FROM messages WHERE conversation_id=?", (conversation_id,))

    def schedules(self) -> list[sqlite3.Row]:
        return self.query("SELECT * FROM schedules ORDER BY enabled DESC, id DESC")

    def add_schedule(self, name: str, kind: str, time_value: str, prompt: str = "") -> int:
        return self.execute(
            "INSERT INTO schedules(name, kind, time_value, prompt, created_at) VALUES (?, ?, ?, ?, ?)",
            (name, kind, time_value, prompt, now_iso()),
        )

    def update_schedule(self, schedule_id: int, **fields: Any) -> None:
        allowed = {"name", "kind", "time_value", "prompt", "enabled", "last_fired_key"}
        values = {key: value for key, value in fields.items() if key in allowed}
        if not values:
            return
        sql = ", ".join(f"{key}=?" for key in values)
        self.execute(f"UPDATE schedules SET {sql} WHERE id=?", (*values.values(), schedule_id))

    def delete_schedule(self, schedule_id: int) -> None:
        self.execute("DELETE FROM schedules WHERE id=?", (schedule_id,))

    def memories(self) -> list[sqlite3.Row]:
        return self.query("SELECT * FROM memories ORDER BY enabled DESC, updated_at DESC")

    def add_memory(self, content: str, keywords: str = "") -> int:
        stamp = now_iso()
        return self.execute(
            "INSERT INTO memories(content, keywords, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (content, keywords, stamp, stamp),
        )

    def update_memory(self, memory_id: int, content: str, keywords: str, enabled: bool) -> None:
        self.execute(
            "UPDATE memories SET content=?, keywords=?, enabled=?, updated_at=? WHERE id=?",
            (content, keywords, int(enabled), now_iso(), memory_id),
        )

    def delete_memory(self, memory_id: int) -> None:
        self.execute("DELETE FROM memories WHERE id=?", (memory_id,))

    def relevant_memories(self, text: str, limit: int = 5) -> list[str]:
        lowered = text.lower()
        scored: list[tuple[int, str]] = []
        for row in self.query("SELECT * FROM memories WHERE enabled=1"):
            words = [word.strip().lower() for word in row["keywords"].replace("，", ",").split(",") if word.strip()]
            score = sum(1 for word in words if word in lowered)
            if score or not words:
                scored.append((score, row["content"]))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [content for _, content in scored[:limit]]

    def proactive_count_today(self, excluded_reasons: tuple[str, ...] = ()) -> int:
        today = datetime.now().astimezone().date().isoformat()
        sql = "SELECT COUNT(*) AS count FROM proactive_log WHERE substr(created_at, 1, 10)=?"
        params: tuple[Any, ...] = (today,)
        if excluded_reasons:
            placeholders = ",".join("?" for _reason in excluded_reasons)
            sql += f" AND trigger_reason NOT IN ({placeholders})"
            params += excluded_reasons
        return self.query(sql, params)[0]["count"]

    def proactive_count_since(self, reason: str, since: datetime) -> int:
        return self.query(
            "SELECT COUNT(*) AS count FROM proactive_log WHERE trigger_reason=? AND created_at>=?",
            (reason, since.isoformat(timespec="seconds")),
        )[0]["count"]

    def log_proactive(self, reason: str, message_id: int | None) -> None:
        self.execute(
            "INSERT INTO proactive_log(trigger_reason, message_id, created_at) VALUES (?, ?, ?)",
            (reason, message_id, now_iso()),
        )
