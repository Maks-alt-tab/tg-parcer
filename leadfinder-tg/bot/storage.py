"""Простое хранилище статистики на SQLite.

Пишем только счётчики поисков — никаких личных данных, кроме id/имени пользователя
Telegram, которые нужны для команды /stats.
"""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id     INTEGER PRIMARY KEY,
    username    TEXT DEFAULT '',
    first_name  TEXT DEFAULT '',
    created_at  INTEGER NOT NULL,
    last_seen   INTEGER NOT NULL,
    searches    INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS searches (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    ts          INTEGER NOT NULL,
    city        TEXT NOT NULL,
    spheres     TEXT NOT NULL,
    radius_m    INTEGER NOT NULL,
    found       INTEGER NOT NULL,
    high        INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_searches_ts ON searches(ts);
"""


class Storage:
    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._lock, self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    # --- запись -----------------------------------------------------------
    def touch_user(self, user: dict) -> None:
        now = int(time.time())
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO users(user_id, username, first_name, created_at, last_seen)
                   VALUES(?, ?, ?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET
                     username = excluded.username,
                     first_name = excluded.first_name,
                     last_seen = excluded.last_seen""",
                (
                    int(user.get("id") or 0),
                    str(user.get("username") or "")[:64],
                    str(user.get("first_name") or "")[:64],
                    now,
                    now,
                ),
            )

    def record_search(
        self,
        user_id: int,
        city: str,
        spheres: list[str],
        radius_m: int,
        found: int,
        high: int,
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO searches(user_id, ts, city, spheres, radius_m, found, high)
                   VALUES(?, ?, ?, ?, ?, ?, ?)""",
                (user_id, int(time.time()), city[:120], ",".join(spheres)[:120], int(radius_m), int(found), int(high)),
            )
            conn.execute(
                "UPDATE users SET searches = searches + 1, last_seen = ? WHERE user_id = ?",
                (int(time.time()), user_id),
            )

    # --- чтение -----------------------------------------------------------
    def user_stats(self, user_id: int) -> dict:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT searches FROM users WHERE user_id = ?", (user_id,)
            ).fetchone()
        return {"searches": int(row["searches"]) if row else 0}

    def global_stats(self) -> dict:
        day_ago = int(time.time()) - 86400
        with self._lock, self._connect() as conn:
            users = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
            day = conn.execute(
                "SELECT COUNT(*) AS c FROM users WHERE last_seen >= ?", (day_ago,)
            ).fetchone()["c"]
            searches = conn.execute("SELECT COUNT(*) AS c FROM searches").fetchone()["c"]
            searches_day = conn.execute(
                "SELECT COUNT(*) AS c FROM searches WHERE ts >= ?", (day_ago,)
            ).fetchone()["c"]
            leads = conn.execute("SELECT COALESCE(SUM(found), 0) AS c FROM searches").fetchone()["c"]
        return {
            "users": int(users),
            "users_day": int(day),
            "searches": int(searches),
            "searches_day": int(searches_day),
            "leads": int(leads),
        }
