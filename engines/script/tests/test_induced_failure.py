"""NETCORE_INDUCED_FAILURE: only a configured, exactly matching campaign name fails a run, and that run saved nothing.

No network and no browser: the end-to-end test uses the fake browser of test_login_recovery."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import netcore  # noqa: E402
import test_login_recovery as recovery  # noqa: E402  (as a module, so its own tests are not collected again)

SETTING = "NETCORE_INDUCED_FAILURE"
NAME = "Fallback acceptance 01"


def configured(value):
    """The environment with the setting as given; None: not set."""
    return mock.patch.dict(os.environ, {k: v for k, v in os.environ.items() if k != SETTING}
                           | ({} if value is None else {SETTING: value}), clear=True)


class InducedFailure(unittest.TestCase):
    def runs(self, setting, payload):
        progress = netcore.Progress()
        with configured(setting):
            netcore.induced_failure(progress, payload)           # raises if it fires
        self.assertIsNone(progress.op)                            # and not even its step was started

    def test_disabled(self):
        for setting in (None, ""):
            for payload in ({"campaign_name": NAME}, {"campaign_name": ""}, {"campaign_name": None}, {}):
                with self.subTest(setting=setting, payload=payload):
                    self.runs(setting, payload)

    def test_missing_campaign_name(self):
        for payload in ({}, {"channel": "sms"}, {"campaign_name": None}, {"campaign_name": ""}):
            with self.subTest(payload=payload):
                self.runs(NAME, payload)

    def test_other_names(self):
        for name in ("Another campaign", NAME.lower(), NAME + " ", " " + NAME, NAME[:-1], NAME + "2", [NAME]):
            with self.subTest(name=name):
                self.runs(NAME, {"campaign_name": name})

    def test_the_exact_name(self):
        with configured(NAME), self.assertRaises(netcore.InducedFailure):
            netcore.induced_failure(netcore.Progress(), {"campaign_name": NAME})


class Run(recovery.Case):
    attempt = recovery.PolicyTests.attempt

    def run_named(self, name):
        real = netcore.induced_failure
        with configured(NAME), mock.patch.object(
                netcore, "induced_failure", lambda progress, _payload: real(progress, {"campaign_name": name})):
            return self.attempt([None])

    def test_the_run_stops_before_the_workflow_and_saved_nothing(self):
        self.assertEqual(self.run_named(NAME), 1)
        self.assertEqual(self.workflows, [])
        self.assertEqual(self.playwright.log, ["launch", "close"])   # one browser, no repeat
        failure = self.document["failure"]
        self.assertEqual((failure["error_type"], failure["op"], failure["classification"]),
                         ("InducedFailure", "setup.induced_failure", "before_dispatch"))
        self.assertEqual((self.document["status"], self.document["draft"]["state"]), ("failed", "none"))
        self.assertEqual(self.outcomes(), ["landing_verified"])

    def test_another_campaign_runs_normally(self):
        self.assertEqual(self.run_named("Another campaign"), 0)
        self.assertEqual(len(self.workflows), 1)


if __name__ == "__main__":
    unittest.main()
