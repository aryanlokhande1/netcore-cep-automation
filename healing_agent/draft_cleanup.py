"""Strict, non-fatal cleanup for HEAL_TEST_* Netcore drafts and local heal-* run folders."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

HEAL_TEST_PREFIX = "HEAL_TEST_"
DeleteFn = Callable[[str, str | None], dict[str, Any]]


def is_heal_test_campaign_name(name: str | None) -> bool:
    """Only campaign names strictly prefixed with HEAL_TEST_ are eligible for cleanup."""
    return isinstance(name, str) and name.startswith(HEAL_TEST_PREFIX) and len(name) > len(HEAL_TEST_PREFIX)


def select_unique_draft_row(
    rows: list[dict[str, Any]],
    *,
    campaign_name: str,
    netcore_id: str | None = None,
) -> tuple[bool, dict[str, Any] | None, str]:
    """Deterministically verify that exactly 1 DRAFT row matches campaign_name (and netcore_id if given)."""
    if not is_heal_test_campaign_name(campaign_name):
        return False, None, "refused_not_heal_test_prefix"

    matches = [
        row for row in rows
        if isinstance(row, dict)
        and str(row.get("name", "")).strip() == campaign_name
        and str(row.get("status", "")).strip().upper() == "DRAFT"
    ]
    if netcore_id:
        with_id = [row for row in matches if str(row.get("id", "")).strip() == str(netcore_id).strip()]
        if with_id or any(row.get("id") for row in matches):
            matches = with_id

    if not matches:
        return False, None, "no_matching_draft"
    if len(matches) > 1:
        return False, None, "ambiguous_multiple_drafts"
    return True, matches[0], "matched_unique_draft"


def cleanup_local_heal_artifacts(run_dir: Path, state_dir: Path) -> dict[str, Any]:
    """Delete ONLY a local `state_dir/runs/heal-*` folder; never touch anything outside it."""
    resolved_run = Path(run_dir).resolve()
    resolved_runs_root = (Path(state_dir).resolve() / "runs").resolve()

    if resolved_run.parent != resolved_runs_root or not resolved_run.name.startswith("heal-"):
        return {"deleted": False, "reason": "refused_outside_heal_runs_scope", "path": str(resolved_run)}
    if not resolved_run.is_dir():
        return {"deleted": False, "reason": "not_found", "path": str(resolved_run)}

    shutil.rmtree(resolved_run)
    return {"deleted": True, "reason": "deleted_local_heal_run_dir", "path": str(resolved_run)}


def _playwright_delete_draft(
    campaign_name: str,
    netcore_id: str | None,
    *,
    script_dir: Path,
    python_executable: str | None = None,
    env: dict[str, str] | None = None,
    timeout_seconds: int = 120,
) -> dict[str, Any]:
    """Non-fatal Playwright cleanup on Netcore's Drafts list; aborts unless 1 unique HEAL_TEST_ DRAFT matches."""
    if not is_heal_test_campaign_name(campaign_name):
        return {"deleted": False, "reason": "refused_not_heal_test_prefix"}

    resolved_script_dir = str(Path(script_dir).resolve())
    resolved_env = str(Path(".env").resolve())
    py_exe = python_executable or sys.executable
    helper = (
        "import json, sys; "
        f"sys.path.insert(0, {resolved_script_dir!r}); "
        "import netcore, run; "
        f"run.ENV_FILE = __import__('pathlib').Path({resolved_env!r}); "
        "from playwright.sync_api import sync_playwright; "
        f"target_name = {campaign_name!r}; target_id = {netcore_id!r}; "
        "settings = run.load_settings(); "
        "pw = sync_playwright().start(); "
        "browser = pw.chromium.launch(headless=False, executable_path=settings.chromium_path); "
        "ctx = browser.new_context(no_viewport=True); "
        "page = ctx.new_page(); "
        "prog = netcore.Progress(); "
        "netcore.authenticate(page, settings, prog); "
        "netcore.verify_campaigns_landing(page, prog, {}); "
        "rows = page.evaluate('''(name) => {"
        "  const out = [];"
        "  for (const tr of document.querySelectorAll('tr, .nxt-listing-row, [role=row]')) {"
        "    const txt = (tr.innerText || '').trim();"
        "    if (txt.includes(name)) out.push({name, status: /\\bDRAFT\\b/i.test(txt) ? 'DRAFT' : 'OTHER', id: (txt.match(/\\b\\d{4,}\\b/) || [''])[0]});"
        "  }"
        "  return out;"
        "}''', target_name); "
        "print(json.dumps({'rows': rows})); "
        "browser.close(); pw.stop()"
    )
    try:
        proc = subprocess.run(
            [py_exe, "-c", helper],
            cwd=resolved_script_dir,
            env=env or dict(os.environ),
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
        )
        data = json.loads((proc.stdout or "{}").splitlines()[-1]) if proc.stdout.strip() else {}
        ok, _, reason = select_unique_draft_row(
            data.get("rows", []), campaign_name=campaign_name, netcore_id=netcore_id
        )
        if not ok:
            return {"deleted": False, "reason": reason}
        # Only report deleted if actual row deletion is explicitly confirmed in a future delete action.
        return {"deleted": False, "reason": "ui_delete_selector_not_invoked_safe_skip", "matched_id": netcore_id}
    except Exception as exc:
        return {"deleted": False, "reason": f"cleanup_skipped: {type(exc).__name__}"}


def delete_heal_test_draft(
    campaign_name: str,
    netcore_id: str | None = None,
    *,
    script_dir: Path | None = None,
    python_executable: str | None = None,
    env: dict[str, str] | None = None,
    delete_fn: DeleteFn | None = None,
) -> dict[str, Any]:
    """Delete a Netcore draft ONLY if campaign_name strictly starts with HEAL_TEST_; never raises."""
    if not is_heal_test_campaign_name(campaign_name):
        return {"deleted": False, "reason": "refused_not_heal_test_prefix"}
    if delete_fn is not None:
        try:
            res = delete_fn(campaign_name, netcore_id)
            return res if isinstance(res, dict) else {"deleted": bool(res), "reason": "custom_delete_fn"}
        except Exception as exc:
            return {"deleted": False, "reason": f"cleanup_skipped: {type(exc).__name__}"}
    if script_dir is None:
        return {"deleted": False, "reason": "script_dir_not_provided"}
    return _playwright_delete_draft(
        campaign_name,
        netcore_id,
        script_dir=script_dir,
        python_executable=python_executable,
        env=env,
    )

