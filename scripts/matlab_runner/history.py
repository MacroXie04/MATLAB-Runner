"""SQLite-backed persistent run history."""

from __future__ import annotations

import json
import sqlite3
import time
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from .models import Job


class RunHistory:
    """Persistent storage for job execution history."""

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS runs (
        job_id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        script_path TEXT NOT NULL,
        original_path TEXT NOT NULL,
        status TEXT NOT NULL,
        is_simulink BOOLEAN DEFAULT 0,
        cores INTEGER DEFAULT 1,
        memory_mb INTEGER DEFAULT 2048,
        gpu BOOLEAN DEFAULT 0,
        submitted_at REAL,
        started_at REAL,
        finished_at REAL,
        exit_code INTEGER,
        elapsed_seconds REAL DEFAULT 0,
        peak_memory_mb REAL DEFAULT 0,
        progress REAL DEFAULT 0,
        mat_files TEXT DEFAULT '[]',
        depends_on TEXT DEFAULT '[]',
        created_at REAL NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status);
    CREATE INDEX IF NOT EXISTS idx_runs_submitted ON runs(submitted_at);
    """

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(self.SCHEMA)

    def record(self, job: Job) -> None:
        """Insert or update a job record."""
        self.conn.execute(
            """
            INSERT OR REPLACE INTO runs
            (job_id, name, script_path, original_path, status, is_simulink,
             cores, memory_mb, gpu, submitted_at, started_at, finished_at,
             exit_code, elapsed_seconds, peak_memory_mb, progress,
             mat_files, depends_on, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job.job_id,
                job.name,
                job.script_path,
                job.original_path,
                job.status.value,
                job.is_simulink,
                job.resources.cores,
                job.resources.memory_mb,
                job.resources.gpu,
                job.submitted_at,
                job.started_at,
                job.finished_at,
                job.result.exit_code if job.result else None,
                job.elapsed,
                job.result.peak_memory_mb if job.result else 0,
                job.progress,
                json.dumps(job.result.mat_files if job.result else []),
                json.dumps(job.depends_on),
                time.time(),
            ),
        )
        self.conn.commit()

    def get_recent(self, limit: int = 50) -> list[dict]:
        """Get recent job records."""
        cursor = self.conn.execute(
            "SELECT * FROM runs ORDER BY submitted_at DESC LIMIT ?",
            (limit,),
        )
        return [dict(row) for row in cursor.fetchall()]

    def get_by_id(self, job_id: int) -> Optional[dict]:
        cursor = self.conn.execute(
            "SELECT * FROM runs WHERE job_id = ?",
            (job_id,),
        )
        row = cursor.fetchone()
        return dict(row) if row else None

    def get_by_status(self, status: str) -> list[dict]:
        cursor = self.conn.execute(
            "SELECT * FROM runs WHERE status = ? ORDER BY submitted_at DESC",
            (status,),
        )
        return [dict(row) for row in cursor.fetchall()]

    def cleanup_old(self, retention_days: int = 30) -> int:
        """Remove records older than retention_days."""
        cutoff = time.time() - (retention_days * 86400)
        cursor = self.conn.execute(
            "DELETE FROM runs WHERE created_at < ?",
            (cutoff,),
        )
        self.conn.commit()
        return cursor.rowcount

    def get_max_job_id(self) -> int:
        """Return the highest job_id in history, for crash recovery."""
        cursor = self.conn.execute("SELECT MAX(job_id) FROM runs")
        row = cursor.fetchone()
        return row[0] if row and row[0] else 0

    def close(self) -> None:
        self.conn.close()
