"""The HTTP layer, on a real server on the loopback interface, with the fake engines."""
import json
import threading
import time
import unittest
import urllib.error
import urllib.request

try:
    import uvicorn

    from service.api import create_app
except ImportError:
    uvicorn = None

from service.script_adapter import ScriptAdapter
from service.store import Store
from service.tests.support import make_config, segment, sms
from service.worker import Worker

KEY = "k" * 40


@unittest.skipIf(uvicorn is None, "FastAPI is not installed here; it is in the service image")
class Api(unittest.TestCase):
    def setUp(self):
        self.config = make_config(self)
        self.store = Store(self.config.database)
        self.worker = Worker(self.config, self.store, ScriptAdapter(self.config))
        server = uvicorn.Server(uvicorn.Config(create_app(self.config, KEY), host="127.0.0.1", port=0, log_level="error"))
        thread = threading.Thread(target=server.run)
        thread.start()

        def stop():
            server.should_exit = True
            thread.join(10)
        self.addCleanup(stop)
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        self.base = "http://127.0.0.1:%d" % server.servers[0].sockets[0].getsockname()[1]

    def call(self, path, body=None, token=KEY, key="request-0001", method=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        if key:
            headers["Idempotency-Key"] = key
        request = urllib.request.Request(self.base + path, body, headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                raw, code, found = response.read(), response.status, response.headers
        except urllib.error.HTTPError as exc:
            with exc:
                raw, code, found = exc.read(), exc.code, exc.headers
        return code, (json.loads(raw) if "json" in found.get("Content-Type", "") else raw.decode()), found

    def test_health_follows_the_worker(self):
        self.assertEqual(self.call("/health", token=None)[0], 503)
        self.store.beat()
        code, body, _ = self.call("/health", token=None)
        self.assertEqual((code, body), (200, {"status": "ok", "worker": "running", "execution_mode": "live"}))

    def test_docs_and_schema_need_no_key(self):
        code, html, _ = self.call("/docs", token=None)
        self.assertEqual((code, "swagger" in html.lower()), (200, True))
        spec = self.call("/openapi.json", token=None)[1]
        self.assertEqual(set(spec["paths"]), {"/make_segment", "/make_campaign_sms", "/make_campaign_whatsapp",
                                              "/make_campaign_rcs", "/jobs/{job_id}", "/health"})
        post = spec["paths"]["/make_campaign_sms"]["post"]
        # Campaign-only or combined (docs/WORKFLOW.md)
        only, combined = post["requestBody"]["content"]["application/json"]["schema"]["oneOf"]
        self.assertIn("campaign_name", only["properties"])
        self.assertEqual(set(combined["required"]), {"channel", "segment", "campaign"})
        self.assertIn("campaign_name", combined["properties"]["campaign"]["properties"])
        self.assertIn("list_name", spec["paths"]["/make_segment"]["post"]["requestBody"]["content"][
            "application/json"]["schema"]["properties"])
        self.assertIn("Idempotency-Key", [p["name"] for p in post["parameters"]])
        self.assertTrue(post["security"])

    def test_a_key_is_required(self):
        for token in (None, "wrong" * 8, KEY + "x"):
            for path, body in (("/make_campaign_sms", sms()), ("/jobs/x", None)):
                with self.subTest(token=token, path=path):
                    code, answer, headers = self.call(path, body, token=token)
                    self.assertEqual((code, answer["error"]["code"], headers["WWW-Authenticate"]),
                                     (401, "unauthorized", "Bearer"))
        self.assertEqual(self.store.list(), [])

    def test_submit_run_and_poll(self):
        for path, body, key in (("/make_campaign_sms", sms(), "request-sms"), ("/make_segment", segment(), "request-seg")):
            with self.subTest(path=path):
                code, job, headers = self.call(path, body, key=key)
                self.assertEqual((code, job["status"], headers["Location"]), (202, "queued", "/jobs/" + job["job_id"]))
                self.worker.run_one()
                code, job, _ = self.call("/jobs/" + job["job_id"])
                self.assertEqual((code, job["status"], job["finished"]), (200, "succeeded", True))

    def test_combined_request_runs_as_one_job_with_its_phases(self):
        from service.tests.test_workflow import body
        from service.workflow import build_worker_adapter
        code, job, _ = self.call("/make_campaign_whatsapp", body("whatsapp"), key="request-combined")
        self.assertEqual((code, job["operation"], job["workflow"]["phase"]), (202, "workflow_whatsapp", "validation"))
        Worker(self.config, self.store, build_worker_adapter(self.config, self.store)).run_one()
        code, job, _ = self.call("/jobs/" + job["job_id"])
        self.assertEqual((code, job["status"], job["result"]["outcome"]), (200, "succeeded", "preview_verified"))
        self.assertEqual({k: v["status"] for k, v in job["workflow"]["phases"].items()},
                         {"segment": "succeeded", "campaign": "succeeded"})
        progress = job["progress"]                  # docs/API.md "Progress"
        self.assertEqual((progress["state"], progress["draft_ready"], progress["published"]), ("draft_ready", True, False))
        self.assertEqual([s["name"] for s in progress["stages"] if s["status"] == "completed"],
                         ["validation", "segment", "segment_upload_accepted", "login", "setup", "audience", "content",
                          "schedule", "preview_verified", "draft_completed"])
        code, answer, _ = self.call("/make_campaign_whatsapp", body("whatsapp"), key="request-combined-2")
        self.assertEqual((code, answer["error"]["code"]), (409, "name_already_submitted"))

    def test_every_campaign_endpoint_accepts_its_channel(self):
        for channel in ("sms", "whatsapp", "rcs"):
            code = self.call("/make_campaign_" + channel, sms(channel=channel), key="request-" + channel)[0]
            self.assertEqual(code, 202)

    def test_repeat(self):
        first = self.call("/make_campaign_sms", sms())
        second = self.call("/make_campaign_sms", sms())
        self.assertEqual((second[0], second[1]["job_id"]), (202, first[1]["job_id"]))
        self.assertEqual((first[2]["Idempotent-Replayed"], second[2]["Idempotent-Replayed"]), ("false", "true"))
        code, answer, _ = self.call("/make_campaign_sms", sms("Other"))
        self.assertEqual((code, answer["error"]["job_id"]), (409, first[1]["job_id"]))

    def test_errors(self):
        for wanted, path, body, key in ((400, "/make_campaign_sms", sms(), None), (400, "/make_campaign_sms", b"{", "request-1"),
                                        (422, "/make_campaign_sms", sms("invalid"), "request-1"),
                                        (422, "/make_campaign_rcs", sms(), "request-1"),
                                        (413, "/make_campaign_sms", b" " * 70000, "request-1"),
                                        (404, "/jobs/unknown", None, None), (404, "/nothing", None, None)):
            with self.subTest(path=path, wanted=wanted):
                code, answer, _ = self.call(path, body, key=key)
                self.assertEqual(code, wanted)
                self.assertTrue(answer["error"]["code"])

    def test_unexpected_error_reveals_nothing(self):
        self.config.database.write_bytes(b"not a database" * 200)
        code, answer, _ = self.call("/jobs/x")
        self.assertEqual((code, answer["error"]["code"]), (500, "internal_error"))
        self.assertNotIn("sqlite", json.dumps(answer).lower())


if __name__ == "__main__":
    unittest.main()
