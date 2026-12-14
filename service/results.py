"""From an engine's result document to a job outcome. Pure functions.

The rule: "failed" only when the engine proves that it saved nothing in Netcore. Anything else that is not a
verified success is "needs_reconciliation", and is never run again automatically.
"""
import hashlib
import json
import re
from pathlib import Path

from service.adapters import Outcome

REDACT = [re.compile(p) for p in (
    r"\b(?:https?|s3)://\S+",                      # URLs and S3 locations
    r"[\w.+%-]+@[\w-]+\.[\w.-]+",                  # email addresses
    r"(?<![\w/])/(?:[\w.@-]+/)*[\w.@-]+",          # file paths
    r"\d{7,}",                                     # phone numbers and other long identifiers
)]


def clean(text) -> str | None:
    """Text that may leave the service."""
    if not text:
        return None
    text = " ".join(str(text).split())
    for pattern in REDACT:
        text = pattern.sub("[redacted]", text)
    return text[:300]


def unknown(message: str) -> Outcome:
    return Outcome("needs_reconciliation", None, {"code": "outcome_unknown", "message": message})


def interpret(job: dict, returncode: int, path: Path) -> Outcome:
    segment, validating = job["operation"] == "segment", job["mode"] == "validate"
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        identity = (document["schema"], document["schema_version"], document["payload_sha256"], document["exit_code"])
    except (OSError, ValueError, KeyError, TypeError):
        return unknown("the engine left no readable result")
    expected = (f"netcore.{'segment' if segment else 'script'}.result", 1,
                hashlib.sha256(job["payload"]).hexdigest(), returncode)
    if identity != expected:
        return unknown("the engine's result does not match this job")
    try:
        if validating:
            done, result = document["status"] == "validated", {"outcome": "validated_only"}
        else:
            done, result = _segment(document) if segment else _campaign(document)
        if done and returncode == 0:
            return Outcome("succeeded", result, None)
        error = _error(document)
        if validating:
            return Outcome("failed", None, error)
        return Outcome("failed" if nothing_saved(document, segment) else "needs_reconciliation", result, error)
    except (KeyError, TypeError, AttributeError):
        return unknown("the engine's result is incomplete")


CATEGORIES = ("verified_completion", "failed", "authorization_refused", "human_intervention_required",
              "reconciliation_required", "uncertain_mutation")


def interpret_agent(job: dict, returncode: int, path: Path) -> Outcome:
    """From the agent's result to a job outcome, by the same rule: "failed" needs proof that nothing was saved."""
    if job["operation"] == "segment":
        return interpret(job, returncode, path)              # the segment agent writes the segment module's schema
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        identity = (document["schema"], document["schema_version"], document["payload_sha256"], document["exit_code"])
    except (OSError, ValueError, KeyError, TypeError):
        return unknown("the agent left no readable result")
    if identity != ("netcore.agent.result", 1, hashlib.sha256(job["payload"]).hexdigest(), returncode):
        return unknown("the agent's result does not match this job")
    try:
        campaign, draft, category = document["campaign"], document["draft"]["state"], document["category"]
        if category not in CATEGORIES or document["published"] is not False:
            return unknown("the agent's result is incomplete")
        done = document["status"] == "verified" and category == "verified_completion" and returncode == 0
        result = {
            "outcome": "preview_verified" if done else "not_completed", "published": False, "category": category,
            "campaign_id": campaign.get("id"), "campaign_id_verification": campaign.get("verification"),
            "observed_campaign_id": campaign.get("id"),
            "name_matched_at_preview": campaign.get("name_matched_at_preview"),
            "draft_state": draft, "last_verified_stage": document["progress"].get("last_verified_stage"),
            "run_id": document["evidence"].get("run_id"),
            "verification": {key: document["verification"].get(key) for key in
                             ("stages", "confirmed_at_preview", "not_displayed_at_preview")},
            "learning": {key: document["learning"].get(key) for key in
                         ("teacher", "teacher_ran", "strategy_before", "strategy_after")}}
        if done:
            return Outcome("succeeded", result, None)
        certain = draft == "none" and category in ("failed", "authorization_refused", "human_intervention_required")
        return Outcome("failed" if certain else "needs_reconciliation", result, _error(document))
    except (KeyError, TypeError, AttributeError):
        return unknown("the agent's result is incomplete")


def _attempts(document: dict) -> list:
    """The browsers one campaign run started for its sign-in. Only values of the expected form are passed on."""
    def text(value, pattern: str):
        return value if isinstance(value, str) and re.fullmatch(pattern, value) else None

    def number(value):
        return value if type(value) is int else None
    return [{"attempt": number(a.get("attempt")), "outcome": text(a.get("outcome"), "[a-z_]{1,40}"),
             "reason": text(a.get("reason"), "[a-z_.]{1,60}"),
             "landing_url": text(a.get("landing_url"), r"[A-Za-z0-9.-]{1,200}(?:/[A-Za-z_.\-\[\]/]{0,300})?"),
             "direct_navigation": text(a.get("direct_navigation"), "[a-z]{1,20}"),
             "duration_ms": number(a.get("duration_ms"))}
            for a in document.get("browser_attempts") or [] if isinstance(a, dict)]


def _campaign(document: dict) -> tuple[bool, dict]:
    campaign, draft = document.get("campaign") or {}, document.get("draft") or {}
    done = document["status"] == "verified" and document["run"].get("stop_after") == "preview"
    return done, {
        "outcome": "preview_verified" if done else "not_completed",
        "published": False,                        # the engine cannot publish
        "campaign_id": campaign.get("id"),
        "campaign_id_verification": campaign.get("verification"),
        "observed_campaign_id": campaign.get("observed_id"),
        "name_matched_at_preview": campaign.get("name_matched_at_preview"),
        "draft_state": draft.get("state"),
        "last_verified_stage": (document.get("progress") or {}).get("last_verified_stage"),
        "browser_attempts": _attempts(document),
        "run_id": (document.get("evidence") or {}).get("run_id")}


def _segment(document: dict) -> tuple[bool, dict]:
    found, upload, csv = (document.get(k) or {} for k in ("list", "upload", "input"))
    done = document["status"] == "verified" and upload.get("state") == "submitted"
    return done, {
        "outcome": "upload_submitted" if done else "not_completed",
        "contact_processing": "not_verified",      # the script never checks it
        "list_state": found.get("state"), "list_id": found.get("id"), "list_id_status": found.get("id_status"),
        "upload_state": upload.get("state"), "upload_request_id": upload.get("request_id"),
        "csv_rows": (csv.get("csv") or {}).get("rows"),
        "warnings": [clean(w) for w in document.get("warnings") or []],
        "run_id": (document.get("evidence") or {}).get("run_id")}


def _error(document: dict) -> dict:
    failure = document.get("failure") or {}
    return {"code": document["status"], "message": clean(failure.get("reason")) or "no reason was recorded",
            **{key: clean(failure.get(key)) for key in ("classification", "stage", "op", "step")}}


def nothing_saved(document: dict, segment: bool) -> bool:
    if document["status"] not in ("failed", "invalid_input", "conflict"):
        return False                               # uncertain, interrupted, internal_error, or an odd "verified"
    if (document.get("action_outcome") or {}).get("dispatch") == "uncertain":
        return False
    if (document.get("failure") or {}).get("classification") not in ("invalid_input", "before_dispatch",
                                                                      "after_dispatch"):
        return False
    if segment:
        return document["list"]["state"] == "none" and document["upload"]["state"] == "none"
    return document["draft"]["state"] == "none"
