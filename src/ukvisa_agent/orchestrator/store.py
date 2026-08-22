"""SQLite 会话/案件存储。

保持薄：cases 表按 contact 维度存储整个 case 的 JSON 快照 + 索引。
足够支撑数千并发会话，未来可平滑迁移 Postgres（SQL 层极薄）。
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from ..models import Case


class SessionStore:
    def __init__(self, db_path: str | Path = "data/sessions.db"):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False + 锁：FastAPI 的同步 handler 跑在线程池，连接需跨线程复用
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS cases (
                case_id    TEXT PRIMARY KEY,
                contact_id TEXT NOT NULL,
                channel    TEXT NOT NULL,
                data       TEXT NOT NULL,
                updated_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_cases_contact ON cases(contact_id, channel);
            """
        )
        self.conn.commit()

    def save(self, case: Case) -> None:
        with self._lock:
            payload = json.dumps(case.to_dict(), ensure_ascii=False)
            self.conn.execute(
                """
                INSERT INTO cases (case_id, contact_id, channel, data, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(case_id) DO UPDATE SET
                    data = excluded.data, updated_at = excluded.updated_at
                """,
                (case.case_id, case.contact_id, case.channel, payload, case.updated_at),
            )
            self.conn.commit()

    def load(self, case_id: str) -> Case | None:
        with self._lock:
            row = self.conn.execute("SELECT data FROM cases WHERE case_id = ?", (case_id,)).fetchone()
        return Case.from_dict(json.loads(row["data"])) if row else None

    def find_by_contact(self, contact_id: str, channel: str) -> Case | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT data FROM cases WHERE contact_id = ? AND channel = ? ORDER BY updated_at DESC LIMIT 1",
                (contact_id, channel),
            ).fetchone()
        return Case.from_dict(json.loads(row["data"])) if row else None

    def find_by_contact_any_channel(self, contact_id: str) -> Case | None:
        """按 contact 跨通道查找最近一次会话（进度视图等跨通道场景用）。"""
        with self._lock:
            row = self.conn.execute(
                "SELECT data FROM cases WHERE contact_id = ? ORDER BY updated_at DESC LIMIT 1",
                (contact_id,),
            ).fetchone()
        return Case.from_dict(json.loads(row["data"])) if row else None

    def list_cases(self, limit: int = 100) -> list[Case]:
        with self._lock:
            rows = self.conn.execute("SELECT data FROM cases ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
        return [Case.from_dict(json.loads(r["data"])) for r in rows]

    def close(self) -> None:
        self.conn.close()

    def touch(self, case: Case) -> None:
        case.touch()
        self.save(case)
