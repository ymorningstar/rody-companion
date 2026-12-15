"""Searchable history ledger.

Every task, nudge, script run, cron output and council session lands here, so
the Command Center can answer "what did you do last night?" without a model.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    ref TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'info',
    meta TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS ledger_kind_ts ON ledger (kind, ts DESC);
"""

KINDS = ("task", "nudge", "script", "cron", "council", "memory", "gate", "power", "observation")


class History:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def record(
        self,
        kind: str,
        title: str,
        *,
        body: str = "",
        ref: str = "",
        status: str = "info",
        meta: dict[str, Any] | None = None,
        now_ms: int | None = None,
    ) -> int:
        if kind not in KINDS:
            raise ValueError(f"unknown history kind {kind!r}")
        cursor = self._conn.execute(
            "INSERT INTO ledger (ts, kind, title, body, ref, status, meta) VALUES (?,?,?,?,?,?,?)",
            (
                int(time.time() * 1000) if now_ms is None else now_ms,
                kind,
                title,
                body,
                ref,
                status,
                json.dumps(meta or {}, ensure_ascii=False),
            ),
        )
        self._conn.commit()
        return int(cursor.lastrowid)  # type: ignore[arg-type]

    def _rows(self, rows) -> list[dict[str, Any]]:
        out = []
        for row in rows:
            item = dict(row)
            try:
                item["meta"] = json.loads(item.get("meta") or "{}")
            except ValueError:
                item["meta"] = {}
            out.append(item)
        return out

    def recent(self, limit: int = 30, kind: str | None = None) -> list[dict[str, Any]]:
        if kind:
            rows = self._conn.execute(
                "SELECT * FROM ledger WHERE kind=? ORDER BY id DESC LIMIT ?", (kind, limit)
            ).fetchall()
        else:
            rows = self._conn.execute("SELECT * FROM ledger ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return self._rows(rows)

    def search(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        needle = f"%{query.strip()}%"
        rows = self._conn.execute(
            "SELECT * FROM ledger WHERE title LIKE ? OR body LIKE ? ORDER BY id DESC LIMIT ?",
            (needle, needle, limit),
        ).fetchall()
        return self._rows(rows)

    def count(self) -> int:
        return int(self._conn.execute("SELECT COUNT(*) FROM ledger").fetchone()[0])
