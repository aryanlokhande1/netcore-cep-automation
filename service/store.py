"""The persistent job store (SQLite). Safe for the API and the worker to use at the same time."""
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

# queued -> running -> succeeded | failed | partial | needs_reconciliation; queued -> cancelled.
# partial: combined jobs only (workflow_*): the segment exists and is reusable, the campaign certainly saved nothing.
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
-- Combined jobs (docs/WORKFLOW.md): where the job is, and one record per phase.
CREATE TABLE IF NOT EXISTS workflows (
    job_id TEXT PRIMARY KEY, channel TEXT NOT NULL, segment_mode TEXT NOT NULL, list_target TEXT, segment_id TEXT,
    phase TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS phases (
    job_id TEXT NOT NULL, name TEXT NOT NULL, status TEXT NOT NULL, record TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY (job_id, name));
-- Lists this service created and Netcore accepted the upload of: the only segments a request may reuse.
CREATE TABLE IF NOT EXISTS segments (
    id TEXT PRIMARY KEY, job_id TEXT NOT NULL UNIQUE, mode TEXT NOT NULL, list_name TEXT NOT NULL,
    list_target TEXT NOT NULL, list_id TEXT, record TEXT NOT NULL, created_at TEXT NOT NULL);
-- Live progress (service/progress.py): one bounded document per job, written by the worker while the job runs.
CREATE TABLE IF NOT EXISTS progress (job_id TEXT PRIMARY KEY, document TEXT NOT NULL, updated_at TEXT NOT NULL);
"""
# The statuses that hold a name. partial is not one: its campaign saved nothing, and its list is in segments.
HOLDING = "('queued', 'running', 'succeeded', 'needs_reconciliation')"
# A campaign name is one name across the campaign-only and the combined endpoint of a channel.
RIVALS = {"campaign_whatsapp": "workflow_whatsapp", "campaign_sms": "workflow_sms", "campaign_rcs": "workflow_rcs"}
RIVALS.update({v: k for k, v in RIVALS.items()})
PHASES = ("segment", "campaign")
INTERRUPTED = {"code": "service_interrupted", "message": "the service stopped while this job was running"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class NameTaken(Exception):
    def __init__(self, job_id: str, field: str | None = None) -> None:
        self.job_id, self.field = job_id, field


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
            payload_sha256: str, target: str, workflow: dict | None = None) -> tuple[dict, bool]:
        """(job, True) for a new job, or (the job that already has this key, False).

        workflow (combined jobs): channel, segment_mode, list_target (create) and segment_id (reuse)."""
        with self._open() as db:
            row = db.execute("SELECT * FROM jobs WHERE mode = ? AND idempotency_key = ?", (mode, key)).fetchone()
            if row:
                return self._full(db, row), False
            if mode == "live":
                self._names_free(db, operation, target, (workflow or {}).get("list_target"))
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
            if workflow is not None:
                db.execute("INSERT INTO workflows (job_id, channel, segment_mode, list_target, segment_id, phase,"
                           " updated_at) VALUES (?, ?, ?, ?, ?, 'validation', ?)",
                           (job_id, workflow["channel"], workflow["segment_mode"], workflow.get("list_target"),
                            workflow.get("segment_id"), now()))
                db.executemany("INSERT INTO phases VALUES (?, ?, 'pending', '{}', ?)",
                               [(job_id, name, now()) for name in PHASES])
            return self._full(db, db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()), True

    @staticmethod
    def _names_free(db, operation: str, target: str, list_target: str | None) -> None:
        """Raises NameTaken for a name another live job holds. Inside add's transaction, so race-free."""
        if rival := RIVALS.get(operation):
            row = db.execute(f"SELECT id FROM jobs WHERE mode = 'live' AND operation IN (?, ?) AND target = ?"
                             f" AND status IN {HOLDING}", (operation, rival, target)).fetchone()
            if row:
                raise NameTaken(row["id"], "campaign_name")
        if operation == "segment":
            list_target = target
        if list_target is None:
            return
        row = (db.execute(f"SELECT id FROM jobs WHERE mode = 'live' AND operation = 'segment' AND target = ?"
                          f" AND status IN {HOLDING}", (list_target,)).fetchone()
               or db.execute(f"SELECT j.id FROM workflows w JOIN jobs j ON j.id = w.job_id WHERE j.mode = 'live'"
                             f" AND w.list_target = ? AND j.status IN {HOLDING}", (list_target,)).fetchone()
               or db.execute("SELECT job_id AS id FROM segments WHERE mode = 'live' AND list_target = ?",
                             (list_target,)).fetchone())
        if row:
            raise NameTaken(row["id"], "list_name")

    def get(self, job_id: str) -> dict | None:
        """The job; a combined job also with "workflow" (its phases)."""
        with self._open() as db:
            return self._full(db, db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone())

    def _full(self, db, row) -> dict | None:
        """The job with its progress, and a combined job with its workflow, read in one transaction."""
        job = self._job(row)
        if job and job["operation"].startswith("workflow_"):
            job["workflow"] = self._workflow(db, job["id"])
        if job:
            found = db.execute("SELECT document FROM progress WHERE job_id = ?", (job["id"],)).fetchone()
            job["progress"] = json.loads(found["document"]) if found else None
        return job

    @staticmethod
    def _workflow(db, job_id: str) -> dict | None:
        row = db.execute("SELECT * FROM workflows WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            return None
        phases = {p["name"]: {"status": p["status"], **json.loads(p["record"]), "updated_at": p["updated_at"]}
                  for p in db.execute("SELECT * FROM phases WHERE job_id = ?", (job_id,))}
        return {**{k: row[k] for k in ("channel", "segment_mode", "segment_id", "phase", "updated_at")},
                "phases": {name: phases.get(name) for name in PHASES}}

    def set_phase(self, job_id: str, name: str, status: str, record: dict) -> None:
        with self._open() as db:
            db.execute("UPDATE phases SET status = ?, record = ?, updated_at = ? WHERE job_id = ? AND name = ?",
                       (status, json.dumps(record), now(), job_id, name))

    def set_workflow(self, job_id: str, phase: str, segment_id: str | None = None) -> None:
        with self._open() as db:
            db.execute("UPDATE workflows SET phase = ?, segment_id = COALESCE(?, segment_id), updated_at = ?"
                       " WHERE job_id = ?", (phase, segment_id, now(), job_id))

    def set_progress(self, job_id: str, document: str) -> bool:
        """Only while the job runs: a late write can never change the record of a finished job."""
        with self._open() as db:
            if db.execute("SELECT 1 FROM jobs WHERE id = ? AND status = 'running'", (job_id,)).fetchone() is None:
                return False
            db.execute("INSERT INTO progress VALUES (?, ?, ?) ON CONFLICT (job_id) DO UPDATE SET"
                       " document = excluded.document, updated_at = excluded.updated_at", (job_id, document, now()))
            return True

    def close_running_phases(self, job_id: str, status: str) -> None:
        """After an adapter failure: a phase must not stay "running" when its job no longer is."""
        with self._open() as db:
            db.execute("UPDATE phases SET status = ?, updated_at = ? WHERE job_id = ? AND status = 'running'",
                       (status, now(), job_id))

    def add_segment(self, job_id: str, mode: str, list_name: str, list_id: str | None, record: dict) -> str:
        """Registers a list whose upload Netcore accepted. Returns its segment_id (once per job)."""
        with self._open() as db:
            row = db.execute("SELECT id FROM segments WHERE job_id = ?", (job_id,)).fetchone()
            if row:
                return row["id"]
            segment_id = uuid.uuid4().hex
            db.execute("INSERT INTO segments VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (segment_id, job_id, mode, list_name, " ".join(list_name.casefold().split()), list_id,
                        json.dumps(record), now()))
            return segment_id

    def segment(self, segment_id: str) -> dict | None:
        with self._open() as db:
            row = db.execute("SELECT * FROM segments WHERE id = ?", (segment_id,)).fetchone()
        return row and {**dict(row), "record": json.loads(row["record"])}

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

    def finish(self, job_id: str, status: str, result: dict | None, error: dict | None,
               progress: dict | None = None) -> None:
        """The final status, and the final progress with it (one transaction)."""
        with self._open() as db:
            changed = db.execute("UPDATE jobs SET status = ?, finished_at = ?, result = ?, error = ?"
                                 " WHERE id = ? AND status = 'running'",
                                 (status, now(), json.dumps(result) if result else None,
                                  json.dumps(error) if error else None, job_id)).rowcount
            if changed and progress is not None:
                db.execute("INSERT INTO progress VALUES (?, ?, ?) ON CONFLICT (job_id) DO UPDATE SET"
                           " document = excluded.document, updated_at = excluded.updated_at",
                           (job_id, json.dumps(progress, sort_keys=True), now()))

    def mark_interrupted(self) -> int:
        """At worker start: a job still "running" was cut off. It is never run again automatically."""
        with self._open() as db:
            db.execute("UPDATE phases SET status = 'interrupted', updated_at = ? WHERE status = 'running' AND job_id"
                       " IN (SELECT id FROM jobs WHERE status = 'running')", (now(),))
            return db.execute("UPDATE jobs SET finished_at = ?, error = ?, status = CASE mode WHEN 'live'"
                              " THEN 'needs_reconciliation' ELSE 'failed' END WHERE status = 'running'",
                              (now(), json.dumps(INTERRUPTED))).rowcount

    def resolve(self, job_id: str, status: str, note: str) -> bool:
        """partial only for combined jobs."""
        with self._open() as db:
            return db.execute("UPDATE jobs SET status = ?, resolution = ? WHERE id = ? AND status ="
                              " 'needs_reconciliation' AND (? <> 'partial' OR substr(operation, 1, 9) = 'workflow_')",
                              (status, json.dumps({"at": now(), "note": note}), job_id, status)).rowcount == 1

    def beat(self) -> None:
        with self._open() as db:
            db.execute("INSERT INTO heartbeat VALUES (1, ?) ON CONFLICT (id) DO UPDATE SET at = excluded.at",
                       (time.time(),))

    def heartbeat_age(self) -> float:
        with self._open() as db:
            row = db.execute("SELECT at FROM heartbeat").fetchone()
        return time.time() - row["at"] if row else float("inf")
