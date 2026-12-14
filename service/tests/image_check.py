"""Integration checks of the built fallback image: API, worker, both engines and the fallback between them.

Run inside the image, without a network (docs/FALLBACK.md). It refuses to run where Netcore could be reached:
    python -m unittest -v service.tests.image_check
The name does not start with test_, so ordinary discovery leaves it out.
"""
import json
import os
import subprocess
import tempfile
import time
import unittest
import urllib.request
from dataclasses import replace
from pathlib import Path
from unittest import mock

from service.config import Config
from service.contracts import OPERATIONS
from service.fallback import FallbackAdapter, build_adapter
from service.store import Store
from service.submission import Submitter
from service.tests.support import segment, sms
from service.tests.test_contracts import VALID
from service.tests.test_fallback import FallbackCase
from service.worker import Worker

ROOT = Path("/opt/netcore")
SCRIPT, AGENT, SERVICE = (Path(f"/opt/venv/{name}/bin/python") for name in ("script", "agent", "service"))
ALL = "campaign_rcs,campaign_whatsapp,campaign_sms,segment"
KEY = "k" * 40
AGENT_ENV = ("PATH", "LANG", "TZ", "PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE", "PLAYWRIGHT_BROWSERS_PATH",
             "CHROMIUM_EXECUTABLE_PATH", "TIKTOKEN_CACHE_DIR", "NETCORE_SKILL_HISTORY_DIR")


def setUpModule():
    routes = Path("/proc/net/route").read_text().splitlines()[1:]
    secrets = [p for p in ("script_env", "agent_env") if Path("/run/secrets", p).exists()]
    if routes or secrets:
        raise AssertionError("run this with --network none and without secrets")


def output(python, code, folder):
    return subprocess.run([str(python), "-c", code], cwd=folder, capture_output=True, text=True, timeout=180)


class Dependencies(unittest.TestCase):
    def test_every_program_is_there(self):
        for path in (SCRIPT, AGENT, SERVICE, os.environ["CHROMIUM_EXECUTABLE_PATH"], "/usr/local/bin/netcore-xvfb"):
            self.assertTrue(os.access(path, os.X_OK), path)
        found = output(SCRIPT, "from playwright.sync_api import sync_playwright as s\n"
                               "with s() as p: print(p.chromium.executable_path)", ROOT)
        self.assertTrue(os.access(found.stdout.strip(), os.X_OK), found.stderr)

    def test_engines_import(self):
        for python, code, folder in (
                (SCRIPT, "import run, campaign, netcore; campaign.RCS_MEDIUM; netcore.induced_failure", ROOT / "script"),
                (AGENT, "import modules.campaign_job, modules.rcs.workflow, modules.segment.workflow,"
                        " modules.sms.campaign_channel, modules.whatsapp.campaign_channel", ROOT / "agent")):
            done = output(python, code, folder)
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])

    def test_the_agent_takes_every_payload_the_script_takes(self):
        for operation in ("campaign_rcs", "campaign_whatsapp", "campaign_sms"):
            code = ("import json\nfrom modules.rcs.job import job_channel\n"
                    f"p = json.loads({json.dumps(VALID[operation])!r})\nc = job_channel(p, 'f' * 64)\n"
                    "assert p['campaign_name'] in c.contract.render(c.contract_values(p))")
            done = output(AGENT, code, ROOT / "agent")
            self.assertEqual(done.returncode, 0, f"{operation}: {done.stderr[-2000:]}")


class Configuration(unittest.TestCase):
    def config(self, **env):
        with mock.patch.dict(os.environ, env):
            return Config.from_env()

    def test_fallback_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            config = replace(self.config(NETCORE_AGENT_FALLBACK=ALL, NETCORE_MAX_CREDENTIAL_SUBMISSIONS="3"),
                             data_dir=Path(folder))
            self.assertEqual(len(config.fallback), 4)
            self.assertEqual(config.engine_env["NETCORE_MAX_CREDENTIAL_SUBMISSIONS"], "2")
            self.assertTrue(os.access(config.agent_python, os.X_OK) and (config.agent_dir / "modules").is_dir())
            self.assertIsInstance(build_adapter(config), FallbackAdapter)
        self.assertEqual(self.config(NETCORE_AGENT_FALLBACK="").fallback, ())
        with self.assertRaises(SystemExit):
            self.config(NETCORE_AGENT_FALLBACK="everything")


class Service(unittest.TestCase):
    """The API and the worker as the containers start them, with the real script engine. Payload checks only."""

    def call(self, path, body=None):
        headers = {"Authorization": "Bearer " + KEY, "Content-Type": "application/json", "Idempotency-Key": "check-" + path[1:]}
        with urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8080" + path, body, headers), timeout=60) as r:
            return json.load(r)

    def wait(self, check, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                if value := check():
                    return value
            except OSError:
                pass
            time.sleep(0.3)
        self.fail("timed out")

    def test_api_worker_and_script_engine(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        (folder / "key").write_text(KEY)
        env = {**os.environ, "NETCORE_SERVICE_DATA": str(folder / "data"), "NETCORE_API_KEY_FILE": str(folder / "key"),
               "NETCORE_EXECUTION": "validate", "NETCORE_AGENT_FALLBACK": ALL, "NETCORE_SEGMENT_S3_PREFIXES": "s3://b/"}
        for name in ("worker", "api"):
            process = subprocess.Popen(["netcore-service", name], env=env)
            self.addCleanup(process.wait, 30)
            self.addCleanup(process.terminate)
        self.assertEqual(self.wait(lambda: self.call("/health"), 60)["execution_mode"], "validate")
        for name, operation in OPERATIONS.items():
            with self.subTest(name):
                job = self.call(operation.path, json.dumps(VALID[name]).encode())["job_id"]
                done = self.wait(lambda: (found := self.call(f"/jobs/{job}"))["status"] not in ("queued", "running")
                                 and found, 60)
                self.assertEqual((done["status"], done["result"]), ("succeeded", {"outcome": "validated_only"}))


class Fallback(FallbackCase):
    """A failed (stand-in) script, then the real agent. Without settings or a network it must refuse and save nothing."""

    def live(self, operation, body):
        self.config = replace(
            self.config, fallback=tuple(ALL.split(",")), agent_python=str(AGENT), agent_dir=ROOT / "agent",
            agent_env={"HOME": os.environ.get("HOME", "/home/netcore"),
                       **{k: os.environ[k] for k in AGENT_ENV if k in os.environ}},
            display_command=("/usr/local/bin/netcore-xvfb",), timeout=60.0, agent_timeout=240.0)
        store = Store(self.config.database)
        worker = Worker(self.config, store, build_adapter(self.config))
        job, _ = Submitter(self.config, store).submit(operation, body, "image-check-0001")
        self.assertTrue(worker.run_one())
        return store.get(job["id"])

    def check(self, operation, body, schema):
        self.failure = {"error_type": "InducedFailure"}
        self.patch()
        job = self.live(operation, body)
        folder = self.config.data_dir / "jobs" / job["id"]
        log = (folder / "agent.log").read_text(errors="replace")[-3000:]
        self.assertTrue((folder / "agent-result.json").exists(), log)
        result, script, record = (self.file(job, n) for n in ("agent-result.json", "result.json", "execution.json"))
        self.assertEqual((result["schema"], result["payload_sha256"]), (schema, job["payload_sha256"]), log)
        self.assertEqual(script["payload_sha256"], job["payload_sha256"])
        self.assertEqual((folder / "payload.json").read_bytes(), body)
        self.assertEqual((job["status"], job["result"]["execution"]["engine"]), ("failed", "agent"), log)
        self.assertLessEqual(record["credential_submissions"]["script"] + record["credential_submissions"]["agent_at_most"], 2)
        return record

    def test_campaign(self):
        record = self.check("campaign_sms", sms("fails-clean"), "netcore.agent.result")
        self.assertTrue(record["script"]["induced_failure"])
        self.assertIs(record["agent"]["teacher"]["ran"], False)

    def test_segment(self):
        self.check("segment", segment("fails-clean"), "netcore.segment.result")


if __name__ == "__main__":
    unittest.main()
