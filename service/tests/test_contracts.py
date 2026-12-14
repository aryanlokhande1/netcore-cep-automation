"""The documented payloads and the API's outcome handling, against the real engines' own code (no browser)."""
import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path

from service.contracts import OPERATIONS
from service.script_adapter import ScriptAdapter, engine_command
from service.store import Store
from service.submission import Rejected, Submitter
from service.tests.support import SEGMENT, SMS, make_config
from service.worker import Worker

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = next(p for p in (ROOT / "script", ROOT / "engines" / "script") if (p / "run.py").is_file())
IMAGE_PYTHON = Path("/opt/venv/script/bin/python")
PYTHON = str(IMAGE_PYTHON) if IMAGE_PYTHON.exists() else sys.executable
HAS_PLAYWRIGHT = subprocess.run([PYTHON, "-c", "import playwright, boto3"], capture_output=True).returncode == 0
COMMON = {k: v for k, v in SMS.items() if k not in ("channel", "content")}
COMMON = {**COMMON, "audience": {"type": "Lists/Segments", "include": ["L"], "exclude_enabled": False},
          "content": {"template_name": "T"}}
UTM = {"google_analytics_tracking": True, "utm_source": "s", "use_case_name": "u"}
VALID = {
    "segment": {**SEGMENT, "list_description": "d", "s3_uri": "s3://b/k.csv", "default_values": {}},
    "campaign_sms": {**copy.deepcopy(SMS), **UTM},
    "campaign_whatsapp": {**COMMON, "channel": "whatsapp", "waba": "w", "business_number": "b",
                          **UTM, "delivery_controls": {"contact_limit_enabled": True}},
    "campaign_rcs": {**COMMON, "channel": "rcs", "bot_name": "b", **UTM,
                     "schedule": {**COMMON["schedule"], "ttl": "preserve_default"}},
}


class Contracts(unittest.TestCase):
    def setUp(self):
        self.config = make_config(self, mode="validate", engine_python=PYTHON, script_dir=SCRIPT,
                                  segment_dir=ROOT / "segment")
        self.store = Store(self.config.database)
        self.submitter = Submitter(self.config, self.store)

    def operations(self):
        for name in OPERATIONS:
            if name != "segment" or HAS_PLAYWRIGHT:
                yield name

    def accepts(self, operation, payload) -> bool:
        try:
            self.submitter._validate(operation, json.dumps(payload).encode())
        except Rejected as exc:
            self.assertEqual(exc.status, 422, exc.message)
            return False
        return True

    def test_documented_fields_are_exactly_what_the_engine_accepts(self):
        for operation in self.operations():
            schema = OPERATIONS[operation].schema
            payload = VALID[operation]
            self.assertTrue(self.accepts(operation, payload), operation)
            self.assertFalse(self.accepts(operation, {**payload, "surprise": 1}), operation)
            for field in schema["properties"]:
                if field not in payload:
                    self.fail(f"{operation}: {field} is missing from the test payload")
                # The analytics fields depend on each other, so they are left out together.
                dropped = UTM if field in UTM else (field,)
                without = {k: v for k, v in payload.items() if k not in dropped}
                with self.subTest(operation=operation, field=field):
                    self.assertEqual(self.accepts(operation, without), field not in schema["required"])
            for part in ("audience", "content", "schedule"):
                for field in payload.get(part, {}):
                    without = {**payload, part: {k: v for k, v in payload[part].items() if k != field}}
                    with self.subTest(operation=operation, field=f"{part}.{field}"):
                        self.assertEqual(self.accepts(operation, without),
                                         field not in schema["properties"][part]["required"])

    def test_examples_have_every_documented_field_name_but_are_refused_until_filled_in(self):
        for operation in self.operations():
            with self.subTest(operation=operation):
                example = OPERATIONS[operation].example
                self.assertLessEqual(set(OPERATIONS[operation].schema["required"]), set(example))
                self.assertFalse(self.accepts(operation, example))

    def test_real_engine_validate_run_through_the_whole_service(self):
        for operation in self.operations():
            with self.subTest(operation=operation):
                job, _ = self.submitter.submit(operation, json.dumps(VALID[operation]).encode(), "key-" + operation)
                Worker(self.config, self.store, ScriptAdapter(self.config)).run_one()
                job = self.store.get(job["id"])
                self.assertEqual((job["status"], job["result"], job["error"]),
                                 ("succeeded", {"outcome": "validated_only"}, None))

    def test_live_options_are_ones_the_engines_have(self):
        """A removed or renamed engine option must fail here, not in production."""
        adapter = ScriptAdapter(make_config(self, mode="live"))
        for operation in self.operations():
            command, folder = engine_command(self.config, operation)
            text = subprocess.run([*command, "--help"], cwd=folder, capture_output=True, text=True).stdout
            for option in adapter._options({"operation": operation, "mode": "live"}, Path("/x")):
                if option.startswith("--"):
                    self.assertIn(option, text)


if __name__ == "__main__":
    unittest.main()
