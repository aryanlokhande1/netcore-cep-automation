"""Acceptance checks of one finished fallback job. Read-only; prints no payload values.

Piped into the test worker's container:
    ... exec -T -w /opt/netcore worker /opt/venv/service/bin/python - JOB_ID < check.py
"""
import hashlib
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.getcwd())
from service.store import Store  # noqa: E402

UTM = {"utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term"}
failed = []


def check(label, ok, shown=""):
    failed.extend([] if ok else [label])
    print(f"{'PASS' if ok else 'FAIL'}  {label}{f'  [{shown}]' if shown != '' else ''}")


def main(job_id):
    data = Path(os.environ.get("NETCORE_SERVICE_DATA", "/var/lib/netcore-service"))
    outputs = Path(os.environ.get("NETCORE_TEST_OUTPUTS", "/opt/netcore/agent/outputs"))
    store, folder = Store(data / "jobs.sqlite3"), data / "jobs" / job_id
    job = store.get(job_id)
    if job is None:
        raise SystemExit("no such job")

    def load(name):
        try:
            return json.loads((folder / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    script, agent, record, context, teacher = (load(n + ".json") for n in (
        "result", "agent-result", "execution", "fallback-context", "agent-teacher"))
    part = lambda document, key: document.get(key) or {}                                     # noqa: E731
    execution, failure = part(job["result"] or {}, "execution"), part(script, "failure")
    print("== Job")
    check("job succeeded", job["status"] == "succeeded", job["status"])
    check("same job ID in every record", {record.get("job_id"), context.get("job_id")} == {job_id}, job_id)
    check("it is the only job of this test", len(store.list(limit=10)) == 1)
    digest = hashlib.sha256(job["payload"]).hexdigest()
    check("original payload used unchanged by both engines", {digest} == {
        job["payload_sha256"], record.get("payload_sha256"), script.get("payload_sha256"), agent.get("payload_sha256")}
        and (folder / "payload.json").read_bytes() == job["payload"], digest[:12])
    print("== Script")
    check("failed on purpose, in Setup", failure.get("error_type") == "InducedFailure"
          and failure.get("op") == "setup.induced_failure", failure.get("op"))
    check("marked as induced", part(record, "script").get("induced_failure") is True
          and part(execution, "script").get("induced_failure") is True)
    check("saved nothing", part(script, "draft").get("state") == "none", part(script, "draft").get("state"))
    print("== Fallback")
    check("the agent ran, for the right reason", part(execution, "fallback") == {
        "used": True, "reason": "script_failed_before_saving"}, part(execution, "fallback").get("reason"))
    check("separate runs", bool(part(script, "evidence").get("run_id")) and bool(part(agent, "evidence").get("run_id"))
          and part(script, "evidence").get("run_id") != part(agent, "evidence").get("run_id"))
    check("the agent started only after the script had ended",
          "" < part(record, "script").get("finished_at", "") <= part(record, "agent").get("started_at", ""))
    used = part(record, "credential_submissions")
    # This test has its own outputs volume, so every count in it belongs to this run.
    counts = [int(n) for p in outputs.rglob("*.json*") if p.is_file()
              for n in re.findall(r'"login_submissions":\s*(\d+)', p.read_text(errors="replace"))]
    check("script signed in once", used.get("script") == 1, used.get("script"))
    check("agent signed in once", max(counts, default=None) == 1, max(counts, default="not recorded"))
    print("== Agent")
    check("verified", (agent.get("status"), agent.get("category")) == ("verified", "verified_completion"),
          f"{agent.get('status')}, {agent.get('category')}")
    proof = part(agent, "verification")
    check("Observer verified every stage", set(proof.get("stages") or ()) == {"setup", "audience", "content", "schedule"},
          ", ".join(proof.get("stages") or ()))
    sealed = {}
    if run_dir := part(agent, "evidence").get("run_dir"):
        try:
            sealed = json.loads((outputs / "human-assisted" / Path(run_dir).name / f"{job['operation'].removeprefix('campaign_')}-attempt-evidence.json").read_text())
        except (OSError, ValueError):
            pass
    fields = part(part(part(sealed, "verified_stages"), "setup"), "fields")
    check("Observer verified all five analytics fields in Setup", all(fields.get(n) is True for n in UTM),
          ", ".join(sorted(n for n in UTM if fields.get(n) is True)) or "no field evidence found")
    campaign = part(agent, "campaign")
    check("campaign name matched at Preview", campaign.get("name_matched_at_preview") is True)
    check("not published", agent.get("published") is False and (job["result"] or {}).get("published") is False)
    check("own browser closed, profile removed", part(agent, "evidence").get("cleanup") == "CLOSED_AND_PROFILE_REMOVED")
    check("Teacher evidence kept", bool(teacher), f"ran: {teacher.get('ran')}, {teacher.get('status')}")
    print("== For information")
    print("campaign ID to look up in Netcore:", campaign.get("id"))
    print("confirmed at Preview:", ", ".join(proof.get("confirmed_at_preview") or ()) or "-")
    print("not displayed at Preview:", ", ".join(proof.get("not_displayed_at_preview") or ()) or "-")
    print("failures reported:", json.dumps({"job": job["error"], "agent": agent.get("failure")}))
    print("\nALL CHECKS PASSED" if not failed else f"\n{len(failed)} CHECK(S) FAILED: " + "; ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
