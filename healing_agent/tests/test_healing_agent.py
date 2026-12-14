"""Offline unit and end-to-end tests for the standalone healing_agent package."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from healing_agent.context_builder import build_healing_context
from healing_agent.draft_ledger import DraftLedger
from healing_agent.runner import heal_and_verify
from healing_agent.schema import ScriptPatch, compute_progress_score
from healing_agent.validator import PatchValidationError, validate_patch

SAMPLE_SCRIPT = '''def fill_setup(page, payload):
    page.fill("#name", payload["campaign_name"])

def fill_audience(page, payload):
    page.click("#audience")

def fill_schedule(page, payload):
    # V1_MARKER: fails at schedule
    page.click("#broken-date")
'''


class TestHealingAgent(unittest.TestCase):
    def test_progress_score(self):
        self.assertEqual(compute_progress_score({"status": "verified"}), 100)
        failed_sched = {
            "status": "failed",
            "progress": {"last_verified_stage": "content", "completed_ops": 15},
            "failure": {"stage": "schedule"},
        }
        self.assertGreaterEqual(compute_progress_score(failed_sched), 80)
        self.assertLess(compute_progress_score(failed_sched), 100)

    def test_validator_blocks_unsafe_patches(self):
        bad_publish = ScriptPatch(
            root_cause="x",
            target_function="fill_schedule",
            replacement_code='def fill_schedule(page, payload):\n    page.click("Save & Publish")\n',
            verification_check="readback",
        )
        with self.assertRaises(PatchValidationError):
            validate_patch(bad_publish, "fill_schedule")

        bad_scope = ScriptPatch(
            root_cause="x",
            target_function="other_fn",
            replacement_code='def other_fn(page, payload):\n    pass\n',
            verification_check="readback",
        )
        with self.assertRaises(PatchValidationError):
            validate_patch(bad_scope, "fill_schedule")

        bad_secret = ScriptPatch(
            root_cause="x",
            target_function="fill_schedule",
            replacement_code='def fill_schedule(page, payload):\n    open(".env").read()\n',
            verification_check="readback",
        )
        with self.assertRaises(PatchValidationError):
            validate_patch(bad_secret, "fill_schedule")

    def test_v1_to_v2_regression_truncates_and_heals_v1_to_v3_promotion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script_path = root / "playwright_rcs.py"
            script_path.write_text(SAMPLE_SCRIPT, encoding="utf-8")

            payload_path = root / "payload.json"
            payload_bytes = json.dumps({"campaign_name": "rcs_test", "channel": "rcs"}).encode("utf-8")
            payload_path.write_bytes(payload_bytes)
            payload_sha_before = hashlib.sha256(payload_bytes).hexdigest()

            skill_md = root / "SKILL.md"
            skill_md.write_text("# RCS\n## Schedule\nUse keyboard open for date.\n", encoding="utf-8")

            ledger = DraftLedger(root / "state" / "draft-ledger.jsonl")
            # 1. Script V1 failed at schedule (~83%)
            ledger.record_from_result(
                job_id="job-1",
                run_id="run-script-1",
                runner="script",
                channel="rcs",
                campaign_name="rcs_test",
                result={
                    "status": "failed",
                    "draft": {"state": "saved"},
                    "campaign": {"observed_id": "17429"},
                    "progress": {"last_verified_stage": "content", "completed_ops": 18},
                    "failure": {
                        "classification": "before_dispatch",
                        "stage": "schedule",
                        "op": "schedule.date",
                        "reason": "broken date selector",
                    },
                },
                script_version="v1",
                is_best_version=True,
            )
            # 2. Doer fallback completed campaign -> single publish_candidate: true
            ledger.record_from_result(
                job_id="job-1",
                run_id="run-doer-1",
                runner="agent",
                channel="rcs",
                campaign_name="rcs_test",
                result={
                    "status": "verified",
                    "draft": {"state": "saved"},
                    "campaign": {"id": "17430"},
                    "progress": {"last_verified_stage": "preview", "completed_ops": 34},
                },
                script_version="agent",
            )

            seen_prompts: list[dict] = []

            def fake_model(_sys: str, user_prompt: str) -> dict:
                ctx = json.loads(user_prompt)
                seen_prompts.append(ctx)
                if len(seen_prompts) == 1:
                    # Attempt 1 (V2): introduces regression
                    return {
                        "root_cause": "try bad selector",
                        "target_function": "fill_schedule",
                        "replacement_code": (
                            "def fill_schedule(page, payload):\n"
                            "    # V2_BROKEN_MARKER\n"
                            "    page.click('#bad-audience-step')\n"
                        ),
                        "verification_check": "verify date",
                    }
                # Attempt 2 (V3): must receive V1_MARKER (not V2_BROKEN_MARKER) + rejected_lessons
                return {
                    "root_cause": "use keyboard open per SKILL.md",
                    "target_function": "fill_schedule",
                    "replacement_code": (
                        "def fill_schedule(page, payload):\n"
                        "    # V3_FIXED_MARKER\n"
                        "    page.keyboard.press('Enter')\n"
                    ),
                    "verification_check": "verify schedule readback",
                }

            exec_calls: list[str] = []

            def fake_executor(cand_path: Path, passed_payload: Path, _res_path: Path) -> dict:
                self.assertEqual(passed_payload, payload_path)
                code = cand_path.read_text(encoding="utf-8")
                exec_calls.append(cand_path.name)
                if "V2_BROKEN_MARKER" in code:
                    # Regresses earlier to audience (~40%)
                    return {
                        "status": "failed",
                        "draft": {"state": "none"},
                        "progress": {"last_verified_stage": "setup", "completed_ops": 5},
                        "failure": {"classification": "before_dispatch", "stage": "audience", "reason": "broke audience"},
                    }
                self.assertIn("V3_FIXED_MARKER", code)
                return {
                    "status": "verified",
                    "draft": {"state": "saved"},
                    "campaign": {"observed_id": "17431"},
                    "progress": {"last_verified_stage": "preview", "completed_ops": 25},
                }

            outcome = heal_and_verify(
                job_id="job-1",
                channel="rcs",
                payload_path=payload_path,
                active_script_path=script_path,
                state_dir=root / "state",
                ledger=ledger,
                skill_md_path=skill_md,
                model_fn=fake_model,
                executor_fn=fake_executor,
                max_heals=3,
            )

            self.assertEqual(outcome["status"], "HEALED_AND_PROMOTED")
            self.assertEqual(outcome["promoted_version"], "v3")
            # Active script updated ONLY after V3 passed 100%
            self.assertIn("V3_FIXED_MARKER", script_path.read_text(encoding="utf-8"))
            # V2 was truncated (deleted from candidates) and V3 branched from V1
            self.assertIn("V1_MARKER", seen_prompts[1]["failing_code"])
            self.assertNotIn("V2_BROKEN_MARKER", seen_prompts[1]["failing_code"])
            self.assertEqual(len(seen_prompts[1]["rejected_lessons"]), 1)
            self.assertFalse((root / "state" / "versions" / "rcs" / "candidates" / "v2.py").exists())
            # Original payload untouched
            self.assertEqual(hashlib.sha256(payload_path.read_bytes()).hexdigest(), payload_sha_before)
            # Single publish_candidate == true (Doer's 17430), heal_verify is false
            publish_target = ledger.publish_target("rcs_test")
            self.assertIsNotNone(publish_target)
            self.assertEqual(publish_target["netcore_id"], "17430")
            rows = ledger.read_all()
            self.assertEqual(sum(1 for r in rows if r["publish_candidate"]), 1)

    def test_context_builder_with_real_repo_skill(self):
        real_skill = Path("engines/agent/skills/rcs/SKILL.md")
        if not real_skill.is_file():
            self.skipTest("Real RCS SKILL.md not present")
        with tempfile.TemporaryDirectory() as tmp:
            sp = Path(tmp) / "script.py"
            sp.write_text(SAMPLE_SCRIPT, encoding="utf-8")
            ctx = build_healing_context(
                script_path=sp,
                ledger_failure={"channel": "rcs", "failure": {"stage": "schedule", "op": "schedule.date", "reason": "err"}},
                skill_md_path=real_skill,
            )
            self.assertEqual(ctx["target_function"], "fill_schedule")
            self.assertTrue(len(ctx["skill_guidance"]) > 0)

    def test_context_builder_matches_real_engines_script_campaign(self):
        real_campaign = Path("engines/script/campaign.py")
        if not real_campaign.is_file():
            self.skipTest("engines/script/campaign.py not present")
        ctx = build_healing_context(
            script_path=real_campaign,
            ledger_failure={"channel": "rcs", "failure": {"stage": "schedule", "op": "schedule.date", "reason": "err"}},
        )
        self.assertEqual(ctx["target_function"], "rcs_schedule")
        self.assertIn("def rcs_schedule(", ctx["failing_code"])


if __name__ == "__main__":
    unittest.main()

