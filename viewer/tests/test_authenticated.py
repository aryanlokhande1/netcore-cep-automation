"""Authenticated exploration. The browser tests run the real engine login against a fake tenant that
Playwright serves itself (no network, synthetic credentials)."""
import contextlib
import io
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import authenticated  # noqa: E402
import explore  # noqa: E402

ENGINE = next((p for p in (authenticated.ENGINE_DIR, Path(__file__).resolve().parents[2] / "engines/script")
               if (p / "netcore.py").is_file()), None)
try:
    from playwright.sync_api import sync_playwright
    netcore, run = authenticated.load_engine(ENGINE)
except ImportError:
    sync_playwright = None

SETTINGS = types.SimpleNamespace(login_url="https://login.test/", account_name="fake-account",
                                 username="fake.user", password="fake-Pass-99", chromium_path=None)
SECRETS = ("fake.user", "fake-Pass-99", "fake-account")
TENANT = "https://tprappin2r.netcoresmartech.com/bajajfinservmarket/"
LOGIN = """<form id="loginForm" onsubmit="event.preventDefault(); %s">
<input id="accountName"><input id="userName"><input id="password" type="password">
<button id="btnLogin" type="submit">Login</button></form><p id="m"></p>"""
HOME = """<div class="nxt-ia-header-sticky"><button>CREATE</button></div>
<nxt-list><span class="nxt-listing-title">Campaigns</span></nxt-list><nav>%s</nav>"""


class PureTests(unittest.TestCase):
    def test_redact_replaces_values_at_any_depth_and_case(self):
        value = {"a": ["hi FAKE.user", {"b": "x fake-Pass-99"}], "n": 3}
        self.assertEqual(authenticated.redact(value, SECRETS),
                         {"a": ["hi <credential>", {"b": "x <credential>"}], "n": 3})

    def test_tenant_account_name_is_not_a_secret(self):
        self.assertEqual(authenticated.secrets_of(SETTINGS, "^https://x/fake-account/"), ["fake-Pass-99", "fake.user"])

    def test_contact_values_are_removed_only_as_whole_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.csv"
            path.write_text("CUSTID,EMAIL,MOBILE,FIRSTNAME\nC-77,a.b@example.com,0000000001,Asha\n1,,0000000002,Al\n")
            values, rows = authenticated.csv_values(path)
        self.assertEqual((rows, "Al" in values, "1" in values), (2, False, False))
        pattern = authenticated.contact_pattern(values)
        self.assertEqual(authenticated.redact_contacts({"t": ["Hi ASHA", "Ashanti", "EMAIL"]}, pattern),
                         {"t": ["Hi <contact>", "Ashanti", "EMAIL"]})

    def test_segment_csv_needs_login_and_drops_screenshots(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            explore.parse_args(["--segment-csv", "x.csv"])
        self.assertTrue(explore.parse_args(["--login", "--segment-csv", "x.csv"]).no_screenshots)

    def test_login_and_url_exclude_each_other(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            explore.parse_args(["--login", "--url", "https://x.test"])

    def test_recorder_removes_credentials(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = explore.Recorder(Path(tmp) / "s", SECRETS)
            recorder._write(recorder._navigation, {"event": "x", "url": "https://t/fake.user"})
            recorder.close()
            self.assertNotIn("fake.user", (Path(tmp) / "s/navigation.jsonl").read_text())


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class SignInTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        cls.browser = cls.playwright.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)
        cls.timeouts = netcore.UI_TIMEOUT, netcore.NAVIGATION_TIMEOUT
        netcore.UI_TIMEOUT = netcore.NAVIGATION_TIMEOUT = 2_000
        cls.addClassCleanup(lambda: (setattr(netcore, "UI_TIMEOUT", cls.timeouts[0]),
                                     setattr(netcore, "NAVIGATION_TIMEOUT", cls.timeouts[1])))

    def start(self, on_submit, home=HOME % "", login=None):
        context = self.browser.new_context()
        self.addCleanup(context.close)
        self.submissions = []

        def serve(route):
            url = route.request.url
            if url.endswith("/submitted"):
                self.submissions.append(url)
                return route.fulfill(status=204)
            if url.startswith("https://login.test/") and login == "abort":
                return route.abort("connectionrefused")
            body = LOGIN % ("fetch('https://login.test/submitted'); " + on_submit) if "login.test" in url else home
            route.fulfill(status=200, content_type="text/html", body=body)
        context.route("**/*", serve)
        return context.new_page()

    def sign_in(self, page):
        self.out = io.StringIO()
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out):
            authenticated.sign_in(page, SETTINGS, netcore, explore.sanitize_url, explore.clean)

    def failure(self, page):
        with self.assertRaises(authenticated.LoginFailed) as caught:
            self.sign_in(page)
        text = str(caught.exception)
        for secret in SECRETS:
            self.assertNotIn(secret, text + self.out.getvalue())
        return text

    def test_success_then_lists(self):
        page = self.start(f"location='{TENANT}home'", HOME % "<nxt-lists-listing>Lists</nxt-lists-listing>")
        self.sign_in(page)
        self.assertIsNone(authenticated.open_lists(page, netcore))
        self.assertEqual(page.url, netcore.TENANT_ROOT + "/data/lists")

    def test_missing_lists_page_is_reported(self):
        page = self.start(f"location='{TENANT}home'")
        self.sign_in(page)
        self.assertIn("did not appear", authenticated.open_lists(page, netcore))

    def test_file_chooser_gets_the_segment_csv(self):
        page = self.start("")
        page.set_content("<input type=file id=f>")
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            path = Path(tmp) / "c.csv"
            path.write_text("CUSTID\n1\n")
            explore.supply_csv(page.context, path)
            page.locator("#f").click()
            page.wait_for_function("document.getElementById('f').files.length === 1")

    def test_unknown_landing_page_on_the_tenant_still_hands_over(self):
        page = self.start(f"location='{TENANT}home'", "<h1>Dashboard</h1>")
        self.sign_in(page)
        self.assertIn("Campaigns landing page was not recognised", self.out.getvalue())

    def test_rejected_credentials_are_submitted_once_and_explained(self):
        page = self.start("document.getElementById('m').textContent='Invalid password for fake.user'")
        text = self.failure(page)
        self.assertIn("page message: Invalid password for <credential>", text)
        self.assertIn("login form still shown", text)
        self.assertEqual(len(self.submissions), 1)

    def test_wrong_tenant_fails(self):
        text = self.failure(self.start("location='https://other.test/app'"))
        self.assertIn("page: https://other.test/app", text)

    def test_network_error_before_submission(self):
        text = self.failure(self.start("", login="abort"))
        self.assertRegex(text, r"network error ERR_CONNECTION_REFUSED; credentials were not submitted")

    def test_password_page_is_recognised(self):
        page = self.start("")
        page.goto("https://login.test/")
        self.assertTrue(explore.shows_password_field(page))


if __name__ == "__main__":
    unittest.main()
