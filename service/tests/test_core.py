"""Job store, submission, engine adapter and worker, against fake engines (no network, no browser)."""
import json
import os
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from service import admin
from service.adapters import Outcome
from service.config import Config
from service.script_adapter import ScriptAdapter
from service.store import Store
from service.submission import Rejected, Submitter
from service.tests.support import make_config, segment, sms
from service.worker import Worker, WorkerAlreadyRunning

KEY = "test-key-0001"


class Case(unittest.TestCase):
    def build(self, **changes):
        self.config = make_config(self, **changes)
        self.home = Path(self.config.engine_env["HOME"])
        self.store = Store(self.config.database)
        self.submitter = Submitter(self.config, self.store)
        self.worker = Worker(self.config, self.store, ScriptAdapter(self.config))

    def setUp(self):
        self.build()

    def rejected(self, *args):
        with self.assertRaises(Rejected) as caught:
            self.submitter.submit(*args)
        return caught.exception

    def runs(self):
        log = self.home / "engine-runs.log"
        return log.read_text().splitlines() if log.exists() else []

    def execute(self, operation="campaign_sms", body=None, key=KEY):
        job, _ = self.submitter.submit(operation, body or sms(), key)
        self.assertTrue(self.worker.run_one())
        return self.store.get(job["id"])


class Submission(Case):
    def test_accepted_request_is_a_queued_job_on_disk(self):
        job, replayed = self.submitter.submit("campaign_sms", sms(), KEY)
        self.assertFalse(replayed)
        self.assertEqual(Store(self.config.database).get(job["id"])["status"], "queued")
        self.assertEqual(self.runs(), [])

    def test_same_key_and_payload_returns_the_same_job(self):
        first, _ = self.submitter.submit("campaign_sms", sms(), KEY)
        spaced = json.dumps(json.loads(sms()), indent=3, sort_keys=True).encode()
        second, replayed = self.submitter.submit("campaign_sms", spaced, KEY)
        self.assertEqual((second["id"], replayed), (first["id"], True))

    def test_same_key_with_another_payload_is_refused(self):
        self.submitter.submit("campaign_sms", sms(), KEY)
        error = self.rejected("campaign_sms", sms("Other"), KEY)
        self.assertEqual((error.status, error.code), (409, "idempotency_key_reused"))

    def test_same_key_on_another_endpoint_is_refused(self):
        self.submitter.submit("campaign_sms", sms(), KEY)
        self.assertEqual(self.rejected("segment", segment(), KEY).code, "idempotency_key_reused")

    def test_replay_still_works_when_the_payload_no_longer_validates(self):
        job, _ = self.submitter.submit("campaign_sms", sms(), KEY)
        (self.config.script_dir / "run.py").write_text("raise SystemExit(2)")
        self.assertEqual(self.submitter.submit("campaign_sms", sms(), KEY)[0]["id"], job["id"])

    def test_another_key_for_the_same_name_is_refused_and_names_the_job(self):
        job, _ = self.submitter.submit("campaign_sms", sms("Diwali Sale"), KEY)
        error = self.rejected("campaign_sms", sms(" diwali  sale "), "another-key-1")
        self.assertEqual((error.status, error.code, error.job_id), (409, "name_already_submitted", job["id"]))

    def test_concurrent_identical_requests_make_one_job(self):
        ids, errors = set(), []

        def go():
            try:
                ids.add(self.submitter.submit("campaign_sms", sms(), KEY)[0]["id"])
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target=go) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual((len(ids), errors), (1, []))

    def test_engine_validation_messages_reach_the_caller(self):
        error = self.rejected("campaign_sms", sms("invalid"), KEY)
        self.assertEqual((error.status, error.details), (422, ["tags: must be a JSON array"]))

    def test_validator_crash_is_a_server_error_not_a_payload_error(self):
        (self.config.script_dir / "run.py").write_text("raise SystemExit(2)")
        self.assertEqual(self.rejected("campaign_sms", sms(), KEY).status, 503)

    def test_wrong_channel_for_the_endpoint(self):
        self.assertEqual(self.rejected("campaign_rcs", sms(), KEY).status, 422)

    def test_malformed_bodies(self):
        for body in (b"", b"{", b"[]", b'{"a":1,"a":2}', b'{"a":NaN}', b"\xff", b"[" * 5000):
            with self.subTest(body=body[:12]):
                self.assertEqual(self.rejected("campaign_sms", body, KEY).status, 400)

    def test_bad_idempotency_keys(self):
        for key in (None, "", "short", "x" * 129, "has space in it"):
            with self.subTest(key=key):
                self.assertEqual(self.rejected("campaign_sms", sms(), key).status, 400)

    def test_full_queue(self):
        self.build(max_queued=1)
        self.submitter.submit("campaign_sms", sms("A"), KEY)
        self.assertEqual(self.rejected("campaign_sms", sms("B"), "another-key-1").status, 503)

    def test_s3_prefix_allowlist(self):
        self.build(s3_prefixes=("s3://ok/in/",))
        self.assertEqual(self.rejected("segment", segment(s3_uri="s3://other/in/a.csv"), KEY).status, 422)
        self.submitter.submit("segment", segment(s3_uri="s3://ok/in/a.csv"), KEY)


class Execution(Case):
    def test_campaign_success_is_preview_only(self):
        job = self.execute()
        self.assertEqual(job["status"], "succeeded")
        self.assertEqual(job["result"]["outcome"], "preview_verified")
        self.assertIs(job["result"]["published"], False)
        self.assertEqual(job["result"]["observed_campaign_id"], "123")
        self.assertTrue(job["started_at"] and job["finished_at"])

    def test_segment_success_does_not_claim_processing(self):
        job = self.execute("segment", segment())
        self.assertEqual((job["status"], job["result"]["outcome"]), ("succeeded", "upload_submitted"))
        self.assertEqual(job["result"]["contact_processing"], "not_verified")
        self.assertIn("--stop-after complete --confirm-create", self.runs()[0])

    def test_campaign_command_stops_at_preview(self):
        self.execute()
        self.assertIn("--stop-after preview", self.runs()[0])

    def test_result_holds_no_private_detail(self):
        for operation, body in (("segment", segment()), ("campaign_sms", sms("fails-clean"))):
            text = json.dumps({k: v for k, v in self.execute(operation, body, "key-" + operation).items() if k != "payload"},
                              default=str)
            for secret in ("private-bucket", "/opt/", "jane@corp.in", "9876543210", str(self.home)):
                self.assertNotIn(secret, text)

    def test_status_of_each_engine_ending(self):
        expected = {"fails-clean": "failed", "in-use": "failed", "fails-after-save": "needs_reconciliation",
                    "fails-uncertain-edit": "needs_reconciliation", "uncertain": "needs_reconciliation",
                    "no-result": "needs_reconciliation", "wrong-payload": "needs_reconciliation",
                    "wrong-code": "needs_reconciliation", "partial-success": "needs_reconciliation"}
        for operation, make in (("campaign_sms", sms), ("segment", segment)):
            for name, status in expected.items():
                if operation == "segment" and name == "partial-success" or operation != "segment" and name == "in-use":
                    continue
                with self.subTest(operation=operation, name=name):
                    self.assertEqual(self.execute(operation, make(name), f"key-{operation}-{name}")["status"], status)

    def test_uncertain_job_keeps_its_name_and_never_runs_again(self):
        job = self.execute(body=sms("uncertain"))
        self.assertFalse(self.worker.run_one())
        self.assertEqual(self.rejected("campaign_sms", sms("uncertain"), "another-key-1").job_id, job["id"])
        self.assertEqual(len(self.runs()), 1)

    def test_clean_failure_frees_the_name_for_a_new_key(self):
        self.execute(body=sms("fails-clean"))
        self.submitter.submit("campaign_sms", sms("fails-clean"), "another-key-1")

    def test_timeout_interrupts_the_engine(self):
        self.build(timeout=1.0)
        job = self.execute(body=sms("slow"))
        self.assertEqual((job["status"], job["error"]["code"]), ("needs_reconciliation", "timeout"))

    def test_engine_that_ignores_the_signal_is_killed(self):
        self.build(timeout=1.0, grace=0.5)
        self.assertEqual(self.execute(body=sms("stubborn"))["status"], "needs_reconciliation")

    def test_engine_that_cannot_start_is_a_clean_failure(self):
        job, _ = self.submitter.submit("campaign_sms", sms(), KEY)
        broken = make_config(self, engine_python="/nonexistent/python")
        Worker(self.config, self.store, ScriptAdapter(broken)).run_one()
        self.assertEqual(self.store.get(job["id"])["status"], "failed")

    def test_adapter_crash_needs_reconciliation(self):
        class Broken:
            def execute(self, job, directory, stopping):
                raise RuntimeError("secret detail")
        job, _ = self.submitter.submit("campaign_sms", sms(), KEY)
        Worker(self.config, self.store, Broken()).run_one()
        job = self.store.get(job["id"])
        self.assertEqual(job["status"], "needs_reconciliation")
        self.assertNotIn("secret detail", json.dumps(job["error"]))

    def test_any_adapter_can_be_dispatched(self):
        class Other:
            def execute(self, job, directory, stopping):
                return Outcome("succeeded", {"outcome": "x"}, None)
        job, _ = self.submitter.submit("campaign_sms", sms(), KEY)
        Worker(self.config, self.store, Other()).run_one()
        self.assertEqual(self.store.get(job["id"])["result"], {"outcome": "x"})


class LoginRecovery(Case):
    """The engine restarts its own browser; the service sees one run of one job."""
    def test_attempts_are_reported_on_the_original_job(self):
        job = self.execute(body=sms("recovered"))
        self.assertEqual((job["status"], job["idempotency_key"], len(self.runs())), ("succeeded", KEY, 1))
        self.assertEqual(self.store.count("succeeded"), 1)
        self.assertEqual(job["result"]["browser_attempts"], [
            {"attempt": 1, "outcome": "landing_unavailable", "reason": "unexpected_landing_page",
             "landing_url": "host.test/app/dashboard", "direct_navigation": "failed", "duration_ms": 900},
            {"attempt": 2, "outcome": "landing_verified", "reason": None, "landing_url": None,
             "direct_navigation": None, "duration_ms": 800}])

    def test_exhausted_attempts_are_a_clean_failure(self):
        job = self.execute(body=sms("never-landed"))
        self.assertEqual((job["status"], len(job["result"]["browser_attempts"]), len(self.runs())), ("failed", 3, 1))

    def test_job_stays_running_during_recovery(self):
        seen = []

        class Slow(ScriptAdapter):
            def execute(inner, job, directory, stopping):
                outcome = super().execute(job, directory, stopping)
                seen.append(self.store.get(job["id"])["status"])
                return outcome
        self.worker = Worker(self.config, self.store, Slow(self.config))
        self.execute(body=sms("recovered"))
        self.assertEqual(seen, ["running"])

    def test_unsafe_attempt_details_are_left_out(self):
        job = self.execute(body=sms("odd-attempts"))
        self.assertEqual(job["status"], "succeeded")
        self.assertEqual(job["result"]["browser_attempts"],
                         [{"attempt": 1, "outcome": None, "reason": None, "landing_url": None,
                           "direct_navigation": None, "duration_ms": None}])


class Configuration(unittest.TestCase):
    def load(self, **env):
        with mock.patch.dict(os.environ, env, clear=True):
            return Config.from_env()

    def test_live_mode_needs_complete_s3_prefixes(self):
        for value in (None, "", " , ", "s3://", "s3:///in/", "s3://bucket", "bucket/in/", "s3://ok/in/,s3://bucket"):
            with self.subTest(value=value), self.assertRaises(SystemExit):
                self.load(NETCORE_EXECUTION="live", **({} if value is None else {"NETCORE_SEGMENT_S3_PREFIXES": value}))

    def test_live_mode_with_prefixes(self):
        config = self.load(NETCORE_EXECUTION="live", NETCORE_SEGMENT_S3_PREFIXES="s3://ok/in/, s3://b/")
        self.assertEqual((config.mode, config.s3_prefixes), ("live", ("s3://ok/in/", "s3://b/")))

    def test_validate_mode_needs_none(self):
        self.assertEqual(self.load().s3_prefixes, ())

    def test_recovery_limits_reach_the_engine(self):
        env = {"NETCORE_MAX_BROWSER_ATTEMPTS": "2", "NETCORE_MAX_CREDENTIAL_SUBMISSIONS": "1"}
        self.assertEqual(self.load(**env, OTHER="x").engine_env, env)


class ValidateMode(Case):
    def setUp(self):
        self.build(mode="validate")

    def test_nothing_is_executed(self):
        job = self.execute()
        self.assertEqual((job["status"], job["result"]["outcome"]), ("succeeded", "validated_only"))
        self.assertEqual(self.runs(), [])

    def test_it_does_not_hold_the_name_or_key_for_live(self):
        self.execute()
        live = Submitter(Config(**{**vars(self.config), "mode": "live"}), self.store)
        _, replayed = live.submit("campaign_sms", sms(), KEY)
        self.assertFalse(replayed)

    def test_live_job_left_in_the_queue_is_cancelled(self):
        live = Submitter(Config(**{**vars(self.config), "mode": "live"}), self.store)
        job, _ = live.submit("campaign_sms", sms(), KEY)
        self.worker.run_one()
        self.assertEqual((self.store.get(job["id"])["status"], self.runs()), ("cancelled", []))


class Recovery(Case):
    def test_running_job_is_marked_and_not_redispatched(self):
        job, _ = self.submitter.submit("campaign_sms", sms(), KEY)
        self.store.claim()
        self.worker.recover()
        self.assertFalse(self.worker.run_one())
        job = self.store.get(job["id"])
        self.assertEqual((job["status"], job["error"]["code"]), ("needs_reconciliation", "service_interrupted"))
        self.assertEqual(self.runs(), [])

    def test_queued_job_survives_and_runs(self):
        job, _ = self.submitter.submit("campaign_sms", sms(), KEY)
        self.worker.recover()
        self.worker.run_one()
        self.assertEqual(self.store.get(job["id"])["status"], "succeeded")

    def test_only_one_worker(self):
        with self.worker.lock():
            with self.assertRaises(WorkerAlreadyRunning):
                with Worker(self.config, self.store, None).lock():
                    pass

    def test_stop_interrupts_the_engine_and_starts_nothing_more(self):
        first, _ = self.submitter.submit("campaign_sms", sms("slow"), KEY)
        second, _ = self.submitter.submit("campaign_sms", sms(), "another-key-1")
        thread = threading.Thread(target=self.worker.run)
        thread.start()
        deadline = time.monotonic() + 10
        while not (self.home / "engine-started").exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.worker.stop()
        thread.join(15)
        self.assertFalse(thread.is_alive())
        self.assertEqual(self.store.get(first["id"])["status"], "needs_reconciliation")
        self.assertEqual(self.store.get(second["id"])["status"], "queued")

    def test_heartbeat_continues_during_a_job(self):
        self.build(timeout=2.5)
        self.execute(body=sms("slow"))
        self.assertLess(self.store.heartbeat_age(), 2.0)


class Admin(Case):
    def test_resolving_a_job_records_it_and_can_free_the_name(self):
        job = self.execute(body=sms("uncertain"))
        admin.resolve(self.store, job["id"], "failed", "checked: no draft")
        job = self.store.get(job["id"])
        self.assertEqual((job["status"], job["resolution"]["note"]), ("failed", "checked: no draft"))
        self.submitter.submit("campaign_sms", sms("uncertain"), "another-key-1")

    def test_only_jobs_awaiting_reconciliation_can_be_resolved(self):
        job = self.execute()
        with self.assertRaises(ValueError):
            admin.resolve(self.store, job["id"], "failed", "x")


if __name__ == "__main__":
    unittest.main()
