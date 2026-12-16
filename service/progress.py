"""Live progress of a job, for GET /jobs/{job_id} (docs/API.md "Progress").

Built only from structured facts, never from console text:
  - the engines' own event stream (events.jsonl: "op_start" and "op_verified" lines and their operation names),
  - the service's own decisions (agent fallback, segment reuse),
  - each engine's final result (its verified stages), which overrides anything the events suggested.

A stage is "completed" only when an engine verified it (a readback, the Preview check, the list's creation) or the
final result says so; starting a stage makes it "running", nothing more. The agent reports its stages only in its
result, so while it runs its stages stay "pending" (stage_reporting "on_completion").

The worker keeps one document per job in the store, rewritten on a stage change and at the end, in the same
transaction as the job's status. Writing progress can never fail a job: every error is logged and ignored.
"""
import json
import logging
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("netcore.progress")

SCHEMA_VERSION = 1
VALIDATION = ("validation",)
SEGMENT = ("segment", "segment_upload_accepted")
CAMPAIGN = ("login", "setup", "audience", "content", "schedule", "preview_verified", "draft_completed")
STATUSES = ("pending", "running", "completed", "failed", "skipped", "uncertain")
# The script's operation stages (docs/EXECUTION_RESULT.md, "stage" on operation events) as campaign stages.
CAMPAIGN_OP_STAGE = {"browser": "login", "login": "login", "entry": "setup", "setup": "setup", "audience": "audience",
                     "content": "content", "schedule": "schedule", "preview": "preview_verified"}
# Operations whose verification proves a stage: the run's sign-in, each stage's independent readback, Preview.
CAMPAIGN_PROOF = {"login.campaigns": "login", "setup.readback": "setup", "audience.readback": "audience",
                  "content.readback": "content", "schedule.readback": "schedule", "preview.verify": "preview_verified"}
SEGMENT_PROOF = {"create.submit": "segment"}           # the list exists; the upload is judged by the result only
RESULT_STAGE = {"setup": "setup", "audience": "audience", "content": "content", "schedule": "schedule",
                "preview": "preview_verified"}
POLL_SECONDS = 1.0
READ_LIMIT = 256 * 1024                                # bytes of events read per poll
MAX_DOCUMENT = 16 * 1024


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def stage_names(operation: str) -> tuple:
    if operation == "segment":
        return VALIDATION + SEGMENT
    if operation.startswith("workflow_"):
        return VALIDATION + SEGMENT + CAMPAIGN
    return VALIDATION + CAMPAIGN


def phase_of(operation: str) -> str:
    return "segment" if operation == "segment" else "campaign"


def initial(operation: str, at: str | None = None) -> dict:
    """An accepted job: its request is valid, nothing else has happened."""
    at = at or now()
    return {"schema_version": SCHEMA_VERSION,
            "stages": [{"name": name, "status": "completed" if name == "validation" else "pending", "updated_at": at}
                       for name in stage_names(operation)],
            "phase": None, "engine": None, "attempt": 0, "stage_reporting": None,
            "fallback": {"invoked": False, "reason": None}, "attempts": [], "updated_at": at}


def settle(document: dict, status: str) -> dict:
    """The document of a job that has ended with status: nothing is running any more. A stage that was running is
    "uncertain" when Netcore may hold its changes (needs_reconciliation), else "failed"; a stage never reached is
    "skipped". Also applied when reading a job the worker could not finish (an interruption)."""
    ended = "uncertain" if status == "needs_reconciliation" else "failed"
    for stage in document.get("stages") or []:
        if stage["status"] == "running":
            stage["status"] = ended
        elif stage["status"] == "pending":
            stage["status"] = "skipped"
    for attempt in document.get("attempts") or []:
        if attempt.get("status") == "running":
            attempt["status"] = "interrupted"
    return document


def summary(document: dict) -> tuple:
    """(current_stage, last_verified_stage) of a document."""
    stages = document.get("stages") or []
    running = [s["name"] for s in stages if s["status"] == "running"]
    completed = [s["name"] for s in stages if s["status"] == "completed"]
    return (running[-1] if running else None), (completed[-1] if completed else None)


class Reporter:
    """One job's progress, kept by the worker. Every public method is safe to call at any time and never raises."""

    def __init__(self, store, job: dict, interval: float = POLL_SECONDS) -> None:
        self.store, self.job, self.interval = store, job, interval
        self.live = job["mode"] == "live"
        self.document = initial(job["operation"])
        self.written = None
        self.follow = None                             # the event stream of the running script engine
        self.polled = 0.0
        self.broken = False

    def begin(self) -> None:
        """The job has started: its progress becomes visible."""
        self._change(lambda: None)

    # The engines' side ---------------------------------------------------------------------------------------------

    def watch(self, stopping):
        """What the worker hands the adapter as stopping(): the same answer, and a poll of the event stream."""
        return Watch(stopping, self)

    def engine_started(self, engine: str, operation: str, events_root: Path | None = None,
                       agent_events: tuple | None = None) -> None:
        """A new execution attempt: a script run, or the agent's fresh browser after a script failure. The stages of
        its phase start again from "pending": an earlier attempt's verification is not this one's.

        events_root: where the script's run folder will appear. agent_events: (file, token, payload_sha256) the agent
        was told to write its progress to, and the payload it runs; its attempt reports "live" once its first valid line is read."""
        def change():
            phase = phase_of(operation)
            names = SEGMENT if phase == "segment" else CAMPAIGN
            for stage in self._stages():
                if stage["name"] in names:
                    self._set(stage, "pending")
            if self.live and engine == "script":
                self._set_name(names[0], "running")
            if engine == "script":              # a new phase: its own fallback decision comes later
                self.document["fallback"] = {"invoked": False, "reason": None}
            number = len(self.document["attempts"]) + 1
            self.document["attempts"].append({
                "attempt": number, "phase": phase, "engine": engine, "status": "running",
                "stage_reporting": "live" if engine == "script" and self.live else "on_completion",
                "reason": self.document["fallback"]["reason"] if engine == "agent" else None,
                "started_at": now(), "finished_at": None, "last_verified_stage": None})
            self.document.update(phase=phase, engine=engine, attempt=number,
                                 stage_reporting=self.document["attempts"][-1]["stage_reporting"])
            self.follow = None
            if engine == "script" and self.live and events_root is not None:
                self.follow = Follow(events_root, phase)
            if engine == "agent" and self.live and agent_events is not None:
                self.follow = AgentFollow(*agent_events, operation=operation, phase=phase)
        self._change(change)

    def engine_finished(self, operation: str, status: str, result: dict | None, error: dict | None = None) -> None:
        """The attempt's end, judged by its result alone. error["stage"]: the stage the engine says it failed in."""
        def change():
            self.poll(force=True)
            self.follow = None
            if self.live:
                if phase_of(operation) == "segment":
                    self._segment_result(status, result or {})
                else:
                    self._campaign_result(status, result or {}, (error or {}).get("stage"))
            attempt = self.document["attempts"][-1] if self.document["attempts"] else {}
            attempt.update(status=status, finished_at=now(), last_verified_stage=summary(self._phase_only())[1])
        self._change(change)

    def fallback(self, invoked: bool, reason: str) -> None:
        self._change(lambda: self.document.update(fallback={"invoked": bool(invoked), "reason": reason}))

    # The workflow's side -------------------------------------------------------------------------------------------

    def mark(self, name: str, status: str) -> None:
        self._change(lambda: self._set_name(name, status))

    def segment_reused(self) -> None:
        """A registered segment, checked against the request: both segment stages are verified."""
        def change():
            self.document["phase"] = "segment"
            for name in SEGMENT:
                self._set_name(name, "completed")
        self._change(change)

    # The end --------------------------------------------------------------------------------------------------------

    def final(self, status: str, result: dict | None) -> dict | None:
        """The document to store with the job's final status. draft_completed only for a verified Preview of a
        live campaign: the result's own outcome, never a reached page."""
        try:
            result = result or {}
            if (self.live and status == "succeeded" and result.get("outcome") == "preview_verified"
                    and (result.get("campaign") or {}).get("draft_verified", True)):
                self._set_name("draft_completed", "completed")
            self.document["updated_at"] = now()
            return settle(self.document, status)
        except Exception as exc:
            log.error("job %s: the final progress could not be built (%s)", self.job["id"], type(exc).__name__)
            return None

    # Inside ------------------------------------------------------------------------------------------------------

    def poll(self, force: bool = False) -> None:
        """Reads what the running engine wrote since the last poll. force: everything there is (its end)."""
        if self.follow is None or self.broken or (not force and time.monotonic() - self.polled < self.interval):
            return
        self.polled = time.monotonic()
        try:
            changed = False
            for _ in range(64 if force else 1):
                actions = list(self.follow.read())
                for action, stage in actions:
                    changed |= self._apply(action, stage)
                if not actions:
                    break
            if changed:
                self._write()
        except Exception as exc:
            self._broken(exc)

    def _apply(self, action: str, stage: str | None) -> bool:
        """One action of a follower: start or verify a stage of the running phase, restart the phase (the agent's
        fresh browser), or note that the engine reports live."""
        names = self._phase_names()
        attempt = self.document["attempts"][-1] if self.document["attempts"] else {}
        if action == "live":
            changed = attempt.get("stage_reporting") != "live"
            attempt["stage_reporting"] = self.document["stage_reporting"] = "live"
            return changed
        if action == "restart":
            for stage_record in self._stages():
                if stage_record["name"] in names:
                    self._set(stage_record, "pending")
            attempt["restarts"] = attempt.get("restarts", 0) + 1
            return True
        if action == "operator_confirmed":
            attempt["login_confirmed_by"] = "operator"           # not a verification: login stays as it is
            return True
        if stage not in names:
            return False
        if action == "verify":
            ordered = [s["name"] for s in self._stages() if s["name"] in names]
            for name in ordered[:ordered.index(stage) + 1]:      # the engines verify their stages in order
                self._set_name(name, "completed")
            if stage == "segment":
                self._set_name("segment_upload_accepted", "running")
            return True
        if action == "start" and self._status(stage) == "pending":
            self._set_name(stage, "running")
            return True
        return False

    def _campaign_result(self, status: str, result: dict, failed_in) -> None:
        verified = RESULT_STAGE.get(result.get("last_verified_stage"))
        order = CAMPAIGN[:-1]                                    # draft_completed: final() only
        reached = order.index(verified) if verified in order else -1
        for index, name in enumerate(order):
            if index <= reached:
                self._set_name(name, "completed")
            elif name != "login" and self._status(name) == "completed":
                self._set_name(name, "running")                  # the result does not confirm it
        failed = CAMPAIGN_OP_STAGE.get(failed_in) if isinstance(failed_in, str) else None
        if status != "succeeded" and failed and self._status(failed) == "pending":
            self._set_name(failed, "running")                    # the agent reports its stages only now
        self._end_running(status)

    def _segment_result(self, status: str, result: dict) -> None:
        if status == "succeeded" and result.get("outcome") == "upload_submitted":
            for name in SEGMENT:
                self._set_name(name, "completed")
            return
        if result.get("list_state") == "created":
            self._set_name("segment", "completed")
            if self._status("segment_upload_accepted") == "pending":
                self._set_name("segment_upload_accepted", "running")
        elif self._status("segment") == "completed":
            self._set_name("segment", "running")                 # the result does not confirm it
        self._end_running(status)

    def _end_running(self, status: str) -> None:
        if status == "succeeded":
            return
        ended = "uncertain" if status == "needs_reconciliation" else "failed"
        for stage in self._stages():
            if stage["status"] == "running" and stage["name"] in self._phase_names():
                self._set(stage, ended)

    def _phase_names(self) -> tuple:
        return SEGMENT if self.document.get("phase") == "segment" else CAMPAIGN

    def _phase_only(self) -> dict:
        return {"stages": [s for s in self._stages() if s["name"] in self._phase_names()]}

    def _stages(self) -> list:
        return self.document["stages"]

    def _status(self, name: str) -> str | None:
        return next((s["status"] for s in self._stages() if s["name"] == name), None)

    def _set_name(self, name: str, status: str) -> None:
        for stage in self._stages():
            if stage["name"] == name:
                self._set(stage, status)

    @staticmethod
    def _set(stage: dict, status: str) -> None:
        if stage["status"] != status:
            stage.update(status=status, updated_at=now())

    def _change(self, change) -> None:
        if self.broken:
            return
        try:
            change()
            self._write()
        except Exception as exc:
            self._broken(exc)

    def _write(self) -> None:
        current, verified = summary(self.document)
        self.document.update(current_stage=current, last_verified_stage=verified)
        text = json.dumps(self.document, sort_keys=True)
        if text == self.written:
            return
        self.document["updated_at"] = now()
        text = json.dumps(self.document, sort_keys=True)
        if len(text) > MAX_DOCUMENT:
            raise ValueError("the progress document is too large")
        try:
            self.store.set_progress(self.job["id"], text)
            self.written = text
        except sqlite3.Error:                                    # the next change writes the whole document again
            log.warning("job %s: progress could not be stored", self.job["id"])

    def _broken(self, exc: Exception) -> None:
        """Progress stops for this job; the job itself is not touched."""
        self.broken = True
        log.error("job %s: progress reporting stopped (%s)", self.job["id"], type(exc).__name__)


class Watch:
    """stopping() for the adapters, with the job's Reporter as .progress. Adapters that run engines report their
    attempts to it; others ignore it."""

    def __init__(self, stopping, progress: Reporter) -> None:
        self._stopping, self.progress = stopping, progress

    def __call__(self) -> bool:
        self.progress.poll()
        return self._stopping()


def reporter_of(stopping) -> Reporter | None:
    return getattr(stopping, "progress", None)


class Lines:
    """Complete new lines of one file, read from where the last read stopped. A line still being written waits."""

    def __init__(self) -> None:
        self.path, self.offset, self.rest = None, 0, b""

    def lines(self):
        if self.path is None:
            return
        try:
            with open(self.path, "rb") as stream:
                stream.seek(self.offset)
                chunk = stream.read(READ_LIMIT)
        except OSError:
            return
        self.offset += len(chunk)
        lines = (self.rest + chunk).split(b"\n")
        self.rest = lines.pop()
        for line in lines:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                yield item


class Follow(Lines):
    """The script's or the segment module's events.jsonl, in the one run folder that appears under root after the
    engine starts. The worker runs one engine at a time, so a single new folder is this run's; with any other count
    nothing is followed."""

    def __init__(self, root: Path, phase: str) -> None:
        super().__init__()
        self.root, self.phase = Path(root), phase
        self.proofs = CAMPAIGN_PROOF if phase == "campaign" else SEGMENT_PROOF
        self.before = self._folders()

    def _folders(self) -> set:
        try:
            return {p.name for p in self.root.iterdir() if p.is_dir()}
        except OSError:
            return set()

    def read(self):
        """(action, stage). Only the "event" and "op" names of a line are read."""
        if self.path is None:
            new = self._folders() - self.before
            if len(new) != 1:
                return
            self.path = self.root / new.pop() / "events.jsonl"
        for item in self.lines():
            event, op = item.get("event"), item.get("op")
            if not isinstance(event, str) or not isinstance(op, str):
                continue
            if event == "op_verified" and op in self.proofs:
                yield "verify", self.proofs[op]
            elif event == "op_start" and self.phase == "campaign" and op.split(".")[0] in CAMPAIGN_OP_STAGE:
                yield "start", CAMPAIGN_OP_STAGE[op.split(".")[0]]


AGENT_SCHEMA = "netcore.agent.progress"
AGENT_EVENTS = {"attempt_started": None, "stage_started": "start", "stage_verified": "verify",
                "login_operator_confirmed": "operator_confirmed"}
# What may verify a stage, per stage (engines/agent/modules/job_progress.py). Anything else is not a verification.
AGENT_VERIFIERS = {"login": "independent_authentication", "segment": "write_verified"}


class AgentFollow(Lines):
    """The agent's progress file for this attempt: the service named the file, emptied it and chose the token, so
    only lines with this attempt's token, operation and payload are this run's. A line repeated or out of order
    (its seq not above the last one) is ignored, and so is anything not in the contract."""

    def __init__(self, path: Path, progress_id: str, payload_sha256: str, *, operation: str, phase: str) -> None:
        super().__init__()
        self.path, self.expected = Path(path), (AGENT_SCHEMA, 1, progress_id, operation, payload_sha256)
        self.phase, self.seq, self.iteration, self.live = phase, 0, None, False
        self.stages = SEGMENT if phase == "segment" else CAMPAIGN[:-1]

    def read(self):
        for item in self.lines():
            identity = tuple(item.get(k) for k in ("schema", "schema_version", "progress_id", "operation",
                                                   "payload_sha256"))
            seq, event, stage = item.get("seq"), item.get("event"), item.get("stage")
            if identity != self.expected or type(seq) is not int or seq <= self.seq or event not in AGENT_EVENTS:
                continue
            if event != "attempt_started" and stage not in self.stages:
                continue
            if event == "stage_verified" and item.get("verification") != AGENT_VERIFIERS.get(stage, "observer"):
                continue
            self.seq = seq
            if not self.live:
                self.live = True
                yield "live", None
            iteration = item.get("iteration")
            if type(iteration) is int:
                if self.iteration is not None and iteration != self.iteration:
                    yield "restart", None                # a fresh browser inside the agent run
                self.iteration = iteration
            if AGENT_EVENTS[event]:
                yield AGENT_EVENTS[event], stage
