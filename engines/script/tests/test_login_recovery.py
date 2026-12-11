"""Direct navigation and fresh-session recovery when the Campaigns page is not reached after sign-in.

PolicyTests decide when a new browser may be started; they need no browser. BrowserTests run the real sign-in
and landing checks in headless Chromium against a fake tenant that Playwright serves itself (no network,
synthetic credentials). Neither can reach Netcore."""
import contextlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import campaign  # noqa: E402
import netcore  # noqa: E402
import result  # noqa: E402
from playwright.sync_api import Error as PlaywrightError, sync_playwright  # noqa: E402

SETTINGS = types.SimpleNamespace(login_url="https://login.test/", account_name="fake-account",
                                 username="fake.user", password="fake-Pass-99", chromium_path=None)
CAMPAIGNS = netcore.TENANT_ROOT + "/campaign/unified"
OPTIONS = {"stop_after": "preview", "entry": "direct"}


class Case(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.workflows = []

    LIMITS = {netcore.BROWSERS_SETTING: "3", netcore.SUBMISSIONS_SETTING: "3"}

    def run_campaign(self, playwright, workflow=None, channel="sms", **patches):
        """run_campaign with a fake channel and its run folder in a temporary directory."""
        def default(page, payload, progress, stop_after):
            pass

        def wrapped(*args):
            self.workflows.append(args)
            return (workflow or default)(*args)
        fake = campaign.Channel("Fake", netcore.TENANT_ROOT + "/create", None, lambda page, progress: None, wrapped)
        report, out = {}, io.StringIO()

        @contextlib.contextmanager
        def started():
            yield playwright
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(netcore, "sync_playwright", started))
            stack.enter_context(mock.patch.object(netcore, "__file__", str(self.tmp / "netcore.py")))
            stack.enter_context(mock.patch.dict(campaign.CHANNELS, {channel: fake}))
            stack.enter_context(mock.patch.dict(os.environ, self.LIMITS))
            for name, value in patches.items():
                stack.enter_context(mock.patch.object(netcore, name, value))
            stack.enter_context(contextlib.redirect_stdout(out))
            stack.enter_context(contextlib.redirect_stderr(out))
            code = netcore.run_campaign(SETTINGS, {"channel": channel}, OPTIONS, report)
        progress = report["progress"]
        self.output = out.getvalue()
        self.events = [json.loads(line) for line in (progress.run_dir / "events.jsonl").read_text().splitlines()]
        self.document = result.build(exit_code=code, mode="configure", options=OPTIONS, channel=channel,
                                     payload_sha256=None, started_at="now", progress=progress)
        return code

    def outcomes(self):
        return [entry["outcome"] for entry in self.document["browser_attempts"]]


# --------------------------------------------------------------------------- when to start again

class FakePlaywright:
    """Records every browser launch and close; opens nothing."""
    def __init__(self):
        self.log = []
        self.chromium = self

    @contextlib.contextmanager
    def launch(self, **_):
        self.log.append("launch")
        browser = types.SimpleNamespace(new_context=self.new_context)
        try:
            yield browser
        finally:
            self.log.append("close")

    @contextlib.contextmanager
    def new_context(self, **_):
        page = mock.MagicMock()
        page.url = CAMPAIGNS + "?_smt_c=secret"
        yield mock.MagicMock(new_page=lambda: page)


def wrong_landing():
    return netcore.LandingUnavailable("unexpected_landing_page")


def challenge():
    return netcore.AuthenticationNotVerified("security_challenge")


class PolicyTests(Case):
    def attempt(self, landings, workflow=None, authenticate=None):
        """One run whose successive landing checks end as listed: an exception, or None for success."""
        self.playwright = FakePlaywright()
        def submit(page, settings, progress):
            progress.login_submissions += 1
            if authenticate:
                raise authenticate
        self.submitted = mock.Mock(side_effect=submit)
        landings = iter(landings)

        def verify(page, progress, attempt):
            with progress.step("verify the Campaigns page", op="login.campaigns"):
                if error := next(landings):
                    raise error
        return self.run_campaign(self.playwright, workflow, authenticate=self.submitted,
                                 verify_campaigns_landing=verify, install_overlay_handlers=mock.Mock(),
                                 open_campaign_direct=mock.Mock())

    def test_wrong_landing_then_campaigns_continues_in_a_second_browser(self):
        self.assertEqual(self.attempt([wrong_landing(), None]), 0)
        self.assertEqual(self.playwright.log, ["launch", "close", "launch", "close"])
        self.assertEqual((self.submitted.call_count, len(self.workflows)), (2, 1))
        self.assertEqual(self.outcomes(), ["landing_unavailable", "landing_verified"])
        self.assertEqual(self.document["status"], "verified")

    def test_every_attempt_is_recorded_without_query_values(self):
        self.attempt([wrong_landing(), None])
        first = self.document["browser_attempts"][0]
        self.assertEqual((first["attempt"], first["reason"]), (1, "unexpected_landing_page"))
        self.assertEqual(first["landing_url"], CAMPAIGNS.removeprefix("https://"))
        self.assertIsInstance(first["duration_ms"], int)
        finished = [e for e in self.events if e["event"] == "browser_attempt_finished"]
        self.assertEqual([e["attempt"] for e in finished], [1, 2])
        self.assertNotIn("secret", json.dumps(self.events) + json.dumps(self.document))

    def test_stops_after_three_browsers(self):
        self.assertEqual(self.attempt([wrong_landing() for _ in range(3)]), 1)
        self.assertEqual(self.playwright.log.count("launch"), 3)
        self.assertEqual((self.submitted.call_count, self.workflows), (3, []))
        self.assertEqual(self.outcomes(), ["landing_unavailable"] * 3)
        failure = self.document["failure"]
        self.assertEqual((failure["classification"], failure["op"]), ("before_dispatch", "login.campaigns"))
        self.assertIn("3 browser sessions", failure["reason"])
        self.assertEqual(self.document["draft"]["state"], "none")

    def test_unverified_authentication_is_not_retried(self):
        self.assertEqual(self.attempt([challenge()]), 1)
        self.assertEqual(self.outcomes(), ["authentication_not_verified"])
        self.assertEqual(self.submitted.call_count, 1)
        self.assertIn("security_challenge", self.document["failure"]["reason"])

    def test_challenge_after_a_retry_stops_the_recovery(self):
        self.attempt([wrong_landing(), challenge()])
        self.assertEqual(self.submitted.call_count, 2)

    def test_failed_sign_in_is_not_retried(self):
        for error in (AssertionError("rejected"), PlaywrightError("net::ERR")):
            with self.subTest(error=type(error).__name__):
                self.assertEqual(self.attempt([], authenticate=error), 1)
                self.assertEqual(self.playwright.log, ["launch", "close"])
                self.assertEqual(self.outcomes(), ["failed"])

    def test_failure_after_a_persistent_write_is_not_retried(self):
        def saved_then(error):
            def workflow(page, payload, progress, stop_after):
                with progress.step("Next Step", op="setup.next_step"):
                    with progress.action("next_step_click", "server"):
                        pass
                    raise error
            return workflow
        for error in (campaign.StageError("x"), campaign.UncertainOutcome("x"), wrong_landing()):
            with self.subTest(error=type(error).__name__):
                self.attempt([None], saved_then(error))
                self.assertEqual(self.playwright.log, ["launch", "close"])
                self.assertEqual(len(self.document["browser_attempts"]), 1)
                self.assertEqual(self.document["draft"]["state"], "possible")

    def test_other_failure_before_dispatch_is_not_retried(self):
        def workflow(page, payload, progress, stop_after):
            with progress.step("choose tags", op="setup.tags"):
                raise campaign.StageError("no such tag")
        self.assertEqual(self.attempt([None], workflow), 1)
        self.assertEqual(self.playwright.log, ["launch", "close"])
        self.assertEqual(self.document["failure"]["classification"], "before_dispatch")

    def limited(self, landings, browsers, submissions):
        self.LIMITS = {netcore.BROWSERS_SETTING: browsers, netcore.SUBMISSIONS_SETTING: submissions}
        self.attempt(landings)
        return self.playwright.log.count("launch")

    def test_credential_submission_limit_is_separate_from_the_browser_limit(self):
        self.assertEqual(self.limited([wrong_landing()], "3", "1"), 1)
        self.assertIn("credential submission limit", self.document["failure"]["reason"])
        self.assertEqual(self.limited([wrong_landing()] * 2, "3", "2"), 2)
        self.assertEqual(self.limited([wrong_landing()] * 2, "2", "3"), 2)

    def test_default_limits(self):
        with mock.patch.dict(os.environ):
            for name in (netcore.BROWSERS_SETTING, netcore.SUBMISSIONS_SETTING):
                os.environ.pop(name, None)
            self.assertEqual(netcore.recovery_limits(), (3, 1))

    def test_limits_never_exceed_three_and_bad_values_allow_one(self):
        for value, expected in (("9", 3), ("0", 1), ("-2", 1), ("x", 1), ("", 1), ("2", 2)):
            with self.subTest(value=value), mock.patch.dict(os.environ, {netcore.BROWSERS_SETTING: value,
                                                                        netcore.SUBMISSIONS_SETTING: value}):
                self.assertEqual(netcore.recovery_limits(), (expected, expected))

    def test_any_recorded_action_forbids_a_restart(self):
        progress, playwright = netcore.Progress(), FakePlaywright()
        with contextlib.redirect_stdout(io.StringIO()), progress.step("x", op="setup.next_step"):
            with progress.action("next_step_click", "server"):
                pass
        with mock.patch.multiple(netcore, authenticate=mock.Mock(),
                                 verify_campaigns_landing=mock.Mock(side_effect=wrong_landing())), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(netcore.LandingUnavailable):
            with netcore.signed_in_campaigns(playwright, SETTINGS, progress):
                pass
        self.assertEqual(playwright.log, ["launch", "close"])

    def test_interrupt_during_recovery_stops(self):
        self.assertEqual(self.attempt([wrong_landing(), KeyboardInterrupt()]), 130)
        self.assertEqual(self.outcomes(), ["landing_unavailable", "interrupted"])

    def test_sanitized_url(self):
        for url, expected in (
                (CAMPAIGNS + "?token=1#x", CAMPAIGNS.removeprefix("https://")),
                (netcore.TENANT_ROOT + "/user/9876543210/a1b2", netcore.TENANT_ROOT.removeprefix("https://") + "/user/[id]/[id]"),
                ("https://other.test/jane/secret?x=1", "other.test"),
                ("https://tprappin2r.netcoresmartech.com/othertenant/x", "tprappin2r.netcoresmartech.com"),
                ("about:blank", None), ("https://[bad", None)):
            with self.subTest(url=url):
                self.assertEqual(netcore.sanitized_url(url), expected)


# --------------------------------------------------------------------------- the checks, in Chromium

LOGIN = """<form id="loginForm" onsubmit="event.preventDefault(); location='@TARGET@'">
<input id="accountName"><input id="userName"><input id="password" type="password">
<button id="btnLogin" type="submit">Login</button></form>"""
HEADER = '<div class="nxt-ia-header-sticky"><button>CREATE</button></div>'
HEADING = '<nxt-list><span class="nxt-listing-title">Campaigns</span></nxt-list>'
GOOD = HEADER + HEADING
DASHBOARD = netcore.TENANT_ROOT + "/dashboard"
POPUP = f"""<div id="app" aria-hidden="true">{GOOD}</div><div role="dialog" id="d">
<h2>Action required: Dropped events detected</h2>
<button onclick="d.remove(); app.removeAttribute('aria-hidden')">DISMISS</button></div>"""


class BrowserTests(Case):
    @classmethod
    def setUpClass(cls):
        cls.real = sync_playwright().start()
        cls.addClassCleanup(cls.real.stop)
        timeouts = mock.patch.multiple(netcore, UI_TIMEOUT=1_500, NAVIGATION_TIMEOUT=3_000)
        timeouts.start()
        cls.addClassCleanup(timeouts.stop)

    def sign_in(self, *landings, workflow=None):
        """One run. Each landing, one per browser: (URL the sign-in leads to, the page there, and optionally
        the page at the Campaigns URL if it differs)."""
        self.calls, self.chromium = Counter(), self
        remaining = list(landings)

        @contextlib.contextmanager
        def launch(**_):
            self.calls["launch"] += 1
            target, body, campaigns = (*remaining.pop(0), None)[:3]

            def serve(route):
                url = route.request.url
                if url.startswith(SETTINGS.login_url):
                    page = LOGIN.replace("@TARGET@", target)
                else:
                    if netcore.CAMPAIGNS_URL.match(url):
                        self.calls["campaigns"] += 1
                    page = campaigns if campaigns is not None and netcore.CAMPAIGNS_URL.match(url) else body
                route.fulfill(content_type="text/html", body=page)

            @contextlib.contextmanager
            def new_context(**_):
                with browser.new_context() as context:
                    context.route("**/*", serve)
                    yield context
            with self.real.chromium.launch(headless=True) as browser:
                yield types.SimpleNamespace(new_context=new_context)
        self.launch = launch
        return self.run_campaign(self, workflow)

    def attempts(self):
        return [(e["outcome"], e["reason"]) for e in self.document["browser_attempts"]]

    def test_campaigns_page_needs_one_browser(self):
        self.assertEqual(self.sign_in((CAMPAIGNS + "?_smt_c=1", GOOD)), 0, self.output)
        self.assertEqual(self.attempts(), [("landing_verified", None)])

    def test_another_admin_page_then_campaigns(self):
        self.assertEqual(self.sign_in((DASHBOARD + "?t=secret", HEADER), (CAMPAIGNS, GOOD)), 0, self.output)
        self.assertEqual(self.attempts(), [("landing_unavailable", "unexpected_landing_page"),
                                           ("landing_verified", None)])
        self.assertEqual(self.document["browser_attempts"][0]["landing_url"], DASHBOARD.removeprefix("https://"))
        self.assertNotIn("secret", json.dumps(self.events))
        self.assertEqual(len(self.workflows), 1)

    def test_direct_navigation_recovers_without_a_second_sign_in(self):
        self.assertEqual(self.sign_in((DASHBOARD + "?t=secret", HEADER, GOOD)), 0, self.output)
        self.assertEqual(self.calls["launch"], 1)
        attempt = self.document["browser_attempts"][0]
        self.assertEqual((attempt["outcome"], attempt["reason"], attempt["direct_navigation"], attempt["landing_url"]),
                         ("landing_verified", "unexpected_landing_page", "succeeded", DASHBOARD.removeprefix("https://")))
        self.assertEqual(len(self.workflows), 1)

    def test_direct_navigation_comes_before_a_fresh_browser(self):
        self.assertEqual(self.sign_in((DASHBOARD, HEADER), (CAMPAIGNS, GOOD)), 0, self.output)
        self.assertEqual(self.document["browser_attempts"][0]["direct_navigation"], "failed")
        self.assertEqual(self.calls["launch"], 2)

    def test_direct_navigation_is_a_read_not_an_action(self):
        self.sign_in((DASHBOARD, HEADER, GOOD))
        actions = [e["action"] for e in self.events if e["event"] == "action_boundary"]
        self.assertEqual(actions, ["open_create_route"])

    def test_sign_in_page_after_direct_navigation_is_not_retried(self):
        self.assertEqual(self.sign_in((DASHBOARD, HEADER, LOGIN)), 1)
        self.assertEqual((self.calls["launch"], self.attempts()), (1, [("authentication_not_verified", "login_page_shown")]))

    def test_blank_tenant_page_is_not_an_authenticated_session(self):
        for target in (DASHBOARD, CAMPAIGNS):
            for body in ("", "<p>Loading</p>", HEADING, '<div class="nxt-ia-header-sticky" style="height:9px"></div>'):
                with self.subTest(target=target, body=body):
                    self.assertEqual(self.sign_in((target, body, body)), 1)
                    self.assertEqual(self.calls["launch"], 1)
                    self.assertEqual(self.calls["campaigns"], int(target == CAMPAIGNS))   # no navigation
                    self.assertEqual(self.attempts(), [("authentication_not_verified", "no_authenticated_session_shown")])
                    self.assertEqual(self.document["failure"]["op"], "login.session")

    def test_one_submission_is_counted_for_one_sign_in(self):
        self.LIMITS = {}
        with mock.patch.dict(os.environ):
            os.environ.pop(netcore.SUBMISSIONS_SETTING, None)
            self.assertEqual(self.sign_in((DASHBOARD, HEADER)), 1)
        self.assertEqual((self.calls["launch"], [e["event"] for e in self.events].count("credentials_submitted")), (1, 1))

    def test_matching_page_content_on_another_url_is_not_enough(self):
        self.sign_in((DASHBOARD, GOOD, HEADER), (CAMPAIGNS, GOOD))
        self.assertEqual(self.attempts()[0][1], "unexpected_landing_page")

    def test_campaigns_url_without_its_page_is_not_enough(self):
        no_create = '<div class="nxt-ia-header-sticky"><a href="#">Account</a></div>' + HEADING
        self.assertEqual(self.sign_in((CAMPAIGNS, HEADER), (CAMPAIGNS, no_create), (CAMPAIGNS, HEADER)), 1)
        self.assertEqual([reason for _, reason in self.attempts()],
                         ["campaigns_heading_missing", "create_button_missing", "campaigns_heading_missing"])

    def test_known_popup_is_dismissed_in_the_same_browser(self):
        self.assertEqual(self.sign_in((CAMPAIGNS, POPUP)), 0, self.output)
        self.assertEqual(self.calls["launch"], 1)

    def test_evidence_is_recorded_for_a_missing_page(self):
        self.sign_in((CAMPAIGNS, "<p>private text</p>" + HEADER), (CAMPAIGNS, GOOD))
        evidence = [e for e in self.events if e["event"] == "landing_evidence"][0]
        self.assertEqual((evidence["reason"], evidence["signed_in"], evidence["heading_count"]),
                         ("campaigns_heading_missing", True, 0))
        self.assertNotIn("private text", json.dumps(self.events))

    def test_challenges_are_not_retried(self):
        for body in ('<iframe src="https://x.test/captcha" width=9 height=9></iframe>',
                     '<input autocomplete="one-time-code">', "<p>Enter the OTP sent to your phone</p>",
                     "<p>Two-factor authentication</p>", "<p>Your account has been locked</p>"):
            with self.subTest(body=body):
                self.assertEqual(self.sign_in((DASHBOARD, body)), 1)
                self.assertEqual(self.calls["launch"], 1)
                self.assertIn("security_challenge", self.document["failure"]["reason"])

    def test_sign_in_form_on_the_tenant_is_not_retried(self):
        self.assertEqual(self.sign_in((DASHBOARD, LOGIN)), 1)
        self.assertEqual(self.calls["launch"], 1)
        self.assertIn("login_page_shown", self.document["failure"]["reason"])

    def test_wrong_tenant_is_not_retried(self):
        self.assertEqual(self.sign_in(("https://other.test/app", GOOD)), 1)
        self.assertEqual((self.calls["launch"], self.document["failure"]["op"]), (1, "login.submit"))
        self.assertEqual(self.document["browser_attempts"][0]["landing_url"], "other.test")

    def test_leaving_the_tenant_after_sign_in_is_not_retried(self):
        self.assertEqual(self.sign_in((DASHBOARD, "<script>setTimeout(()=>location='https://other.test/',700)</script>")), 1)
        self.assertEqual(self.calls["launch"], 1)
        self.assertIn("left_approved_tenant", self.document["failure"]["reason"])

    def test_campaign_text_that_mentions_otp_does_not_look_like_a_challenge(self):
        self.sign_in((DASHBOARD, HEADER + "<p>OTP reminder campaign</p>"), (CAMPAIGNS, GOOD))
        self.assertEqual(self.calls["launch"], 2)


if __name__ == "__main__":
    unittest.main()
