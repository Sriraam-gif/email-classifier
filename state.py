"""Local SQLite state: incremental-sync cursor, per-message decisions, and corrections.

One file, no ORM. The DB is created fresh on first connect(); there is no migration path
(delete state.db to reset).
"""
import datetime as dt
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent / "state.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sync_state (
    id              INTEGER PRIMARY KEY CHECK (id = 1),
    last_history_id TEXT
);
CREATE TABLE IF NOT EXISTS decisions (
    msg_id        TEXT PRIMARY KEY,
    thread_id     TEXT,
    classified_at TEXT,
    subject       TEXT,
    sender        TEXT,
    category      TEXT,
    urgent        INTEGER,
    important     INTEGER,
    confidence    REAL,
    reason        TEXT,
    applied_label TEXT,
    model         TEXT
);
CREATE TABLE IF NOT EXISTS corrections (
    msg_id          TEXT PRIMARY KEY,
    predicted_label TEXT,
    actual_label    TEXT,
    subject         TEXT,
    sender          TEXT,
    noticed_at      TEXT
);
"""


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


# --- sync cursor ---------------------------------------------------------------

def get_cursor(conn):
    row = conn.execute("SELECT last_history_id FROM sync_state WHERE id = 1").fetchone()
    return row["last_history_id"] if row else None


def set_cursor(conn, history_id):
    conn.execute(
        "INSERT INTO sync_state (id, last_history_id) VALUES (1, ?) "
        "ON CONFLICT(id) DO UPDATE SET last_history_id = excluded.last_history_id",
        (str(history_id),),
    )
    conn.commit()


# --- decisions -----------------------------------------------------------------

def has_seen(conn, msg_id):
    return conn.execute(
        "SELECT 1 FROM decisions WHERE msg_id = ?", (msg_id,)
    ).fetchone() is not None


def record_decision(conn, email, result, applied_label, model, when):
    conn.execute(
        "INSERT OR REPLACE INTO decisions "
        "(msg_id, thread_id, classified_at, subject, sender, category, urgent, important, "
        " confidence, reason, applied_label, model) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            email["id"], email["thread_id"], when, email["subject"], email["from"],
            result["category"], int(result["urgent"]), int(result["important"]),
            result["confidence"], result["reason"], applied_label, model,
        ),
    )
    conn.commit()


def recent_decisions(conn, days):
    """Decisions classified within the last `days` days (for harvest + digest)."""
    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).isoformat()
    return conn.execute(
        "SELECT * FROM decisions WHERE classified_at >= ? ORDER BY classified_at DESC",
        (cutoff,),
    ).fetchall()


# --- corrections ---------------------------------------------------------------

def record_correction(conn, msg_id, predicted_label, actual_label, subject, sender, when):
    conn.execute(
        "INSERT OR REPLACE INTO corrections "
        "(msg_id, predicted_label, actual_label, subject, sender, noticed_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (msg_id, predicted_label, actual_label, subject, sender, when),
    )
    conn.commit()


def recent_corrections(conn, limit):
    """Most recent corrections, newest first — injected as few-shot examples."""
    return conn.execute(
        "SELECT subject, sender, actual_label FROM corrections "
        "ORDER BY noticed_at DESC LIMIT ?",
        (limit,),
    ).fetchall()
