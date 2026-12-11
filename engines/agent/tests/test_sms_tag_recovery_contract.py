from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from modules.sms.executor import SMSExecutor
from modules.sms.workflow import CampaignPermissions
from modules.whatsapp.contract import V2Stop


@pytest.mark.asyncio
@pytest.mark.parametrize("eligible", [True, False])
async def test_safe_owned_option_miss_exposes_distinct_dom_binding_attempt(eligible):
    sms = SMSExecutor.__new__(SMSExecutor)
    sms.stage, sms.continuous, sms.terminal, sms.early_progression_approved = "setup", True, False, True
    sms.last_blocker, sms.tag_approach, sms.tag_preparation_dispatched = None, None, False
    sms.tag_attempts, sms.discovery_states, sms.stop = set(), set(), None
    sms.possible_persistence, sms.mutation_count = False, 0
    sms.content_diagnostic = False
    sms.before_first_write = Mock()
    sms.browser = SimpleNamespace(trace=SimpleNamespace(agent_event=Mock()))
    entry = {"matched": False, "popup": "owned" if eligible else None,
             "query_matches_payload": True, "selected_count": 0}
    sms.snapshot = AsyncMock(return_value=({"stage_visible": True, "fields": {"tag": entry}}, "doc"))
    async def fail(*args):
        raise V2Stop("SMS_TAG_OWNED_EXISTING_OPTION_UNVERIFIED", owner="recognition")
    sms.set_field = fail
    result = await sms.mutate("set_sms_field", "tag")
    expected = "select_sms_tag_dom" if eligible else None
    assert result.get("next_operation") == expected
    permissions = CampaignPermissions.__new__(CampaignPermissions)
    permissions.executor = sms
    assert permissions.required_tag_operation() == expected
    assert not sms.terminal
    sms.before_first_write.assert_not_called()
    sms.terminal = True
    assert permissions.required_tag_operation() is None


def test_dom_recovery_is_not_offered_after_attempt_or_outside_setup():
    permissions = CampaignPermissions.__new__(CampaignPermissions)
    permissions.executor = SimpleNamespace(stage="setup", terminal=False, stop=None,
        tag_recovery_operation="select_sms_tag_dom", tag_attempts={"owned_option", "dom"})
    assert permissions.required_tag_operation() is None
    permissions.executor.tag_attempts = {"owned_option"}
    permissions.executor.last_readbacks = {"setup": {"fields": {"tag": True}}}
    assert permissions.required_tag_operation() is None
    permissions.executor.stage = "content"
    assert permissions.required_tag_operation() is None



from test_rcs_ttl import local_browser


@pytest.mark.asyncio
@pytest.mark.parametrize("missing_plus", [False, True])
async def test_distinct_tag_binding_in_actual_chromium(local_browser, missing_plus):
    import json
    from datetime import datetime
    from pathlib import Path
    from browser.protected_tabs import bind_confirmed_primary_tab
    from modules.sms.contract import SMSPreviewPayload
    from test_sms_workflow import FIXTURE

    browser = local_browser
    browser.trace.enable_agent_trace()
    payload = SMSPreviewPayload.model_validate_json(Path("modules/sms/payload.json").read_bytes())
    route = await browser.page.url()
    await browser.page.evaluate(FIXTURE.replace("PAYLOAD", json.dumps(
        {**payload.model_dump(), "custom_tags": True, "dom_tag": True})))
    sms = SMSExecutor(browser, bind_confirmed_primary_tab(browser), payload, route=route,
                      continuous=True, clock=lambda: datetime.fromisoformat("2026-11-30T12:00:00+05:30"))
    sms.stage, sms.early_progression_approved = "setup", True
    sms.payload_approval_ref = "fixture-payload-grant"
    sms.approved_session = (await sms.protect())[:3]
    claims = []
    sms.before_first_write = lambda: claims.append(sms.mutation_count)
    await sms.mutate("set_sms_field", "campaign_name")
    miss = await sms.mutate("set_sms_field", "tag")
    assert miss["next_operation"] == "select_sms_tag_dom"
    assert miss["dispatch_status"] == "NOT_DISPATCHED"
    before = sms.mutation_count
    if missing_plus:
        await browser.page.evaluate("document.querySelectorAll('#tag-options button').forEach(n=>n.remove())")
        with pytest.raises(V2Stop, match="SMS_STUCK_AFTER_TWO_VALID_APPROACHES"):
            await sms.select_tag_dom()
        assert not sms.terminal
        assert sms.mutation_count == before
        assert await browser.page.evaluate("window.tagPickClicks") == 0
    else:
        assert (await sms.select_tag_dom())["ok"]
        assert (await sms.readback())["fields"]["tag"] is True
        assert sms.mutation_count == before + 1
        assert await browser.page.evaluate("window.tagPickClicks") == 1
    assert claims == [0]


@pytest.mark.asyncio
@pytest.mark.parametrize("grant_present", [True, False])
async def test_autonomous_sms_payload_uses_bound_grant_without_console(grant_present):
    from pathlib import Path
    from modules.sms.contract import SMSPreviewPayload
    from modules.sms.preflight import Preflight

    run = Preflight.__new__(Preflight)
    run.campaign_iteration, run.content_diagnostic = 1, False
    run.payload = SMSPreviewPayload.model_validate_json(Path("modules/sms/payload.json").read_bytes())
    run.digest, run.independent_attempt_id = "exact-digest", "single-attempt"
    run.autonomous_campaign = True
    require = AsyncMock()
    run.launch_grant = SimpleNamespace(require=require) if grant_present else None
    run.console = Mock(side_effect=AssertionError("autonomous flow requested console"))
    observer = SimpleNamespace(browser=SimpleNamespace(trace=SimpleNamespace(agent_event=Mock(return_value="grant-event"))),
                               binding=object(), protect=AsyncMock(return_value="doc"))
    evidence = {}
    if not grant_present:
        with pytest.raises(V2Stop, match="SMS_LAUNCH_GRANT_REQUIRED"):
            await run.approve_payload(observer, evidence)
        assert not evidence
    else:
        await run.approve_payload(observer, evidence)
        require.assert_awaited_once_with(observer.browser, observer.binding, "exact-digest", "single-attempt")
        assert evidence["payload_approval"]["source"] == "SESSION_BOUND_LAUNCH_GRANT"
        assert evidence["payload_approval"]["accepted"] is True
        assert evidence["payload_approval"]["duplicate_uncertainty_accepted"] is True
    run.console.assert_not_called()


@pytest.mark.parametrize("change", [None, "unsafe", "dispatch", "sealed_failure", "predicate", "wrong_digest", "tag_dispatch"])
def test_independent_draft_accepts_only_sealed_safe_tag_binding_stop(tmp_path, change):
    import json
    from hashlib import sha256
    from uuid import uuid4
    from app.config import ConfigurationError
    from modules.sms.eligibility import historical_link, APPROVED_DIGEST
    attempt, run_id = str(uuid4()), "a" * 32
    digest = "b" * 64 if change == "wrong_digest" else APPROVED_DIGEST
    identity = {"tenant": "approved", "campaign_name": "approved", "create_url": "approved"}
    failure = {"owner": "recognition", "code": "SMS_STUCK_NO_MEANINGFUL_PROGRESS", "unsafe": False,
               "stage": "setup", "category": "STUCK", "predicate": "SMS_TAG_OWNED_EXISTING_OPTION_UNVERIFIED"}
    if change == "unsafe": failure["unsafe"] = True
    if change == "predicate": failure["predicate"] = "OTHER"
    fingerprint = {"stage": "setup", "field": "tag", "operation": "set_sms_field",
                   "dispatch": change == "dispatch", "predicate": failure["predicate"]}
    sealed = {"run_id": run_id, "payload_sha256": digest, "failure": dict(failure),
              "failure_fingerprint": fingerprint, "execution": []}
    if change == "tag_dispatch":
        sealed["execution"] = [{"kind": "sms_campaign_mutation_dispatched", "field": "tag"}]
    if change == "sealed_failure": sealed["failure"]["owner"] = "security"
    raw = json.dumps(sealed).encode()
    reservation = {**identity, "independent_attempt_id": attempt, "payload_sha256": digest}
    approval = {**reservation, "accepted": True, "duplicate_uncertainty_accepted": True}
    outcome = {"run_id": run_id, "payload_sha256": digest, "independent_attempt_id": attempt,
               "cleanup": "CLOSED_AND_PROFILE_REMOVED", "failure": failure,
               "dashboard_handoff_evidence": {"payload_approval": approval, "failure": failure,
                    "failure_fingerprint": fingerprint,
                    "attempt_evidence": {"file": "sms-attempt-evidence.json", "sha256": sha256(raw).hexdigest()}}}
    claim = {"run_id": run_id, "payload_sha256": digest, "independent_attempt_id": attempt,
             "status": "PREVIEW_ATTEMPT_CLAIMED", "action": "Campaign mutation"}
    path = tmp_path / (attempt + ".json")
    path.write_text(json.dumps(claim)); path.with_suffix(".reserved").write_text(json.dumps(reservation))
    directory = tmp_path / "outputs/human-assisted" / ("login-whatsapp-" + run_id)
    directory.mkdir(parents=True)
    (directory / "sms-result.json").write_text(json.dumps(outcome))
    (directory / "sms-attempt-evidence.json").write_bytes(raw)
    (tmp_path / "outputs" / (run_id + "-summary.json")).write_text(json.dumps({"cleanup_diagnostic": {
        "state": "CONFIRMED", "process_exit_confirmed": True, "profile_removed": True, "transport_closed": True}}))
    if change is None:
        assert historical_link(path, root=tmp_path, expected_digest=digest, expected_identity=identity)["reconciled"] is False
    else:
        with pytest.raises(ConfigurationError):
            historical_link(path, root=tmp_path, expected_digest=digest, expected_identity=identity)


@pytest.mark.parametrize("verification,independent,accepted", [
    ("OPERATOR_CONFIRMED", False, True), ("AUTHENTICATED_AND_VERIFIED", True, True),
    ("AUTHENTICATED_AND_VERIFIED", False, False), ("UNKNOWN", True, False)])
def test_sms_iteration_login_gate_preserves_distinct_authentication(verification, independent, accepted):
    from modules.sms.workflow import campaign_login_authorized
    assert campaign_login_authorized({"login_verification": verification,
                                      "authentication_verified": independent}) is accepted


@pytest.mark.asyncio
async def test_expired_campaign_grant_stops_before_browser_access():
    from modules.login.autonomous import CampaignLaunchGrant
    from datetime import datetime, timezone, timedelta
    sms = SMSExecutor.__new__(SMSExecutor)
    sms.launch_grant = CampaignLaunchGrant("sms", "digest", "attempt", "tenant",
                                         datetime.now(timezone.utc) - timedelta(seconds=1))
    with pytest.raises(V2Stop, match="AUTONOMOUS_LAUNCH_GRANT_EXPIRED"):
        await sms.protect()
