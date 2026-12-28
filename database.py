import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

DB_PATH = Path("career_command.db")


def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path or DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Optional[Path] = None) -> None:
    with get_connection(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                external_id TEXT,
                source TEXT NOT NULL,
                title TEXT NOT NULL,
                company TEXT NOT NULL,
                location TEXT NOT NULL,
                url TEXT NOT NULL UNIQUE,
                bucket TEXT NOT NULL,
                match_score INTEGER NOT NULL DEFAULT 0,
                score_breakdown TEXT NOT NULL DEFAULT '{}',
                matched_skills TEXT NOT NULL DEFAULT '[]',
                description_snippet TEXT DEFAULT '',
                posted_at TEXT,
                discovered_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'new',
                saved INTEGER NOT NULL DEFAULT 0,
                notes TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                detail TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
            CREATE INDEX IF NOT EXISTS idx_jobs_score ON jobs(match_score DESC);
            CREATE INDEX IF NOT EXISTS idx_events_job_id ON events(job_id);
            """
        )


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log_event(
    conn: sqlite3.Connection, job_id: int, event_type: str, detail: str
) -> None:
    conn.execute(
        "INSERT INTO events (job_id, event_type, detail, created_at) VALUES (?, ?, ?, ?)",
        (job_id, event_type, detail, utc_now_iso()),
    )


def upsert_job(job: Dict[str, Any], db_path: Optional[Path] = None) -> bool:
    """Insert a new job if its URL is not already stored. Returns True if newly inserted."""
    with get_connection(db_path) as conn:
        existing = conn.execute(
            "SELECT id FROM jobs WHERE url = ?", (job["url"],)
        ).fetchone()
        if existing:
            return False

        cur = conn.execute(
            """
            INSERT INTO jobs (
                external_id, source, title, company, location, url,
                bucket, match_score, score_breakdown, matched_skills,
                description_snippet, posted_at, discovered_at, status, saved, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job.get("external_id", ""),
                job["source"],
                job["title"],
                job["company"],
                job["location"],
                job["url"],
                job["bucket"],
                job["match_score"],
                json.dumps(job.get("score_breakdown", {})),
                json.dumps(job.get("matched_skills", [])),
                job.get("description_snippet", ""),
                job.get("posted_at") or utc_now_iso(),
                utc_now_iso(),
                job.get("status", "new"),
                1 if job.get("saved") else 0,
                job.get("notes", ""),
            ),
        )
        log_event(conn, cur.lastrowid, "discovered", f"Discovered via {job['source']}")
        return True


def serialize_job(row: sqlite3.Row) -> Dict[str, Any]:
    data = dict(row)
    data["score_breakdown"] = json.loads(data.get("score_breakdown") or "{}")
    data["matched_skills"] = json.loads(data.get("matched_skills") or "[]")
    data["saved"] = bool(data.get("saved"))
    return data
