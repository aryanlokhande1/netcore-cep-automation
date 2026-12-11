"""Browser-free checks of the execution contract: tracing, dispatch uncertainty, campaign
identity, the --result-file document and backward compatibility of the command line.

Every file is written to a temporary directory; nothing touches runs/, volumes or Netcore.
These tests validate the contract offline; they do not establish live Netcore behaviour."""
import contextlib
import hashlib
import io
import json
import os
import signal
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import campaign  # noqa: E402
import netcore  # noqa: E402
import result  # noqa: E402
import run  # noqa: E402
from playwright.sync_api import TimeoutError as PlaywrightTimeout  # noqa: E402

VALID = {
    "channel": "whatsapp",
    "campaign_name": "Test campaign",
    "waba": "Account - 1",
    "business_number": "Brand (+910000000000)",
    "tags": ["tag-a"],
    "audience": {"type": "Lists/Segments", "include": ["list-a"], "exclude_enabled": False},
    "content": {"template_name": "template_a"},
    "schedule": {"type": "send_later", "date": "2099-01-01", "time": "16:00", "timezone": "Asia/Kolkata"},
}
PREVIEW_URL = f"{netcore.TENANT_ROOT}/campaign/whatsapp_campaign/preview?channel=whatsapp&id=4711"


class TempDir(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def progress(self) -> netcore.Progress:
        progress = netcore.Progress(self.tmp / "events.jsonl", "test-run", self.tmp)
        self.addCleanup(progress.close)
        return progress

    def events(self) -> list[dict]:
        return [json.loads(line) for line in (self.tmp / "events.jsonl").read_text().splitlines()]


@contextlib.contextmanager
def quiet():
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        yield


# --------------------------------------------------------------------------- tracing

class TracingTests(TempDir):
    def test_sequence_stage_and_last_verified_op(self):
        progress = self.progress()
        with quiet():
            progress.record("run_started")
            with progress.step("set Campaign name", op="setup.campaign_name"):
                pass
            with progress.step("read back every setup field", op="setup.readback"):
                pass
            with self.assertRaises(campaign.StageError), progress.step("choose include", op="audience.include"):
                raise campaign.StageError("include readback did not match")
        events = self.events()
        self.assertEqual([e["seq"] for e in events], list(range(1, len(events) + 1)))
        self.assertTrue(all(e["stage"] == "setup" for e in events if e.get("op", "").startswith("setup.")))
        failed = [e for e in events if e["event"] == "op_failed"][0]
        self.assertEqual((failed["op"], failed["stage"], failed["last_verified_op"]),
                         ("audience.include", "audience", "setup.readback"))
        self.assertEqual(progress.completed_ops, ["setup.campaign_name", "setup.readback"])
        self.assertEqual(progress.last_verified_stage, "setup")
        self.assertEqual(progress.stage, "audience")

    def test_seq_counts_without_an_events_file(self):
        progress = netcore.Progress()
        self.assertEqual([progress.record("a"), progress.record("b")], [1, 2])

    def test_action_boundary_precedes_dispatch_and_outcome(self):
        progress = self.progress()
        order = []
        with quiet(), progress.step("set Campaign name", op="setup.campaign_name"):
            with progress.action("fill", "form"):
                order.append(progress.seq)  # the boundary is already recorded when the call runs
        boundary, outcome = [e for e in self.events() if e["event"].startswith("action_")]
        self.assertEqual(order, [boundary["seq"]])
        self.assertEqual((boundary["action"], boundary["persistence"], boundary["op"]),
                         ("fill", "form", "setup.campaign_name"))
        self.assertEqual(outcome["dispatch"], "dispatched")
        self.assertEqual(progress.actions[0]["verified"], True)
        self.assertEqual(progress.actions[0]["outcome_seq"], outcome["seq"])

    def test_exception_during_dispatch_is_uncertain_not_undispatched(self):
        progress = self.progress()
        with quiet(), self.assertRaises(PlaywrightTimeout), progress.step("Next Step", op="setup.next_step"):
            with progress.action("next_step_click", "server"):
                raise PlaywrightTimeout("Timeout 15000ms exceeded")
        outcome = [e for e in self.events() if e["event"] == "action_outcome"][0]
        self.assertEqual((outcome["dispatch"], outcome["error"]), ("uncertain", "TimeoutError"))
        self.assertEqual((progress.actions[0]["dispatch"], progress.actions[0]["verified"]), ("uncertain", False))
        self.assertEqual(progress.classify("failed"), "dispatch_uncertain")

    def test_failure_classification(self):
        cases = {"before": "before_dispatch", "after": "after_dispatch"}
        for case, expected in cases.items():
            progress = netcore.Progress()
            with quiet(), self.assertRaises(campaign.StageError), progress.step("choose", op="setup.waba"):
                if case == "after":
                    with progress.action("option_click", "form"):
                        pass
                raise campaign.StageError("readback did not match")
            self.assertEqual(progress.classify("failed"), expected, case)
        progress = netcore.Progress()
        self.assertEqual(progress.classify("uncertain"), "outcome_uncertain")
        self.assertEqual(progress.classify("interrupted"), "interrupted")

    def test_failure_outside_an_operation_is_before_dispatch(self):
        progress = netcore.Progress()
        with quiet():
            with progress.step("choose", op="setup.waba"), progress.action("option_click", "form"):
                pass
            progress.report_failure("browser operation timed out", error="TimeoutError")
        self.assertEqual(progress.failure["classification"], "before_dispatch")
        self.assertIsNone(progress.failure["op"])

    def test_report_failure_records_sanitized_context(self):
        progress = self.progress()
        with quiet():
            with progress.step("read back", op="setup.readback"):
                pass
            with self.assertRaises(campaign.StageError), progress.step("Next Step", op="setup.next_step"):
                raise campaign.StageError("Next Step stayed covered for 15 s; it was not clicked")
            progress.report_failure("Next Step stayed covered for 15 s; it was not clicked", error="StageError")
        failed = [e for e in self.events() if e["event"] == "run_failed"][0]
        self.assertEqual((failed["classification"], failed["stage"], failed["op"], failed["last_verified_op"]),
                         ("before_dispatch", "setup", "setup.next_step", "setup.readback"))


# --------------------------------------------------------------------------- act()

class ActTests(TempDir):
    def run_act(self, persistence, error):
        progress = self.progress()

        def dispatch():
            raise error

        with quiet(), progress.step("x", op="setup.x"):
            campaign.act(progress, "click", persistence, dispatch)

    def test_server_write_that_raises_is_uncertain_outcome(self):
        for error in (PlaywrightTimeout("Timeout"), RuntimeError("target closed")):
            with self.assertRaises(campaign.UncertainOutcome):
                self.run_act("server", error)

    def test_form_write_that_raises_is_action_uncertain(self):
        with self.assertRaises(campaign.ActionUncertain) as caught:
            self.run_act("form", PlaywrightTimeout("Timeout"))
        self.assertNotIsInstance(caught.exception, campaign.UncertainOutcome)
        self.assertIsInstance(caught.exception, campaign.StageError)  # exit 1, as before

    def test_interrupt_passes_through_with_uncertain_outcome(self):
        progress = self.progress()

        def dispatch():
            raise KeyboardInterrupt

        with quiet(), self.assertRaises(KeyboardInterrupt), progress.step("x", op="setup.x"):
            campaign.act(progress, "click", "server", dispatch)
        self.assertEqual(progress.actions[0]["dispatch"], "uncertain")

    def test_success_returns_the_call_result_and_is_dispatched_once(self):
        progress = self.progress()
        calls = []
        with quiet(), progress.step("x", op="setup.x"):
            value = campaign.act(progress, "fill", "form", lambda: calls.append(1) or "done")
        self.assertEqual((value, calls, progress.actions[0]["dispatch"]), ("done", [1], "dispatched"))


# --------------------------------------------------------------------------- transitions (mocked page)

def fake_page(url: str, click_error: BaseException | None = None):
    locator = mock.MagicMock(name="locator")
    locator.filter.return_value = locator
    locator.or_.return_value = locator
    locator.count.return_value = 0
    if click_error:
        locator.click.side_effect = click_error
    page = mock.MagicMock(name="page")
    page.get_by_role.return_value = locator
    page.url = url
    return page, locator


class TransitionTests(TempDir):
    def next_step(self, page, progress):
        with mock.patch.object(campaign, "expect"), mock.patch.object(campaign, "close_panels", return_value=0), \
                mock.patch.object(campaign, "clear_cover"), quiet():
            campaign.next_step(page, progress, "setup", "audience")

    def test_next_step_click_that_raises_is_uncertain_and_not_retried(self):
        page, button = fake_page("about:blank", click_error=PlaywrightTimeout("Timeout 15000ms exceeded"))
        progress = self.progress()
        with self.assertRaises(campaign.UncertainOutcome):
            self.next_step(page, progress)
        self.assertEqual(button.click.call_count, 1)
        self.assertEqual(result.draft_state(progress.actions)["state"], "possible")
        page.wait_for_url.assert_not_called()

    def test_next_step_cover_that_never_clears_is_before_dispatch(self):
        page, button = fake_page("about:blank")
        progress = self.progress()
        cover = campaign.StageError("Next Step stayed covered for 15 s; it was not clicked")
        with mock.patch.object(campaign, "expect"), mock.patch.object(campaign, "close_panels", return_value=0), \
                mock.patch.object(campaign, "clear_cover", side_effect=cover), quiet(), \
                self.assertRaises(campaign.StageError):
            campaign.next_step(page, progress, "setup", "audience")
        button.click.assert_not_called()
        self.assertEqual((progress.classify("failed"), progress.actions), ("before_dispatch", []))
        self.assertEqual(result.draft_state(progress.actions)["state"], "none")

    def test_next_step_route_not_verified_is_uncertain_with_dispatched_click(self):
        page, _ = fake_page("about:blank")
        page.wait_for_url.side_effect = PlaywrightTimeout("Timeout")
        progress = self.progress()
        with self.assertRaises(campaign.UncertainOutcome):
            self.next_step(page, progress)
        self.assertEqual((progress.actions[0]["dispatch"], progress.actions[0]["verified"]), ("dispatched", False))

    def test_first_save_records_the_route_id_only_when_exposed(self):
        for url, status in ((f"{netcore.TENANT_ROOT}/campaign/x/create/whatsapp/regular#audience", "not_exposed"),
                            (f"{netcore.TENANT_ROOT}/campaign/x/edit?id=4711#audience", "observed")):
            page, _ = fake_page(url)
            progress = netcore.Progress()
            self.next_step(page, progress)
            self.assertEqual(progress.campaign.sources["after_first_save"]["status"], status, url)
            self.assertEqual(result.draft_state(progress.actions)["state"], "saved")

    def test_later_next_steps_do_not_add_identity_sources(self):
        page, _ = fake_page(f"{netcore.TENANT_ROOT}/x?id=1#content")
        progress = netcore.Progress()
        with mock.patch.object(campaign, "expect"), mock.patch.object(campaign, "close_panels", return_value=0), \
                mock.patch.object(campaign, "clear_cover"), quiet():
            campaign.next_step(page, progress, "audience", "content")
        self.assertEqual(progress.campaign.sources, {})


# --------------------------------------------------------------------------- campaign identity

class IdentityTests(unittest.TestCase):
    def identity(self, **sources):
        identity = netcore.CampaignIdentity()
        for name, values in sources.items():
            identity.observe(name, values)
        return identity

    def test_unavailable_without_observation(self):
        summary = netcore.CampaignIdentity().summary()
        self.assertEqual((summary["id"], summary["verification"]), (None, "unavailable"))

    def test_single_source_is_observed_not_verified(self):
        identity = self.identity(after_first_save=[], preview_route=["4711"], preview_row=[])
        identity.name_matched = True
        summary = identity.summary()
        self.assertEqual((summary["verification"], summary["id"], summary["observed_id"]),
                         ("observed", None, "4711"))

    def test_two_agreeing_sources_and_name_match_verify(self):
        identity = self.identity(preview_route=["4711"], preview_row=["4711"])
        identity.name_matched = True
        self.assertEqual(identity.summary()["id"], "4711")
        identity = self.identity(after_first_save=["4711"], preview_route=["4711"])
        identity.name_matched = True
        self.assertEqual(identity.summary()["verification"], "verified")

    def test_name_mismatch_leaves_the_id_unverified(self):
        identity = self.identity(preview_route=["4711"], preview_row=["4711"])
        identity.name_matched = False
        summary = identity.summary()
        self.assertEqual((summary["verification"], summary["id"], summary["observed_id"]),
                         ("unverified", None, "4711"))

    def test_conflicts_and_ambiguity(self):
        identity = self.identity(preview_route=["4711"], preview_row=["4712"])
        identity.name_matched = True
        self.assertEqual(identity.summary()["verification"], "conflict")
        self.assertIsNone(identity.summary()["id"])
        identity = self.identity(preview_route=["1", "2"])
        self.assertEqual(identity.summary()["verification"], "conflict")

    def test_invalid_values_are_never_used(self):
        identity = self.identity(preview_route=["47 11"], preview_row=["<script>"])
        identity.name_matched = True
        summary = identity.summary()
        self.assertEqual((summary["verification"], summary["sources"]["preview_route"]["status"]),
                         ("unavailable", "invalid"))

    def test_route_ids_reads_only_the_id_key(self):
        self.assertEqual(campaign.route_ids(PREVIEW_URL), (["4711"], ["channel", "id"]))
        self.assertEqual(campaign.route_ids(f"{netcore.TENANT_ROOT}/x?campaign_id=5#setup"), ([], ["campaign_id"]))

    def test_only_preview_page_conflicts_stop_the_run(self):
        identity = self.identity(after_first_save=["1"], preview_route=["4711"], preview_row=["4711"])
        identity.name_matched = True
        self.assertEqual((identity.summary()["verification"], identity.conflict_at_preview()), ("conflict", False))
        identity = self.identity(preview_route=["4711"], preview_row=["4712"])
        self.assertTrue(identity.conflict_at_preview())
        identity = self.identity(preview_route=["1", "2"])
        self.assertTrue(identity.conflict_at_preview())

    def test_preview_identity_check_records_and_detects_conflict(self):
        progress = netcore.Progress()
        progress.campaign.observe("preview_route", ["4711"])
        pairs = [{"key": "campaign name", "values": ["Test campaign"]}, {"key": "campaign id", "values": ["4711"]}]
        status = campaign.verify_preview_identity(progress, pairs, {"matched": ["campaign_name"]})
        self.assertEqual(status, "verified")
        progress = netcore.Progress()
        progress.campaign.observe("preview_route", ["4711"])
        pairs[1]["values"] = ["9999"]
        self.assertEqual(campaign.verify_preview_identity(progress, pairs, {"matched": ["campaign_name"]}),
                         "conflict")


# --------------------------------------------------------------------------- result document

class ResultDocumentTests(TempDir):
    def test_draft_state(self):
        def server(dispatch, verified):
            return {"op": "setup.next_step", "action": "next_step_click", "persistence": "server",
                    "dispatch": dispatch, "verified": verified, "boundary_seq": 1}
        form = {"op": "setup.tags", "action": "tag_add_click", "persistence": "form", "dispatch": "uncertain",
                "verified": False, "boundary_seq": 1}
        self.assertEqual(result.draft_state([form])["state"], "none")
        self.assertEqual(result.draft_state([server("uncertain", False)])["state"], "possible")
        self.assertEqual(result.draft_state([server("dispatched", False)])["state"], "possible")
        state = result.draft_state([server("dispatched", True), server("dispatched", False)])
        self.assertEqual((state["state"], state["unverified_server_writes"]), ("saved", 1))

    def test_engine_version_is_content_addressed(self):
        first, second = result.engine_version(), result.engine_version()
        self.assertEqual(first, second)
        self.assertEqual(set(first["files"]), set(result.SOURCE_FILES))
        self.assertTrue(all(len(digest) == 64 for digest in first["files"].values()))

    def test_write_atomic_replaces_whole_file_and_leaves_no_temporary(self):
        target = self.tmp / "result.json"
        target.write_text("old")
        result.write_atomic(target, {"a": 1})
        self.assertEqual(json.loads(target.read_text()), {"a": 1})
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["result.json"])

    def test_write_atomic_failure_keeps_previous_file(self):
        target = self.tmp / "result.json"
        target.write_text('{"previous": true}')
        with self.assertRaises(TypeError):
            result.write_atomic(target, {"bad": object()})
        self.assertEqual(json.loads(target.read_text()), {"previous": True})
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["result.json"])

    def test_check_destination(self):
        self.assertIsNone(result.check_destination(self.tmp / "r.json"))
        self.assertIsNotNone(result.check_destination(self.tmp / "missing" / "r.json"))
        self.assertIsNotNone(result.check_destination(self.tmp))

    def test_document_shape(self):
        document = result.build(exit_code=0, mode="configure", options={"stop_after": "preview", "entry": "direct"},
                                channel="sms", payload_sha256="0" * 64, started_at=result.now())
        self.assertEqual((document["schema"], document["schema_version"]), ("netcore.script.result", 1))
        for key in ("engine", "run", "status", "exit_code", "channel", "payload_sha256", "campaign", "draft",
                    "progress", "failure", "action_outcome", "preview", "evidence"):
            self.assertIn(key, document)
        self.assertEqual(document["status"], "verified")


# --------------------------------------------------------------------------- run.main end to end

class MainTests(TempDir):
    def setUp(self) -> None:
        super().setUp()
        self.payload = self.tmp / "payload.json"
        self.payload.write_text(json.dumps(VALID), encoding="utf-8")
        self.out = self.tmp / "result.json"

    def main(self, *extra, result_file=True, run_campaign=None):
        argv = ["--payload", str(self.payload), *extra] + (["--result-file", str(self.out)] if result_file else [])
        stdout, stderr = io.StringIO(), io.StringIO()
        patches = [mock.patch.object(run, "load_settings", return_value=object())]
        if run_campaign:
            patches.append(mock.patch.object(netcore, "run_campaign", run_campaign))
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            stack.enter_context(contextlib.redirect_stdout(stdout))
            stack.enter_context(contextlib.redirect_stderr(stderr))
            code = run.main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def document(self) -> dict:
        return json.loads(self.out.read_text(encoding="utf-8"))

    @staticmethod
    def simulated(behaviour):
        """A run_campaign double that drives a real Progress through the given behaviour."""
        def run_campaign(settings, payload, options, report=None):
            progress = netcore.Progress()
            report["progress"] = progress
            with quiet():
                return behaviour(progress)
        return run_campaign

    def test_validate_only_writes_validated_result_with_exact_payload_hash(self):
        self.payload.write_bytes(b"\xef\xbb\xbf" + json.dumps(VALID).encode())  # BOM: hash covers exact bytes
        code, stdout, _ = self.main("--validate-only")
        document = self.document()
        self.assertEqual((code, document["status"], document["exit_code"], document["channel"]),
                         (0, "validated", 0, "whatsapp"))
        self.assertEqual(document["payload_sha256"], hashlib.sha256(self.payload.read_bytes()).hexdigest())
        self.assertIn("Payload valid for whatsapp configure.", stdout)

    def test_invalid_input(self):
        self.payload.write_text(json.dumps({**VALID, "channel": "email"}))
        code, _, stderr = self.main()
        document = self.document()
        self.assertEqual((code, document["status"], document["failure"]["classification"]),
                         (2, "invalid_input", "invalid_input"))
        self.assertNotIn("email", json.dumps(document["failure"]))  # sanitized: no payload values
        self.assertIn("Failed step: validate inputs", stderr)

    def test_unwritable_destination_is_rejected_before_any_run(self):
        self.out = self.tmp / "missing" / "result.json"
        called = mock.Mock()
        code, _, stderr = self.main(run_campaign=called)
        self.assertEqual(code, 2)
        called.assert_not_called()
        self.assertFalse(self.out.exists())
        self.assertIn("--result-file directory does not exist", stderr)

    def test_success(self):
        def behaviour(progress):
            with progress.step("read back", op="setup.readback"):
                pass
            with progress.step("Next Step", op="setup.next_step"), progress.action("next_step_click", "server"):
                pass
            progress.campaign.observe("preview_route", ["4711"])
            progress.campaign.observe("preview_row", ["4711"])
            progress.campaign.name_matched = True
            with progress.step("compare", op="preview.verify"):
                progress.preview = {"matched": ["campaign_name"], "mismatched": [], "unreadable": [],
                                    "not_displayed": []}
            return 0
        code, _, _ = self.main(run_campaign=self.simulated(behaviour))
        document = self.document()
        self.assertEqual((code, document["status"], document["failure"]), (0, "verified", None))
        self.assertEqual((document["campaign"]["id"], document["campaign"]["verification"]), ("4711", "verified"))
        self.assertEqual(document["draft"]["state"], "saved")
        self.assertEqual((document["progress"]["last_verified_stage"], document["progress"]["last_verified_op"]),
                         ("preview", "preview.verify"))
        self.assertEqual(document["action_outcome"]["dispatch"], "dispatched")

    def test_stage_failure(self):
        def behaviour(progress):
            try:
                with progress.step("choose tags", op="setup.tags"):
                    raise campaign.StageError("no existing tag has exactly this label (case-sensitive)")
            except campaign.StageError as exc:
                progress.report_failure(str(exc), error="StageError")
            return 1
        code, _, _ = self.main(run_campaign=self.simulated(behaviour))
        document = self.document()
        self.assertEqual((code, document["status"], document["failure"]["classification"]),
                         (1, "failed", "before_dispatch"))
        self.assertEqual((document["failure"]["stage"], document["failure"]["op"]), ("setup", "setup.tags"))
        self.assertEqual(document["draft"]["state"], "none")

    def test_uncertain_outcome(self):
        def behaviour(progress):
            try:
                with progress.step("Next Step", op="setup.next_step"):
                    campaign.act(progress, "next_step_click", "server", mock.Mock(side_effect=PlaywrightTimeout("t")))
            except campaign.UncertainOutcome as exc:
                progress.report_failure(f"outcome uncertain, not retried: {exc}", "uncertain", "UncertainOutcome")
            return 3
        code, _, _ = self.main(run_campaign=self.simulated(behaviour))
        document = self.document()
        self.assertEqual((code, document["status"], document["failure"]["classification"]),
                         (3, "uncertain", "outcome_uncertain"))
        self.assertEqual((document["action_outcome"]["dispatch"], document["draft"]["state"]),
                         ("uncertain", "possible"))
        self.assertEqual(document["campaign"]["verification"], "unavailable")

    def test_handled_interrupt_inside_the_run(self):
        def behaviour(progress):
            progress.report_failure("interrupted", "interrupted", "KeyboardInterrupt")
            return 130
        code, _, _ = self.main(run_campaign=self.simulated(behaviour))
        document = self.document()
        self.assertEqual((code, document["status"], document["failure"]["classification"],
                          document["failure"]["interrupted_by"]), (130, "interrupted", "interrupted", "SIGINT"))

    def test_sigterm_is_handled_and_recorded(self):
        def behaviour(progress):
            os.kill(os.getpid(), signal.SIGTERM)  # raises run.Terminated here via the installed handler
            return 0
        before = signal.getsignal(signal.SIGTERM)
        code, _, _ = self.main(run_campaign=self.simulated(behaviour))
        document = self.document()
        self.assertEqual((code, document["status"], document["failure"]["interrupted_by"]),
                         (130, "interrupted", "SIGTERM"))
        self.assertEqual(signal.getsignal(signal.SIGTERM), before)  # handler restored

    def test_internal_error_writes_result_and_reraises(self):
        def behaviour(progress):
            raise ZeroDivisionError
        with self.assertRaises(ZeroDivisionError):
            self.main(run_campaign=self.simulated(behaviour))
        document = self.document()
        self.assertEqual((document["status"], document["failure"]["classification"]),
                         ("internal_error", "internal_error"))

    def test_without_result_file_behaviour_is_unchanged(self):
        code, stdout, _ = self.main("--validate-only", result_file=False)
        self.assertEqual((code, stdout), (0, "Payload valid for whatsapp configure.\n"))
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["payload.json"])
        self.payload.write_text("{}")
        code, _, stderr = self.main(result_file=False)
        self.assertEqual(code, 2)
        self.assertIn("Failed step: validate inputs. Last verified step: none.", stderr)
        self.assertEqual(signal.getsignal(signal.SIGTERM), signal.SIG_DFL)

    def test_exit_codes_pass_through_unchanged(self):
        for code in (0, 1, 3, 130):
            seen = self.main(result_file=False, run_campaign=lambda s, p, o, r=None, code=code: code)[0]
            self.assertEqual(seen, code)
            seen = self.main(run_campaign=self.simulated(lambda progress, code=code: code))[0]
            self.assertEqual((seen, self.document()["exit_code"]), (code, code))


if __name__ == "__main__":
    unittest.main()
