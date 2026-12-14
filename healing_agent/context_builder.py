"""Stage-scoped, sanitized context extractor from script, SKILL.md, strategy.md, and Doer traces."""
import ast
import json
import re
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


def build_healing_context(
    *,
    script_path: Path,
    ledger_failure: dict[str, Any],
    skill_md_path: Path | None = None,
    strategy_md_path: Path | None = None,
    doer_evidence_path: Path | None = None,
    doer_trace_path: Path | None = None,
    rejected_lessons: list[str] | None = None,
) -> dict[str, Any]:
    """Build a compact, stage-scoped healing packet for Healer LLM."""
    failure = ledger_failure.get("failure") or {}
    stage = str(failure.get("stage") or "setup")
    op = failure.get("op")
    channel = str(ledger_failure.get("channel") or "")
    fn_name, fn_source = extract_function_source(script_path, stage, op, channel=channel)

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

