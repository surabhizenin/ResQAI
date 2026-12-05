"""SQLite persistence for simulated incidents, conversation turns, and an audit log."""
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from . import config

_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
    id            TEXT PRIMARY KEY,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    status        TEXT NOT NULL,
    scenario_id   TEXT,
    state_json    TEXT NOT NULL,
    final_report  TEXT
);
CREATE TABLE IF NOT EXISTS turns (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id   TEXT NOT NULL REFERENCES incidents(id),
    ts            TEXT NOT NULL,
    speaker       TEXT NOT NULL,
    input_source  TEXT NOT NULL,
    text          TEXT NOT NULL,
    language      TEXT
);
CREATE TABLE IF NOT EXISTS audit_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id   TEXT NOT NULL,
    ts            TEXT NOT NULL,
    actor         TEXT NOT NULL,
    action        TEXT NOT NULL,
    detail        TEXT
);
"""


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect():
    Path(config.DATABASE_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with _lock, _connect() as conn:
        conn.executescript(SCHEMA)


def health():
    try:
        with _connect() as conn:
            conn.execute("SELECT 1")
        return True
    except sqlite3.Error:
        return False


def next_incident_id():
    stamp = datetime.now().strftime("%y%m%d")
    with _lock, _connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM incidents WHERE id LIKE ?", (f"RQ-{stamp}-%",)
        ).fetchone()
    return f"RQ-{stamp}-{row['n'] + 1:03d}"


def create_incident(incident_id, state, scenario_id=None):
    ts = now_iso()
    with _lock, _connect() as conn:
        conn.execute(
            "INSERT INTO incidents (id, created_at, updated_at, status, scenario_id, state_json) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (incident_id, ts, ts, state.get("status", "Open"), scenario_id, json.dumps(state)),
        )
    return ts


def save_state(incident_id, state):
    with _lock, _connect() as conn:
        conn.execute(
            "UPDATE incidents SET state_json = ?, status = ?, updated_at = ? WHERE id = ?",
            (json.dumps(state), state.get("status", "Open"), now_iso(), incident_id),
        )


def save_final_report(incident_id, report):
    with _lock, _connect() as conn:
        conn.execute(
            "UPDATE incidents SET final_report = ?, updated_at = ? WHERE id = ?",
            (json.dumps(report), now_iso(), incident_id),
        )


def get_incident(incident_id):
    with _connect() as conn:
        row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
    if not row:
        return None
    return {
        "id": row["id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "status": row["status"],
        "scenario_id": row["scenario_id"],
        "state": json.loads(row["state_json"]),
        "final_report": json.loads(row["final_report"]) if row["final_report"] else None,
    }


def list_incidents(limit=30):
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, created_at, updated_at, status, scenario_id, state_json "
            "FROM incidents ORDER BY created_at DESC, id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    out = []
    for r in rows:
        st = json.loads(r["state_json"])
        rep = st.get("report", {})
        out.append({
            "id": r["id"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
            "status": r["status"],
            "scenario_id": r["scenario_id"],
            "incident_type": (rep.get("incident_type") or {}).get("value"),
            "priority": (st.get("priority") or {}).get("level", "Unassessed"),
            "turns": len(st.get("turns", [])),
        })
    return out


def add_turn(incident_id, speaker, input_source, text, language):
    with _lock, _connect() as conn:
        conn.execute(
            "INSERT INTO turns (incident_id, ts, speaker, input_source, text, language) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (incident_id, now_iso(), speaker, input_source, text, language),
        )


def audit(incident_id, actor, action, detail=None):
    with _lock, _connect() as conn:
        conn.execute(
            "INSERT INTO audit_log (incident_id, ts, actor, action, detail) VALUES (?, ?, ?, ?, ?)",
            (incident_id, now_iso(), actor, action, json.dumps(detail) if detail is not None else None),
        )


def get_audit(incident_id):
    with _connect() as conn:
        rows = conn.execute(
            "SELECT ts, actor, action, detail FROM audit_log WHERE incident_id = ? ORDER BY id",
            (incident_id,),
        ).fetchall()
    return [dict(r) for r in rows]
