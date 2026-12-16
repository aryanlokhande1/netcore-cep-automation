"""The public view of a job. It holds no payload, customer data, credential or path."""
import copy

from service.progress import initial, settle, summary

FINAL = ("succeeded", "failed", "partial", "cancelled")
STATE = {"queued": "queued", "running": "in_progress", "partial": "partial", "failed": "failed",
         "needs_reconciliation": "reconciliation_required", "cancelled": "cancelled"}


def job_view(job: dict) -> dict:
    """A combined job (operation workflow_<channel>) also has "workflow": its phase and phase records."""
    view = {
        "job_id": job["id"], "operation": job["operation"], "execution_mode": job["mode"], "status": job["status"],
        "finished": job["status"] in FINAL or job["status"] == "needs_reconciliation",
        "requires_reconciliation": job["status"] == "needs_reconciliation",
        "created_at": job["created_at"], "started_at": job["started_at"], "finished_at": job["finished_at"],
        "payload_sha256": job["payload_sha256"], "result": job["result"], "error": job["error"],
        "resolution": job["resolution"],
    }
    if "workflow" in job:
        view["workflow"] = job["workflow"]
    view["progress"] = progress_view(job)
    return view


def draft_ready(job: dict) -> bool:
    """A live campaign whose Preview the engine verified: the job's own result, never a reached page."""
    result = job["result"] or {}
    return (job["mode"] == "live" and job["status"] == "succeeded" and job["operation"] != "segment"
            and result.get("outcome") == "preview_verified"
            and (result.get("campaign") or {}).get("draft_verified", True) is True)


def state(job: dict) -> str:
    if job["status"] != "succeeded":
        return STATE.get(job["status"], job["status"])
    if draft_ready(job):
        return "draft_ready"
    if job["mode"] != "live":
        return "validated"
    return "segment_ready" if job["operation"] == "segment" else "completed"


def progress_view(job: dict) -> dict:
    """Where the job is. The stored document is settled against the job's status, so a job the worker could not
    finish (an interruption) shows no stage as still running, and keeps what was verified before."""
    document = job.get("progress")
    if document is None and job["status"] == "queued":
        document = initial(job["operation"], job["created_at"])
    if document is not None:
        document = copy.deepcopy(document)
        if job["status"] not in ("queued", "running"):
            settle(document, job["status"])
    current, verified = summary(document) if document else (None, None)
    document = document or {}
    return {
        "state": state(job), "draft_ready": draft_ready(job), "published": False,
        "phase": document.get("phase"), "current_stage": current, "last_verified_stage": verified,
        "engine": document.get("engine"), "attempt": document.get("attempt"),
        "stage_reporting": document.get("stage_reporting"),
        "fallback": document.get("fallback") or {"invoked": False, "reason": None},
        "stages": document.get("stages"), "attempts": document.get("attempts"),
        "updated_at": document.get("updated_at"),
    }
