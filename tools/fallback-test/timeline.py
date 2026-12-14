"""Read-only timeline of one fallback job's agent run, for diagnosis. Prints allowlisted facts only: event kinds,
roles, stages, statuses, predicate names, codes and URL paths with every digit masked. Never a field value.

Piped into a one-off container of the test worker:
    ... run --rm --no-deps -T --entrypoint /opt/venv/service/bin/python worker - JOB_ID < timeline.py
"""
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

KEYS = ("timestamp", "kind", "type", "component", "code", "url_category", "returned_new_reference", "role", "phase", "stage", "status", "state", "action", "code", "reason", "owner",
        "failed_predicates", "previous_failed_predicates", "sdk_cdp_url_differences", "generation",
        "document_generation", "attempt", "operation", "destination", "error_class", "delay_seconds", "category",
        "classification", "landing", "route", "verification", "login_verification", "id", "elapsed_ms", "scope",
        "resource", "policy", "command", "completion", "blocked_host", "session", "frame", "request", "redirect",
        "read_differences", "observed_requests", "dispatch_status", "samples", "kind_of_target", "primary_observable", "attached", "duration_ms",
        "rcvd_close_code", "sent_close_code", "error_type",
        "tool", "field", "capability", "mode", "gesture", "unverified_fields", "not_displayed",
        "campaign_identity_verified", "fields_verified", "page_ready")
URL_KEYS = ("url", "frame_url", "location", "address")
NAME = re.compile(r"^[A-Za-z0-9_.:+\- ]{0,80}$")


def path_only(url):
    if not isinstance(url, str):
        return None
    if url.startswith("about:"):
        return url
    parts = urlsplit(url)
    return re.sub(r"\d", "#", parts.path) + ("?<query>" if parts.query else "") + ("#<fragment>" if parts.fragment else "")


def safe(value):
    """Short names and lists of short names only; anything else is shown as its type."""
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    if isinstance(value, str):
        return value if NAME.match(value) else f"<text {len(value)}>"
    if isinstance(value, list):
        return [safe(v) for v in value[:20]]
    return f"<{type(value).__name__}>"


def tree(value, depth=0):
    """Nested diagnostics: dict keys and leaves pass through safe(); depth and width are bounded."""
    if isinstance(value, dict) and depth < 4:
        return {str(k): tree(v, depth + 1) for k, v in list(value.items())[:40] if NAME.match(str(k))}
    if isinstance(value, list) and depth < 4:
        return [tree(v, depth + 1) for v in value[:10]]
    return safe(value)


def rows(path):
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    lines = text.splitlines() if path.suffix == ".jsonl" else [text]
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        for event in (item if isinstance(item, list) else [item]):
            if isinstance(event, dict):
                inner = [event[k] for k in ("agent_execution", "diagnostic") if isinstance(event.get(k), dict)]
                for found in inner or [event]:
                    yield {"timestamp": event.get("timestamp"), "kind": event.get("type"), **found}


def main(job_id):
    data = Path(os.environ.get("NETCORE_SERVICE_DATA", "/var/lib/netcore-service")) / "jobs" / job_id
    outputs = Path(os.environ.get("NETCORE_TEST_OUTPUTS", "/opt/netcore/agent/outputs"))
    try:
        agent = json.loads((data / "agent-result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        agent = {}
    print("== agent result")
    for key in ("status", "category", "published"):
        print(f"{key}: {safe(agent.get(key))}")
    for key, value in (agent.get("failure") or {}).items():
        print(f"failure.{key}: {safe(value)}")
    run_dir = ((agent.get("evidence") or {}).get("run_dir")) or ""
    folder = outputs / "human-assisted" / Path(run_dir).name if run_dir else None
    if not folder or not folder.is_dir():
        print("run folder not found; searched:", folder)
        return 1
    print("== files:", ", ".join(sorted(p.name for p in folder.iterdir())))
    seen = set()
    events = []
    for path in sorted(folder.rglob("*.json*")):
        for event in rows(path):
            ident = event.get("id") or json.dumps(event, sort_keys=True, default=str)[:300]
            if ident in seen or not isinstance(event, dict):
                continue
            seen.add(ident)
            line = {k: safe(event[k]) for k in KEYS if k in event}
            line.update({k: path_only(event[k]) for k in URL_KEYS if k in event})
            arguments = event.get("arguments")
            if isinstance(arguments, dict) and isinstance(arguments.get("field"), str) and NAME.match(arguments["field"]):
                line["argument_field"] = arguments["field"]      # a payload field's name, never its value
            diagnostics = event.get("preview_diagnostics") or (event.get("facts") or {}).get("preview_diagnostics") \
                if isinstance(event.get("facts", {}), dict) else event.get("preview_diagnostics")
            if isinstance(diagnostics, dict):
                line["preview_diagnostics"] = tree(diagnostics)          # counts, reasons and names; no values
            fields = event.get("fields")
            if isinstance(fields, dict) and fields and all(isinstance(v, bool) for v in fields.values()):
                line["readback"] = {k: v for k, v in fields.items() if NAME.match(str(k))}   # name: verified
            if len(line) > 1:
                events.append((str(event.get("timestamp", "")), path.name, line))
    print(f"== {len(events)} events, in time order")
    for stamp, name, line in sorted(events, key=lambda e: e[0]):
        print(name, json.dumps(line, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
