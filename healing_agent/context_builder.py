"""Stage-scoped, sanitized context extractor from script, SKILL.md, strategy.md, and Doer traces."""
import ast
import html
import json
import re
import zipfile
from pathlib import Path
from typing import Any

SENSITIVE_KEYS = re.compile(r"(password|secret|token|api_key|cookie|authorization)", re.I)


def extract_function_source(
    script_path: Path, stage: str, op: str | None = None, *, channel: str | None = None
) -> tuple[str, str]:
    """Return (function_name, source_text) for the failing stage/op function in script_path."""
    source = Path(script_path).read_text(encoding="utf-8")
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    candidates = [
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    if not candidates:
        raise ValueError(f"No top-level functions found in {script_path}")

    tokens = [t for t in re.split(r"[._\W]+", f"{channel or ''} {stage} {op or ''}".lower()) if t]
    best = None
    best_hits = -1
    for node in candidates:
        name_lower = node.name.lower()
        hits = sum(1 for tok in tokens if tok in name_lower)
        if stage and stage.lower() in name_lower:
            hits += 3
        if channel and channel.lower() in name_lower:
            hits += 4
        if hits > best_hits:
            best_hits = hits
            best = node

    target = best or candidates[0]
    fn_source = "".join(lines[target.lineno - 1 : target.end_lineno])
    return target.name, fn_source


def extract_markdown_stage(md_path: Path | None, stage: str, max_chars: int = 3000) -> str:
    """Extract only the heading section matching `stage` from a SKILL.md or strategy.md file."""
    if not md_path or not Path(md_path).is_file():
        return ""
    text = Path(md_path).read_text(encoding="utf-8")
    sections = re.split(r"(?m)^(#{1,4}\s+.*)$", text)
    if len(sections) <= 1:
        return text[:max_chars]

    matched: list[str] = []
    stage_re = re.compile(rf"\b{re.escape(stage)}\b", re.I)
    for idx in range(1, len(sections), 2):
        heading = sections[idx]
        body = sections[idx + 1] if idx + 1 < len(sections) else ""
        if stage_re.search(heading):
            matched.append(f"{heading}\n{body}".strip())
    if matched:
        return "\n\n".join(matched)[:max_chars]
    return text[:max_chars]


def _sanitize(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: ("<REDACTED>" if SENSITIVE_KEYS.search(str(k)) else _sanitize(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_sanitize(item) for item in obj[:25]]
    return obj


def extract_doer_stage_trace(
    evidence_path: Path | None,
    trace_path: Path | None,
    stage: str,
    max_events: int = 20,
) -> dict[str, Any]:
    """Slice only the matching stage's readbacks and tool events from Doer evidence/trace."""
    stage_lower = stage.lower()
    summary: dict[str, Any] = {"stage": stage_lower, "readbacks": [], "events": []}

    if evidence_path and Path(evidence_path).is_file():
        ev = json.loads(Path(evidence_path).read_text(encoding="utf-8"))
        for key in ("readbacks", "stage_readbacks", "execution", "observations"):
            rows = ev.get(key)
            if isinstance(rows, list):
                filtered = [
                    _sanitize(r) for r in rows
                    if isinstance(r, dict) and stage_lower in json.dumps(r).lower()
                ]
                summary["readbacks"].extend(filtered[-max_events:])

    if trace_path and Path(trace_path).is_file():
        tr = json.loads(Path(trace_path).read_text(encoding="utf-8"))
        events = tr.get("events") if isinstance(tr, dict) else None
        if isinstance(events, list):
            kept = [
                _sanitize(e) for e in events
                if isinstance(e, dict)
                and str(e.get("stage", "")).lower() == stage_lower
                and e.get("kind") != "browser_diagnostic"
            ]
            summary["events"] = kept[-max_events:]

    return summary


_SKIP_DOM_TAGS = frozenset({"script", "style", "svg", "path", "noscript", "meta", "link"})
_KEEP_DOM_ATTRS = frozenset({
    "id", "class", "name", "role", "type", "formcontrolname", "aria-label",
    "aria-expanded", "aria-checked", "aria-disabled", "placeholder", "disabled",
    "readonly", "for", "data-testid",
})
_KEEP_DOM_TAGS = frozenset({
    "form", "input", "button", "select", "option", "textarea", "label",
    "dialog", "mat-select", "mat-option", "mat-checkbox", "mat-slide-toggle",
    "mat-expansion-panel-header", "a",
})


def _render_playwright_snapshot_node(node: Any, out: list[str], budget: list[int], depth: int = 0) -> None:
    """Render a Playwright frame-snapshot node into compact, sanitized Inspect HTML."""
    if budget[0] <= 0 or depth > 18:
        return
    if isinstance(node, str):
        text = " ".join(node.split())
        if text:
            snippet = html.escape(text[:80])
            out.append(snippet)
            budget[0] -= len(snippet)
        return
    if not isinstance(node, list) or not node:
        return

    tag = str(node[0]).lower() if isinstance(node[0], str) else ""
    if not tag or tag in _SKIP_DOM_TAGS:
        return
    attrs = node[1] if len(node) > 1 and isinstance(node[1], dict) else {}
    children = node[2:] if len(node) > 2 else (node[1:] if len(node) > 1 and not isinstance(node[1], dict) else [])

    kept_attrs: list[str] = []
    is_pw_secret = str(attrs.get("type", "")).lower() == "password"
    for key, val in attrs.items():
        k_lower = str(key).lower()
        if k_lower not in _KEEP_DOM_ATTRS or val is None or val is False:
            continue
        if is_pw_secret and k_lower == "value":
            continue
        val_str = "" if val is True else str(val)[:80]
        kept_attrs.append(f'{k_lower}="{html.escape(val_str, quote=True)}"' if val_str else k_lower)

    is_interesting = (
        tag in _KEEP_DOM_TAGS
        or tag.startswith(("nxt-", "mat-"))
        or bool(kept_attrs)
    )
    if is_interesting:
        attr_text = (" " + " ".join(kept_attrs)) if kept_attrs else ""
        open_tag = f"<{tag}{attr_text}>"
        out.append(open_tag)
        budget[0] -= len(open_tag)

    for child in children:
        if budget[0] <= 0:
            break
        _render_playwright_snapshot_node(child, out, budget, depth + 1)

    if is_interesting and budget[0] > 0:
        close_tag = f"</{tag}>"
        out.append(close_tag)
        budget[0] -= len(close_tag)


def extract_playwright_failure_dom(run_dir: Path | None, max_chars: int = 4000) -> str:
    """Extract a compact, sanitized Inspect-style HTML snapshot from Playwright's trace.zip."""
    if not run_dir:
        return ""
    trace_zip = Path(run_dir) / "trace.zip"
    if not trace_zip.is_file():
        return ""
    try:
        with zipfile.ZipFile(trace_zip) as zf:
            if "trace.trace" not in zf.namelist():
                return ""
            lines = zf.read("trace.trace").decode("utf-8", errors="ignore").splitlines()
    except (OSError, zipfile.BadZipFile):
        return ""

    last_snapshot: dict[str, Any] | None = None
    for raw in lines:
        if "frame-snapshot" not in raw:
            continue
        try:
            event = json.loads(raw)
        except ValueError:
            continue
        if event.get("type") == "frame-snapshot" and isinstance(event.get("snapshot"), dict):
            last_snapshot = event["snapshot"]

    if not last_snapshot or not last_snapshot.get("html"):
        return ""

    out: list[str] = []
    _render_playwright_snapshot_node(last_snapshot["html"], out, [max_chars])
    return "\n".join(out)[:max_chars]


def _resolve_failure_run_dir(ledger_failure: dict[str, Any], failure_run_dir: Path | None) -> Path | None:
    if failure_run_dir:
        return Path(failure_run_dir)
    artifacts = ledger_failure.get("artifacts") or {}
    if artifacts.get("run_dir"):
        return Path(artifacts["run_dir"])
    result_file = artifacts.get("result_file")
    if result_file and Path(result_file).is_file():
        try:
            doc = json.loads(Path(result_file).read_text(encoding="utf-8"))
            run_dir = (doc.get("evidence") or {}).get("run_dir")
            if run_dir:
                return Path(run_dir)
        except (OSError, ValueError):
            return None
    return None


def build_healing_context(
    *,
    script_path: Path,
    ledger_failure: dict[str, Any],
    skill_md_path: Path | None = None,
    strategy_md_path: Path | None = None,
    doer_evidence_path: Path | None = None,
    doer_trace_path: Path | None = None,
    failure_run_dir: Path | None = None,
    rejected_lessons: list[str] | None = None,
) -> dict[str, Any]:
    """Build a compact, stage-scoped healing packet for Healer LLM."""
    failure = ledger_failure.get("failure") or {}
    stage = str(failure.get("stage") or "setup")
    op = failure.get("op")
    channel = str(ledger_failure.get("channel") or "")
    fn_name, fn_source = extract_function_source(script_path, stage, op, channel=channel)
    resolved_run_dir = _resolve_failure_run_dir(ledger_failure, failure_run_dir)

    return {
        "channel": ledger_failure.get("channel"),
        "stage": stage,
        "op": op,
        "failure": {
            "classification": failure.get("classification"),
            "error_type": failure.get("error_type"),
            "reason": failure.get("reason"),
            "step": failure.get("step"),
        },
        "target_function": fn_name,
        "failing_code": fn_source,
        "failure_dom_html": extract_playwright_failure_dom(resolved_run_dir),
        "skill_guidance": extract_markdown_stage(skill_md_path, stage),
        "strategy_guidance": extract_markdown_stage(strategy_md_path, stage),
        "doer_trace_slice": extract_doer_stage_trace(doer_evidence_path, doer_trace_path, stage),
        "rejected_lessons": list(rejected_lessons or []),
        "hard_rules": [
            "Never click Save & Publish, Publish, Activate, or Send.",
            "Stop at verified Preview (draft saved).",
            "Do not modify payload values, .env, or credentials.",
            "Include independent readback verification in the patched function.",
        ],
    }

