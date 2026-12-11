"""The persistent job store (SQLite). Safe for the API and the worker to use at the same time."""
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

# queued -> running -> succeeded | failed | needs_reconciliation; queued -> cancelled.
# Only an operator moves a job out of needs_reconciliation (service/admin.py).
SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE, operation TEXT NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL,
    idempotency_key TEXT NOT NULL, request_sha256 TEXT NOT NULL, payload BLOB NOT NULL, payload_sha256 TEXT NOT NULL,
    target TEXT NOT NULL, created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT,
    result TEXT, error TEXT, resolution TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS one_job_per_key ON jobs (mode, idempotency_key);
-- A campaign or list name belongs to one job, unless that job certainly saved nothing in Netcore.
CREATE UNIQUE INDEX IF NOT EXISTS one_job_per_name ON jobs (operation, target)
    WHERE mode = 'live' AND status IN ('queued', 'running', 'succeeded', 'needs_reconciliation');
CREATE TABLE IF NOT EXISTS heartbeat (id INTEGER PRIMARY KEY CHECK (id = 1), at REAL NOT NULL);
"""
INTERRUPTED = {"code": "service_interrupted", "message": "the service stopped while this job was running"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class NameTaken(Exception):
    def __init__(self, job_id: str) -> None:
        self.job_id = job_id


class Store:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self._open() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _open(self):
        """One short transaction that takes the write lock at once."""
        db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            if db.in_transaction:
                db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    @staticmethod
    def _job(row) -> dict | None:
        if row is None:
            return None
        job = dict(row)
        for key in ("result", "error", "resolution"):
            job[key] = json.loads(job[key]) if job[key] else None
        return job

    def add(self, *, operation: str, mode: str, key: str, request_sha256: str, payload: bytes,
            payload_sha256: str, target: str) -> tuple[dict, bool]:
        """(job, True) for a new job, or (the job that already has this key, False)."""
        with self._open() as db:
            row = db.execute("SELECT * FROM jobs WHERE mode = ? AND idempotency_key = ?", (mode, key)).fetchone()
            if row:
                return self._job(row), False
            job_id = uuid.uuid4().hex
            try:
                db.execute("INSERT INTO jobs (id, operation, mode, status, idempotency_key, request_sha256, payload,"
                           " payload_sha256, target, created_at) VALUES (?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?)",
                           (job_id, operation, mode, key, request_sha256, payload, payload_sha256, target, now()))
            except sqlite3.IntegrityError:
                row = db.execute("SELECT id FROM jobs WHERE mode = 'live' AND operation = ? AND target = ? AND status"
                                 " NOT IN ('failed', 'cancelled')", (operation, target)).fetchone()
                if row is None:
                    raise
                raise NameTaken(row["id"]) from None
            return self._job(db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()), True

    def get(self, job_id: str) -> dict | None:
        with self._open() as db:
            return self._job(db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone())

    def by_key(self, mode: str, key: str) -> dict | None:
        with self._open() as db:
            return self._job(db.execute("SELECT * FROM jobs WHERE mode = ? AND idempotency_key = ?",
                                        (mode, key)).fetchone())

    def list(self, status: str | None = None, limit: int = 50) -> list:
        with self._open() as db:
            rows = db.execute("SELECT * FROM jobs WHERE ?1 IS NULL OR status = ?1 ORDER BY seq DESC LIMIT ?2",
                              (status, limit)).fetchall()
        return [self._job(row) for row in rows]

    def count(self, status: str) -> int:
        with self._open() as db:
            return db.execute("SELECT COUNT(*) FROM jobs WHERE status = ?", (status,)).fetchone()[0]

    def claim(self, mode: str | None = None) -> dict | None:
        """The oldest queued job, now running. Queued jobs of another mode are cancelled, so a job accepted
        while live can never surprise someone who restarted in validate mode, or the reverse."""
        with self._open() as db:
            if mode:
                error = {"code": "mode_changed", "message": "the service was restarted in another execution mode"}
                db.execute("UPDATE jobs SET status = 'cancelled', finished_at = ?, error = ?"
                           " WHERE status = 'queued' AND mode <> ?", (now(), json.dumps(error), mode))
            row = db.execute("SELECT id FROM jobs WHERE status = 'queued' ORDER BY seq LIMIT 1").fetchone()
            if row is None:
                return None
            db.execute("UPDATE jobs SET status = 'running', started_at = ? WHERE id = ?", (now(), row["id"]))
            return self._job(db.execute("SELECT * FROM jobs WHERE id = ?", (row["id"],)).fetchone())

    def finish(self, job_id: str, status: str, result: dict | None, error: dict | None) -> None:
        with self._open() as db:
            db.execute("UPDATE jobs SET status = ?, finished_at = ?, result = ?, error = ?"
                       " WHERE id = ? AND status = 'running'",
                       (status, now(), json.dumps(result) if result else None, json.dumps(error) if error else None,
                        job_id))

    def mark_interrupted(self) -> int:
        """At worker start: a job still "running" was cut off. It is never run again automatically."""
        with self._open() as db:
            return db.execute("UPDATE jobs SET finished_at = ?, error = ?, status = CASE mode WHEN 'live'"
                              " THEN 'needs_reconciliation' ELSE 'failed' END WHERE status = 'running'",
                              (now(), json.dumps(INTERRUPTED))).rowcount

    def resolve(self, job_id: str, status: str, note: str) -> bool:
        with self._open() as db:
            return db.execute("UPDATE jobs SET status = ?, resolution = ? WHERE id = ? AND status ="
                              " 'needs_reconciliation'", (status, json.dumps({"at": now(), "note": note}), job_id)
                              ).rowcount == 1

    def beat(self) -> None:
        with self._open() as db:
            db.execute("INSERT INTO heartbeat VALUES (1, ?) ON CONFLICT (id) DO UPDATE SET at = excluded.at",
                       (time.time(),))

    def heartbeat_age(self) -> float:
        with self._open() as db:
            row = db.execute("SELECT at FROM heartbeat").fetchone()
        return time.time() - row["at"] if row else float("inf")
