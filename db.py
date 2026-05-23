"""
SQLite layer for the ping monitor.

Two tables:
- sessions: one row per Start/Stop cycle (e.g. "wireless-5ghz" run)
- pings:    one row per individual ping result, linked to a session

Keeping the schema this minimal so it's easy to query in pandas later.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import pandas as pd

DB_PATH = Path(__file__).parent / "data" / "pings.db"


def init_db() -> None:
    """Create tables and indexes if they don't exist. Safe to call repeatedly."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                label       TEXT    NOT NULL,
                target      TEXT    NOT NULL,
                method      TEXT    NOT NULL,        -- 'icmp' or 'tcp'
                port        INTEGER,                 -- only for tcp
                started_at  TEXT    NOT NULL,
                ended_at    TEXT,                    -- NULL while running
                notes       TEXT
            );

            CREATE TABLE IF NOT EXISTS pings (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id  INTEGER NOT NULL,
                timestamp   TEXT    NOT NULL,
                latency_ms  REAL,                    -- NULL on timeout
                status      TEXT    NOT NULL,        -- 'Success' or 'Timeout'
                FOREIGN KEY (session_id) REFERENCES sessions(id)
            );

            CREATE INDEX IF NOT EXISTS idx_pings_session ON pings(session_id);
            CREATE INDEX IF NOT EXISTS idx_pings_ts      ON pings(timestamp);
            """
        )


@contextmanager
def get_conn():
    """Context-managed SQLite connection. Auto-commits on success."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# ---------- Session CRUD ----------

def create_session(label: str, target: str, method: str, port: int | None = None) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO sessions (label, target, method, port, started_at)
               VALUES (?, ?, ?, ?, ?)""",
            (label, target, method, port, datetime.now().isoformat()),
        )
        return cur.lastrowid


def end_session(session_id: int) -> None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE sessions SET ended_at = ? WHERE id = ? AND ended_at IS NULL",
            (datetime.now().isoformat(), session_id),
        )


def end_all_active_sessions() -> int:
    """Useful for cleaning up orphaned sessions on app restart."""
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE sessions SET ended_at = ? WHERE ended_at IS NULL",
            (datetime.now().isoformat(),),
        )
        return cur.rowcount


def get_active_session() -> dict | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM sessions WHERE ended_at IS NULL "
            "ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None


def delete_session(session_id: int) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM pings WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))


# ---------- Ping inserts ----------

def insert_pings(rows: list[tuple]) -> None:
    """Batch insert. Each row: (session_id, timestamp_iso, latency_ms_or_none, status)."""
    if not rows:
        return
    with get_conn() as conn:
        conn.executemany(
            """INSERT INTO pings (session_id, timestamp, latency_ms, status)
               VALUES (?, ?, ?, ?)""",
            rows,
        )


# ---------- Read helpers (return DataFrames for easy plotting) ----------

def get_sessions() -> pd.DataFrame:
    with get_conn() as conn:
        return pd.read_sql(
            "SELECT * FROM sessions ORDER BY started_at DESC",
            conn,
            parse_dates=["started_at", "ended_at"],
        )


def get_pings(session_id: int) -> pd.DataFrame:
    with get_conn() as conn:
        return pd.read_sql(
            "SELECT * FROM pings WHERE session_id = ? ORDER BY timestamp",
            conn,
            params=(session_id,),
            parse_dates=["timestamp"],
        )
