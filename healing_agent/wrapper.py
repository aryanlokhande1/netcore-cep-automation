"""3-stage external wrapper: Stage 1 (Playwright) -> Stage 2 (Deep Agent) -> Stage 3 (Healing Agent)."""
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from healing_agent.draft_cleanup import DeleteFn
from healing_agent.draft_ledger import DraftLedger
from healing_agent.healer import ModelFn
from healing_agent.runner import _subprocess_env, heal_and_verify, run_playwright_subprocess
from healing_agent.schema import compute_progress_score

AgentExecutorFn = Callable[[str, Path, Path], dict[str, Any]]
ScriptExecutorFn = Callable[[Path, Path, Path], dict[str, Any]]

_UNSAFE_STATUSES = frozenset({"invalid_input", "interrupted"})
_UNSAFE_CLASSIFICATIONS = frozenset({"invalid_input", "conflict", "name_in_use"})
_SIGN_IN_OPS = frozenset({"login.form", "login.submit"})
_UNSAFE_ERRORS = frozenset({"AuthenticationNotVerified", "CreateBlocked", "InputError"})


def is_safe_fallback_eligibility(result: dict[str, Any]) -> tuple[bool, str]:
    """Allow Stage 2/Stage 3 only when Stage 1 failed safely before saving anything in Netcore."""
    status = str(result.get("status") or "")
    if status == "verified":
        return False, "already_verified"
    if status in _UNSAFE_STATUSES:
        return False, status

    draft_state = str((result.get("draft") or {}).get("state") or "none")
    if draft_state != "none":
        return False, "reconciliation_required"

    failure = result.get("failure") or {}
    if failure.get("classification") in _UNSAFE_CLASSIFICATIONS:
        return False, str(failure.get("classification"))
    if failure.get("op") in _SIGN_IN_OPS or failure.get("error_type") in _UNSAFE_ERRORS:
        return False, "sign_in_or_input_blocked"
    return True, "script_failed_before_saving"


def run_agent_subprocess(
    channel: str,
    payload_path: Path,
    result_path: Path,
    *,
    agent_dir: Path | None = None,
    python_executable: str | None = None,
    timeout_seconds: int = 600,
) -> dict[str, Any]:
    """Run Stage 2 (engines/agent/modules/campaign_job.py) as an isolated subprocess."""
    resolved_payload = Path(payload_path).resolve()
    resolved_result = Path(result_path).resolve()
    resolved_result.parent.mkdir(parents=True, exist_ok=True)
    resolved_agent_dir = (agent_dir or Path("engines/agent")).resolve()
    py_exe = python_executable or sys.executable

    sha = hashlib.sha256(resolved_payload.read_bytes()).hexdigest()
    expires_at = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(timespec="seconds")
    env = _subprocess_env()
    env.setdefault("NETCORE_LIVE_LOGIN_ENABLED", "true")
    env.setdefault("HEADLESS", "false")

    cmd_args = [
        "--operation", f"campaign_{channel}",
        "--payload", str(resolved_payload),
        "--approve-payload-sha256", sha,
        "--launch-expires-at", expires_at,
        "--result-file", str(resolved_result),
        "--authorized-fallback",
    ]
    if sys.platform == "win32":
        bootstrap = (
            "import asyncio, sys; "
            "from modules import campaign_job; "
            "args = campaign_job.parse(sys.argv[1:]); "
            "raise SystemExit(asyncio.run(campaign_job.campaign(args, args.approve_payload_sha256)))"
        )
        cmd = [py_exe, "-c", bootstrap, *cmd_args]
    else:
        cmd = [py_exe, "-m", "modules.campaign_job", *cmd_args]

    subprocess.run(cmd, cwd=str(resolved_agent_dir), env=env, timeout=timeout_seconds, check=False)
    if resolved_result.is_file():
        return json.loads(resolved_result.read_text(encoding="utf-8"))
    return {"status": "failed", "draft": {"state": "none"}, "failure": {"reason": "No agent-result.json written"}}


def run_with_healing(
    *,
    job_id: str,
    channel: str,
    payload_path: Path,
    initial_script_path: Path,
    state_dir: Path,
    script_dir: Path = Path("engines/script"),
    agent_dir: Path = Path("engines/agent"),
    script_python: str | None = None,
    agent_python: str | None = None,
    skill_md_path: Path | None = None,
    strategy_md_path: Path | None = None,
    promote_main: bool = False,
    cleanup_local_runs: bool = False,
    max_heals: int = 3,
    script_executor_fn: ScriptExecutorFn | None = None,
    agent_executor_fn: AgentExecutorFn | None = None,
    model_fn: ModelFn | None = None,
    delete_fn: DeleteFn | None = None,
) -> dict[str, Any]:
    """Run Stage 1 (Playwright) -> Stage 2 (Deep Agent) -> Stage 3 (Healing Agent)."""
    state_dir = Path(state_dir)
    payload_path = Path(payload_path)
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    campaign_name = str(payload.get("campaign_name") or payload.get("name") or "unknown_campaign")
    ledger = DraftLedger(state_dir / "draft-ledger.jsonl")

    target_script = Path(initial_script_path)
    if not promote_main:
        promoted = state_dir / "versions" / channel / "promoted_campaign.py"
        if promoted.is_file():
            target_script = promoted
        else:
            promoted.parent.mkdir(parents=True, exist_ok=True)
            promoted.write_text(target_script.read_text(encoding="utf-8"), encoding="utf-8")
            target_script = promoted

    script_runner = script_executor_fn or (
        lambda s, p, r: run_playwright_subprocess(
            s, p, r, script_dir=script_dir, python_executable=script_python
        )
    )
    agent_runner = agent_executor_fn or (
        lambda ch, p, r: run_agent_subprocess(
            ch, p, r, agent_dir=agent_dir, python_executable=agent_python
        )
    )

    # --- Stage 1: Playwright script ---
    s1_run_id = f"script-{uuid4().hex[:10]}"
    s1_result_path = state_dir / "runs" / s1_run_id / "result.json"
    s1_result = script_runner(target_script, payload_path, s1_result_path)
    s1_score = compute_progress_score(s1_result)
    s1_run_dir_raw = (s1_result.get("evidence") or {}).get("run_dir")
    s1_run_dir = Path(s1_run_dir_raw) if s1_run_dir_raw else None

    ledger.record_from_result(
        job_id=job_id,
        run_id=s1_run_id,
        runner="script",
        channel=channel,
        campaign_name=campaign_name,
        result=s1_result,
        script_version="v1",
        is_best_version=(s1_score == 100),
        artifacts={"result_file": str(s1_result_path), "run_dir": str(s1_run_dir) if s1_run_dir else None},
    )

    if s1_result.get("status") == "verified":
        return {"status": "SCRIPT_SUCCEEDED", "stage": 1, "script_result": s1_result}

    allowed, reason = is_safe_fallback_eligibility(s1_result)
    if not allowed:
        return {"status": "FALLBACK_BLOCKED", "stage": 1, "reason": reason, "script_result": s1_result}

    # --- Stage 2: Deep Agent Doer + Teacher ---
    s2_run_id = f"agent-{uuid4().hex[:10]}"
    s2_result_path = state_dir / "runs" / s2_run_id / "agent-result.json"
    s2_result = agent_runner(channel, payload_path, s2_result_path)
    ledger.record_from_result(
        job_id=job_id,
        run_id=s2_run_id,
        runner="agent",
        channel=channel,
        campaign_name=campaign_name,
        result=s2_result,
        script_version="agent",
        artifacts={"result_file": str(s2_result_path)},
    )

    agent_ev_dir_raw = (s2_result.get("evidence") or {}).get("run_dir")
    agent_ev_dir = Path(agent_ev_dir_raw) if agent_ev_dir_raw else None
    doer_trace = (agent_ev_dir / "agent-trace.json") if agent_ev_dir else None
    doer_evidence = (agent_ev_dir / f"{channel}-attempt-evidence.json") if agent_ev_dir else None
    if doer_evidence and not doer_evidence.is_file() and agent_ev_dir:
        fallback_ev = agent_ev_dir / "rcs-attempt-evidence.json"
        if fallback_ev.is_file():
            doer_evidence = fallback_ev

    # --- Stage 3: Healing Agent ---
    resolved_skill = skill_md_path or (agent_dir / "skills" / channel / "SKILL.md")
    heal_outcome = heal_and_verify(
        job_id=job_id,
        channel=channel,
        payload_path=payload_path,
        active_script_path=target_script,
        state_dir=state_dir,
        ledger=ledger,
        skill_md_path=resolved_skill,
        strategy_md_path=strategy_md_path,
        doer_evidence_path=doer_evidence,
        doer_trace_path=doer_trace,
        failure_run_dir=s1_run_dir,
        model_fn=model_fn,
        executor_fn=script_runner,
        delete_fn=delete_fn,
        script_dir=script_dir,
        python_executable=script_python,
        cleanup_local_runs=cleanup_local_runs,
        max_heals=max_heals,
    )
    return {
        "status": heal_outcome.get("status"),
        "stage": 3,
        "script_run_id": s1_run_id,
        "agent_run_id": s2_run_id,
        "agent_status": s2_result.get("status"),
        "heal": heal_outcome,
    }
