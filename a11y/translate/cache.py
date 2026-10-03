"""Caché local de traducciones (SQLite).

Los juegos repiten mucho texto (menús, frases de NPC, objetos): con la caché
la segunda vez es instantánea, funciona sin conexión y no gasta cuota de API.
"""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path


class TranslationCache:
    def __init__(self, path: Path):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS translations (
                   engine TEXT NOT NULL, src TEXT NOT NULL, tgt TEXT NOT NULL,
                   text TEXT NOT NULL, translation TEXT NOT NULL,
                   hits INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL,
                   PRIMARY KEY (engine, src, tgt, text))"""
        )
        self._db.commit()

    def get_many(self, engine: str, src: str, tgt: str, texts: list[str]) -> dict[str, str]:
        if not texts:
            return {}
        found: dict[str, str] = {}
        with self._lock:
            for i in range(0, len(texts), 400):
                chunk = texts[i:i + 400]
                marks = ",".join("?" * len(chunk))
                rows = self._db.execute(
                    f"SELECT text, translation FROM translations WHERE engine=? AND src=? AND tgt=? AND text IN ({marks})",
                    [engine, src, tgt, *chunk],
                ).fetchall()
                found.update(rows)
            if found:
                self._db.executemany(
                    "UPDATE translations SET hits = hits + 1 WHERE engine=? AND src=? AND tgt=? AND text=?",
                    [(engine, src, tgt, t) for t in found],
                )
                self._db.commit()
        return found

    def put_many(self, engine: str, src: str, tgt: str, pairs: dict[str, str]) -> None:
        if not pairs:
            return
        now = time.time()
        with self._lock:
            self._db.executemany(
                "INSERT OR REPLACE INTO translations (engine, src, tgt, text, translation, hits, created) "
                "VALUES (?, ?, ?, ?, ?, 0, ?)",
                [(engine, src, tgt, t, tr, now) for t, tr in pairs.items()],
            )
            self._db.commit()

    def count(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM translations").fetchone()[0]

    def clear(self) -> None:
        with self._lock:
            self._db.execute("DELETE FROM translations")
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()
