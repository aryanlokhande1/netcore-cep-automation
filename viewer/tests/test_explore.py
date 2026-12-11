"""Exploratory capture: sanitizing rules and evidence files (headless Chromium, no network)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import explore  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # host without Playwright: only the pure functions are tested
    sync_playwright = None

SECRETS = ("jane.doe", "9876543210", "hunter2", "Alice Customer", "9123456789", "rahul@", "5551234567",
           "abcdSECRET123", "VIP Club", "SECRETTOKEN123", "SECRETKEY9", "a1b2c3d4e5f6a1b2c3d4e5f6a1b2")
FIXTURE = """<!doctype html><html><head><title>Upload for jane.doe@example.com</title></head><body>
<h1>Create segment</h1>
<label for="seg">Segment name</label><input id="seg" formcontrolname="segmentName" value="VIP Club 9876543210">
<input type="password" name="password" value="hunter2">
<input type="file" accept=".csv" data-sa-bind="csv-upload" style="display:none">
<button aria-label="Upload CSV">Upload</button>
<table><tr><th>Name</th><th>Phone</th></tr><tr><td>Alice Customer</td><td>9123456789</td></tr></table>
<div style="cursor:pointer">Contact rahul@example.org</div>
<span role="status">Session a1b2c3d4e5f6a1b2c3d4e5f6a1b2</span>
<select formcontrolname="listType"><option>Static list</option><option>Dynamic 5551234567</option></select>
<a href="/segments/edit?token=abcdSECRET123&id=42#step?x=1">Edit</a>
<textarea name="notes">VIP Club notes</textarea>
</body></html>"""


class RecorderTests(unittest.TestCase):
    def test_writes_after_close_are_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = explore.Recorder(Path(tmp) / "session")
            recorder._write(recorder._navigation, {"event": "before"})
            recorder.close()
            recorder._write(recorder._navigation, {"event": "after"})   # must not raise
            lines = (recorder.dir / "navigation.jsonl").read_text().splitlines()
            self.assertEqual([json.loads(l)["event"] for l in lines], ["before"])


class SanitizeTests(unittest.TestCase):
    def test_clean_replaces_personal_looking_values(self):
        self.assertEqual(explore.clean("Mail jane.doe@example.com or +91 98765-43210"), "Mail <email> or +<digits>")
        self.assertEqual(explore.clean("Campaign 2026 step 3"), "Campaign 2026 step 3")
        self.assertEqual(explore.clean("x" * 100, 10), "x" * 10 + "…")

    def test_urls_keep_route_and_drop_query_values(self):
        url = "https://user:pw@app.test:8443/a/jane%40x.com/b?token=SECRET&id=1#/upload?step=2"
        self.assertEqual(explore.sanitize_url(url), {
            "url": "https://app.test:8443/a/<email>/b#/upload", "query_keys": ["id", "token"],
            "fragment_query_keys": ["step"]})
        self.assertEqual(explore.sanitize_url("data:text/html,secret"), {"url": "data:"})
        self.assertEqual(explore.sanitize_url("about:blank"), {"url": "about:blank"})
        self.assertEqual(explore.sanitize_url(
            "https://t.netcoresmartech.com/bajajfinservmarket/admin/index.php")["url"],
            "https://t.netcoresmartech.com/bajajfinservmarket/admin/index.php")

    def test_labels_become_safe_folder_names(self):
        self.assertEqual(explore.slug("Upload dialog: step 2!"), "upload-dialog-step-2")
        self.assertEqual(explore.slug("***"), "capture")


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class CaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.recorder = explore.Recorder(Path(self.tmp.name) / "session")
        self.addCleanup(self.recorder.close)
        self.context = self.browser.new_context()
        self.addCleanup(self.context.close)   # cleanups run in reverse: the context closes first, like main()
        self.recorder.attach(self.context)
        self.page = self.context.new_page()

    def test_events_after_the_recorder_closes_do_not_break_the_driver(self):
        """Regression: closing the recorder before its context made the page "close" event write to a
        closed file; the error surfaced in the next test as "Browser.new_context: I/O operation on
        closed file"."""
        self.recorder.close()
        self.context.close()          # delivers page_closed after the recorder has closed
        context = self.browser.new_context()
        context.new_page().close()
        context.close()
        events = [json.loads(l)["event"] for l in (self.recorder.dir / "navigation.jsonl").read_text().splitlines()]
        self.assertEqual(events, ["page_opened"])

    def files_text(self):
        return "\n".join(p.read_text(errors="replace") for p in Path(self.tmp.name).rglob("*")
                         if p.is_file() and p.suffix != ".png")

    def serve(self, body):
        self.context.route("https://app.test/**", lambda route: route.fulfill(
            status=200, content_type="text/html", body=body))

    def test_dom_capture_keeps_structure_and_selectors_but_no_values(self):
        self.serve(FIXTURE)
        self.page.goto("https://app.test/segments?token=SECRETTOKEN123")
        target = self.recorder.capture(self.page, "upload page", screenshot=True)
        dom = json.loads((target / "dom.json").read_text())
        text = json.dumps(dom)
        for secret in SECRETS:
            self.assertNotIn(secret, text)
        elements = dom["frames"][0]["elements"]
        by_tag = lambda tag: [e for e in elements if e["tag"] == tag]
        self.assertEqual(dom["frames"][0]["title"], "Upload for <email>")
        self.assertIn('get_by_role("button", name="Upload CSV", exact=True)',
                      by_tag("button")[0]["selectors"]["playwright"])
        upload = [e for e in by_tag("input") if e.get("type") == "file"][0]
        self.assertFalse(upload["visible"])
        self.assertEqual(upload["field"]["accept"], ".csv")
        self.assertEqual(upload["data"], {"data-sa-bind": "csv-upload"})
        name = [e for e in by_tag("input") if e.get("formcontrolname") == "segmentName"][0]
        self.assertEqual(name["field"], {"has_value": True})
        self.assertIn('get_by_label("Segment name", exact=True)', name["selectors"]["playwright"])
        self.assertEqual(name["selectors"]["css"], "input#seg")
        self.assertEqual(name["selectors"]["css_matches"], 1)
        self.assertEqual([e["text"] for e in by_tag("th")], ["Name", "Phone"])
        self.assertEqual(by_tag("table")[0]["table"], {"rows": 2, "columns": 2})
        self.assertEqual(by_tag("select")[0]["field"]["options"], ["Static list", "Dynamic <digits>"])
        self.assertEqual(by_tag("a")[0]["href"], "https://app.test/segments/edit#step")
        self.assertEqual((dom["url"], dom["query_keys"]), ("https://app.test/segments", ["token"]))
        pointer = [e for e in elements if e["tag"] == "div"][0]
        self.assertEqual(pointer["text"], "Contact <email>")
        self.assertTrue(pointer["text_redacted"])
        self.assertTrue((target / "screenshot.png").read_bytes().startswith(b"\x89PNG"))
        self.assertEqual(self.page.locator("[data-netcore-explore-mask]").count(), 0)

    def test_outline_locates_plain_text_without_keeping_it(self):
        self.serve("""<table class="map"><tr><th>Column</th><th>Sample</th></tr>
            <tr><td>FIRSTNAME</td><td>Alice Customer</td></tr><tr><td>MOBILE</td><td>9123456789</td></tr></table>
            <div class="confirm"><p>List ID: 777888</p><p>Upload Request ID</p><b>req-4455</b>
            <span>jane.doe@example.com</span></div>""")
        self.page.goto("https://app.test/upload")
        dom = json.loads((self.recorder.capture(self.page, "map", screenshot=False) / "dom.json").read_text())
        text = json.dumps(dom)
        for secret in SECRETS + ("777888", "req-4455", "Alice"):
            self.assertNotIn(secret, text)
        items = dom["frames"][0]["outline"]["items"]
        words = {i["wording"]: i for i in items if "wording" in i}
        self.assertEqual((words["firstname"]["row_index"], words["firstname"]["cell_index"]), (1, 0))
        self.assertEqual(words["list id"]["rest"], "digits(6)")
        self.assertIn("upload request id", words)
        shapes = [i["shape"] for i in items if "shape" in i]
        for expected in ("id_like(8)", "email", "digits(10)"):
            self.assertIn(expected, shapes)

    def test_navigation_and_network_logs_have_no_values(self):
        def fulfil(route):
            if "/api/" in route.request.url:
                route.fulfill(status=201, content_type="application/json", body='{"ok": true}')
            else:
                route.fulfill(status=200, content_type="text/html", body="<p>segments</p>")
        self.context.route("https://app.test/**", fulfil)
        self.page.goto("https://app.test/segments/new?token=SECRETTOKEN123&id=7#/upload?step=2")
        self.page.evaluate("fetch('/api/upload?key=SECRETKEY9', {method: 'POST', body: 'phone\\n9123456789'})")
        self.page.wait_for_timeout(500)
        self.page.evaluate("setTimeout(() => confirm('Delete 9876543210?'), 0)")
        self.page.wait_for_timeout(500)
        text = self.files_text()
        for secret in SECRETS:
            self.assertNotIn(secret, text)
        navigation = [json.loads(l) for l in (self.recorder.dir / "navigation.jsonl").read_text().splitlines()]
        visited = [e for e in navigation if e["event"] == "navigated" and e["url"].startswith("https")][0]
        self.assertEqual(visited["url"], "https://app.test/segments/new#/upload")
        self.assertEqual(visited["query_keys"], ["id", "token"])
        self.assertEqual(visited["fragment_query_keys"], ["step"])
        self.assertIn({"event": "dialog_dismissed", "page": 1, "type": "confirm"},
                      [{k: v for k, v in e.items() if k != "ts"} for e in navigation])
        network = [json.loads(l) for l in (self.recorder.dir / "network.jsonl").read_text().splitlines()]
        upload = [e for e in network if e["method"] == "POST"][0]
        self.assertEqual((upload["url"], upload["query_keys"], upload["status"], upload["resource"]),
                         ("https://app.test/api/upload", ["key"], 201, "fetch"))
        self.assertEqual(upload["response_content_type"], "application/json")


if __name__ == "__main__":
    unittest.main()
