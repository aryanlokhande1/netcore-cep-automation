"""The agent fallback: when it may run, what it is told, and how one job reports both engines. Fake engines only."""
import json
import sys
import textwrap
import unittest
from dataclasses import replace
from pathlib import Path

from service.adapters import Outcome
from service.config import engine_environment
from service.fallback import build_adapter, eligibility
from service.script_adapter import ScriptAdapter
from service.store import Store
from service.submission import Submitter
from service.tests.support import make_config, segment, sms
from service.worker import Worker

# Stands in for "python -m modules.campaign_job". The payload's first tag selects what it does.
AGENT = textwrap.dedent('''
    import argparse, hashlib, json, os, signal, sys, time
    from pathlib import Path
    p = argparse.ArgumentParser()
    for name in ("operation", "payload", "context", "result-file", "approve-payload-sha256", "launch-expires-at"):
        p.add_argument("--" + name, required=True)
    p.add_argument("--authorized-fallback", action="store_true")
    a = p.parse_args()
    raw = Path(a.payload).read_bytes()
    with open(Path(os.environ["HOME"]) / "agent-runs.log", "a") as f: f.write(a.operation + "\\n")
    does = json.loads(raw).get("tags", ["ok"])[0]
    # Live progress (engines/agent/modules/job_progress.py): HOME/agent-events.json scripts what this run writes to the
    # file the service names. Items: {"raw": event} through the real translator, {"line": fields} as a contract line,
    # a string written as it is, "PAUSE" to wait for HOME/agent-go.
    plan, out = Path(os.environ["HOME"]) / "agent-events.json", os.environ.get("NETCORE_AGENT_PROGRESS_FILE")
    if plan.exists() and out:
        script = json.loads(plan.read_text())
        sha = hashlib.sha256(raw).hexdigest()
        writer = None
        if script.get("translator"):
            import importlib.util
            spec = importlib.util.spec_from_file_location(
                "job_progress", Path(script["translator"]) / "modules" / "job_progress.py")
            real = importlib.util.module_from_spec(spec); spec.loader.exec_module(real)
            writer = real.ProgressWriter(out, os.environ["NETCORE_AGENT_PROGRESS_ID"], a.operation, sha)
        with open(out, "a") as stream:
            for item in script["items"]:
                if item == "PAUSE":
                    Path(os.environ["HOME"], "agent-paused").touch()
                    for _ in range(400):
                        if Path(os.environ["HOME"], "agent-go").exists(): break
                        time.sleep(0.05)
                    for marker in ("agent-go", "agent-paused"):        # consumed: the next PAUSE waits again
                        Path(os.environ["HOME"], marker).unlink(missing_ok=True)
                elif isinstance(item, str):
                    stream.write(item); stream.flush()
                elif "raw" in item:
                    writer(item["raw"])
                else:
                    line = {"schema": "netcore.agent.progress", "schema_version": 1,
                            "progress_id": os.environ["NETCORE_AGENT_PROGRESS_ID"], "operation": a.operation,
                            "payload_sha256": sha, "iteration": 1, "ts": "t", "verification": None, **item["line"]}
                    stream.write(json.dumps(line) + "\\n"); stream.flush()
    doc = {"schema": "netcore.agent.result", "schema_version": 1, "status": "verified", "exit_code": 0,
           "category": "verified_completion", "published": False, "payload_sha256": hashlib.sha256(raw).hexdigest(),
           "campaign": {"id": "456", "verification": "observed", "name_matched_at_preview": True},
           "draft": {"state": "saved"}, "failure": None, "progress": {"last_verified_stage": "preview"},
           "verification": {}, "learning": {}, "evidence": {"run_id": "a1"}}
    def finish(code=0, **kw):
        doc.update(exit_code=code, **kw)
        Path(a.result_file).write_text(json.dumps(doc)); sys.exit(code)
    if a.operation == "segment":
        finish(schema="netcore.segment.result", list={"state": "created", "id": "77"}, upload={"state": "submitted"})
    fail = {"classification": "doer", "reason": "stuck at /opt/x for jane@corp.in", "stage": "setup"}
    if does.startswith("agent-"): doc["progress"] = {"last_verified_stage": None}   # it failed in Setup
    if does == "agent-fails": finish(1, status="failed", category="failed", draft={"state": "none"}, failure=fail)
    if does == "agent-half": finish(1, status="failed", category="reconciliation_required", failure=fail)
    if does == "agent-lies": finish(1, status="failed", category="failed", failure=fail)
    if does == "agent-uncertain": finish(3, status="uncertain", category="uncertain_mutation", draft={"state": "possible"}, failure=fail)
    if does == "agent-refuses": finish(2, status="refused", category="authorization_refused", draft={"state": "none"}, failure=fail)
    if does == "agent-crashes": sys.exit(1)
    if does == "agent-publishes": finish(published=True)
    if does == "agent-slow":
        signal.signal(signal.SIGTERM, lambda *_: finish(130, status="interrupted", category="uncertain_mutation", draft={"state": "possible"}, failure=fail))
        Path(os.environ["HOME"], "engine-started").touch()
        while True: time.sleep(0.05)
    finish()
''')


class FallbackCase(unittest.TestCase):
    def setUp(self):
        config = make_config(self)
        self.home = Path(config.engine_env["HOME"])
        agent = self.home / "agent" / "modules"
        agent.mkdir(parents=True)
        (agent / "campaign_job.py").write_text(AGENT)
        self.config = replace(config, fallback=("campaign_sms", "segment"), agent_python=sys.executable,
                              agent_dir=agent.parent, agent_env=config.engine_env, agent_timeout=20.0)
        # The shared fake engine reports no browsers for a clean failure; a real one always does.
        self.attempts = [{"attempt": 1, "outcome": "landing_verified"}]
        self.failure = {}
        self.patch()

    def patch(self):
        path = self.config.script_dir / "run.py"
        extra = (f"\nimport atexit\nATTEMPTS = {self.attempts!r}\nFAILURE = {self.failure!r}\n"
                 "def _amend():\n    f = a.result_file\n    if not f or not f.exists(): return\n"
                 "    d = json.loads(f.read_text()); d['browser_attempts'] = ATTEMPTS\n"
                 "    if d.get('failure'): d['failure'].update(FAILURE)\n    f.write_text(json.dumps(d))\n"
                 "atexit.register(_amend)\n")
        from service.tests.support import FAKE
        source = FAKE.replace("@KIND@", "script")
        marker = "a = p.parse_args()\n"
        path.write_text(source.replace(marker, marker + extra))

    def execute(self, name="fails-clean", does="ok", operation="campaign_sms"):
        self.store = Store(self.config.database)
        worker = Worker(self.config, self.store, build_adapter(self.config))
        self.body = segment(name) if operation == "segment" else sms(name, tags=[does])
        job, _ = Submitter(self.config, self.store).submit(operation, self.body, "test-key-0001")
        self.assertTrue(worker.run_one())
        return self.store.get(job["id"])

    def agent_runs(self):
        log = self.home / "agent-runs.log"
        return len(log.read_text().splitlines()) if log.exists() else 0

    def file(self, job, name):
        return json.loads((self.config.data_dir / "jobs" / job["id"] / name).read_text())


class Runs(FallbackCase):
    def test_agent_finishes_the_same_job(self):
        job = self.execute()
        self.assertEqual((job["status"], self.agent_runs()), ("succeeded", 1))
        self.assertEqual(job["result"]["observed_campaign_id"], "456")
        self.assertIs(job["result"]["published"], False)
        execution = job["result"]["execution"]
        self.assertEqual((execution["engine"], execution["category"]), ("agent", "verified_completion"))
        self.assertEqual(execution["fallback"], {"used": True, "reason": "script_failed_before_saving"})
        self.assertEqual((execution["script"]["status"], execution["agent"]["status"]), ("failed", "succeeded"))
        self.assertIs(execution["script"]["induced_failure"], False)

    def test_everything_is_recorded_under_the_job(self):
        job = self.execute()
        record = self.file(job, "execution.json")
        self.assertEqual((record["job_id"], record["payload_sha256"]), (job["id"], job["payload_sha256"]))
        self.assertEqual(record["final"], {"status": "succeeded", "category": "verified_completion", "engine": "agent"})
        told = self.file(job, "fallback-context.json")
        self.assertEqual((told["job_id"], told["script"]["run_id"]), (job["id"], "r1"))
        self.assertEqual(told["script"]["failure"]["op"], "audience.include")
        self.assertEqual(told["script"]["credential_submissions"], 1)
        self.assertNotIn("jane@corp.in", json.dumps(told))

    def test_script_success_needs_no_agent(self):
        job = self.execute("Plain")
        self.assertEqual((job["status"], self.agent_runs()), ("succeeded", 0))
        self.assertEqual(job["result"]["execution"]["fallback"], {"used": False, "reason": "not_needed"})

    def test_induced_failure_is_named(self):
        self.failure = {"error_type": "InducedFailure"}
        self.patch()
        job = self.execute()
        self.assertIs(job["result"]["execution"]["script"]["induced_failure"], True)
        self.assertIs(self.file(job, "execution.json")["script"]["induced_failure"], True)
        self.assertIs(self.file(job, "fallback-context.json")["script"]["induced_failure"], True)

    def test_both_engines_get_the_request_byte_for_byte_and_keep_their_own_results(self):
        job = self.execute()
        folder = self.config.data_dir / "jobs" / job["id"]
        self.assertEqual((folder / "payload.json").read_bytes(), self.body)
        script, agent = self.file(job, "result.json"), self.file(job, "agent-result.json")
        self.assertEqual((script["schema"], script["status"]), ("netcore.script.result", "failed"))
        self.assertEqual((agent["schema"], agent["status"]), ("netcore.agent.result", "verified"))
        self.assertEqual({script["payload_sha256"], agent["payload_sha256"]}, {job["payload_sha256"]})
        execution = job["result"]["execution"]
        self.assertEqual((execution["script"]["run_id"], execution["agent"]["run_id"]), ("r1", "a1"))

    def test_sign_ins_are_counted_for_the_whole_job(self):
        record = self.file(self.execute(), "execution.json")
        self.assertEqual(record["credential_submissions"], {"job_limit": 2, "script": 1, "agent_at_most": 1})

    def test_the_teacher_is_reported(self):
        self.assertEqual(self.execute()["result"]["execution"]["agent"]["teacher"],
                         {"ran": None, "status": None, "evidence": None})
        self.setUp()
        program = self.config.agent_dir / "modules" / "campaign_job.py"
        program.write_text(AGENT.replace("    finish()\n", "").replace("\nfinish()\n",
            '\nPath(a.result_file).with_name("agent-teacher.json").write_text(json.dumps({"ran": True, "status": "S"}))\nfinish()\n'))
        self.assertEqual(self.execute()["result"]["execution"]["agent"]["teacher"],
                         {"ran": True, "status": "S", "evidence": "agent-teacher.json"})

    def test_segment(self):
        job = self.execute(operation="segment")
        self.assertEqual((job["status"], self.agent_runs(), job["result"]["list_id"]), ("succeeded", 1, "77"))

    def test_outcomes_of_the_agent(self):
        for does, status in (("agent-fails", "failed"), ("agent-refuses", "failed"), ("agent-half", "needs_reconciliation"),
                             ("agent-lies", "needs_reconciliation"), ("agent-uncertain", "needs_reconciliation"),
                             ("agent-crashes", "needs_reconciliation"), ("agent-publishes", "needs_reconciliation")):
            with self.subTest(does):
                self.setUp()
                job = self.execute(does=does)
                self.assertEqual((job["status"], self.agent_runs()), (status, 1))
                self.assertNotIn("jane@corp.in", json.dumps(job["error"]))

    def test_agent_that_cannot_start_saved_nothing(self):
        self.config = replace(self.config, agent_python="/nonexistent/python")
        job = self.execute()
        self.assertEqual((job["status"], job["error"]["code"]), ("failed", "agent_not_started"))

    def test_timeout_of_the_agent_is_reconciled(self):
        self.config = replace(self.config, agent_timeout=-58.0)
        job = self.execute(does="agent-slow")
        self.assertEqual((job["status"], job["error"]["code"]), ("needs_reconciliation", "timeout"))

    def test_without_the_setting_there_is_no_fallback(self):
        self.assertIsInstance(build_adapter(replace(self.config, fallback=())), ScriptAdapter)


class NeverRuns(FallbackCase):
    def refused(self, reason, name="fails-clean"):
        job = self.execute(name)
        self.assertEqual(self.agent_runs(), 0)
        self.assertEqual(job["result"]["execution"]["fallback"], {"used": False, "reason": reason})
        return job

    def test_after_a_saved_or_uncertain_draft(self):
        for name in ("fails-after-save", "uncertain", "fails-uncertain-edit", "no-result"):
            with self.subTest(name):
                self.setUp()
                self.assertEqual(self.refused("reconciliation_required", name)["status"], "needs_reconciliation")

    def test_segment_after_a_list_or_upload_may_exist(self):
        for name in ("fails-after-save", "uncertain", "fails-uncertain-edit", "no-result"):
            with self.subTest(name):
                self.setUp()
                job = self.execute(name, operation="segment")
                self.assertEqual((job["status"], self.agent_runs()), ("needs_reconciliation", 0))
        self.setUp()
        job = self.execute("in-use", operation="segment")           # the list already exists
        self.assertEqual((job["status"], self.agent_runs()), ("failed", 0))
        self.assertEqual(job["result"]["execution"]["fallback"]["reason"], "name_in_use")

    def test_when_the_payload_file_changed(self):
        self.store = Store(self.config.database)
        adapter = build_adapter(self.config)
        run = adapter.script.execute

        def execute(job, directory, stopping):
            outcome = run(job, directory, stopping)
            (directory / "payload.json").write_bytes(job["payload"] + b" ")
            return outcome
        adapter.script.execute = execute
        job, _ = Submitter(self.config, self.store).submit("campaign_sms", sms("fails-clean"), "test-key-0001")
        Worker(self.config, self.store, adapter).run_one()
        job = self.store.get(job["id"])
        self.assertEqual((job["result"]["execution"]["fallback"]["reason"], self.agent_runs()), ("payload_changed", 0))

    def test_after_an_unverified_sign_in(self):
        for attempts, failure in (([{"outcome": "authentication_not_verified"}], {}),
                                  ([{"outcome": "failed", "reason": "login.submit"}], {"op": "login.submit"}),
                                  ([{"outcome": "failed", "reason": "login.form"}], {"op": "login.form"})):
            with self.subTest(failure=failure):
                self.setUp()
                self.attempts, self.failure = attempts, failure
                self.patch()
                self.refused("sign_in_not_verified")

    def test_when_the_tenant_is_in_doubt(self):
        self.failure = {"error_type": "CreateBlocked"}
        self.patch()
        self.refused("session_or_tenant_in_doubt")

    def test_after_two_sign_ins(self):
        for attempts in ([{"outcome": "landing_unavailable"}] * 2, []):
            with self.subTest(attempts=len(attempts)):
                self.setUp()
                self.attempts = attempts
                self.patch()
                self.refused("sign_in_limit_reached")

    def test_rules(self):
        job = {"mode": "live", "operation": "campaign_sms"}
        config = self.config
        failed = lambda code: Outcome("failed", None, {"code": code})
        document = {"status": "failed", "failure": {"classification": "before_dispatch"}, "draft": {"state": "none"},
                    "browser_attempts": self.attempts}
        self.assertEqual(eligibility(job, failed("failed"), document, config), (True, "script_failed_before_saving"))
        for expected, args in (
                ("interrupted", (job, failed("timeout"), document, config)),
                ("interrupted", (job, failed("service_stopped"), document, config)),
                ("invalid_payload", (job, failed("invalid_input"), {"status": "invalid_input"}, config)),
                ("name_in_use", (job, failed("conflict"), {"status": "conflict"}, config)),
                ("script_engine_not_started", (job, failed("engine_not_started"), None, config)),
                ("reconciliation_required", (job, failed("failed"), {**document, "draft": {"state": "saved"}}, config)),
                ("reconciliation_required", (job, failed("failed"), {**document, "draft": {"state": "possible"}}, config)),
                ("reconciliation_required", (job, failed("failed"), {k: document[k] for k in ("status", "failure")}, config)),
                ("not_needed", ({**job, "mode": "validate"}, failed("failed"), document, config)),
                ("fallback_not_enabled", ({**job, "operation": "campaign_rcs"}, failed("failed"), document, config))):
            with self.subTest(expected):
                self.assertEqual(eligibility(*args), (False, expected))

    def test_segment_rules(self):
        job = {"mode": "live", "operation": "segment"}
        base = {"schema": "netcore.segment.result", "status": "failed", "failure": {"classification": "before_dispatch"}}
        for found, upload, allowed in (("none", "none", True), ("created", "none", False), ("possible", "none", False),
                                       ("none", "file_sent", False), ("none", "possible", False),
                                       ("created", "submitted", False)):
            document = {**base, "list": {"state": found}, "upload": {"state": upload}}
            with self.subTest(list=found, upload=upload):
                self.assertIs(eligibility(job, Outcome("failed", None, {"code": "failed"}), document, self.config)[0], allowed)

    def test_the_script_never_gets_more_sign_ins_than_the_job(self):
        for setting, given in (("1", "1"), ("2", "2"), ("3", "2"), ("bad", "bad")):
            env = engine_environment({"NETCORE_MAX_CREDENTIAL_SUBMISSIONS": setting})
            self.assertEqual(env["NETCORE_MAX_CREDENTIAL_SUBMISSIONS"], given)


if __name__ == "__main__":
    unittest.main()
