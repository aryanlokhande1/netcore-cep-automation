"""Google Analytics: payload rules, Preview comparison, and the Setup form in a real browser.

The form repeats the markup captured from Netcore on all three channels (exploration 20261211-093414).
The browser tests need Playwright and run in the container; nothing reaches the network.
"""
import copy
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run  # noqa: E402
from test_payload import VALID, write  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
    import campaign
    import netcore
except ImportError:
    sync_playwright = None

UTM = {"google_analytics_tracking": True, "utm_source": "INT_CAMP", "use_case_name": "UseCase01"}
PAYLOAD = {**VALID, **UTM}
RCS = {**PAYLOAD, "channel": "rcs"}


def form(medium: str, on: bool = True) -> str:
    def field(key, label, value):
        return (f'<mat-form-field><label for="{key}">{label} ({key})</label>'
                f'<input id="{key}" formcontrolname="{key}" value="{value}"></mat-form-field>')
    fields = "".join(field(*f) for f in (("utm_source", "Source", "Netcore"), ("utm_medium", "Medium", medium),
                     ("utm_campaign", "Campaign", ""), ("utm_content", "Content", "old"), ("utm_term", "Term", "Campaign")))
    return f"""<input id="campaign_name_1" aria-label="Campaign name">
      <nxt-ga-analytics data-sit="ga_tracking"><form><div class="row"><div class="col-12">
        <h3>Google Analytics tracking</h3>
        <mat-slide-toggle id="ga_enabled" formcontrolname="ga_enabled"><button id="ga_enabled-button" type="button"
          role="switch" aria-checked="{str(on).lower()}" style="width:32px;height:16px"></button></mat-slide-toggle>
        </div></div><div id="fields" {'' if on else 'hidden'}>{fields}</div></form></nxt-ga-analytics>
      <script>{{   // a block: set_content keeps the page's globals, so a second form could not declare b again
        const b = document.querySelector('#ga_enabled-button');
        b.onclick = () => {{ const v = b.getAttribute('aria-checked') !== 'true';
          b.setAttribute('aria-checked', v); document.querySelector('#fields').hidden = !v; }};
        document.querySelector('#campaign_name_1').oninput = e => utm_campaign.value = e.target.value;
        window.edited = []; document.querySelector('#fields').oninput = e => edited.push(e.target.id);
      }}</script>"""


class Payload(unittest.TestCase):
    def errors(self, payload):
        try:
            run.validate_payload(write(payload), "configure")
        except run.InputError as exc:
            return str(exc)
        return ""

    def test_fields_come_together_and_need_tracking(self):
        self.assertEqual(self.errors(PAYLOAD), "")
        self.assertEqual(self.errors({**VALID, "google_analytics_tracking": True}), "")   # as before
        for missing in ("utm_source", "use_case_name"):
            self.assertIn("send both or neither", self.errors({k: v for k, v in PAYLOAD.items() if k != missing}))
        for tracking in (False, None):
            payload = {**PAYLOAD, "google_analytics_tracking": tracking}
            if tracking is None:
                del payload["google_analytics_tracking"]
            self.assertIn("need google_analytics_tracking to be true", self.errors(payload))
        for bad in ("", "  ", 5, "<source>"):
            self.assertIn("utm_source:", self.errors({**PAYLOAD, "utm_source": bad}))


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class Preview(unittest.TestCase):
    ROWS = [("source", ["INT_CAMP"]), ("medium", ["WhatsApp"]), ("campaign tracking", ["Test campaign"]),
            ("content tracking", []), ("term", ["UseCase01"])]
    FIELDS = {"utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term"}

    def compare(self, rows):
        pairs = [{"key": k, "values": v} for k, v in rows]
        medium = {"utm_medium": lambda values: " ".join(values) == "WhatsApp"}
        result = campaign.compare_preview(pairs, copy.deepcopy(PAYLOAD), medium)
        return {key: set(value) & self.FIELDS for key, value in result.items()}

    def test_shown_rows_are_compared(self):
        self.assertEqual(self.compare(self.ROWS)["matched"], self.FIELDS)

    def test_absent_rows_are_not_reported_as_verified(self):
        self.assertEqual(self.compare([])["not_displayed"], self.FIELDS)

    def test_each_difference_is_a_mismatch(self):
        for index, (key, _) in enumerate(self.ROWS):
            rows = [*self.ROWS[:index], (key, ["other"]), *self.ROWS[index + 1:]]
            with self.subTest(key):
                self.assertEqual(len(self.compare(rows)["mismatched"]), 1)


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class Form(unittest.TestCase):
    def setUp(self):
        self.playwright = sync_playwright().start()
        self.addCleanup(self.playwright.stop)
        self.page = self.playwright.chromium.launch(headless=True).new_page()

    def run_form(self, medium="WhatsApp", on=True, payload=PAYLOAD):
        self.page.set_content(form(medium, on))
        self.page.fill("#campaign_name_1", payload["campaign_name"])
        return campaign.analytics(self.page, netcore.Progress(), payload)

    def shown(self):
        return [self.page.input_value(f"#utm_{k}") for k in ("source", "medium", "campaign", "content", "term")]

    def test_sets_and_reads_back_every_field(self):
        for on in (True, False):
            with self.subTest(on=on):
                checks = self.run_form(on=on)
                self.assertEqual(self.shown(), ["INT_CAMP", "WhatsApp", "Test campaign", "", "UseCase01"])
                self.assertEqual(len(checks), 6)
                self.assertTrue(all(check() for check in checks.values()))
                self.assertNotIn("utm_medium", self.page.evaluate("edited"))
                for field in ("source", "medium", "campaign", "content", "term"):
                    before = self.page.input_value(f"#utm_{field}")
                    self.page.fill(f"#utm_{field}", "changed later")
                    self.assertFalse(all(check() for check in checks.values()), field)
                    self.page.fill(f"#utm_{field}", before)

    def test_blank_medium_stops_whatsapp_and_sms(self):
        for channel in ("whatsapp", "sms"):
            with self.subTest(channel), mock.patch.object(campaign.poll, "__defaults__", (0,)), \
                    self.assertRaisesRegex(campaign.StageError, "Medium"):
                self.run_form(medium="", payload={**PAYLOAD, "channel": channel})
            self.assertEqual(self.page.evaluate("edited"), [])

    def test_rcs_fills_a_blank_medium(self):
        for medium in ("", "  "):
            with self.subTest(medium=medium), mock.patch.object(campaign.poll, "__defaults__", (500,)):
                checks = self.run_form(medium=medium, payload=RCS)
                self.assertEqual(self.shown()[1], "RCS")
                self.assertTrue(all(check() for check in checks.values()))
                at_preview = campaign.medium_at_preview(self.page, RCS)["utm_medium"]
                self.assertEqual((at_preview(["RCS"]), at_preview(["Other"])), (True, False))

    def test_rcs_keeps_a_populated_medium(self):
        self.run_form(medium="Netcore's own", payload=RCS)
        self.assertEqual(self.shown()[1], "Netcore's own")
        self.assertNotIn("utm_medium", self.page.evaluate("edited"))

    def test_rcs_waits_for_the_medium_the_bot_brings(self):
        self.page.set_content(form("") + "<script>setTimeout(() => utm_medium.value = 'From the bot', 400)</script>")
        campaign.analytics(self.page, netcore.Progress(), RCS)
        self.assertEqual(self.shown()[1], "From the bot")

    def test_rcs_blank_medium_that_cannot_be_edited_stops_the_run(self):
        for lock in ("disabled", "readonly"):
            self.page.set_content(form("").replace('id="utm_medium"', f'id="utm_medium" {lock}'))
            with self.subTest(lock), mock.patch.object(campaign.poll, "__defaults__", (0,)), \
                    self.assertRaisesRegex(campaign.StageError, "cannot be edited"):
                campaign.analytics(self.page, netcore.Progress(), RCS)
            self.assertEqual(self.page.evaluate("edited"), [])

    def test_old_payloads_only_set_the_switch(self):
        checks = self.run_form(payload={**VALID, "google_analytics_tracking": True})
        self.assertEqual(list(checks), ["google_analytics_tracking"])
        self.assertEqual(self.page.evaluate("edited"), [])
        without = {k: v for k, v in VALID.items() if k != "google_analytics_tracking"}
        self.assertEqual(self.run_form(payload=without), {})


if __name__ == "__main__":
    unittest.main()
