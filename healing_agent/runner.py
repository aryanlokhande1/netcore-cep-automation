"""End-to-end healing orchestrator: heal best_version, verify in real Chromium, then promote or truncate."""
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from healing_agent.context_builder import build_healing_context
from healing_agent.draft_cleanup import (
    DeleteFn,
    cleanup_local_heal_artifacts,
    delete_heal_test_draft,
    is_heal_test_campaign_name,
)
from healing_agent.draft_ledger import DraftLedger
from healing_agent.healer import ModelFn, apply_function_patch, generate_patch
from healing_agent.schema import compute_progress_score
from healing_agent.validator import PatchValidationError, validate_patch
from healing_agent.version_manager import VersionManager

ExecutorFn = Callable[[Path, Path, Path], dict[str, Any]]


def _dotenv_values(env_path: Path) -> dict[str, str]:
    """Read key=value pairs from a .env file using stdlib only (never logs or prints values)."""
    if not env_path.is_file():
        return {}
    values: dict[str, str] = {}
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            values[key] = val
    return values


def _subprocess_env(dotenv_path: Path | None = None) -> dict[str, str]:
    env = dict(os.environ)
    for key, val in _dotenv_values(dotenv_path or Path(".env")).items():
        env.setdefault(key, val)
    if not env.get("NETCORE_CHROMIUM_PATH") and env.get("CHROMIUM_EXECUTABLE_PATH"):
        env["NETCORE_CHROMIUM_PATH"] = env["CHROMIUM_EXECUTABLE_PATH"]
    return env


def run_playwright_subprocess(
    script_path: Path,
    payload_path: Path,
    result_path: Path,
    *,
    script_dir: Path | None = None,
    python_executable: str | None = None,
    timeout_seconds: int = 300,
) -> dict[str, Any]:
    """Execute a candidate Playwright script with the ORIGINAL payload_path in a real Chromium subprocess.

    Reads `run.py`, `netcore.py`, `result.py`, and `.env` directly from `script_dir` (e.g. `engines/script`)
    without copying them, pre-loading only the candidate `campaign.py` (`script_path`).
    """
    result_path.parent.mkdir(parents=True, exist_ok=True)
    py_exe = python_executable or sys.executable
    resolved_payload = str(Path(payload_path).resolve())
    resolved_result = str(result_path.resolve())

    if script_dir is not None and script_dir.is_dir():
        resolved_dir = str(script_dir.resolve())
        resolved_cand = str(Path(script_path).resolve())
        resolved_env = str(Path(".env").resolve())
        is_campaign_cand = Path(script_path).name != "run.py"
        preload = (
            f"spec = importlib.util.spec_from_file_location('campaign', {resolved_cand!r}); "
            "mod = importlib.util.module_from_spec(spec); "
            "sys.modules['campaign'] = mod; "
            "spec.loader.exec_module(mod); "
        ) if is_campaign_cand else ""
        bootstrap = (
            "import importlib.util, pathlib, sys; "
            f"sys.path.insert(0, {resolved_dir!r}); "
            f"{preload}"
            "import run; "
            f"run.ENV_FILE = pathlib.Path({resolved_env!r}); "
            "raise SystemExit(run.main())"
        )
        cmd = [
            py_exe,
            "-c",
            bootstrap,
            "--payload",
            resolved_payload,
            "--result-file",
            resolved_result,
            "--stop-after",
            "preview",
        ]
        cwd = resolved_dir
    else:
        resolved_script = Path(script_path).resolve()
        cmd = [
            py_exe,
            str(resolved_script),
            "--payload",
            resolved_payload,
            "--result-file",
            resolved_result,
            "--stop-after",
            "preview",
        ]
        cwd = str(resolved_script.parent)

    env = _subprocess_env()
    env.setdefault("PYTHONUNBUFFERED", "1")
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    output_lines: list[str] = []
    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            print(line, end="", flush=True)
            output_lines.append(line)
        proc.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        return {
            "status": "failed",
            "exit_code": 124,
            "draft": {"state": "possible"},
            "progress": {"last_verified_stage": None, "completed_ops": 0},
            "failure": {
                "classification": "timeout",
                "stage": "entry",
                "reason": f"Playwright subprocess timed out after {timeout_seconds}s",
            },
        }
    if result_path.is_file():
        return json.loads(result_path.read_text(encoding="utf-8"))
    tail = "".join(output_lines[-20:])
    return {
        "status": "failed",
        "exit_code": proc.returncode,
        "draft": {"state": "none"},
        "progress": {"last_verified_stage": None, "completed_ops": 0},
        "failure": {
            "classification": "internal_error",
            "stage": "entry",
            "reason": (tail or "No result.json written")[:500],
        },
    }


def heal_and_verify(
    *,
    job_id: str,
    channel: str,
    payload_path: Path,
    active_script_path: Path,
    state_dir: Path,
    ledger: DraftLedger,
    skill_md_path: Path | None = None,
    strategy_md_path: Path | None = None,
    doer_evidence_path: Path | None = None,
    doer_trace_path: Path | None = None,
    failure_run_dir: Path | None = None,
    model_fn: ModelFn | None = None,
    executor_fn: ExecutorFn | None = None,
    delete_fn: DeleteFn | None = None,
    script_dir: Path | None = None,
    python_executable: str | None = None,
    cleanup_local_runs: bool = False,
    max_heals: int = 3,
) -> dict[str, Any]:
    """Run bounded self-healing against the original payload; promote active_script_path ONLY at 100% verified."""
    # Ensure OPENAI_API_KEY / OPENAI_MODEL from root .env are available to healer if not already exported.
    for key, val in _dotenv_values(Path(".env")).items():
        os.environ.setdefault(key, val)

    payload = json.loads(Path(payload_path).read_text(encoding="utf-8"))
    campaign_name = str(payload.get("campaign_name") or payload.get("name") or "unknown_campaign")

    latest_fail = ledger.latest_failure(channel=channel)
    if latest_fail is None:
        raise RuntimeError(f"No failed ledger entry found for channel '{channel}'")

    initial_score = int((latest_fail.get("version") or {}).get("progress_score", 0))
    initial_reason = (latest_fail.get("failure") or {}).get("reason")

    vm = VersionManager(state_dir / "versions" / channel, active_script_path)
    vm.initialize_baseline(score=initial_score, failure_reason=initial_reason)

    runner_fn = executor_fn or run_playwright_subprocess
    attempts: list[dict[str, Any]] = []

    for attempt_idx in range(1, max_heals + 1):
        best_ver, best_score, best_path = vm.best_version_info()
        print(f"[HEALER] Attempt {attempt_idx}/{max_heals}: base={best_ver} (score={best_score}%)", flush=True)
        # Use the most recent failure matching best_ver if available, else latest failure.
        ledger_context = latest_fail
        context = build_healing_context(
            script_path=best_path,
            ledger_failure=ledger_context,
            skill_md_path=skill_md_path,
            strategy_md_path=strategy_md_path,
            doer_evidence_path=doer_evidence_path,
            doer_trace_path=doer_trace_path,
            failure_run_dir=failure_run_dir,
            rejected_lessons=vm.rejected_lessons(),
        )
        print(f"[HEALER] Extracted target_function={context['target_function']} (stage={context['stage']})", flush=True)

        patch = generate_patch(context, model_fn=model_fn)
        try:
            validate_patch(patch, expected_function=context["target_function"])
            print(f"[VALIDATOR] Patch approved for {patch.target_function}: {patch.root_cause}", flush=True)
        except PatchValidationError as exc:
            print(f"[VALIDATOR] Rejected patch: {exc}", flush=True)
            lesson = f"heal_attempt_{attempt_idx} rejected by validator: {exc}"
            attempts.append({"attempt": attempt_idx, "status": "VALIDATOR_REJECTED", "reason": str(exc)})
            state = vm._load_state()
            state["rejected_lessons"].append(lesson)
            vm._save_state(state)
            continue

        patched_source = apply_function_patch(best_path.read_text(encoding="utf-8"), patch)
        cand_ver, cand_path = vm.create_candidate(patched_source, parent_version=best_ver)
        print(f"[VERIFY] Launching Chromium for candidate {cand_ver} (from {best_ver})...", flush=True)

        run_id = f"heal-{uuid4().hex[:12]}"
        result_path = state_dir / "runs" / run_id / "result.json"
        # Pass the ORIGINAL payload_path unchanged.
        result = runner_fn(cand_path, Path(payload_path), result_path)
        score = compute_progress_score(result)
        fail_reason = (result.get("failure") or {}).get("reason")

        decision = vm.evaluate_candidate(cand_ver, cand_path, score, failure_summary=fail_reason)
        print(f"[VERSION] {cand_ver} score={score}% -> {decision['decision']}", flush=True)
        ledger.record_from_result(
            job_id=job_id,
            run_id=run_id,
            runner="heal_verify",
            channel=channel,
            campaign_name=campaign_name,
            result=result,
            script_version=cand_ver,
            parent_version=best_ver,
            is_best_version=decision["decision"] in {"PROMOTED", "ADVANCED_BEST"},
            truncated=decision["truncated"],
            rejected_lesson=decision.get("lesson"),
            artifacts={"result_file": str(result_path)},
        )
        attempts.append({"attempt": attempt_idx, "run_id": run_id, **decision})

        if decision["decision"] == "PROMOTED":
            cleanup_info: dict[str, Any] | None = None
            if is_heal_test_campaign_name(campaign_name):
                netcore_id = (result.get("campaign") or {}).get("id") or (result.get("campaign") or {}).get("observed_id")
                cleanup_info = delete_heal_test_draft(
                    campaign_name,
                    netcore_id=str(netcore_id) if netcore_id else None,
                    script_dir=script_dir,
                    python_executable=python_executable,
                    env=_subprocess_env(),
                    delete_fn=delete_fn,
                )
            if cleanup_local_runs:
                cleanup_local_heal_artifacts(result_path.parent, state_dir)
            return {
                "status": "HEALED_AND_PROMOTED",
                "promoted_version": cand_ver,
                "draft_cleanup": cleanup_info,
                "attempts": attempts,
            }

        # Update latest_fail if this candidate advanced best_score so the next heal targets the new failure.
        if decision["decision"] == "ADVANCED_BEST":
            latest_fail = ledger.latest_failure(channel=channel) or latest_fail

    final_ver, final_score, _ = vm.best_version_info()
    return {
        "status": "HEALING_EXHAUSTED",
        "best_version": final_ver,
        "best_score": final_score,
        "attempts": attempts,
    }

