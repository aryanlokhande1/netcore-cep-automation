"""Live progress while the AI agent runs: its job-scoped progress file, read by the service while the agent subprocess
is still running. Fake agent; the translator is the agent's real one (engines/agent/modules/job_progress.py), fed
events shaped as the agent's trace records them. Offline: this proves the service and the contract, not Netcore."""
import json
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path

from service.store import Store
from service.submission import Submitter
from service.tests.support import segment
from service.tests.test_fallback import FallbackCase
from service.tests.test_progress import CHANNELS, standalone, stages
from service.tests.test_workflow import body, campaign_part, create_part
from service.views import job_view
from service.worker import Worker
from service.workflow import build_worker_adapter

ROOT = Path(__file__).resolve().parents[2]
AGENT = next((p for p in (ROOT / "agent", ROOT / "engines" / "agent")
              if (p / "modules" / "job_progress.py").is_file()), None)
CAMPAIGN_STAGES = ("login", "setup", "audience", "content", "schedule", "preview_verified")


def raw(kind, iteration=1, **fields):
    """An agent trace event as app/trace.py records it (already redacted)."""
    return {"raw": {"kind": kind, "run_id": "r", "iteration": iteration, "iteration_id": f"r{iteration}:{iteration}",
                    "phase": "task_doer", "role": "doer", **fields}}


def login(channel, iteration=1):
    return [raw("graph_started", iteration, role="controller", stage="login", phase="login_doer"),
            raw("login_verification", iteration, stage="login", verification="AUTHENTICATED_AND_VERIFIED"),
            raw("authentication_verified", iteration, stage="login", result="INDEPENDENTLY_VERIFIED")]


def passed(channel, source, destination, iteration=1):
    """The Observer's verified Next Step (modules/rcs/tools.py advance())."""
    return raw(f"{channel}_browser_operation", iteration, stage=destination, action="transition_verified",
               from_stage=source, destination=destination, ok=True, dispatch_status="DESTINATION_VERIFIED")


def working(channel, stage, iteration=1):
    return raw(f"{channel}_browser_operation", iteration, stage=stage, action="set_field", field="tags", ok=True)


def through(channel, last, iteration=1):
    """Login, then every stage up to last verified by the Observer."""
    order = ["setup", "audience", "content", "schedule", "preview"]
    items = login(channel, iteration) + [working(channel, "setup", iteration)]
    for source, destination in zip(order, order[1:]):
        items += [passed(channel, source, destination, iteration), working(channel, destination, iteration)]
        if source == last:
            break
    return items


@unittest.skipUnless(AGENT, "the agent's job_progress.py is not in this tree")
class AgentProgress(FallbackCase):
    def setUp(self):
        super().setUp()
        self.config = replace(self.config, fallback=("campaign_sms", "campaign_whatsapp", "campaign_rcs", "segment"))
        self.store = Store(self.config.database)
        self.worker = Worker(self.config, self.store, build_worker_adapter(self.config, self.store))

    def plan(self, items, translator=True):
        (self.home / "agent-events.json").write_text(json.dumps(
            {"translator": str(AGENT) if translator else None, "items": items}))

    def start(self, operation, data, key="agent-key-0001"):
        job, _ = Submitter(self.config, self.store).submit(operation, data, key)
        self.thread = threading.Thread(target=self.worker.run_one)
        self.thread.start()
        return job["id"]

    def view(self, job_id):
        return job_view(self.store.get(job_id))

    def paused(self, job_id, check):
        """The view once the paused agent's lines have been read and the check holds."""
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            view = self.view(job_id)
            if (self.home / "agent-paused").exists() and check(view):
                return view
            time.sleep(0.05)
        self.fail(f"never reached: {self.view(job_id)['progress']}")

    def release(self, job_id):
        (self.home / "agent-go").touch()
        self.thread.join(30)
        for name in ("agent-paused", "agent-go", "agent-events.json"):
            (self.home / name).unlink(missing_ok=True)
        return self.view(job_id)

    def run_all(self, operation, data, key="agent-key-0001"):
        job_id = self.start(operation, data, key)
        self.thread.join(30)
        return self.view(job_id)

    def assertPrivate(self, view):
        text = json.dumps(view["progress"])
        for secret in ("tags", "set_field", "jane", "corp.in", "fails-clean", "/opt", "/tmp", "r1:1"):
            self.assertNotIn(secret, text)


class Channels(AgentProgress):
    def test_each_channel_reports_the_agent_stages_while_it_runs(self):
        for channel in CHANNELS:
            with self.subTest(channel=channel):
                self.plan(through(channel, "audience") + ["PAUSE"]
                          + [passed(channel, "content", "schedule"), passed(channel, "schedule", "preview")])
                job_id = self.start(f"campaign_{channel}", standalone(channel, "fails-clean"), f"key-{channel}-01")
                view = self.paused(job_id, lambda v: v["progress"]["current_stage"] == "content")
                progress = view["progress"]
                self.assertEqual(view["status"], "running")
                self.assertEqual({k: stages(view)[k] for k in CAMPAIGN_STAGES}, {
                    "login": "completed", "setup": "completed", "audience": "completed", "content": "running",
                    "schedule": "pending", "preview_verified": "pending"})
                self.assertEqual(stages(view)["draft_completed"], "pending")
                self.assertEqual({k: progress[k] for k in ("state", "engine", "attempt", "stage_reporting",
                                                           "last_verified_stage", "draft_ready", "fallback")},
                                 {"state": "in_progress", "engine": "agent", "attempt": 2, "stage_reporting": "live",
                                  "last_verified_stage": "audience", "draft_ready": False,
                                  "fallback": {"invoked": True, "reason": "script_failed_before_saving"}})
                self.assertEqual([(a["engine"], a["status"], a["last_verified_stage"], a["stage_reporting"])
                                  for a in progress["attempts"]],
                                 [("script", "failed", "setup", "live"), ("agent", "running", None, "live")])
                self.assertPrivate(view)
                view = self.release(job_id)
                self.assertEqual((view["status"], view["progress"]["state"], view["progress"]["draft_ready"]),
                                 ("succeeded", "draft_ready", True))
                self.assertEqual(set(stages(view).values()), {"completed"})
                self.assertEqual(view["progress"]["attempts"][1]["last_verified_stage"], "preview_verified")

    def test_the_script_stages_are_not_carried_into_the_agent_attempt(self):
        self.plan(["PAUSE"])                    # the agent has started and said nothing yet
        job_id = self.start("campaign_sms", standalone("sms", "fails-clean"))
        view = self.paused(job_id, lambda v: v["progress"]["engine"] == "agent")
        self.assertEqual({stages(view)[k] for k in CAMPAIGN_STAGES}, {"pending"})
        self.assertEqual(view["progress"]["attempts"][0]["last_verified_stage"], "setup")
        self.release(job_id)

    def test_a_combined_job_keeps_its_segment_while_the_agent_runs_the_campaign(self):
        self.plan(through("sms", "setup") + ["PAUSE"])
        job_id = self.start("campaign_sms", body(segment_part=create_part("Agent list"),
                                                 campaign=campaign_part(name="fails-clean")))
        view = self.paused(job_id, lambda v: v["progress"]["current_stage"] == "audience")
        self.assertEqual((stages(view)["segment"], stages(view)["segment_upload_accepted"], stages(view)["setup"]),
                         ("completed", "completed", "completed"))
        self.assertEqual([(a["phase"], a["engine"]) for a in view["progress"]["attempts"]],
                         [("segment", "script"), ("campaign", "script"), ("campaign", "agent")])
        view = self.release(job_id)
        self.assertEqual((view["status"], view["progress"]["draft_ready"]), ("succeeded", True))


class Verification(AgentProgress):
    def test_doer_claims_and_teacher_events_verify_nothing(self):
        claims = [
            raw("sms_browser_operation", stage="setup", action="transition_dispatch", destination="audience",
                dispatch_status="DISPATCHED_PENDING"),
            raw("sms_browser_operation", stage="setup", action="readback", ok=True),
            raw("sms_browser_operation", stage="audience", action="transition_verified", from_stage="setup",
                destination="audience", ok=False, dispatch_status="DESTINATION_VERIFIED"),
            raw("sms_browser_operation", stage="audience", action="transition_verified", from_stage="setup",
                destination="audience", ok=True, dispatch_status="DESTINATION_ROUTE_REACHED"),
            raw("sms_browser_operation", stage="audience", action="transition_verified", from_stage="setup",
                destination="audience", ok=True, dispatch_status="DESTINATION_VERIFIED", role="teacher",
                phase="teacher"),
            raw("sms_doer_message", stage="setup", text="Setup is complete and verified"),
            {"line": {"seq": 900, "event": "stage_verified", "stage": "setup", "verification": "doer"}},
        ]
        self.plan(login("sms") + [working("sms", "setup")] + claims + ["PAUSE"])
        job_id = self.start("campaign_sms", standalone("sms", "fails-clean"))
        view = self.paused(job_id, lambda v: stages(v)["login"] == "completed" and stages(v)["setup"] != "pending")
        # The dispatched Next Step moves the agent to Audience ("running"); nothing past Login is verified.
        self.assertEqual((stages(view)["login"], stages(view)["setup"], stages(view)["audience"]),
                         ("completed", "running", "running"))
        self.assertEqual(view["progress"]["last_verified_stage"], "login")
        self.release(job_id)

    def test_operator_confirmation_is_not_shown_as_a_verified_sign_in(self):
        self.plan([raw("login_verification", stage="login", role="operator", verification="OPERATOR_CONFIRMED",
                       authentication_verified=False), "PAUSE"])
        job_id = self.start("campaign_sms", standalone("sms", "fails-clean"))
        view = self.paused(job_id, lambda v: v["progress"]["attempts"][-1].get("login_confirmed_by") == "operator")
        self.assertEqual(stages(view)["login"], "pending")
        self.release(job_id)

    def test_a_preview_that_is_reached_but_not_verified_is_not_preview_verified(self):
        reached = raw("sms_browser_operation", stage="preview", action="preview_reached", from_stage="schedule",
                      ok=False, dispatch_status="DESTINATION_IDENTIFIED")
        self.plan(through("sms", "content") + [reached, "PAUSE"])
        job_id = self.start("campaign_sms", sms_agent("agent-half"))
        view = self.paused(job_id, lambda v: v["progress"]["current_stage"] == "preview_verified")
        self.assertEqual((stages(view)["schedule"], stages(view)["preview_verified"]), ("completed", "running"))
        view = self.release(job_id)
        self.assertEqual((view["status"], view["progress"]["draft_ready"]), ("needs_reconciliation", False))
        self.assertNotEqual(stages(view)["preview_verified"], "completed")


def sms_agent(does):
    from service.tests.support import sms
    return sms("fails-clean", tags=[does])


class Reconciliation(AgentProgress):
    def test_the_result_overrules_live_events(self):
        """Every stage verified live, but the agent's result verifies none: nothing after login stays completed."""
        self.plan(through("sms", "schedule"))
        view = self.run_all("campaign_sms", sms_agent("agent-uncertain"))
        self.assertEqual((view["status"], view["progress"]["state"], view["progress"]["draft_ready"]),
                         ("needs_reconciliation", "reconciliation_required", False))
        self.assertEqual(stages(view)["login"], "completed")
        self.assertNotIn("completed", {stages(view)[k] for k in CAMPAIGN_STAGES[1:]})
        self.assertEqual(stages(view)["draft_completed"], "skipped")

    def test_agent_failure_after_live_progress(self):
        self.plan(through("sms", "setup"))
        view = self.run_all("campaign_sms", sms_agent("agent-fails"))
        self.assertEqual((view["status"], view["progress"]["state"]), ("failed", "failed"))
        self.assertEqual(stages(view)["login"], "completed")
        self.assertNotIn("completed", {stages(view)[k] for k in CAMPAIGN_STAGES[1:]})
        self.assertNotIn("running", set(stages(view).values()))
        self.assertEqual(view["progress"]["attempts"][1]["status"], "failed")

    def test_without_a_progress_file_the_stages_come_from_the_result(self):
        view = self.run_all("campaign_sms", sms_agent("ok"))
        self.assertEqual(view["progress"]["attempts"][1]["stage_reporting"], "on_completion")
        self.assertEqual((view["progress"]["draft_ready"], set(stages(view).values())), (True, {"completed"}))

    def test_an_interrupted_agent_keeps_only_what_was_verified(self):
        self.plan(through("sms", "setup"))
        job, _ = Submitter(self.config, self.store).submit("campaign_sms", sms_agent("agent-slow"), "key-slow-0001")
        thread = threading.Thread(target=self.worker.run)
        thread.start()
        deadline = time.monotonic() + 15
        while not (self.home / "engine-started").exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        time.sleep(1.5)                          # one poll of the progress file
        middle = self.view(job["id"])
        self.worker.stop()
        thread.join(30)
        self.assertEqual((stages(middle)["setup"], stages(middle)["audience"]), ("completed", "running"))
        view = self.view(job["id"])
        self.assertEqual((view["status"], view["progress"]["state"]), ("needs_reconciliation",
                                                                         "reconciliation_required"))
        self.assertEqual((stages(view)["login"], stages(view)["audience"], stages(view)["content"]),
                         ("completed", "uncertain", "skipped"))
        self.assertEqual(self.agent_runs(), 1)


class Robustness(AgentProgress):
    def test_stale_unrelated_duplicate_and_malformed_lines_are_ignored(self):
        good = {"seq": 1, "event": "attempt_started"}
        self.plan([
            {"line": good},
            {"line": {"seq": 2, "event": "stage_started", "stage": "login"}},
            {"line": {"seq": 3, "event": "stage_verified", "stage": "login", "verification": "independent_authentication",
                      "progress_id": "another-attempt"}},
            {"line": {"seq": 4, "event": "stage_verified", "stage": "login", "verification": "independent_authentication",
                      "payload_sha256": "0" * 64}},
            {"line": {"seq": 5, "event": "stage_verified", "stage": "login", "verification": "independent_authentication",
                      "operation": "campaign_rcs"}},
            {"line": {"seq": 2, "event": "stage_verified", "stage": "login", "verification": "independent_authentication"}},
            {"line": {"seq": 6, "event": "stage_verified", "stage": "login", "verification": "observer"}},
            {"line": {"seq": 7, "event": "stage_verified", "stage": "draft_completed", "verification": "observer"}},
            {"line": {"seq": "8", "event": "stage_verified", "stage": "login", "verification": "independent_authentication"}},
            {"line": {"seq": 9, "event": "published", "stage": "login"}},
            "not json at all\n", "[1, 2]\n", "\n",
            '{"schema": "netcore.agent.progress", "schema_version": 1, "seq": 10, "event": "stage_verif',
            "PAUSE",
        ])
        submitted, _ = Submitter(self.config, self.store).submit("campaign_sms", standalone("sms", "fails-clean"),
                                                                 "key-robust-01")
        folder = self.config.data_dir / "jobs" / submitted["id"]
        folder.mkdir(parents=True)                 # a stale file from before this attempt, with a verified login
        (folder / "agent-progress.jsonl").write_text(json.dumps({"seq": 99, "event": "stage_verified",
                                                                 "stage": "login"}) + "\n")
        self.thread = threading.Thread(target=self.worker.run_one)
        self.thread.start()
        view = self.paused(submitted["id"], lambda v: v["progress"]["stage_reporting"] == "live"
                           and stages(v)["login"] == "running")
        self.assertEqual(stages(view)["login"], "running")         # started, never verified by a valid line
        self.assertEqual(view["status"], "running")
        view = self.release(submitted["id"])
        self.assertEqual((view["status"], view["progress"]["draft_ready"]), ("succeeded", True))

    def test_a_line_half_written_counts_only_once_it_is_whole(self):
        verified = json.dumps({"schema": "netcore.agent.progress", "schema_version": 1, "seq": 3,
                               "event": "stage_verified", "stage": "login",
                               "verification": "independent_authentication", "iteration": 1, "ts": "t"})
        self.plan([{"line": {"seq": 1, "event": "attempt_started"}},
                   {"line": {"seq": 2, "event": "stage_started", "stage": "login"}}, "PAUSE"])
        job_id = self.start("campaign_sms", standalone("sms", "fails-clean"))
        self.paused(job_id, lambda v: stages(v)["login"] == "running")
        # The rest is written by the test into the file the agent was given (its token is not known here, so the
        # half line is built from the file's own first line).
        path = self.config.data_dir / "jobs" / job_id / "agent-progress.jsonl"
        first = json.loads(path.read_text().splitlines()[0])
        whole = json.dumps({**json.loads(verified), **{k: first[k] for k in ("progress_id", "operation",
                                                                              "payload_sha256")}})
        with open(path, "a") as stream:
            stream.write(whole[:40])
        time.sleep(1.5)
        self.assertEqual(stages(self.view(job_id))["login"], "running")
        with open(path, "a") as stream:
            stream.write(whole[40:] + "\n")
        self.paused(job_id, lambda v: stages(v)["login"] == "completed")
        self.release(job_id)

    def test_a_fresh_browser_inside_the_agent_run_restarts_its_stages(self):
        self.plan(through("sms", "setup", iteration=1) + login("sms", iteration=2) + [working("sms", "setup", 2),
                                                                                       "PAUSE"])
        job_id = self.start("campaign_sms", standalone("sms", "fails-clean"))
        view = self.paused(job_id, lambda v: v["progress"]["attempts"][-1].get("restarts") == 1
                           and stages(v)["login"] == "completed")
        self.assertEqual((stages(view)["login"], stages(view)["setup"], stages(view)["audience"]),
                         ("completed", "running", "pending"))
        self.assertEqual(view["progress"]["attempt"], 2)
        self.release(job_id)


class Segment(AgentProgress):
    def test_the_segment_agent_reports_the_list_then_the_upload(self):
        created = raw("segment_browser_operation", stage="setup", action="create", ok=True,
                      dispatch_status="DISPATCHED", http_status=200)
        self.plan(login("segment") + [raw("segment_browser_operation", stage="setup", action="fill_name"), "PAUSE",
                                      created, "PAUSE"])
        job_id = self.start("segment", segment("fails-clean"))
        view = self.paused(job_id, lambda v: v["progress"]["engine"] == "agent" and stages(v)["segment"] == "running")
        self.assertEqual((stages(view)["segment"], stages(view)["segment_upload_accepted"]), ("running", "pending"))
        (self.home / "agent-paused").unlink()
        (self.home / "agent-go").touch()                 # the agent consumes it and waits at the next pause
        view = self.paused(job_id, lambda v: stages(v)["segment"] == "completed")
        self.assertEqual(stages(view)["segment_upload_accepted"], "running")
        self.assertEqual(view["progress"]["stage_reporting"], "live")
        view = self.release(job_id)
        self.assertEqual((view["status"], view["progress"]["state"], set(stages(view).values())),
                         ("succeeded", "segment_ready", {"completed"}))
