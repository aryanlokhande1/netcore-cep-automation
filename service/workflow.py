"""The combined workflow: one parent job, a segment phase and then a campaign phase. Shared by all three channels.

Each phase hands the existing engine adapter (the script, with the agent fallback where it is enabled and
eligible) an ordinary segment or campaign job, generated from the combined request, in a folder of its own:

    jobs/<job_id>/segment/    the segment module's files, as for POST /make_segment
    jobs/<job_id>/campaign/   the campaign engines' files, as for POST /make_campaign_<channel>

So the engines, their payloads and the fallback rules are unchanged, and each phase is judged on its own evidence.
Segment and campaign persistence are tracked apart. Description: docs/WORKFLOW.md.
"""
import hashlib
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path

from service import combined
from service.adapters import Outcome
from service.config import Config
from service.fallback import build_adapter, read
from service.progress import reporter_of
from service.store import Store

log = logging.getLogger("netcore.workflow")

# The stages a caller sees, in order (service/progress.py builds them, docs/API.md "Progress" describes them).
PROGRESS = ("validation", "segment", "segment_upload_accepted", "login", "setup", "audience", "content", "schedule",
            "preview_verified", "draft_completed")
HASH = re.compile(r"[0-9a-f]{64}")
TOKEN = re.compile(r"[A-Za-z0-9\"._-]{1,200}")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_worker_adapter(config: Config, store: Store):
    """What the worker runs: combined jobs through the workflow, every other job as before."""
    return Dispatcher(config, store, build_adapter(config))


def child(job: dict, operation: str, payload: bytes) -> dict:
    """An ordinary job for one phase. It keeps the parent's ID, so every engine record names the parent job."""
    return {"id": job["id"], "operation": operation, "mode": job["mode"], "payload": payload,
            "payload_sha256": sha256(payload)}


def engine_of(outcome: Outcome) -> str:
    return ((outcome.result or {}).get("execution") or {}).get("engine") or "script"


def segment_document(folder: Path, outcome: Outcome) -> dict | None:
    """The segment result of the engine that finished the phase."""
    return read(folder / ("agent-result.json" if engine_of(outcome) == "agent" else "result.json"))


def source_identity(uri, document: dict | None, rows) -> dict:
    """Which CSV the list was made from, without its location: S3 names can be private. uri: the request's s3_uri
    (None when a standalone request used the configured default)."""
    source = ((document or {}).get("input") or {}).get("source") or {}

    def token(value, pattern=TOKEN):
        return value if isinstance(value, str) and pattern.fullmatch(value) else None
    return {"s3_uri_sha256": sha256(uri.encode()) if isinstance(uri, str) else None,
            "object_sha256": token(source.get("sha256"), HASH),
            "etag": token(source.get("etag")), "version_id": token(source.get("version_id")),
            "size_bytes": source.get("size_bytes") if type(source.get("size_bytes")) is int else None,
            "csv_rows": rows if type(rows) is int else None}


def segment_failure(outcome: Outcome, document: dict | None, record: dict) -> str:
    """Why the segment phase stopped the workflow, as a code."""
    failure = (document or {}).get("failure") or {}
    if outcome.status == "failed":
        if failure.get("op") == "input.fetch":
            return "s3_download_failed"
        if failure.get("op") == "input.validate":
            return "csv_invalid"
        if (document or {}).get("status") == "conflict":
            return "list_name_in_use"
        return "segment_failed_before_mutation"
    if record.get("list_state") == "created" and record.get("upload_state") in ("none", "file_sent"):
        return "list_created_upload_failed"
    return "segment_outcome_uncertain"


class WorkflowAdapter:
    def __init__(self, config: Config, store: Store, engines) -> None:
        self.config, self.store, self.engines = config, store, engines

    def execute(self, job: dict, directory: Path, stopping) -> Outcome:
        try:
            return self._execute(job, directory, stopping)
        except Exception:
            self.store.close_running_phases(job["id"], "needs_reconciliation" if job["mode"] == "live" else "failed")
            raise

    def _execute(self, job: dict, directory: Path, stopping) -> Outcome:
        channel = job["operation"].removeprefix("workflow_")
        try:
            plan = combined.plan(channel, json.loads(job["payload"]))
        except (ValueError, TypeError):          # accepted at submission, so only a changed service gets here
            if progress := reporter_of(stopping):
                progress.mark("validation", "failed")
            return self._end(job, "failed", None, None, "validation", "invalid_payload",
                             "the request is no longer valid", {})
        segment = self._segment(job, plan, directory, stopping)
        if segment["stop"]:
            return segment["stop"]
        record, created = segment["record"], plan.segment_mode == "create" and job["mode"] == "live"
        if stopping():
            self.store.set_phase(job["id"], "campaign", "skipped", {"reason": "service_stopped"})
            return self._end(job, "partial" if created else "failed", record, None, "campaign", "service_stopped",
                             "the service stopped before the campaign started" +
                             ("; the segment is kept" if created else ""), {})
        return self._campaign(job, plan, directory, stopping, record, created)

    # Segment ---------------------------------------------------------------------------------------------------

    def _segment(self, job: dict, plan: combined.Plan, directory: Path, stopping) -> dict:
        self.store.set_workflow(job["id"], "segment")
        if plan.segment_mode == "reuse":
            return self._reuse(job, plan, reporter_of(stopping))
        started = now()
        self.store.set_phase(job["id"], "segment", "running", {"mode": "create", "list_name": plan.list_name,
                                                               "engine": "script", "started_at": started})
        folder = directory / "segment"
        folder.mkdir(exist_ok=True, mode=0o700)
        outcome = self.engines.execute(child(job, "segment", plan.segment_bytes()), folder, stopping)
        document = segment_document(folder, outcome)
        result = outcome.result or {}
        accepted = (job["mode"] == "live" and outcome.status == "succeeded"
                    and result.get("outcome") == "upload_submitted")
        record = {
            "mode": "create", "list_name": plan.list_name, "segment_id": None,
            "list_state": result.get("list_state"), "list_id": result.get("list_id"),
            "list_id_status": result.get("list_id_status"), "upload_state": result.get("upload_state"),
            "upload_request_id": result.get("upload_request_id"), "upload_accepted": accepted,
            "contact_processing": "not_verified",
            "source": source_identity(plan.segment["s3_uri"], document, result.get("csv_rows")),
            "warnings": result.get("warnings") or [], "run_id": result.get("run_id"),
            "engine": engine_of(outcome), "fallback": (result.get("execution") or {}).get("fallback"),
            "saved_in_netcore": None, "started_at": started, "finished_at": now(), "error": outcome.error}
        if outcome.status == "succeeded":
            if accepted:
                record["saved_in_netcore"] = "created"
                record["segment_id"] = self.store.add_segment(job["id"], job["mode"], plan.list_name,
                                                              record["list_id"], record)
            self.store.set_phase(job["id"], "segment", "succeeded" if accepted else "validated", record)
            self.store.set_workflow(job["id"], "segment_upload_accepted" if accepted else "segment",
                                    record["segment_id"])
            return {"stop": None, "record": record}
        code = segment_failure(outcome, document, record)
        record["saved_in_netcore"] = ("none" if outcome.status == "failed" else
                                      "list_created" if code == "list_created_upload_failed" else "possible")
        self.store.set_phase(job["id"], "segment", outcome.status, record)
        self.store.set_phase(job["id"], "campaign", "skipped", {"reason": "segment_not_accepted"})
        return {"stop": self._end(job, outcome.status, record, None, "segment", code,
                                  (outcome.error or {}).get("message") or code, outcome.error or {})}

    def _reuse(self, job: dict, plan: combined.Plan, progress) -> dict:
        """Only a list this service registered, named and identified exactly as the request says."""
        reference = plan.reference
        found = self.store.segment(reference["segment_id"])
        problem = combined.reference_problem(found, reference, job["mode"])
        if problem and not (job["mode"] != "live" and found is None):
            record = {"mode": "reuse", **reference, "saved_in_netcore": "none", "error": {"message": problem}}
            self.store.set_phase(job["id"], "segment", "failed", record)
            self.store.set_phase(job["id"], "campaign", "skipped", {"reason": "segment_not_accepted"})
            if progress:
                progress.mark("segment", "failed")
            return {"stop": self._end(job, "failed", record, None, "segment", "segment_reference_invalid", problem, {})}
        kept = (found or {}).get("record") or {}
        record = {"mode": "reuse", **reference, "source_job_id": (found or {}).get("job_id"),
                  "reference_check": "verified" if found else "not_checked_in_validate_mode",
                  **{key: kept.get(key) for key in ("list_id_status", "upload_state", "upload_request_id",
                                                     "upload_accepted", "source")},
                  "contact_processing": "not_verified", "saved_in_netcore": "none", "reused_at": now()}
        self.store.set_phase(job["id"], "segment", "reused", record)
        self.store.set_workflow(job["id"], "segment_upload_accepted", reference["segment_id"])
        if progress and found:                   # validate mode without a registered list: not checked, so skipped
            progress.segment_reused()
        return {"stop": None, "record": record}

    # Campaign --------------------------------------------------------------------------------------------------

    def _campaign(self, job: dict, plan: combined.Plan, directory: Path, stopping, segment: dict,
                  created: bool) -> Outcome:
        started = now()
        self.store.set_workflow(job["id"], "campaign")
        base = {"channel": plan.channel, "campaign_name": plan.campaign["campaign_name"], "list_name": plan.list_name}
        self.store.set_phase(job["id"], "campaign", "running", {**base, "engine": "script", "started_at": started})
        folder = directory / "campaign"
        folder.mkdir(exist_ok=True, mode=0o700)
        operation = combined.CAMPAIGN_OF[job["operation"]]
        outcome = self.engines.execute(child(job, operation, plan.campaign_bytes()), folder, stopping)
        result, done = outcome.result or {}, outcome.status == "succeeded"
        execution = result.get("execution")
        record = {
            **base, "engine": engine_of(outcome),
            "fallback": (execution or {}).get("fallback") or (
                {"used": False, "reason": "fallback_not_enabled"} if job["mode"] == "live" else None),
            "outcome": result.get("outcome"), "last_verified_stage": result.get("last_verified_stage"),
            "campaign_id": result.get("campaign_id"), "campaign_id_verification": result.get("campaign_id_verification"),
            "observed_campaign_id": result.get("observed_campaign_id"),
            "name_matched_at_preview": result.get("name_matched_at_preview"),
            "draft_state": result.get("draft_state"),
            "draft_verified": done and result.get("outcome") == "preview_verified",
            "published": False, "run_id": result.get("run_id"), "browser_attempts": result.get("browser_attempts"),
            "execution": execution,
            "saved_in_netcore": self._campaign_saved(job, outcome, result.get("draft_state")),
            "started_at": started, "finished_at": now(), "error": outcome.error}
        self.store.set_phase(job["id"], "campaign", "validated" if done and job["mode"] != "live" else outcome.status,
                             record)
        if done:
            return self._end(job, "succeeded", segment, record, "draft_completed" if job["mode"] == "live"
                             else "validated_only", None, None, {})
        status = "partial" if outcome.status == "failed" and created else outcome.status
        return self._end(job, status, segment, record, "campaign", (outcome.error or {}).get("code") or "failed",
                         (outcome.error or {}).get("message") or "the campaign did not complete", outcome.error or {})

    @staticmethod
    def _campaign_saved(job: dict, outcome: Outcome, draft_state) -> str:
        """draft_saved | none (proved) | the engine's draft state, or "possible" when it claims none but is unsure."""
        if outcome.status == "succeeded":
            return "draft_saved" if job["mode"] == "live" else "none"
        if outcome.status == "failed":
            return "none"
        return draft_state if draft_state not in (None, "none") else "possible"

    # The end -----------------------------------------------------------------------------------------------------

    def _end(self, job: dict, status: str, segment: dict | None, campaign: dict | None, phase: str,
             code: str | None, message: str | None, error: dict) -> Outcome:
        """The parent job's outcome. succeeded | failed (this job saved nothing in Netcore) | partial (its segment
        exists, its campaign saved nothing) | needs_reconciliation (something may exist that nobody verified)."""
        self.store.set_workflow(job["id"], phase)
        mutations = {"segment": (segment or {}).get("saved_in_netcore") or "none",
                     "campaign": (campaign or {}).get("saved_in_netcore") or "none"}
        uncertain = [name for name, part in (("segment", segment), ("campaign", campaign))
                     if part and part.get("saved_in_netcore") not in (None, "none", "created", "draft_saved")]
        failure = None if status == "succeeded" else {"phase": "campaign" if campaign else phase, "code": code,
                                                      "message": message}
        campaign_outcome = (campaign or {}).get("outcome")
        result = {
            "outcome": campaign_outcome if status == "succeeded" else "not_completed",
            "published": False, "channel": job["operation"].removeprefix("workflow_"),
            "segment": segment, "campaign": campaign, "mutations": mutations, "failure": failure,
            "reconciliation": {"required": status == "needs_reconciliation", "phases": uncertain},
        }
        error = None if failure is None else {**{k: v for k, v in error.items() if k != "code"}, **failure,
                                              "code": code}
        return Outcome(status, result, error)


class Dispatcher:
    """Routes combined jobs to the workflow and every other job to the engines, as before. A standalone segment
    whose upload Netcore accepted is registered too, so that a combined request may reuse it."""

    def __init__(self, config: Config, store: Store, engines) -> None:
        self.config, self.store, self.engines = config, store, engines
        self.workflow = WorkflowAdapter(config, store, engines)

    def execute(self, job: dict, directory: Path, stopping) -> Outcome:
        if job["operation"] in combined.CAMPAIGN_OF:
            return self.workflow.execute(job, directory, stopping)
        outcome = self.engines.execute(job, directory, stopping)
        result = outcome.result or {}
        if (job["operation"] == "segment" and job["mode"] == "live" and outcome.status == "succeeded"
                and result.get("outcome") == "upload_submitted"):
            try:
                payload = json.loads(job["payload"])
                name = payload["list_name"]
                record = {key: result.get(key) for key in ("list_state", "list_id", "list_id_status", "upload_state",
                                                           "upload_request_id", "run_id")}
                record.update(list_name=name, upload_accepted=True, contact_processing="not_verified",
                              source=source_identity(payload.get("s3_uri"), segment_document(directory, outcome),
                                                     result.get("csv_rows")))
                segment_id = self.store.add_segment(job["id"], job["mode"], name, result.get("list_id"), record)
                outcome = Outcome(outcome.status, {**result, "segment_id": segment_id}, outcome.error)
            except Exception as exc:             # must never cost a finished job
                log.error("job %s: the segment could not be registered (%s)", job["id"], type(exc).__name__)
        return outcome
