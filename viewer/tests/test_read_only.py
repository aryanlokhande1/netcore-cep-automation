"""Exploratory browser --read-only and delayed captures (no network)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import explore  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

ROOT = "https://tenant.netcoresmartech.com/x/admin/index.php"
WRITES = ("alldata/lists/create_list", "v1/contacts/upload_contacts", "v1/contacts/save_contacts_attributes",
          "v1/contacts/save_attribute_map", "alldata/lists/delete_list", "alldata/lists/updateList", "upload",
          "campaign/autosave", "campaign/auto_save_campaign", "campaign/saveDraft", "campaign/draft")
READS = ("alldata/lists/get_list", "v1/contacts/get_contacts", "alldata/contacts_overview", "x/upload_logs",
         "campaigns_api/get_campaign_stats", "campaign/draft_list", "x/settings", "x/address", "x/download.svg")


class Rules(unittest.TestCase):
    def test_writes_and_reads(self):
        for path in WRITES:
            self.assertTrue(explore.is_write("POST", f"{ROOT}/{path}?a=1", "xhr"), path)
        for path in READS:
            self.assertFalse(explore.is_write("POST", f"{ROOT}/{path}", "xhr"), path)
        self.assertTrue(explore.is_write("DELETE", f"{ROOT}/x/1", "fetch"))
        self.assertFalse(explore.is_write("GET", f"{ROOT}/data/all_contacts/upload_file", "document"))

    def test_only_netcore_is_matched(self):
        self.assertTrue(explore.NETCORE_URL.match(ROOT))
        self.assertFalse(explore.NETCORE_URL.match("https://example.test/netcoresmartech.com/"))

    def test_labels(self):
        self.assertEqual(explore.parse_label("+8 row hover\n"), (8, "row hover"))
        self.assertEqual(explore.parse_label("menu\n"), (0, "menu"))

    def test_arguments(self):
        self.assertEqual(explore.parse_args(["--login", "--read-only", "--known", "AB_1"]).known, ["ab_1"])
        for argv in (["--read-only"], ["--login", "--read-only", "--allow-downloads"],
                     ["--login", "--read-only", "--segment-csv", "/x.csv"]):
            with self.assertRaises(SystemExit):
                explore.parse_args(argv)


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class GuardTest(unittest.TestCase):
    def test_browser(self):
        served = []

        def serve(route):
            served.append(route.request.url)
            route.fulfill(status=200, content_type="text/html",
                          body='<input type="file"><table><tr><td>5242267</td><td>Completed</td><td>Secret</td></tr></table>')
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context()
            context.route("**/*", serve)         # nothing leaves the test
            page = context.new_page()
            guard = explore.Guard(context)
            page.goto(ROOT + "/data/all_contacts/upload_file")
            post = "u => fetch(u, {method: 'POST', body: 'x'}).then(() => 'sent', () => 'blocked')"
            for path in WRITES:
                self.assertEqual(page.evaluate(post, f"{ROOT}/{path}"), "blocked", path)
            for path in READS:
                self.assertEqual(page.evaluate(post, f"{ROOT}/{path}"), "sent", path)
            page.locator("input").click()
            page.wait_for_timeout(300)
            self.assertEqual(page.evaluate("document.querySelector('input').files.length"), 0)
            items = explore.capture_dom(page, ["5242267"])["frames"][0]["outline"]["items"]
            self.assertEqual([i.get("wording") for i in items], ["5242267", "completed", None])
            # Locked: any name, host or transport; reads by GET still pass.
            any_name = f"{ROOT}/campaigns_api"
            get = "u => fetch(u).then(() => 'sent', () => 'blocked')"
            before = len(served)
            guard.locked = True
            for url in (any_name, f"{ROOT}/alldata/lists/get_list", "https://other.example/x"):
                self.assertEqual(page.evaluate(post, url), "blocked", url)
            page.evaluate("u => navigator.sendBeacon(u, 'x')", any_name)
            page.wait_for_timeout(300)
            self.assertEqual(len(served), before)
            self.assertEqual(page.evaluate(get, any_name), "sent")
            self.assertEqual(page.evaluate(get, f"{ROOT}/campaign/autosave"), "blocked")

            # Opening a form: the earlier tab is closed first, and the lock is back on afterwards.
            form = explore.open_setup(context, guard, ROOT + explore.SETUP_ROUTES["sms"], settle=200)
            self.assertTrue(page.is_closed() and guard.locked)
            self.assertEqual(form.evaluate(post, any_name), "blocked")

            # A page that posts from its unload handler cannot do so while being replaced.
            form.evaluate("u => addEventListener('pagehide', () => navigator.sendBeacon(u, 'x'))", any_name + "/unload")
            explore.open_setup(context, guard, ROOT + explore.SETUP_ROUTES["rcs"], settle=200)
            self.assertFalse([u for u in served if u.endswith("/unload")])
            browser.close()
        self.assertFalse([u for u in served for w in WRITES if u.partition("?")[0].endswith("/" + w)])


if __name__ == "__main__":
    unittest.main()
