"""Versioned, machine-readable execution result for run.py --result-file (standard library only).

One JSON document per run, written atomically (temporary file in the same directory, fsync,
rename). It holds identities, verdicts, operation names and sanitized reasons, never payload
values or credentials. Schema and intended use: docs/EXECUTION_RESULT.md.

A result file is written on every path that Python handles: success, invalid input, stage
failure, uncertain outcome, interruption (SIGINT, and SIGTERM when --result-file is given) and
unexpected internal errors. It cannot be written after SIGKILL, OOM kills or host failure: a
missing or unreadable result file means the outcome is unknown and must be reconciled.
"""
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "netcore.script.result"
SCHEMA_VERSION = 1
ROOT = Path(__file__).resolve().parent
SOURCE_FILES = ("run.py", "netcore.py", "campaign.py", "result.py", "requirements.txt")
DERIVED_FROM = "Scripts_automation@4ee7908"

STATUS_BY_CODE = {0: "verified", 1: "failed", 2: "invalid_input", 3: "uncertain", 130: "interrupted"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def engine_version(root: Path = ROOT) -> dict:
    """Content identity of the engine source: per-file SHA-256 and one digest over all of them."""
    files = {}
    for name in SOURCE_FILES:
        try:
            files[name] = sha256_bytes((root / name).read_bytes())
        except OSError:
            files[name] = None
    combined = "".join(f"{name}\0{digest}\n" for name, digest in sorted(files.items()))
    return {"name": "script", "derived_from": DERIVED_FROM,
            "source_sha256": sha256_bytes(combined.encode()), "files": files}


def check_destination(path: Path) -> str | None:
    """A reason the result file cannot be written there, checked before any browser work."""
    parent = path.parent
    if path.is_dir():
        return "--result-file must name a file, not a directory"
    if not parent.is_dir():
        return "--result-file directory does not exist"
    if not os.access(parent, os.W_OK | os.X_OK):
        return "--result-file directory is not writable"
    return None


def write_atomic(path: Path, document: dict) -> None:
    """Write the whole document or nothing: readers never see a partial file."""
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(document, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    try:  # persist the rename itself (POSIX); not available on Windows
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except OSError:
        pass


def draft_state(actions: list[dict]) -> dict:
    """What Netcore may hold, from the server-persisting actions (Next Step, Save and Preview).

    none:     no server-persisting action was dispatched; no draft was created by this run.
    saved:    at least one server-persisting action was dispatched and verified; a draft exists.
    possible: a server-persisting action was dispatched or may have been, and none was verified.
    unverified_server_writes counts dispatched-or-uncertain server writes not verified."""
    server = [a for a in actions if a["persistence"] == "server" and a["dispatch"] != "not_dispatched"]
    verified = [a for a in server if a["verified"] is True]
    state = "saved" if verified else "possible" if server else "none"
    return {"state": state, "unverified_server_writes": sum(a["verified"] is not True for a in server),
            "server_writes": [{key: a[key] for key in ("op", "action", "dispatch", "verified", "boundary_seq")}
                              for a in server]}


def action_view(action: dict | None) -> dict | None:
    if not action:
        return None
    return {key: action.get(key) for key in ("op", "stage", "action", "persistence", "dispatch", "verified",
                                             "boundary_seq", "outcome_seq", "error")}


def build(*, exit_code: int, mode: str, options: dict, channel: str | None, payload_sha256: str | None,
          started_at: str, progress=None, failure: dict | None = None, internal_error: bool = False,
          interrupted_by: str | None = None, run_dir: Path | None = None) -> dict:
    """Assemble the result document. progress is the run's netcore.Progress (None when the run
    stopped before the browser phase, e.g. invalid input)."""
    status = "internal_error" if internal_error else STATUS_BY_CODE.get(exit_code, "failed")
    if status == "verified" and mode == "validate-only":
        status = "validated"
    actions = list(getattr(progress, "actions", []) or [])
    failure = dict(failure) if failure else (getattr(progress, "failure", None) and dict(progress.failure))
    if failure is None and status not in ("verified", "validated"):
        failure = {"classification": "internal_error" if internal_error else "unknown", "reason": None}
    if failure is not None and interrupted_by:
        failure["interrupted_by"] = interrupted_by
    identity = getattr(progress, "campaign", None)
    run_dir = run_dir or getattr(progress, "run_dir", None)
    evidence = {"run_id": getattr(progress, "run_id", None), "run_dir": str(run_dir) if run_dir else None,
                "events": None, "trace": None, "last_seq": getattr(progress, "seq", None)}
    if run_dir:
        for key, name in (("events", "events.jsonl"), ("trace", "trace.zip")):
            if (Path(run_dir) / name).is_file():
                evidence[key] = name
    return {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "engine": engine_version(),
        "run": {"mode": mode, "stop_after": options.get("stop_after"), "entry": options.get("entry"),
                "started_at": started_at, "finished_at": now()},
        "status": status,
        "exit_code": exit_code,
        "channel": channel,
        "payload_sha256": payload_sha256,
        "campaign": identity.summary() if identity else {
            "id": None, "verification": "unavailable", "observed_id": None, "name_matched_at_preview": None,
            "sources": {}},
        "draft": draft_state(actions),
        "progress": {
            "last_verified_stage": getattr(progress, "last_verified_stage", None),
            "last_verified_op": getattr(progress, "last_verified_op", None),
            "last_verified_step": getattr(progress, "last_verified", None) if progress else None,
            "completed_ops": len(getattr(progress, "completed_ops", []) or []),
        },
        "browser_attempts": [dict(a) for a in getattr(progress, "browser_attempts", None) or []],
        "failure": failure,
        "action_outcome": action_view(actions[-1] if actions else None),
        "preview": getattr(progress, "preview", None),
        "evidence": evidence,
    }
