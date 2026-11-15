"""Tiny SQLite cache for upstream API responses.

The free Open-Meteo APIs are fast, but a page reload should not refetch.
A 30 minute TTL keeps the plan honest and the network quiet.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "cache.db"
DB_PATH = Path(os.environ.get("WINDOWWISE_DB", DEFAULT_PATH))
TTL_SECONDS = int(os.environ.get("WINDOWWISE_TTL", "1800"))


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=5.0)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cache (
            key        TEXT PRIMARY KEY,
            body       TEXT NOT NULL,
            fetched_at REAL NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def get(key: str, ttl: int = TTL_SECONDS) -> tuple[dict[str, Any], float] | None:
    """Return (payload, fetched_at) when a fresh entry exists."""

    with connect() as conn:
        row = conn.execute(
            "SELECT body, fetched_at FROM cache WHERE key = ?", (key,)
        ).fetchone()
    if not row:
        return None
    body, fetched_at = row
    if time.time() - float(fetched_at) > ttl:
        return None
    try:
        return json.loads(body), float(fetched_at)
    except json.JSONDecodeError:
        return None


def put(key: str, payload: dict[str, Any]) -> float:
    """Store a payload and return the timestamp."""

    stamp = time.time()
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO cache (key, body, fetched_at) VALUES (?, ?, ?)",
            (key, json.dumps(payload), stamp),
        )
        conn.commit()
    return stamp


def purge() -> int:
    """Drop every cache row. Returns the row count."""

    with connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM cache").fetchone()[0]
        conn.execute("DELETE FROM cache")
        conn.commit()
    return int(count)