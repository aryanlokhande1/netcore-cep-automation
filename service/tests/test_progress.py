"""Live progress on GET /jobs/{job_id}: stages from the engines' event streams and results, attempts, fallback, draft
completion, failures and interruptions. Fake engines only: this establishes the service's behaviour, not Netcore's."""
import json
import sqlite3
import threading
import time
from pathlib import Path

from service import combined
from service.adapters import Outcome
from service.progress import CAMPAIGN, SEGMENT, Reporter
from service.store import Store
from service.tests.support import segment, sms
from service.tests.test_fallback import FallbackCase
from service.tests.test_workflow import KEY, Flow, body, campaign_part, create_part, reuse_part
from service.views import job_view
from service.worker import Worker
from service.workflow import build_worker_adapter

CHANNELS = ("sms", "whatsapp", "rcs")
OLD_KEYS = {"job_id", "operation", "execution_mode", "status", "finished", "requires_reconciliation", "created_at",
            "started_at", "finished_at", "payload_sha256", "result", "error", "resolution"}


def standalone(channel: str, name: str = "Flow campaign") -> bytes:
    """A campaign-only request for channel: the campaign part a combined request generates."""
    return combined.plan(channel, json.loads(body(channel, campaign=campaign_part(channel, name)))).campaign_bytes()


def stages(view: dict) -> dict:
    return {s["name"]: s["status"] for s in view["progress"]["stages"]}


class Live(Flow):
    """Runs the worker in a thread; the fake engine waits at the operation named in HOME/pause-at."""

    def start(self, data, operation="campaign_sms", pause=None, key=KEY):
        if pause:
            (self.home / "pause-at").write_text(pause)
        job = self.submit(data, key, operation)
        self.thread = threading.Thread(target=self.worker.run_one)
        self.thread.start()
        return job["id"]

    def view(self, job_id):
        return job_view(self.store.get(job_id))

    def paused(self, job_id, current):
        """The view once the paused run's progress has been stored (the worker polls once a second)."""
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            view = self.view(job_id)
            if (self.home / "engine-paused").exists() and view["progress"]["current_stage"] == current:
                return view
            time.sleep(0.05)
        self.fail(f"progress never reached {current}: {self.view(job_id)['progress']}")

    def release(self, job_id):
        (self.home / "engine-go").touch()
        self.thread.join(20)
        for name in ("pause-at", "engine-paused", "engine-go"):
            (self.home / name).unlink(missing_ok=True)
        return self.view(job_id)

    def assertPrivate(self, view):
        text = json.dumps(view["progress"])
        for secret in ("jane", "corp.in", "Flow campaign", "Flow list", "private-bucket", "/opt", "/tmp"):
            self.assertNotIn(secret, text)


class Campaign(Live):
    def test_each_channel_shows_its_stages_while_it_runs_and_a_verified_draft_at_the_end(self):
        for channel in CHANNELS:
            with self.subTest(channel=channel):
                job_id = self.start(standalone(channel, f"Run {channel}"), f"campaign_{channel}", "content.template",
                                    key=f"key-standalone-{channel}")
                view = self.paused(job_id, "content")
                progress = view["progress"]
                self.assertEqual((view["status"], view["finished"]), ("running", False))
                self.assertEqual(stages(view), {
                    "validation": "completed", "login": "completed", "setup": "completed", "audience": "completed",
                    "content": "running", "schedule": "pending", "preview_verified": "pending",
                    "draft_completed": "pending"})
                self.assertEqual({k: progress[k] for k in ("state", "draft_ready", "published", "phase",
                                                           "current_stage", "last_verified_stage", "engine",
                                                           "attempt", "stage_reporting")},
                                 {"state": "in_progress", "draft_ready": False, "published": False,
                                  "phase": "campaign", "current_stage": "content", "last_verified_stage": "audience",
                                  "engine": "script", "attempt": 1, "stage_reporting": "live"})
                self.assertEqual(progress["fallback"], {"invoked": False, "reason": None})
                self.assertIsNotNone(progress["updated_at"])
                self.assertPrivate(view)
                view = self.release(job_id)
                self.assertEqual(view["status"], "succeeded")
                self.assertEqual(set(stages(view).values()), {"completed"})
                progress = view["progress"]
                self.assertEqual((progress["state"], progress["draft_ready"], progress["current_stage"],
                                  progress["last_verified_stage"], progress["published"]),
                                 ("draft_ready", True, None, "draft_completed", False))
                self.assertEqual([(a["attempt"], a["phase"], a["engine"], a["status"], a["last_verified_stage"])
                                  for a in progress["attempts"]],
                                 [(1, "campaign", "script", "succeeded", "preview_verified")])

    def test_reaching_preview_is_not_a_draft_without_the_verified_result(self):
        """Every stage verified in the events, but the result does not belong to this job."""
        view = job_view(self.execute(sms("wrong-payload")))
        self.assertEqual(view["status"], "needs_reconciliation")
        self.assertFalse(view["progress"]["draft_ready"])
        self.assertEqual(stages(view)["login"], "completed")
        self.assertEqual({s for n, s in stages(view).items() if n in CAMPAIGN[1:-1]}, {"uncertain"})
        self.assertEqual(stages(view)["draft_completed"], "skipped")
        self.assertEqual(view["progress"]["state"], "reconciliation_required")

    def test_a_clean_failure_marks_its_stage_and_skips_the_rest(self):
        view = job_view(self.execute(sms("fails-clean")))
        self.assertEqual(stages(view), {
            "validation": "completed", "login": "completed", "setup": "completed", "audience": "failed",
            "content": "skipped", "schedule": "skipped", "preview_verified": "skipped", "draft_completed": "skipped"})
        self.assertEqual((view["progress"]["state"], view["progress"]["last_verified_stage"],
                          view["progress"]["current_stage"]), ("failed", "setup", None))

    def test_a_failure_after_a_possible_save_is_uncertain(self):
        view = job_view(self.execute(sms("fails-after-save")))
        self.assertEqual((view["status"], stages(view)["audience"], stages(view)["content"]),
                         ("needs_reconciliation", "uncertain", "skipped"))

    def test_validate_mode_runs_no_stage(self):
        self.build(mode="validate")
        view = job_view(self.execute(sms()))
        self.assertEqual(stages(view), {"validation": "completed", **{name: "skipped" for name in CAMPAIGN}})
        self.assertEqual((view["progress"]["state"], view["progress"]["draft_ready"]), ("validated", False))


class Segment(Live):
    def test_a_standalone_segment_shows_the_list_then_the_upload(self):
        job_id = self.start(segment("Flow list"), "segment", "upload.file")
        view = self.paused(job_id, "segment_upload_accepted")
        self.assertEqual(stages(view), {"validation": "completed", "segment": "completed",
                                        "segment_upload_accepted": "running"})
        self.assertEqual((view["progress"]["phase"], view["progress"]["engine"]), ("segment", "script"))
        self.assertPrivate(view)
        view = self.release(job_id)
        self.assertEqual(set(stages(view).values()), {"completed"})
        self.assertEqual((view["progress"]["state"], view["progress"]["draft_ready"]), ("segment_ready", False))

    def test_the_list_is_not_shown_created_before_it_is(self):
        job_id = self.start(segment("Flow list"), "segment", "create.submit")
        view = self.paused(job_id, "segment")
        self.assertEqual(stages(view), {"validation": "completed", "segment": "running",
                                        "segment_upload_accepted": "pending"})
        self.release(job_id)


class Combined(Live):
    def test_each_channel_keeps_the_segment_and_runs_the_campaign_stages(self):
        for channel in CHANNELS:
            with self.subTest(channel=channel):
                data = body(channel, create_part(f"List {channel}"), campaign_part(channel, f"Run {channel}"))
                job_id = self.start(data, f"campaign_{channel}", "schedule.datetime", key=f"key-combined-{channel}")
                view = self.paused(job_id, "schedule")
                self.assertEqual(stages(view), {
                    "validation": "completed", "segment": "completed", "segment_upload_accepted": "completed",
                    "login": "completed", "setup": "completed", "audience": "completed", "content": "completed",
                    "schedule": "running", "preview_verified": "pending", "draft_completed": "pending"})
                progress = view["progress"]
                self.assertEqual((progress["phase"], progress["attempt"], progress["last_verified_stage"]),
                                 ("campaign", 2, "content"))
                self.assertEqual([(a["phase"], a["status"]) for a in progress["attempts"]],
                                 [("segment", "succeeded"), ("campaign", "running")])
                self.assertEqual(view["workflow"]["phase"], "campaign")          # consistent with the workflow
                self.assertPrivate(view)
                view = self.release(job_id)
                self.assertEqual((view["status"], view["progress"]["state"], view["progress"]["draft_ready"]),
                                 ("succeeded", "draft_ready", True))
                self.assertEqual(set(stages(view).values()), {"completed"})

    def test_a_reused_segment_is_verified_without_running_the_segment_module(self):
        first = self.execute(segment("Kept list"), "seg-key-0001", "segment")
        view = job_view(self.execute(body(segment_part=reuse_part(first, list_name="Kept list")), "reuse-key-001"))
        self.assertEqual(view["status"], "succeeded")
        self.assertEqual((stages(view)["segment"], stages(view)["segment_upload_accepted"]), ("completed", "completed"))
        self.assertEqual([a["phase"] for a in view["progress"]["attempts"]], ["campaign"])

    def test_a_reference_that_no_longer_checks_out_fails_the_segment_stage(self):
        first = self.execute(segment("Kept list"), "seg-key-0001", "segment")
        self.submit(body(segment_part=reuse_part(first, list_name="Kept list")), "reuse-key-001")
        with sqlite3.connect(self.config.database) as db:   # submission checked it; the worker checks it again
            db.execute("DELETE FROM segments")
        self.assertTrue(self.worker.run_one())
        view = job_view(self.store.get(self.store.list(limit=1)[0]["id"]))
        self.assertEqual((stages(view)["segment"], stages(view)["segment_upload_accepted"], stages(view)["login"]),
                         ("failed", "skipped", "skipped"))
        self.assertEqual(view["progress"]["attempts"], [])

    def test_segment_failure_skips_the_campaign(self):
        view = job_view(self.execute(body(segment_part=create_part("s3-fails"))))
        self.assertEqual(view["status"], "failed")
        self.assertEqual((stages(view)["segment"], stages(view)["segment_upload_accepted"]), ("failed", "skipped"))
        self.assertEqual({stages(view)[name] for name in CAMPAIGN}, {"skipped"})

    def test_an_uncertain_upload_is_shown_uncertain(self):
        view = job_view(self.execute(body(segment_part=create_part("uncertain"))))
        self.assertEqual((view["status"], view["progress"]["state"]), ("needs_reconciliation",
                                                                       "reconciliation_required"))
        self.assertEqual((stages(view)["segment"], stages(view)["segment_upload_accepted"]), ("completed", "uncertain"))
        self.assertEqual({stages(view)[name] for name in CAMPAIGN}, {"skipped"})

    def test_campaign_failure_after_a_new_segment_is_partial(self):
        view = job_view(self.execute(body(campaign=campaign_part(name="fails-clean"))))
        self.assertEqual((view["status"], view["progress"]["state"], view["progress"]["draft_ready"]),
                         ("partial", "partial", False))
        self.assertEqual(stages(view), {
            "validation": "completed", "segment": "completed", "segment_upload_accepted": "completed",
            "login": "completed", "setup": "completed", "audience": "failed", "content": "skipped",
            "schedule": "skipped", "preview_verified": "skipped", "draft_completed": "skipped"})


class Interruption(Live):
    def test_a_worker_lost_mid_run_keeps_what_was_verified(self):
        job = self.submit(sms())
        claimed = self.store.claim()
        progress = Reporter(self.store, claimed)
        progress.begin()
        progress.engine_started("script", "campaign_sms")
        for name, status in (("login", "completed"), ("setup", "completed"), ("audience", "running")):
            progress.mark(name, status)
        self.worker.recover()                                 # the next worker start
        view = self.view(job["id"])
        self.assertEqual(view["status"], "needs_reconciliation")
        self.assertEqual(stages(view), {
            "validation": "completed", "login": "completed", "setup": "completed", "audience": "uncertain",
            "content": "skipped", "schedule": "skipped", "preview_verified": "skipped", "draft_completed": "skipped"})
        self.assertEqual((view["progress"]["current_stage"], view["progress"]["last_verified_stage"]),
                         (None, "setup"))
        self.assertEqual(view["progress"]["attempts"][0]["status"], "interrupted")

    def test_a_stopped_service_shows_the_running_stage_as_uncertain(self):
        job = self.submit(sms("slow"))
        thread = threading.Thread(target=self.worker.run)
        thread.start()
        deadline = time.monotonic() + 10
        while not (self.home / "engine-started").exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.worker.stop()
        thread.join(20)
        view = self.view(job["id"])
        self.assertEqual(view["status"], "needs_reconciliation")
        self.assertEqual((stages(view)["audience"], stages(view)["content"], stages(view)["schedule"]),
                         ("completed", "uncertain", "skipped"))

    def test_concurrent_polling_does_not_disturb_the_run(self):
        job_id = self.start(sms(), pause="content.template")
        errors, seen = [], []

        def poll():
            try:
                for _ in range(150):
                    seen.append(self.view(job_id)["progress"]["last_verified_stage"])
            except Exception as exc:                          # noqa: BLE001 - any error fails the test
                errors.append(exc)
        pollers = [threading.Thread(target=poll) for _ in range(4)]
        for thread in pollers:
            thread.start()
        self.paused(job_id, "content")
        view = self.release(job_id)
        for thread in pollers:
            thread.join(30)
        self.assertEqual(errors, [])
        self.assertEqual((view["status"], view["progress"]["state"]), ("succeeded", "draft_ready"))
        self.assertEqual(len(self.runs()), 1)
        order = [None, "validation"] + list(CAMPAIGN)
        for before, after in zip(seen, seen[1:]):            # one thread's reads are not ordered with another's,
            self.assertIn(before, order)                      # but no read shows an unknown stage
            self.assertIn(after, order)


class Safety(Live):
    def test_a_progress_store_failure_never_costs_the_job_or_repeats_it(self):
        class Failing(Store):
            def set_progress(self, job_id, document):
                raise sqlite3.OperationalError("database is locked")
        self.store = Failing(self.config.database)
        self.worker = Worker(self.config, self.store, build_worker_adapter(self.config, self.store))
        view = job_view(self.execute(sms()))
        self.assertEqual((view["status"], view["progress"]["state"]), ("succeeded", "draft_ready"))
        self.assertEqual(set(stages(view).values()), {"completed"})   # the final document is the job's own write
        self.assertEqual(len(self.runs()), 1)

    def test_a_broken_reporter_never_costs_the_job(self):
        class Broken(Reporter):
            def _write(self):
                raise RuntimeError("boom")
        import service.worker as worker_module
        original = worker_module.Reporter
        worker_module.Reporter = Broken
        try:
            view = job_view(self.execute(sms()))
        finally:
            worker_module.Reporter = original
        self.assertEqual((view["status"], view["progress"]["draft_ready"]), ("succeeded", True))
        self.assertEqual(len(self.runs()), 1)

    def test_a_late_write_cannot_change_a_finished_job(self):
        job = self.execute(sms())
        before = self.view(job["id"])["progress"]
        self.assertFalse(self.store.set_progress(job["id"], json.dumps({"stages": []})))
        self.assertEqual(self.view(job["id"])["progress"], before)


class Compatibility(Live):
    def test_the_old_fields_are_unchanged_and_progress_is_added(self):
        view = job_view(self.execute(sms()))
        self.assertEqual(set(view), OLD_KEYS | {"progress"})
        self.assertEqual((view["status"], view["finished"], view["result"]["outcome"]),
                         ("succeeded", True, "preview_verified"))

    def test_a_queued_job_shows_its_stages_pending(self):
        view = job_view(self.submit(sms()))
        self.assertEqual(stages(view), {"validation": "completed", **{name: "pending" for name in CAMPAIGN}})
        self.assertEqual((view["progress"]["state"], view["progress"]["attempt"]), ("queued", 0))

    def test_a_job_from_before_progress_existed(self):
        job = self.execute(sms())
        with sqlite3.connect(self.config.database) as db:
            db.execute("DELETE FROM progress")
        view = self.view(job["id"])
        self.assertEqual((view["progress"]["state"], view["progress"]["draft_ready"], view["progress"]["stages"]),
                         ("draft_ready", True, None))

    def test_the_document_is_bounded(self):
        job = self.execute(body(campaign=campaign_part(name="fails-clean")))
        with sqlite3.connect(self.config.database) as db:
            (size,) = db.execute("SELECT length(document) FROM progress WHERE job_id = ?", (job["id"],)).fetchone()
        self.assertLess(size, 4096)


class Fallback(FallbackCase):
    """Script, then the agent in a fresh browser: a new attempt whose stages start again."""

    def test_the_agent_is_a_new_attempt_and_its_result_verifies_the_stages(self):
        job = self.execute()                                   # the script fails at Audience, the agent finishes
        view = job_view(job)
        progress = view["progress"]
        self.assertEqual((view["status"], progress["state"], progress["draft_ready"]),
                         ("succeeded", "draft_ready", True))
        self.assertEqual((progress["engine"], progress["attempt"], progress["fallback"]),
                         ("agent", 2, {"invoked": True, "reason": "script_failed_before_saving"}))
        self.assertEqual([(a["attempt"], a["engine"], a["status"], a["last_verified_stage"], a["stage_reporting"])
                          for a in progress["attempts"]],
                         [(1, "script", "failed", "setup", "live"),
                          (2, "agent", "succeeded", "preview_verified", "on_completion")])
        self.assertEqual(set(stages(view).values()), {"completed"})

    def test_a_failed_agent_shows_no_stage_it_did_not_verify(self):
        view = job_view(self.execute(does="agent-fails"))
        self.assertEqual(view["status"], "failed")
        self.assertEqual(stages(view), {
            "validation": "completed", "login": "skipped", "setup": "failed", "audience": "skipped",
            "content": "skipped", "schedule": "skipped", "preview_verified": "skipped", "draft_completed": "skipped"})
        self.assertEqual(view["progress"]["attempts"][1]["status"], "failed")

    def test_no_fallback_is_shown_with_its_reason(self):
        view = job_view(self.execute("fails-after-save"))
        self.assertEqual(view["progress"]["fallback"], {"invoked": False, "reason": "reconciliation_required"})
        self.assertEqual(view["progress"]["engine"], "script")

    def test_while_the_agent_runs_the_script_stages_are_not_carried_over(self):
        store = Store(self.config.database)
        job, _ = __import__("service.submission").submission.Submitter(self.config, store).submit(
            "campaign_sms", sms("x"), "key-agent-0001")
        claimed = store.claim()
        progress = Reporter(store, claimed)
        progress.begin()
        progress.engine_started("script", "campaign_sms")
        for name in ("login", "setup", "audience"):
            progress.mark(name, "completed")
        progress.engine_finished("campaign_sms", "failed", {"last_verified_stage": "audience"},
                                 {"stage": "content"})
        progress.fallback(True, "script_failed_before_saving")
        progress.engine_started("agent", "campaign_sms")
        view = job_view(store.get(job["id"]))
        self.assertEqual({stages(view)[name] for name in CAMPAIGN}, {"pending"})
        self.assertEqual((view["progress"]["engine"], view["progress"]["attempt"], view["progress"]["current_stage"],
                          view["progress"]["last_verified_stage"], view["progress"]["stage_reporting"]),
                         ("agent", 2, None, "validation", "on_completion"))
        self.assertEqual(view["progress"]["attempts"][0]["last_verified_stage"], "audience")
