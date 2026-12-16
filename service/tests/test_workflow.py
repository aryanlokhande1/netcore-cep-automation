"""The combined workflow: one parent job, a segment phase and a campaign phase. Fake engines only (no network, no
browser); the last class checks the combined form against the real campaign validator."""
import copy
import json
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

from service import admin
from service.adapters import Outcome
from service.combined import AUDIENCE_TYPE
from service.contracts import OPERATIONS, combined_schema
from service.store import Store
from service.submission import Rejected, Submitter
from service.tests.support import SEGMENT, SMS, make_config, segment, sms
from service.tests.test_fallback import FallbackCase
from service.views import job_view
from service.worker import Worker
from service.workflow import WorkflowAdapter, build_worker_adapter

KEY = "flow-key-0001"
CHANNEL_FIELDS = {"sms": {"content": SMS["content"]},
                  "whatsapp": {"waba": "w", "business_number": "b", "content": {"template_name": "t"},
                               "delivery_controls": {"frequency_cap_enabled": True, "contact_limit_enabled": False}},
                  "rcs": {"bot_name": "b", "content": {"template_name": "t"}}}


def campaign_part(channel="sms", name="Flow campaign", **changes) -> dict:
    part = {"campaign_name": name, "tags": ["t"], "audience": {"exclude_enabled": True, "exclude": ["Old buyers"]},
            "schedule": copy.deepcopy(SMS["schedule"]), "google_analytics_tracking": True, "utm_source": "s",
            "use_case_name": "u", **copy.deepcopy(CHANNEL_FIELDS[channel])}
    return {**part, **changes}


def create_part(list_name="Flow list", **changes) -> dict:
    fields = {k: v for k, v in copy.deepcopy(SEGMENT).items() if k != "operation"}
    return {"mode": "create", **fields, "list_name": list_name, "s3_uri": "s3://private-bucket/in/a.csv", **changes}


def body(channel="sms", segment_part=None, campaign=None, **top) -> bytes:
    return json.dumps({"channel": channel, "segment": segment_part or create_part(),
                       "campaign": campaign or campaign_part(channel), **top}).encode()


def reuse_part(found: dict, **changes) -> dict:
    """The reference a caller copies from an earlier job's result."""
    part = found["result"].get("segment") or found["result"]
    return {"mode": "reuse", "segment_id": part["segment_id"], "list_name": part.get("list_name", "Test list"),
            "list_id": part["list_id"], **changes}


class Flow(unittest.TestCase):
    def build(self, **changes):
        self.config = make_config(self, **changes)
        self.home = Path(self.config.engine_env["HOME"])
        self.store = Store(self.config.database)
        self.submitter = Submitter(self.config, self.store)
        self.worker = Worker(self.config, self.store, build_worker_adapter(self.config, self.store))

    def setUp(self):
        self.build()

    def runs(self):
        log = self.home / "engine-runs.log"
        return [line.split(" --")[0] for line in log.read_text().splitlines()] if log.exists() else []

    def submit(self, data=None, key=KEY, operation="campaign_sms"):
        return self.submitter.submit(operation, data or body(), key)[0]

    def execute(self, data=None, key=KEY, operation="campaign_sms"):
        job = self.submit(data, key, operation)
        self.assertTrue(self.worker.run_one())
        return self.store.get(job["id"])

    def rejected(self, data, key=KEY, operation="campaign_sms"):
        with self.assertRaises(Rejected) as caught:
            self.submitter.submit(operation, data, key)
        return caught.exception

    def folder(self, job, phase):
        return self.config.data_dir / "jobs" / job["id"] / phase


class Validation(Flow):
    def test_combined_requests_are_checked_before_a_job_exists(self):
        good = json.loads(body())
        cases = {
            "unknown top field": {**good, "extra": 1},
            "no segment": {k: v for k, v in good.items() if k != "segment"},
            "no campaign": {k: v for k, v in good.items() if k != "campaign"},
            "unknown mode": {**good, "segment": create_part(mode="append")},
            "create without s3_uri": {**good, "segment": {k: v for k, v in create_part().items() if k != "s3_uri"}},
            "operation in segment": {**good, "segment": create_part(operation="create_list_bulk_upload")},
            "channel twice": {**good, "campaign": {**campaign_part(), "channel": "sms"}},
            "include given": {**good, "campaign": campaign_part(audience={"include": ["X"], "exclude_enabled": False})},
            "no audience": {**good, "campaign": {k: v for k, v in campaign_part().items() if k != "audience"}},
            "reuse without ID": {**good, "segment": {"mode": "reuse", "list_name": "L", "list_id": "1"}},
            "reuse with extra": {**good, "segment": {"mode": "reuse", "segment_id": "a" * 32, "list_name": "L",
                                                     "list_id": "1", "s3_uri": "s3://x/y.csv"}},
            "wrong channel": {**good, "channel": "rcs"},
        }
        for name, payload in cases.items():
            with self.subTest(name):
                error = self.rejected(json.dumps(payload).encode(), key="key-" + name.replace(" ", "-"))
                self.assertEqual((error.status, error.code), (422, "invalid_payload"))
        self.assertEqual((self.store.list(), self.runs()), ([], []))

    def test_engine_messages_name_the_part_they_are_about(self):
        error = self.rejected(body(segment_part=create_part("invalid")))
        self.assertEqual(error.details, ["segment.tags: must be a JSON array"])
        error = self.rejected(body(campaign=campaign_part(name="invalid")))
        self.assertEqual(error.details, ["campaign.tags: must be a JSON array"])

    def test_s3_prefix_allowlist_applies_to_the_segment(self):
        self.build(s3_prefixes=("s3://ok/in/",))
        self.assertEqual(self.rejected(body()).details, ["segment.s3_uri: this location is not allowed"])
        self.submit(body(segment_part=create_part(s3_uri="s3://ok/in/a.csv")))

    def test_unknown_or_mismatched_reuse_is_refused_in_live_mode(self):
        made = self.execute()
        reference = reuse_part(made)
        for name, part in {"unknown": {**reference, "segment_id": "f" * 32},
                           "other list ID": {**reference, "list_id": "78"},
                           "other list name": {**reference, "list_name": "Flow list 2"}}.items():
            with self.subTest(name):
                error = self.rejected(body(segment_part=part, campaign=campaign_part(name="Second")), key="key-" + name
                                      .replace(" ", "-"))
                self.assertEqual(error.status, 422)
                self.assertTrue(error.details[0].startswith("segment."))

    def test_the_engines_get_their_own_payloads_with_every_field_kept(self):
        job = self.execute(body("whatsapp", campaign=campaign_part("whatsapp")), operation="campaign_whatsapp")
        sent = json.loads((self.folder(job, "campaign") / "payload.json").read_bytes())
        expected = {"channel": "whatsapp", **campaign_part("whatsapp")}
        expected["audience"] = {"type": AUDIENCE_TYPE["whatsapp"], "exclude_enabled": True, "exclude": ["Old buyers"],
                                "include": ["Flow list"]}
        self.assertEqual(sent, expected)
        made = json.loads((self.folder(job, "segment") / "payload.json").read_bytes())
        self.assertEqual(made, {"operation": "create_list_bulk_upload", **{k: v for k, v in create_part().items()
                                                                          if k != "mode"}})


class Success(Flow):
    def test_each_channel_creates_the_segment_and_then_the_campaign(self):
        for channel in ("sms", "whatsapp", "rcs"):
            with self.subTest(channel):
                job = self.execute(body(channel, create_part(f"List {channel}"), campaign_part(channel, f"Camp {channel}")),
                                   key=f"key-{channel}-01", operation=f"campaign_{channel}")
                self.assertEqual((job["operation"], job["status"]), (f"workflow_{channel}", "succeeded"))
                result, flow = job["result"], job["workflow"]
                self.assertEqual((result["outcome"], result["published"], result["failure"]),
                                 ("preview_verified", False, None))
                self.assertEqual(result["mutations"], {"segment": "created", "campaign": "draft_saved"})
                self.assertEqual(result["segment"]["list_id"], "77")
                self.assertEqual(result["segment"]["upload_request_id"], "88")
                self.assertIs(result["segment"]["upload_accepted"], True)
                self.assertEqual(result["segment"]["contact_processing"], "not_verified")
                self.assertTrue(result["campaign"]["draft_verified"])
                self.assertEqual(result["campaign"]["observed_campaign_id"], "123")
                self.assertEqual(flow["phase"], "draft_completed")
                self.assertEqual(flow["segment_id"], result["segment"]["segment_id"])
                self.assertEqual({k: v["status"] for k, v in flow["phases"].items()},
                                 {"segment": "succeeded", "campaign": "succeeded"})
        self.assertEqual(self.runs(), ["List sms", "Camp sms", "List whatsapp", "Camp whatsapp", "List rcs", "Camp rcs"])

    def test_the_csv_is_identified_without_its_location(self):
        job = self.execute()
        source = job["result"]["segment"]["source"]
        self.assertEqual((source["object_sha256"], source["etag"], source["version_id"], source["csv_rows"]),
                         ("ab" * 32, '"e1"', "v1", 4))
        self.assertEqual(len(source["s3_uri_sha256"]), 64)
        text = json.dumps(job_view(job))
        for secret in ("private-bucket", "private/key.csv", "/opt/", str(self.home)):
            self.assertNotIn(secret, text)

    def test_a_segment_is_reused_across_channels_without_running_again(self):
        made = self.execute()
        for channel in ("whatsapp", "rcs", "sms"):
            with self.subTest(channel):
                job = self.execute(body(channel, reuse_part(made, list_name="Flow list"),
                                        campaign_part(channel, f"Reuse {channel}")),
                                   key=f"reuse-{channel}-1", operation=f"campaign_{channel}")
                self.assertEqual(job["status"], "succeeded")
                part = job["result"]["segment"]
                self.assertEqual((part["mode"], part["reference_check"], part["source_job_id"], part["list_id"]),
                                 ("reuse", "verified", made["id"], "77"))
                self.assertEqual(job["result"]["mutations"], {"segment": "none", "campaign": "draft_saved"})
                self.assertEqual(job["workflow"]["phases"]["segment"]["status"], "reused")
                sent = json.loads((self.folder(job, "campaign") / "payload.json").read_bytes())
                self.assertEqual(sent["audience"]["include"], ["Flow list"])
        self.assertEqual(self.runs(), ["Flow list", "Flow campaign", "Reuse whatsapp", "Reuse rcs", "Reuse sms"])

    def test_validate_mode_checks_both_phases_and_creates_nothing(self):
        self.build(mode="validate")
        job = self.execute()
        self.assertEqual((job["status"], job["result"]["outcome"]), ("succeeded", "validated_only"))
        self.assertEqual({k: v["status"] for k, v in job["workflow"]["phases"].items()},
                         {"segment": "validated", "campaign": "validated"})
        self.assertIsNone(job["result"]["segment"]["segment_id"])
        self.assertEqual(self.runs(), [])

    def test_validate_mode_accepts_a_reference_it_cannot_know(self):
        self.build(mode="validate")
        job = self.execute(body(segment_part={"mode": "reuse", "segment_id": "a" * 32, "list_name": "L",
                                              "list_id": "1"}))
        self.assertEqual(job["status"], "succeeded")
        self.assertEqual(job["result"]["segment"]["reference_check"], "not_checked_in_validate_mode")


class SegmentFailure(Flow):
    def check(self, list_name, status, code, saved):
        job = self.execute(body(segment_part=create_part(list_name)))
        self.assertEqual((job["status"], job["error"]["code"], job["error"]["phase"]), (status, code, "segment"))
        self.assertEqual(job["result"]["failure"]["phase"], "segment")
        self.assertEqual(job["result"]["mutations"], {"segment": saved, "campaign": "none"})
        self.assertIsNone(job["result"]["campaign"])
        self.assertEqual(job["workflow"]["phases"]["campaign"]["status"], "skipped")
        self.assertEqual(self.runs(), [list_name])                  # the campaign never ran
        self.assertFalse(self.folder(job, "campaign").exists())
        return job

    def test_s3_download_failure(self):
        self.check("s3-fails", "failed", "s3_download_failed", "none")

    def test_csv_validation_failure(self):
        self.check("csv-invalid", "failed", "csv_invalid", "none")

    def test_failure_before_any_mutation(self):
        job = self.check("fails-clean", "failed", "segment_failed_before_mutation", "none")
        self.assertEqual(job["error"]["stage"], "audience")             # the engine's own detail is kept

    def test_list_name_already_in_netcore(self):
        self.check("in-use", "failed", "list_name_in_use", "none")

    def test_list_created_but_upload_failed_needs_reconciliation(self):
        job = self.check("list-only", "needs_reconciliation", "list_created_upload_failed", "list_created")
        self.assertEqual(job["result"]["reconciliation"], {"required": True, "phases": ["segment"]})
        self.assertIsNone(self.store.segment(job["result"]["segment"]["segment_id"] or "x"))

    def test_uncertain_upload_needs_reconciliation_and_keeps_both_names(self):
        job = self.check("uncertain", "needs_reconciliation", "segment_outcome_uncertain", "possible")
        self.assertFalse(self.worker.run_one())
        self.assertEqual(self.rejected(segment("uncertain"), "other-key-1", "segment").code, "name_already_submitted")
        self.assertEqual(self.rejected(sms("Flow campaign"), "other-key-2").job_id, job["id"])

    def test_a_clean_failure_frees_both_names(self):
        self.check("fails-clean", "failed", "segment_failed_before_mutation", "none")
        self.submit(body(segment_part=create_part("fails-clean")), key="other-key-1")


class CampaignFailure(Flow):
    def test_after_a_new_segment_the_job_is_partial_and_the_segment_is_kept(self):
        job = self.execute(body(campaign=campaign_part(name="fails-clean")))
        self.assertEqual((job["status"], job["error"]["phase"], job["error"]["stage"]), ("partial", "campaign", "audience"))
        self.assertEqual(job["result"]["mutations"], {"segment": "created", "campaign": "none"})
        self.assertFalse(job["result"]["reconciliation"]["required"])
        view = job_view(job)
        self.assertEqual((view["finished"], view["requires_reconciliation"]), (True, False))
        found = self.store.segment(job["result"]["segment"]["segment_id"])
        self.assertEqual((found["job_id"], found["list_id"]), (job["id"], "77"))
        # The campaign name is free for an authorized new attempt that reuses the list; the list name is not.
        retry = self.execute(body(segment_part=reuse_part(job, list_name="Flow list"),
                                  campaign=campaign_part(name="fails-clean")), key="retry-key-1")
        self.assertEqual(retry["result"]["mutations"]["segment"], "none")
        self.assertEqual(self.rejected(segment("Flow list"), "other-key-1", "segment").job_id, job["id"])
        self.assertEqual(self.rejected(body(campaign=campaign_part(name="Other")), "other-key-2").details, None)
        self.assertEqual(self.runs(), ["Flow list", "fails-clean", "fails-clean"])

    def test_after_a_reused_segment_nothing_was_saved(self):
        made = self.execute()
        job = self.execute(body(segment_part=reuse_part(made, list_name="Flow list"),
                                campaign=campaign_part(name="fails-clean")), key="reuse-key-1")
        self.assertEqual((job["status"], job["result"]["mutations"]), ("failed", {"segment": "none", "campaign": "none"}))

    def test_a_draft_that_may_exist_needs_reconciliation(self):
        for name in ("fails-after-save", "uncertain", "fails-uncertain-edit"):
            with self.subTest(name):
                job = self.execute(body(segment_part=create_part(f"L {name}"), campaign=campaign_part(name=name)),
                                   key=f"key-{name}")
                self.assertEqual(job["status"], "needs_reconciliation")
                self.assertEqual(job["result"]["reconciliation"], {"required": True, "phases": ["campaign"]})
                self.assertEqual(job["result"]["mutations"]["segment"], "created")
                self.assertIsNotNone(self.store.segment(job["result"]["segment"]["segment_id"]))
                self.assertEqual(job["workflow"]["phases"]["campaign"]["status"], "needs_reconciliation")

    def test_operator_may_close_a_combined_job_as_partial_only(self):
        job = self.execute(body(campaign=campaign_part(name="uncertain")))
        admin.resolve(self.store, job["id"], "partial", "list exists, no draft")
        self.assertEqual(self.store.get(job["id"])["status"], "partial")
        plain, _ = self.submitter.submit("campaign_sms", sms("uncertain-2"), "plain-key-1")
        self.store.claim()
        self.store.finish(plain["id"], "needs_reconciliation", None, None)
        with self.assertRaises(ValueError):
            admin.resolve(self.store, plain["id"], "partial", "x")


class Evidence(Flow):
    def test_each_phase_keeps_its_own_files_and_payload(self):
        job = self.execute()
        for phase, name in (("segment", "Flow list"), ("campaign", "Flow campaign")):
            folder = self.folder(job, phase)
            payload = (folder / "payload.json").read_bytes()
            result = json.loads((folder / "result.json").read_text())
            self.assertEqual(result["payload_sha256"], __import__("hashlib").sha256(payload).hexdigest())
            self.assertIn(name, payload.decode())
        self.assertFalse((self.config.data_dir / "jobs" / job["id"] / "payload.json").exists())


class Idempotency(Flow):
    def test_same_key_and_request_is_the_same_job(self):
        first = self.submit()
        again, replayed = self.submitter.submit("campaign_sms", json.dumps(json.loads(body()), indent=4).encode(), KEY)
        self.assertEqual((again["id"], replayed), (first["id"], True))

    def test_same_key_for_a_campaign_only_request_is_refused(self):
        self.submit()
        self.assertEqual(self.rejected(sms("Flow campaign")).code, "idempotency_key_reused")

    def test_names_are_held_across_the_endpoints(self):
        job = self.submit()
        cases = {"same request, new key": (body(), "campaign_sms", "campaign_name"),
                 "campaign only, same name": (sms("Flow campaign"), "campaign_sms", "campaign_name"),
                 "same list, other campaign": (body(campaign=campaign_part(name="Other")), "campaign_sms", "list_name"),
                 "standalone segment, same list": (segment("flow  LIST"), "segment", "list_name")}
        for number, (name, (data, operation, field)) in enumerate(cases.items()):
            with self.subTest(name):
                error = self.rejected(data, f"other-key-{number}", operation)
                self.assertEqual((error.status, error.job_id), (409, job["id"]))
                self.assertIn(field, error.message)

    def test_a_campaign_only_job_holds_its_name_against_a_combined_one(self):
        plain, _ = self.submitter.submit("campaign_sms", sms("Flow campaign"), "plain-key-1")
        self.assertEqual(self.rejected(body()).job_id, plain["id"])

    def test_concurrent_identical_requests_make_one_job(self):
        ids, errors = set(), []

        def go():
            try:
                ids.add(self.submit()["id"])
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target=go) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual((len(ids), errors), (1, []))


class Interruption(Flow):
    def test_restart_during_a_phase_is_never_replayed(self):
        job = self.submit()
        self.store.claim()
        self.store.set_phase(job["id"], "segment", "running", {"mode": "create"})
        self.worker.recover()
        self.assertFalse(self.worker.run_one())
        job = self.store.get(job["id"])
        self.assertEqual((job["status"], job["error"]["code"]), ("needs_reconciliation", "service_interrupted"))
        self.assertEqual({k: v["status"] for k, v in job["workflow"]["phases"].items()},
                         {"segment": "interrupted", "campaign": "pending"})
        self.assertEqual(self.runs(), [])

    def test_stop_between_the_phases_keeps_the_segment_and_starts_no_campaign(self):
        flag = {"stop": False}

        class Engines:
            def execute(inner, job, directory, stopping):
                flag["stop"] = True                 # the stop arrives while the segment phase ends
                return Outcome("succeeded", {"outcome": "upload_submitted", "list_id": "77", "list_state": "created",
                                             "upload_state": "submitted"}, None)
        job = self.submit()
        self.store.claim()
        outcome = WorkflowAdapter(self.config, self.store, Engines()).execute(
            self.store.get(job["id"]), self.config.data_dir, lambda: flag["stop"])
        self.assertEqual((outcome.status, outcome.error["code"]), ("partial", "service_stopped"))
        self.assertEqual(self.store.get(job["id"])["workflow"]["phases"]["campaign"]["status"], "skipped")

    def test_stop_during_the_campaign_needs_reconciliation(self):
        job = self.submit(body(campaign=campaign_part(name="slow")))
        thread = threading.Thread(target=self.worker.run)
        thread.start()
        deadline = time.monotonic() + 10
        while not (self.home / "engine-started").exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.worker.stop()
        thread.join(15)
        job = self.store.get(job["id"])
        self.assertEqual((job["status"], job["result"]["mutations"]["segment"]), ("needs_reconciliation", "created"))
        self.assertIsNotNone(self.store.segment(job["result"]["segment"]["segment_id"]))

    def test_an_adapter_crash_closes_the_running_phase(self):
        class Broken:
            def execute(self, job, directory, stopping):
                raise RuntimeError("secret detail")
        job = self.submit()
        worker = Worker(self.config, self.store, build_worker_adapter(self.config, self.store))
        worker.adapter.workflow.engines = Broken()
        worker.run_one()
        job = self.store.get(job["id"])
        self.assertEqual((job["status"], job["workflow"]["phases"]["segment"]["status"]),
                         ("needs_reconciliation", "needs_reconciliation"))


class Compatibility(Flow):
    def test_a_campaign_only_request_runs_as_before(self):
        job = self.execute(sms(), "plain-key-1")
        self.assertEqual((job["operation"], job["status"], job["result"]["outcome"]),
                         ("campaign_sms", "succeeded", "preview_verified"))
        self.assertNotIn("workflow", job_view(job))
        self.assertNotIn("segment", job["result"])
        self.assertEqual(self.runs(), ["Test SMS"])

    def test_a_standalone_segment_is_registered_and_reusable(self):
        made = self.execute(segment(), "plain-key-1", "segment")
        self.assertEqual((made["status"], made["result"]["outcome"]), ("succeeded", "upload_submitted"))
        found = self.store.segment(made["result"]["segment_id"])
        self.assertEqual((found["list_name"], found["list_id"], found["record"]["source"]["object_sha256"]),
                         ("Test list", "77", "ab" * 32))
        job = self.execute(body(segment_part=reuse_part(made)))
        self.assertEqual((job["status"], job["result"]["segment"]["source_job_id"]), ("succeeded", made["id"]))

    def test_a_validate_mode_segment_is_not_registered(self):
        self.build(mode="validate")
        made = self.execute(segment(), "plain-key-1", "segment")
        self.assertNotIn("segment_id", made["result"])

    def test_the_schema_shows_both_forms(self):
        for operation in ("campaign_sms", "campaign_whatsapp", "campaign_rcs"):
            schema = combined_schema(operation)
            self.assertEqual(set(schema["required"]), {"channel", "segment", "campaign"})
            self.assertNotIn("include", schema["properties"]["campaign"]["properties"]["audience"]["properties"])
            example = OPERATIONS[operation].combined_example
            self.assertEqual((example["channel"], example["segment"]["mode"]), (OPERATIONS[operation].value, "create"))


class Fallback(FallbackCase):
    """The agent may finish the campaign after a new segment, by the unchanged rules for the campaign alone."""
    def setUp(self):
        super().setUp()
        self.store = Store(self.config.database)
        self.submitter = Submitter(self.config, self.store)
        self.worker = Worker(self.config, self.store, build_worker_adapter(self.config, self.store))

    def flow(self, campaign_name):
        job, _ = self.submitter.submit("campaign_sms", body(campaign=campaign_part(name=campaign_name)), KEY)
        self.worker.run_one()
        return self.store.get(job["id"])

    def test_eligible_campaign_failure_after_a_new_segment_falls_back(self):
        job = self.flow("fails-clean")
        self.assertEqual(job["status"], "succeeded")
        campaign = job["result"]["campaign"]
        self.assertEqual((campaign["engine"], campaign["fallback"]), ("agent", {"used": True,
                                                                               "reason": "script_failed_before_saving"}))
        self.assertEqual(job["result"]["mutations"], {"segment": "created", "campaign": "draft_saved"})
        folder = self.config.data_dir / "jobs" / job["id"]
        segment_record = json.loads((folder / "segment" / "execution.json").read_text())
        self.assertEqual(segment_record["fallback"]["used"], False)
        self.assertTrue((folder / "campaign" / "agent-result.json").exists())
        self.assertFalse((folder / "segment" / "agent-result.json").exists())

    def test_no_fallback_after_a_draft_may_exist(self):
        job = self.flow("fails-after-save")
        self.assertEqual(job["status"], "needs_reconciliation")
        self.assertEqual(job["result"]["campaign"]["fallback"], {"used": False, "reason": "reconciliation_required"})
        self.assertEqual(job["result"]["mutations"]["segment"], "created")


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = next(p for p in (ROOT / "script", ROOT / "engines" / "script") if (p / "run.py").is_file())
IMAGE_PYTHON = Path("/opt/venv/script/bin/python")
PYTHON = str(IMAGE_PYTHON) if IMAGE_PYTHON.exists() else sys.executable
HAS_SEGMENT = subprocess.run([PYTHON, "-c", "import playwright, boto3"], capture_output=True).returncode == 0


class RealValidators(unittest.TestCase):
    """The generated payloads against the engines' own validators (validate mode, no browser)."""
    def setUp(self):
        self.config = make_config(self, mode="validate", engine_python=PYTHON, script_dir=SCRIPT,
                                  segment_dir=ROOT / "segment")
        self.store = Store(self.config.database)
        self.submitter = Submitter(self.config, self.store)

    def test_every_channel_with_a_reused_segment(self):
        reference = {"mode": "reuse", "segment_id": "a" * 32, "list_name": "Flow list", "list_id": "1"}
        for channel in ("sms", "whatsapp", "rcs"):
            with self.subTest(channel):
                campaign = campaign_part(channel)
                if channel == "rcs":
                    campaign["schedule"]["ttl"] = "preserve_default"
                job, _ = self.submitter.submit(f"campaign_{channel}", body(channel, reference, campaign), f"key-{channel}1")
                Worker(self.config, self.store, build_worker_adapter(self.config, self.store)).run_one()
                self.assertEqual(self.store.get(job["id"])["status"], "succeeded")
                bad = campaign_part(channel, tags=[])
                with self.assertRaises(Rejected) as caught:
                    self.submitter.submit(f"campaign_{channel}", body(channel, reference, bad), f"bad-{channel}1")
                self.assertTrue(all(d.startswith("campaign.") for d in caught.exception.details))

    def test_examples_are_refused_until_filled_in(self):
        for operation in ("campaign_sms", "campaign_whatsapp", "campaign_rcs"):
            example = OPERATIONS[operation].combined_example
            example["segment"] = {"mode": "reuse", "segment_id": "a" * 32, "list_name": "L", "list_id": "1"}
            with self.subTest(operation), self.assertRaises(Rejected) as caught:
                self.submitter.submit(operation, json.dumps(example).encode(), "key-" + operation)
            self.assertEqual(caught.exception.status, 422)

    @unittest.skipUnless(HAS_SEGMENT, "the segment validator needs the image's script environment")
    def test_a_new_segment_with_the_real_segment_validator(self):
        part = create_part(list_description="d", default_values={}, s3_uri="s3://b/k.csv")
        job, _ = self.submitter.submit("campaign_sms", body(segment_part=part), KEY)
        Worker(self.config, self.store, build_worker_adapter(self.config, self.store)).run_one()
        self.assertEqual(self.store.get(job["id"])["status"], "succeeded")


if __name__ == "__main__":
    unittest.main()
