"""SQLite memory: FTS5 for words, vectors for meaning, hard deletes everywhere."""

from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from ..redact import Redactor
from .embed import Embedder, HashedEmbedder, cosine, pack, unpack

_SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT 'fact',
    text TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    pinned INTEGER NOT NULL DEFAULT 0,
    embedding BLOB
);
CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
    text, tags, content='notes', content_rowid='id', tokenize='unicode61'
);
CREATE TRIGGER IF NOT EXISTS notes_ai AFTER INSERT ON notes BEGIN
    INSERT INTO notes_fts(rowid, text, tags) VALUES (new.id, new.text, new.tags);
END;
CREATE TRIGGER IF NOT EXISTS notes_ad AFTER DELETE ON notes BEGIN
    INSERT INTO notes_fts(notes_fts, rowid, text, tags) VALUES ('delete', old.id, old.text, old.tags);
END;
CREATE TRIGGER IF NOT EXISTS notes_au AFTER UPDATE ON notes BEGIN
    INSERT INTO notes_fts(notes_fts, rowid, text, tags) VALUES ('delete', old.id, old.text, old.tags);
    INSERT INTO notes_fts(rowid, text, tags) VALUES (new.id, new.text, new.tags);
END;
"""

_WORD = re.compile(r"[\w]+", re.UNICODE)


class MemoryStore:
    def __init__(self, path: Path | str, embedder: Embedder | None = None) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.embedder = embedder or HashedEmbedder()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    # ── writes ─────────────────────────────────────────────────────────────
    def add(
        self,
        text: str,
        *,
        kind: str = "fact",
        tags: str = "",
        source: str = "",
        pinned: bool = False,
        now_ms: int | None = None,
    ) -> int:
        text = text.strip()
        if not text:
            raise ValueError("memory text cannot be empty")
        embedding = pack(self.embedder.embed(text))
        cursor = self._conn.execute(
            "INSERT INTO notes (ts, kind, text, tags, source, pinned, embedding) VALUES (?,?,?,?,?,?,?)",
            (int(time.time() * 1000) if now_ms is None else now_ms, kind, text, tags, source, int(pinned), embedding),
        )
        self._conn.commit()
        return int(cursor.lastrowid)  # type: ignore[arg-type]

    def edit(self, note_id: int, *, text: str | None = None, tags: str | None = None) -> bool:
        row = self.get(note_id)
        if row is None:
            return False
        new_text = text if text is not None else row["text"]
        new_tags = tags if tags is not None else row["tags"]
        self._conn.execute(
            "UPDATE notes SET text=?, tags=?, embedding=? WHERE id=?",
            (new_text, new_tags, pack(self.embedder.embed(new_text)), note_id),
        )
        self._conn.commit()
        return True

    def pin(self, note_id: int, pinned: bool = True) -> bool:
        cursor = self._conn.execute("UPDATE notes SET pinned=? WHERE id=?", (int(pinned), note_id))
        self._conn.commit()
        return cursor.rowcount > 0

    def forget(self, note_id: int) -> bool:
        cursor = self._conn.execute("DELETE FROM notes WHERE id=?", (note_id,))
        self._conn.commit()
        return cursor.rowcount > 0

    def forget_last(self, count: int = 1) -> int:
        rows = self._conn.execute(
            "SELECT id FROM notes WHERE pinned=0 ORDER BY id DESC LIMIT ?", (max(1, count),)
        ).fetchall()
        for row in rows:
            self._conn.execute("DELETE FROM notes WHERE id=?", (row["id"],))
        self._conn.commit()
        return len(rows)

    def purge_matching(self, needle: str) -> int:
        needle = needle.strip()
        if not needle:
            return 0
        rows = self._conn.execute("SELECT id FROM notes WHERE text LIKE ?", (f"%{needle}%",)).fetchall()
        for row in rows:
            self._conn.execute("DELETE FROM notes WHERE id=?", (row["id"],))
        self._conn.commit()
        return len(rows)

    # ── reads ──────────────────────────────────────────────────────────────
    def get(self, note_id: int) -> sqlite3.Row | None:
        return self._conn.execute("SELECT * FROM notes WHERE id=?", (note_id,)).fetchone()

    def count(self) -> int:
        return int(self._conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0])

    def list(self, *, kind: str | None = None, limit: int = 50, pinned_only: bool = False) -> list[dict[str, Any]]:
        clauses, params = [], []
        if kind:
            clauses.append("kind=?")
            params.append(kind)
        if pinned_only:
            clauses.append("pinned=1")
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self._conn.execute(
            f"SELECT id, ts, kind, text, tags, source, pinned FROM notes{where} ORDER BY id DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
        return [dict(row) for row in rows]

    def _fts(self, query: str, limit: int) -> list[int]:  # type: ignore[valid-type]
        tokens = _WORD.findall(query)
        if not tokens:
            return []
        match = " OR ".join(f'"{t}"' for t in tokens)
        try:
            rows = self._conn.execute(
                "SELECT rowid FROM notes_fts WHERE notes_fts MATCH ? ORDER BY bm25(notes_fts) LIMIT ?",
                (match, limit),
            ).fetchall()
            return [int(r[0]) for r in rows]
        except sqlite3.OperationalError:
            return []

    def _vector(self, query: str, limit: int) -> list[int]:  # type: ignore[valid-type]
        qv = self.embedder.embed(query)
        rows = self._conn.execute("SELECT id, embedding FROM notes WHERE embedding IS NOT NULL").fetchall()
        scored = []
        for row in rows:
            score = cosine(qv, unpack(row["embedding"]))
            if score > 0:
                scored.append((score, int(row["id"])))
        scored.sort(reverse=True)
        return [note_id for _score, note_id in scored[:limit]]

    def search(self, query: str, *, limit: int = 5) -> list[dict[str, Any]]:  # type: ignore[valid-type]
        if not query.strip():
            return []
        fts_ids = self._fts(query, limit * 3)
        vec_ids = self._vector(query, limit * 3)
        # Reciprocal rank fusion: robust when one side is noisy.
        scores: dict[int, float] = {}
        for rank, note_id in enumerate(fts_ids):  # type: ignore[var-annotated]
            scores[note_id] = scores.get(note_id, 0.0) + 1.0 / (60 + rank)
        for rank, note_id in enumerate(vec_ids):
            scores[note_id] = scores.get(note_id, 0.0) + 1.0 / (60 + rank)
        best = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:limit]
        out = []
        for note_id, score in best:
            row = self.get(note_id)
            if row is not None:
                item = dict(row)
                item.pop("embedding", None)
                item["score"] = round(score, 5)
                out.append(item)
        return out

    # ── mirror ─────────────────────────────────────────────────────────────
    def export_markdown(self, path: Path | str, redactor: Redactor | None = None, title: str = "USER_MEMORY") -> int:
        redactor = redactor or Redactor()
        lines = [f"# {title}", "", "_Maintained by Rody. Edit or delete anything here._", ""]
        entries = self.list(limit=1000)
        written = 0
        for entry in reversed(entries):
            if redactor.is_secret_line(entry["text"]):
                continue
            pin = " 📌" if entry["pinned"] else ""
            lines.append(f"- **{entry['kind']}**{pin} — {entry['text']}")
            written += 1
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
        return written
