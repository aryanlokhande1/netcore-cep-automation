"""Structured result of a segment run: one JSON document, schema "netcore.segment.result" v1.

Holds identities, states, operation names and sanitized reasons; never CSV values, default values or
credentials. Description: docs/SEGMENT_MODULE.md. Written with the script engine's result.write_atomic.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from segment import engine  # noqa: F401
import result as engine_result  # noqa: E402

SCHEMA = "netcore.segment.result"
SCHEMA_VERSION = 1
STATUS_BY_CODE = {0: "verified", 1: "failed", 2: "invalid_input", 3: "uncertain", 4: "conflict", 130: "interrupted"}
now = engine_result.now


def source_sha256() -> str:
    """One digest over the segment module's own source files."""
    files = sorted(Path(__file__).resolve().parent.glob("*.py"))
    return hashlib.sha256(b"".join(f.name.encode() + b"\0" + f.read_bytes() for f in files)).hexdigest()


def _last(actions: list, op: str) -> dict | None:
    return next((a for a in reversed(actions) if a["op"] == op and a["persistence"] == "server"), None)


def _write_state(actions: list, op: str, done: str) -> str | None:
    """done when the write was verified, "possible" when dispatched but not verified, else None."""
    action = _last(actions, op)
    return None if action is None else done if action["verified"] is True else "possible"


def list_state(actions: list) -> str:
    """none | created | possible."""
    return _write_state(actions, "create.submit", "created") or "none"


def upload_state(actions: list) -> str:
    """none | file_sent (file uploaded, request not submitted) | submitted | possible (submit unverified)."""
    return (_write_state(actions, "submit.click", "submitted")
            or ("file_sent" if _last(actions, "upload.file") else "none"))


def build(*, exit_code: int, mode: str, started_at: str, report: dict, interrupted_by: str | None = None) -> dict:
    """report: what run_segment.execute collected (every key optional)."""
    progress, outcome = report.get("progress"), report.get("outcome")
    actions = list(getattr(progress, "actions", None) or [])
    status = "internal_error" if report.get("internal_error") else STATUS_BY_CODE.get(exit_code, "failed")
    if status == "verified" and mode != "complete":
        status = "validated" if mode == "validate-only" else "stage_verified"
    failure = getattr(progress, "failure", None) or report.get("failure")
    failure = dict(failure) if failure and status not in ("verified", "validated", "stage_verified") else None
    if failure is not None and interrupted_by:
        failure["interrupted_by"] = interrupted_by
    list_id, list_id_status = outcome.list_id() if outcome else (None, "not_found")
    payload = report.get("payload") or {}
    run_dir = getattr(progress, "run_dir", None)
    temporary = report.get("temporary_dir")
    return {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "engine": {"segment_source_sha256": source_sha256(), "script": engine_result.engine_version()},
        "run": {"mode": mode, "started_at": started_at, "finished_at": now()},
        "status": status,
        "exit_code": exit_code,
        "payload_sha256": report.get("payload_sha256"),
        "input": {"source": report.get("source"), "csv": report.get("csv"),
                  "temporary_copy_deleted": None if temporary is None else not Path(temporary).exists()},
        "list": {"name": payload.get("list_name"), "state": list_state(actions), "id": list_id,
                 "id_status": list_id_status, "id_sources": dict(outcome.list_ids) if outcome else {},
                 "existing_list_check": outcome.existing_list_check if outcome else None,
                 "found_after_upload": outcome.list_found_after if outcome else None},
        "upload": {"state": upload_state(actions), "request_id": outcome.request_id if outcome else None,
                   "request_id_status": outcome.request_id_status if outcome else "not_reached",
                   "mapping": outcome.mapping if outcome else None},
        "warnings": list(outcome.warnings) if outcome else [],
        "progress": {"last_verified_op": getattr(progress, "last_verified_op", None),
                     "completed_ops": list(getattr(progress, "completed_ops", None) or [])},
        "failure": failure,
        "server_writes": [engine_result.action_view(a) for a in actions if a["persistence"] == "server"],
        "action_outcome": engine_result.action_view(actions[-1] if actions else None),
        "evidence": {"run_id": getattr(progress, "run_id", None), "run_dir": str(run_dir) if run_dir else None,
                     "failure_dom": report.get("failure_dom")},
    }
