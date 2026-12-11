"""Isolated stand-ins for the engines. Nothing here can reach Netcore."""
import copy
import json
import sys
import tempfile
import textwrap
from pathlib import Path

from service.config import Config

# One fake program for both engines. The payload's name selects what it does.
FAKE = textwrap.dedent('''
    import argparse, hashlib, json, os, signal, sys, time
    from pathlib import Path
    KIND = "@KIND@"
    p = argparse.ArgumentParser()
    p.add_argument("--payload", type=Path); p.add_argument("--result-file", type=Path)
    p.add_argument("--validate-only", action="store_true"); p.add_argument("--stop-after")
    p.add_argument("--confirm-create", action="store_true"); p.add_argument("--run-root")
    a = p.parse_args()
    raw = a.payload.read_bytes(); data = json.loads(raw)
    name = data.get("campaign_name") or data.get("list_name") or ""
    if not a.validate_only:
        with open(Path(os.environ["HOME"]) / "engine-runs.log", "a") as f: f.write(name + " " + " ".join(sys.argv[1:]) + "\\n")
    if name == "invalid":
        print("Failed step: validate inputs. Last verified step: none.\\ntags: must be a JSON array", file=sys.stderr)
        sys.exit(2)
    camp = KIND == "script"
    doc = {"schema": f"netcore.{KIND}.result", "schema_version": 1, "status": "verified", "exit_code": 0,
           "payload_sha256": hashlib.sha256(raw).hexdigest(), "failure": None, "action_outcome": None,
           "evidence": {"run_id": "r1", "run_dir": "/opt/netcore/private/r1"}}
    if camp:
        doc.update(channel=data["channel"], run={"mode": "configure", "stop_after": "preview"},
                   campaign={"id": None, "verification": "observed", "observed_id": "123", "name_matched_at_preview": True},
                   draft={"state": "saved"}, progress={"last_verified_stage": "preview"})
    else:
        doc.update(run={"mode": a.stop_after}, list={"state": "created", "id": "77", "id_status": "verified", "name": name},
                   upload={"state": "submitted", "request_id": "88", "request_id_status": "found"}, warnings=[],
                   input={"source": {"bucket": "private-bucket"}, "csv": {"rows": 4}})
    if a.validate_only: doc["status"] = "validated"
    def finish(code=0, **kw):
        doc.update(exit_code=code, **kw)
        if a.result_file: a.result_file.write_text(json.dumps(doc))
        sys.exit(code)
    fail = {"classification": "before_dispatch", "reason": "no option in /opt/netcore/x for jane@corp.in 9876543210",
            "stage": "audience", "op": "audience.include", "step": "include"}
    none = {"draft": {"state": "none"}} if camp else {"list": {"state": "none"}, "upload": {"state": "none"}}
    if a.validate_only: finish()
    if name == "fails-clean": finish(1, status="failed", failure=fail, **none)
    if name == "fails-after-save": finish(1, status="failed", failure=fail)
    if name == "fails-uncertain-edit": finish(1, status="failed", failure=dict(fail, classification="dispatch_uncertain"), **none)
    if name == "uncertain": finish(3, status="uncertain", failure=dict(fail, classification="outcome_uncertain"))
    wrong = {"attempt": 1, "outcome": "landing_unavailable", "reason": "unexpected_landing_page",
             "landing_url": "host.test/app/dashboard", "direct_navigation": "failed", "duration_ms": 900}
    if name == "recovered": finish(browser_attempts=[wrong, {"attempt": 2, "outcome": "landing_verified", "duration_ms": 800}])
    if name == "never-landed": finish(1, status="failed", failure=fail, browser_attempts=[wrong] * 3, **none)
    if name == "odd-attempts": finish(browser_attempts=["x", {"attempt": 1, "outcome": "a b", "reason": ["x"],
        "landing_url": "https://h.test/x?token=1", "duration_ms": "9", "extra": "jane@corp.in"}])
    if name == "in-use": finish(4, status="conflict", failure=fail, **none)
    if name == "no-result": sys.exit(0)
    if name == "wrong-payload": finish(0, payload_sha256="0" * 64)
    if name == "wrong-code":
        a.result_file.write_text(json.dumps(doc)); sys.exit(1)
    if name == "partial-success": finish(0, run={"mode": "configure", "stop_after": "schedule"})
    if name in ("slow", "stubborn"):
        def term(*_):
            if name == "slow": finish(130, status="interrupted", failure=dict(fail, classification="interrupted"))
        signal.signal(signal.SIGTERM, term)
        Path(os.environ["HOME"], "engine-started").touch()
        while True: time.sleep(0.05)
    finish()
''')

SMS = {"channel": "sms", "campaign_name": "Test SMS", "tags": ["t"],
       "audience": {"type": "Segments/Lists", "include": ["L"]},
       "content": {"sms_channel": "c", "sender_id": "s", "custom_domain": "http://example.in/",
                   "template_name": "t", "template_id": 1},
       "schedule": {"type": "send_later", "date": "2099-12-31", "time": "16:00", "timezone": "Asia/Kolkata"}}
SEGMENT = {"operation": "create_list_bulk_upload", "list_name": "Test list", "audience_type": "identified",
           "upload_method": "bulk_upload", "fix_typos": True, "columns": ["CUSTID", "EMAIL", "MOBILE", "FIRSTNAME"],
           "attribute_mapping": {c: c for c in ("CUSTID", "EMAIL", "MOBILE", "FIRSTNAME")}}


def sms(name="Test SMS", **changes) -> bytes:
    return json.dumps({**copy.deepcopy(SMS), "campaign_name": name, **changes}).encode()


def segment(name="Test list", **changes) -> bytes:
    return json.dumps({**copy.deepcopy(SEGMENT), "list_name": name, **changes}).encode()


def make_config(test, mode="live", **changes) -> Config:
    """A Config on a temporary folder with the fake engines."""
    temporary = tempfile.TemporaryDirectory()
    test.addCleanup(temporary.cleanup)
    root = Path(temporary.name)
    for kind, file in (("script", "run.py"), ("segment", "run_segment.py")):
        (root / kind).mkdir()
        (root / kind / file).write_text(FAKE.replace("@KIND@", kind))
    settings = dict(data_dir=root / "data", mode=mode, engine_python=sys.executable, script_dir=root / "script",
                    segment_dir=root / "segment", display_command=(), timeout=20.0, grace=5.0,
                    engine_env={"HOME": str(root), "PATH": "/usr/bin:/bin"}, s3_prefixes=(), max_queued=50)
    return Config(**{**settings, **changes})
