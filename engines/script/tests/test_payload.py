"""Browser-free checks: payload validation, channel routing and schedule parsing."""
import copy
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import run  # noqa: E402

VALID = {
    "channel": "whatsapp",
    "campaign_name": "Test campaign",
    "waba": "Account - 1",
    "business_number": "Brand (+910000000000)",
    "tags": ["tag-a"],
    "google_analytics_tracking": False,
    "audience": {"type": "Lists/Segments", "include": ["list-a"], "exclude_enabled": True, "exclude": ["list-b"]},
    "content": {"template_name": "template_a"},
    "schedule": {"type": "send_later", "date": "2099-01-01", "time": "16:00", "timezone": "Asia/Kolkata"},
    "delivery_controls": {"frequency_cap_enabled": True, "contact_limit_enabled": False},
}


def write(payload) -> Path:
    handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
    handle.write(payload if isinstance(payload, str) else json.dumps(payload))
    handle.close()
    return Path(handle.name)


class PayloadTests(unittest.TestCase):
    def errors(self, payload, mode="configure"):
        try:
            run.validate_payload(write(payload), mode)
        except run.InputError as exc:
            return str(exc)
        return ""

    def changed(self, **updates):
        payload = copy.deepcopy(VALID)
        for path, value in updates.items():
            target = payload
            *parents, leaf = path.split("__")
            for key in parents:
                target = target[key]
            if value is ...:
                del target[leaf]
            else:
                target[leaf] = value
        return payload

    def test_valid_payload(self):
        self.assertEqual(self.errors(VALID), "")

    def test_optional_fields_may_be_omitted(self):
        self.assertEqual(self.errors(self.changed(google_analytics_tracking=..., delivery_controls=...)), "")

    def test_channel_routing(self):
        self.assertIn("unsupported fields business_number, delivery_controls, waba",
                      self.errors(self.changed(channel="rcs")))
        self.assertIn("content: missing custom_domain, sender_id, sms_channel, template_id",
                      self.errors(self.changed(channel="sms")))
        self.assertIn("must be one of rcs, sms, whatsapp", self.errors(self.changed(channel="email")))
        self.assertIn("must be one of rcs, sms, whatsapp", self.errors(self.changed(channel=...)))

    def test_channel_maps_agree(self):
        import campaign
        self.assertEqual(set(run.CHANNEL_VALIDATORS), set(campaign.CHANNELS))

    def test_verify_setup_payloads_still_valid(self):
        root = Path(__file__).resolve().parents[1]
        for name in ("campaigns/whatsapp.json", "inputs/whatsapp-verify.json"):
            run.validate_payload(root / name, "verify-setup")

    def test_past_schedule_rejected(self):
        self.assertIn("must be in the future", self.errors(self.changed(schedule__date="2020-01-01")))

    def test_bad_schedule_format(self):
        self.assertIn("YYYY-MM-DD", self.errors(self.changed(schedule__time="4pm")))
        self.assertIn("YYYY-MM-DD", self.errors(self.changed(schedule__timezone="Mars/Base")))

    def test_exclusion_rules(self):
        self.assertIn("audience.exclude", self.errors(self.changed(audience__exclude=[])))
        self.assertIn("must be empty", self.errors(self.changed(audience__exclude_enabled=False)))
        self.assertEqual(self.errors(self.changed(audience__exclude_enabled=False, audience__exclude=...)), "")

    def test_unknown_and_missing_fields(self):
        self.assertIn("unsupported fields waba_id", self.errors(self.changed(waba_id="1")))
        self.assertIn("missing content", self.errors(self.changed(content=...)))

    def test_placeholders_and_duplicates(self):
        self.assertIn("placeholder", self.errors(self.changed(content__template_name="<template>")))
        self.assertIn("duplicates", self.errors(self.changed(tags=["a", "a"])))
        self.assertIn("duplicate JSON field", self.errors('{"channel": "whatsapp", "channel": "whatsapp"}'))

    def test_example_payload_only_fails_on_placeholders(self):
        example = Path(__file__).resolve().parents[1] / "inputs" / "whatsapp-campaign.example.json"
        lines = self.errors(json.loads(example.read_text(encoding="utf-8"))).splitlines()
        self.assertTrue(lines)
        self.assertTrue(all("placeholder" in line or "future" in line for line in lines), lines)


RCS = {
    "channel": "rcs",
    "campaign_name": "Test campaign",
    "bot_name": "BOT_1",
    "tags": ["tag-a"],
    "google_analytics_tracking": False,
    "audience": {"type": "Lists/Segments", "include": ["list-a"], "exclude_enabled": True, "exclude": ["list-b"]},
    "content": {"template_name": "template_a"},
    "schedule": {"type": "send_later", "date": "2099-01-01", "time": "16:00", "timezone": "Asia/Kolkata",
                 "ttl": "preserve_default"},
}


class RcsPayloadTests(unittest.TestCase):
    errors = PayloadTests.errors

    def test_valid_rcs_payload(self):
        self.assertEqual(self.errors(RCS), "")
        without_ttl = copy.deepcopy(RCS)
        del without_ttl["schedule"]["ttl"], without_ttl["google_analytics_tracking"]
        self.assertEqual(self.errors(without_ttl), "")

    def test_rcs_rules(self):
        bad = copy.deepcopy(RCS)
        bad["schedule"]["ttl"] = "7 days"
        self.assertIn("schedule.ttl", self.errors(bad))
        bad = copy.deepcopy(RCS)
        del bad["bot_name"]
        self.assertIn("missing bot_name", self.errors(bad))
        bad = dict(RCS, delivery_controls={"frequency_cap_enabled": True})
        self.assertIn("unsupported fields delivery_controls", self.errors(bad))
        bad = copy.deepcopy(VALID)
        bad["schedule"]["ttl"] = "preserve_default"
        self.assertIn("schedule: unsupported fields ttl", self.errors(bad))  # WhatsApp has no TTL

    def test_rcs_example_only_fails_on_placeholders(self):
        example = Path(__file__).resolve().parents[1] / "inputs" / "rcs-campaign.example.json"
        lines = self.errors(json.loads(example.read_text(encoding="utf-8"))).splitlines()
        self.assertTrue(lines)
        self.assertTrue(all("placeholder" in line or "future" in line for line in lines), lines)

    def test_verify_setup_is_whatsapp_only(self):
        self.assertIn("not available", self.errors({"channel": "rcs"}, mode="verify-setup"))


SMS = {
    "channel": "sms",
    "campaign_name": "Test campaign",
    "tags": ["tag-a"],
    "audience": {"type": "Segments/Lists", "include": ["list-a"]},
    "content": {"sms_channel": "channel_a", "sender_id": "SENDER", "custom_domain": "http://m.example.in/",
                "template_name": "TEMPLATE_A", "template_id": 16683},
    "schedule": {"type": "send_later", "date": "2099-01-01", "time": "16:00", "timezone": "Asia/Kolkata"},
}


class SmsPayloadTests(unittest.TestCase):
    errors = PayloadTests.errors

    def test_valid_sms_payload(self):
        self.assertEqual(self.errors(SMS), "")
        with_exclusion = copy.deepcopy(SMS)
        with_exclusion["audience"].update(type="Lists/Segments", exclude_enabled=False)
        self.assertEqual(self.errors(with_exclusion), "")

    def test_same_domain(self):
        import campaign
        # Agent rootURL: absolute root URL only; the trailing slash may differ (run 20261207-131121).
        for shown in ("http://m.bmkts.in/", "http://m.bmkts.in", "HTTP://M.bmkts.in/"):
            self.assertTrue(campaign.same_domain(shown, "http://m.bmkts.in/"), shown)
        for shown in ("http://m.bmkts.in/ Clear", "https://m.bmkts.in/", "http://n.bmkts.in/", "m.bmkts.in",
                      "http://m.bmkts.in/path", ""):
            self.assertFalse(campaign.same_domain(shown, "http://m.bmkts.in/"), shown)

    def test_sms_rules(self):
        for value in (0, "16683", True, 1.5):
            bad = copy.deepcopy(SMS)
            bad["content"]["template_id"] = value
            self.assertIn("content.template_id", self.errors(bad))
        bad = copy.deepcopy(SMS)
        bad["content"]["custom_domain"] = "m.example.in"
        self.assertIn("content.custom_domain", self.errors(bad))
        bad = copy.deepcopy(SMS)
        bad["content"]["custom_domain"] = "http://m.example.in/path"
        self.assertIn("content.custom_domain", self.errors(bad))
        self.assertIn("unsupported fields google_analytics_tracking",
                      self.errors(dict(SMS, google_analytics_tracking=False)))
        bad = copy.deepcopy(SMS)
        bad["schedule"]["ttl"] = "preserve_default"
        self.assertIn("schedule: unsupported fields ttl", self.errors(bad))
        bad = copy.deepcopy(SMS)
        bad["audience"]["type"] = "Upload CSV"
        self.assertIn("audience.type", self.errors(bad))
        bad = copy.deepcopy(VALID)
        bad["content"]["sender_id"] = "SENDER"
        self.assertIn("content: unsupported fields sender_id", self.errors(bad))  # WhatsApp has no sender

    def test_sms_example_only_fails_on_placeholders(self):
        example = Path(__file__).resolve().parents[1] / "inputs" / "sms-campaign.example.json"
        lines = self.errors(json.loads(example.read_text(encoding="utf-8"))).splitlines()
        self.assertTrue(lines)
        self.assertTrue(all("placeholder" in line or "future" in line or "template_id" in line
                            for line in lines), lines)

    def test_verify_setup_is_whatsapp_only(self):
        self.assertIn("not available", self.errors({"channel": "sms"}, mode="verify-setup"))


class ScheduleParsingTests(unittest.TestCase):
    def test_display_formats(self):
        import campaign
        expected = datetime(2026, 12, 4, 16, 0)
        for text in ("Dec 4, 2026 4:00 PM", "December 4, 2026 16:00", "2026-12-04 16:00", "04 Dec 2026 04:00 PM"):
            self.assertEqual(campaign.parse_display(text), expected, text)
        self.assertIsNone(campaign.parse_display("Select date and time"))

    def test_zone_aliases(self):
        import campaign
        self.assertTrue(campaign.zone_matches("Asia/Calcutta", "Asia/Kolkata"))
        self.assertTrue(campaign.zone_matches("(GMT+05:30) Asia/Kolkata", "Asia/Kolkata"))
        self.assertFalse(campaign.zone_matches("Asia/Kolkata2", "Asia/Kolkata"))


class NamePatternTests(unittest.TestCase):
    """Live 20261207-115500: role-name regexes are serialized into Playwright selectors."""

    PATTERNS = ("LISTS_SEGMENTS", "SEND_LATER", "TEMPLATE", "TAGS", "DATE_TIME", "NEXT_STEP",
                "SAVE_AND_PREVIEW", "SAVE_AND_PUBLISH", "APPLY", "SMS_CHANNEL", "SENDER_ID", "CUSTOM_DOMAIN")

    def test_no_unescaped_slash(self):
        import re
        import campaign
        for name in self.PATTERNS:
            self.assertIsNone(re.search(r"(?<!\\)/", getattr(campaign, name).pattern), name)

    def test_icon_glyph_in_accessible_name(self):
        import campaign
        self.assertTrue(campaign.LISTS_SEGMENTS.match("Lists/Segments "))
        self.assertTrue(campaign.LISTS_SEGMENTS.match("Lists/Segments"))
        self.assertTrue(campaign.LISTS_SEGMENTS.match("Segments/Lists"))  # SMS
        self.assertTrue(campaign.SMS_CHANNEL.search("Choose channel"))
        self.assertTrue(campaign.SMS_CHANNEL.search("Channel"))
        self.assertFalse(campaign.SMS_CHANNEL.search("Sender ID channel"))
        self.assertFalse(campaign.SMS_CHANNEL.search("Channel type"))
        self.assertTrue(campaign.SENDER_ID.match("Sender ID *"))
        self.assertTrue(campaign.CUSTOM_DOMAIN.match("Select custom domain"))
        self.assertTrue(campaign.SEND_LATER.match("Send later "))
        self.assertTrue(campaign.TEMPLATE.match("Template *"))
        self.assertFalse(campaign.SEND_LATER.match("Send later today"))
        self.assertFalse(campaign.NEXT_STEP.match("Next Steps"))
        self.assertFalse(campaign.SAVE_AND_PREVIEW.match("SAVE & PUBLISH"))
        self.assertTrue(campaign.SAVE_AND_PREVIEW.match("SAVE & PREVIEW"))
        # SMS Schedule header action (trace 20261207-133851): button#preview_publish " Preview".
        sms = campaign.preview_action({"channel": "sms"})
        self.assertTrue(sms.match(" Preview") and sms.match("PREVIEW"))
        for other in ("SAVE & PUBLISH", "Save and Preview", "Preview template", "Publish"):
            self.assertFalse(sms.match(other), other)
        for channel in ("whatsapp", "rcs"):
            self.assertIs(campaign.preview_action({"channel": channel}), campaign.SAVE_AND_PREVIEW)


class PreviewComparisonTests(unittest.TestCase):
    """Rows as READ_PREVIEW_PAIRS returns them (labels from agent d7961fc8's Preview capture)."""

    def compare(self, rows, payload=VALID):
        import campaign
        return campaign.compare_preview([{"key": k, "values": v} for k, v in rows], payload)

    def test_categories(self):
        result = self.compare([
            ("campaign name", ["Test campaign"]), ("waba id", ["Account - 1"]),
            ("business number", ["Brand (+910000000000)"]), ("tags", ["tag-a"]),
            ("exclude list/segment", ["list-b"]), ("frequency cap", ["On"]), ("contact limit", ["On"]),
            ("when to send", ["Send later", "Jan 1, 2099 04:00 PM"]), ("template", ["unknown format?"]),
        ])
        self.assertEqual(result["mismatched"], ["template_name", "contact_limit"])
        for field in ("campaign_name", "waba", "business_number", "tags", "exclude", "send_later",
                      "schedule", "frequency_cap"):
            self.assertIn(field, result["matched"])
        self.assertEqual(result["unreadable"], [])
        for field in ("include", "audience_type", "google_analytics_tracking", "timezone"):
            self.assertIn(field, result["not_displayed"])

    def test_unrecognised_date_is_not_a_match(self):
        result = self.compare([("campaign name", ["Test campaign"]), ("scheduled on", ["sometime soon"])])
        self.assertEqual(result["unreadable"], ["schedule"])
        self.assertNotIn("schedule", result["matched"])

    def test_rcs_preview(self):
        import campaign
        from datetime import datetime
        ttl = datetime(2027, 1, 3, 18, 26)
        def shown_ttl(values):  # same rule as rcs_schedule's Preview check
            dates = [d for d in map(campaign.parse_display, values) if d]
            return (ttl in dates) if dates else None
        extra = {"ttl": shown_ttl}
        # Live 7e614c61 Preview: name, bot, tags, exclude, template shown; "Time to live:" without a value.
        rows = [("campaign name", ["Test campaign"]), ("bot name", ["BOT_1"]), ("tags", ["tag-a"]),
                ("exclude list/segment", ["list-b"]), ("template", ["template_a"]), ("time to live", ["Send later"])]
        result = campaign.compare_preview([{"key": k, "values": v} for k, v in rows], RCS, extra)
        self.assertEqual(result["matched"], ["campaign_name", "bot_name", "tags", "template_name", "exclude"])
        self.assertEqual(result["unreadable"], ["ttl"])
        self.assertEqual(result["mismatched"], [])
        self.assertNotIn("waba", result["not_displayed"])
        shown = campaign.compare_preview([{"key": "time to live", "values": ["Jan 04, 2027 06:26 PM"]}], RCS, extra)
        self.assertEqual(shown["mismatched"], ["ttl"])

    def test_sms_preview(self):
        import campaign
        # Agent a3d65904 Preview: campaign name, tags, sender id, custom domain and template id shown;
        # "When to send" shared; channel, template name, audience and time zone not displayed.
        rows = [("campaign name", ["Test campaign"]), ("tags", ["tag-a"]), ("sender id", ["SENDER"]),
                ("custom domain", ["http://m.example.in"]), ("template id", ["16683"]),
                ("when to send", ["Send later", "Jan 01, 2099 04:00 PM"])]
        result = campaign.compare_preview([{"key": k, "values": v} for k, v in rows], SMS)
        self.assertEqual(result["mismatched"], [])
        self.assertEqual(result["unreadable"], [])
        for field in ("campaign_name", "tags", "sender_id", "custom_domain", "template_id", "send_later", "schedule"):
            self.assertIn(field, result["matched"])
        for field in ("sms_channel", "template_name", "audience_type", "include", "timezone"):
            self.assertIn(field, result["not_displayed"])
        self.assertNotIn("exclude_enabled", result["not_displayed"] + result["matched"])
        wrong = campaign.compare_preview([{"key": "template id", "values": ["Template ID: 16684"]},
                                          {"key": "custom domain", "values": ["http://other.in/"]}], SMS)
        self.assertEqual(wrong["mismatched"], ["custom_domain", "template_id"])

    def test_preview_url(self):
        import campaign
        root = campaign.TENANT_ROOT
        self.assertTrue(campaign.is_preview_url(f"{root}/campaign/campaign/preview?channel=rcs&id=7"))
        self.assertTrue(campaign.is_preview_url(f"{root}/campaign/email_campaign/preview?channel=sms&id=53974"))
        self.assertTrue(campaign.is_preview_url(f"{root}/campaign/whatsapp_campaign/preview?channel=w&id=1"))
        self.assertFalse(campaign.is_preview_url(f"{root}/campaign/whatsapp_campaign/preview?id=1"))
        self.assertFalse(campaign.is_preview_url(f"{root}/campaign/whatsapp_campaign/create/whatsapp/regular#schedule"))
        self.assertFalse(campaign.is_preview_url("https://example.com/campaign/whatsapp_campaign/preview?channel=w&id=1"))


if __name__ == "__main__":
    unittest.main()
