"""Script first; the agent afterwards, in a fresh browser, when that is certainly safe. One job throughout.

The evidence contract (every file in the job's folder) is in docs/FALLBACK.md:
  result.json             the script's result                    agent-result.json  the agent's result
  fallback-context.json   what the agent is told                 execution.json     the whole story, for people and tools
  payload.json            the request, for both engines          agent-teacher.json what the Teacher did
  agent-progress.jsonl    the agent's live stage reports (service/progress.py)
"""
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from service.adapters import Outcome
from service.agent_adapter import AgentAdapter
from service.config import MAX_SUBMISSIONS, Config
from service.progress import reporter_of
from service.results import clean, nothing_saved
from service.script_adapter import ScriptAdapter

AGENT_SUBMISSIONS = 1                            # the agent signs in at most once (engines/agent/app/config.py)
STAGES = ("setup", "audience", "content", "schedule", "preview")
SIGN_IN_OPS = ("login.form", "login.submit")     # a rejected sign-in, a CAPTCHA, MFA or another tenant ends here
NO_SUBMISSION_OPS = ("browser.launch", "login.form")


def build_adapter(config: Config):
    script = ScriptAdapter(config)
    return FallbackAdapter(config, script, AgentAdapter(config)) if config.fallback else script


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def read(path: Path) -> dict | None:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        return document if isinstance(document, dict) else None
    except (OSError, ValueError):
        return None


def write(path: Path, document: dict) -> None:
    """Whole or not at all."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        json.dump(document, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def submissions(document: dict) -> int | None:
    """How often a campaign run submitted the credentials. None: unknown."""
    attempts = document.get("browser_attempts")
    if not isinstance(attempts, list) or not attempts:
        # The segment module signs in once, at most; its result does not list browsers.
        return 1 if document.get("schema") == "netcore.segment.result" else None
    return sum(not (a.get("outcome") == "failed" and a.get("reason") in NO_SUBMISSION_OPS) for a in attempts)


def saved_nothing(job: dict, document: dict) -> bool:
    """Campaign: no draft. Segment: no list, and no file sent or upload submitted. Missing facts count as saved."""
    try:
        return nothing_saved(document, job["operation"] == "segment")
    except (KeyError, TypeError, AttributeError):
        return False


def payload_unchanged(job: dict, directory: Path) -> bool:
    """The agent gets the very bytes the request had."""
    try:
        raw = (directory / "payload.json").read_bytes()
    except OSError:
        return False
    return raw == job["payload"] and hashlib.sha256(raw).hexdigest() == job["payload_sha256"]


def eligibility(job: dict, outcome: Outcome, document: dict | None, config: Config) -> tuple[bool, str]:
    """(may the agent run, why). outcome and document are the script's."""
    if job["mode"] != "live" or outcome.status == "succeeded":
        return False, "not_needed"
    if job["operation"] not in config.fallback:
        return False, "fallback_not_enabled"
    if outcome.status != "failed":
        return False, "reconciliation_required"
    code = (outcome.error or {}).get("code")
    if code in ("service_stopped", "timeout"):
        return False, "interrupted"
    if document is None or document.get("status") != "failed":
        return False, {"invalid_input": "invalid_payload", "conflict": "name_in_use"}.get(code, f"script_{code}")
    # outcome already says so; a second reading of the script's own record, before another engine may write.
    if not saved_nothing(job, document):
        return False, "reconciliation_required"
    failure = document.get("failure") or {}
    attempts = [a for a in document.get("browser_attempts") or [] if isinstance(a, dict)]
    if (failure.get("op") in SIGN_IN_OPS or failure.get("error_type") == "AuthenticationNotVerified"
            or any(a.get("outcome") == "authentication_not_verified" for a in attempts)):
        return False, "sign_in_not_verified"
    if failure.get("error_type") == "CreateBlocked":
        return False, "session_or_tenant_in_doubt"
    used = submissions(document)
    if used is None or used + AGENT_SUBMISSIONS > MAX_SUBMISSIONS:
        return False, "sign_in_limit_reached"
    return True, "script_failed_before_saving"


def induced(document: dict | None) -> bool:
    """A failure an operator asked for (NETCORE_INDUCED_FAILURE), never to be counted as a natural one."""
    return ((document or {}).get("failure") or {}).get("error_type") == "InducedFailure"


def context(job: dict, document: dict) -> dict:
    """What the agent is told about the failed run. The payload itself is in payload.json, unchanged."""
    failure, progress = document.get("failure") or {}, document.get("progress") or {}
    draft, campaign = document.get("draft") or document.get("list") or {}, document.get("campaign") or {}
    evidence = document.get("evidence") or {}
    stage = progress.get("last_verified_stage")
    after = STAGES.index(stage) + 1 if stage in STAGES else 0
    return {
        "schema": "netcore.fallback.context", "schema_version": 1,
        "job_id": job["id"], "operation": job["operation"], "payload_sha256": job["payload_sha256"],
        "script": {
            "run_id": evidence.get("run_id"), "status": document.get("status"),
            "failure": {key: clean(failure.get(key)) for key in (
                "classification", "reason", "error_type", "stage", "op", "step")},
            "last_verified": {key: clean(progress.get(f"last_verified_{key}")) for key in ("stage", "op", "step")},
            "completed_ops": progress.get("completed_ops"),
            "remaining_stages": list(STAGES[after:]) if job["operation"] != "segment" else [],
            "saved_in_netcore": draft.get("state"), "campaign_id": campaign.get("id"),
            "credential_submissions": submissions(document),
            "induced_failure": induced(document),
            # In the script's own run folder (docs/EXECUTION_RESULT.md). They hold campaign values: not for prompts.
            "evidence": {key: evidence.get(key) for key in ("run_dir", "events", "trace", "failure_dom")},
        },
    }


FINAL = {"succeeded": "verified_completion", "failed": "failed", "needs_reconciliation": "reconciliation_required"}


class FallbackAdapter:
    def __init__(self, config: Config, script, agent) -> None:
        self.config, self.script, self.agent = config, script, agent

    def execute(self, job: dict, directory: Path, stopping) -> Outcome:
        record = {"schema": "netcore.job.execution", "schema_version": 1, "job_id": job["id"],
                  "operation": job["operation"], "payload_sha256": job["payload_sha256"],
                  "script": {"started_at": now()}, "fallback": None, "agent": None, "final": None,
                  "credential_submissions": {"job_limit": MAX_SUBMISSIONS, "script": None, "agent_at_most": 0}}
        path = directory / "execution.json"
        write(path, record)
        outcome = self.script.execute(job, directory, stopping)
        document = read(directory / "result.json")
        record["script"].update(finished_at=now(), **self._summary(outcome, document))
        record["credential_submissions"]["script"] = submissions(document) if document else None
        allowed, reason = eligibility(job, outcome, document, self.config)
        if allowed and not payload_unchanged(job, directory):
            allowed, reason = False, "payload_changed"
        if allowed and stopping():
            allowed, reason = False, "interrupted"
        record["fallback"] = {"decided_at": now(), "used": allowed, "reason": reason}
        write(path, record)
        if progress := reporter_of(stopping):
            progress.fallback(allowed, reason)
        if allowed:
            write(directory / "fallback-context.json", context(job, document))
            record["agent"] = {"started_at": now()}
            record["credential_submissions"]["agent_at_most"] = AGENT_SUBMISSIONS
            write(path, record)                  # before the agent starts: a crash must not look like a script-only job
            outcome, agent_document = self.agent.execute(job, directory, stopping)
            record["agent"].update(finished_at=now(), **self._summary(outcome, agent_document),
                                   teacher=self._teacher(directory))
        category = (outcome.result or {}).get("category") or FINAL[outcome.status]
        record["final"] = {"status": outcome.status, "category": category, "engine": "agent" if allowed else "script"}
        write(path, record)
        if job["mode"] != "live":
            return outcome
        public = {"engine": record["final"]["engine"], "category": category,
                  "fallback": {"used": allowed, "reason": reason},
                  "script": self._public(record["script"]), "agent": self._public(record["agent"])}
        return Outcome(outcome.status, {**(outcome.result or {}), "execution": public}, outcome.error)

    @staticmethod
    def _summary(outcome: Outcome, document: dict | None) -> dict:
        result = outcome.result or {}
        return {"status": outcome.status, "error": outcome.error, "run_id": result.get("run_id"),
                "last_verified_stage": result.get("last_verified_stage"),
                "saved_in_netcore": result.get("draft_state", result.get("list_state")),
                "browser_attempts": result.get("browser_attempts"),
                "induced_failure": induced(document)}

    @staticmethod
    def _teacher(directory: Path) -> dict:
        document = read(directory / "agent-teacher.json") or {}
        return {"ran": document.get("ran"), "status": clean(document.get("status")),
                "evidence": "agent-teacher.json" if document else None}

    @staticmethod
    def _public(part: dict | None) -> dict | None:
        return part and {key: part.get(key) for key in (
            "started_at", "finished_at", "status", "error", "run_id", "last_verified_stage", "saved_in_netcore",
            "induced_failure", "teacher") if key in part}
