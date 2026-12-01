from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

import pytest

from app.config import ConfigurationError, ROOT
from modules.sms.contract import load_sms_payload


def test_renewal_changes_only_approved_schedule():
    from modules.sms.eligibility import APPROVED_DIGEST, PAYLOAD_FILE
    old = json.loads((ROOT / "credentials/sms-preview-validation-29nov-sms-final-testing-channel-confirmed.json").read_bytes())
    new, digest = load_sms_payload(PAYLOAD_FILE, approved_digest=APPROVED_DIGEST)
    assert digest == sha256(PAYLOAD_FILE.read_bytes()).hexdigest()
    assert new.model_dump() == {**old, "schedule_datetime": "2026-12-02T16:00:00+05:30"}


def test_check_preserves_history_and_does_not_reserve():
    from modules.sms.eligibility import APPROVED_DIGEST, PAYLOAD_FILE, prerequisites
    from app.config import PRIVATE_STATE
    paths = list((PRIVATE_STATE / "sms-preview").rglob("*.json")) + list((PRIVATE_STATE / "sms-preview").rglob("*.reserved"))
    before = {p: sha256(p.read_bytes()).hexdigest() for p in paths}
    attempt = uuid4()
    report = prerequisites(PAYLOAD_FILE, APPROVED_DIGEST, [attempt])
    assert report["status"] == "SMS_CHECK_PASSED"
    assert report["historical_link"]["run_id"] == "a6ac3480687d4822a13564f5f4094346"
    assert report["historical_link"]["reconciled"] is False
    assert before == {p: sha256(p.read_bytes()).hexdigest() for p in paths}
    assert not (PRIVATE_STATE / "sms-preview/independent-attempts" / (str(attempt)+".reserved")).exists()


@pytest.mark.parametrize("change", [None, "digest", "run_id", "cleanup", "seal", "identity", "security"])
def test_historical_corruption_blocks(tmp_path, change):
    from modules.sms.eligibility import historical_link
    claim = {"status": "PREVIEW_ATTEMPT_CLAIMED", "action": "Campaign mutation", "run_id": "a"*32,
             "payload_sha256": "b"*64, "independent_attempt_id": str(uuid4())}
    reservation = {"independent_attempt_id": claim["independent_attempt_id"], "payload_sha256": "b"*64,
                   "tenant": "bajajfinservmarket", "campaign_name": "25nov_sms_final_testing", "create_url": "approved"}
    sealed = {"run_id": "a"*32, "payload_sha256": "b"*64, "failure": {"owner": "observer", "code": "SMS_WRITE_READBACK_MISMATCH"}}
    outcome = {"run_id": "a"*32, "payload_sha256": "b"*64, "independent_attempt_id": claim["independent_attempt_id"],
               "cleanup": "CLOSED_AND_PROFILE_REMOVED", "failure": {"owner": "observer", "code": "SMS_WRITE_READBACK_MISMATCH"},
               "dashboard_handoff_evidence": {"failure": {"owner": "observer", "code": "SMS_WRITE_READBACK_MISMATCH"}, "payload_approval": {"accepted": True, "duplicate_uncertainty_accepted": True, **reservation},
                 "attempt_evidence": {"file": "sms-attempt-evidence.json", "sha256": sha256(json.dumps(sealed).encode()).hexdigest()}}}
    summary = {"cleanup_diagnostic": {"state": "CONFIRMED", "process_exit_confirmed": True, "profile_removed": True, "transport_closed": True}}
    if change == "digest": outcome["payload_sha256"] = "c"*64
    if change == "run_id": outcome["run_id"] = "c"*32
    if change == "cleanup": summary["cleanup_diagnostic"]["process_exit_confirmed"] = False
    if change == "seal": outcome["dashboard_handoff_evidence"]["attempt_evidence"]["sha256"] = "c"*64
    if change == "identity": reservation["campaign_name"] = "another"
    if change == "security": outcome["failure"]["owner"] = "security"
    p = tmp_path / (claim["independent_attempt_id"] + ".json")
    p.write_text(json.dumps(claim)); p.with_suffix(".reserved").write_text(json.dumps(reservation))
    folder = tmp_path / "outputs/human-assisted" / ("login-whatsapp-"+claim["run_id"]); folder.mkdir(parents=True)
    (folder / "sms-result.json").write_text(json.dumps(outcome)); (folder / "sms-attempt-evidence.json").write_text(json.dumps(sealed))
    (tmp_path / "outputs" / (claim["run_id"]+"-summary.json")).write_text(json.dumps(summary))
    if change is None:
        assert historical_link(p, root=tmp_path, expected_digest="b"*64, expected_identity={"tenant": "bajajfinservmarket", "campaign_name": "25nov_sms_final_testing", "create_url": "approved"})["reconciled"] is False
        return
    with pytest.raises(ConfigurationError):
        historical_link(p, root=tmp_path, expected_digest="b"*64, expected_identity={"tenant": "bajajfinservmarket", "campaign_name": "25nov_sms_final_testing", "create_url": "approved"})


@pytest.mark.parametrize("block", ["reservation", "claim", "lock", "expired", "repeated", "uuid_version", "wrong_grant"])
def test_preparation_rejects_unsafe_boundary_before_history(tmp_path, monkeypatch, block):
    from datetime import datetime
    from uuid import uuid1
    from modules.sms import eligibility
    from modules.sms.contract import load_sms_payload
    from modules.sms.workflow import preview_claim_path
    from modules.whatsapp.contract import V2Stop
    payload, _ = load_sms_payload(eligibility.PAYLOAD_FILE, approved_digest=eligibility.APPROVED_DIGEST)
    monkeypatch.setattr(eligibility, 'PRIVATE_STATE', tmp_path)
    attempt = uuid4()
    ids = [attempt]
    if block in {'reservation', 'claim'}:
        target = tmp_path / 'sms-preview/independent-attempts' / (str(attempt) + ('.reserved' if block == 'reservation' else '.json'))
        target.parent.mkdir(parents=True); target.write_text('{}')
    if block == 'lock':
        target = preview_claim_path(tmp_path, payload).with_suffix('.lock')
        target.parent.mkdir(parents=True); target.write_text('{}')
    if block == 'repeated': ids = [attempt, attempt]
    if block == 'uuid_version': ids = [uuid1()]
    digest = '0'*64 if block == 'wrong_grant' else eligibility.APPROVED_DIGEST
    now = datetime.fromisoformat('2026-12-02T16:00:00+05:30') if block == 'expired' else None
    with pytest.raises((ConfigurationError, V2Stop)):
        eligibility.prerequisites(eligibility.PAYLOAD_FILE, digest, ids, now=now)


@pytest.mark.asyncio
async def test_cli_check_only_returns_before_live_authorization_and_browser(monkeypatch, capsys):
    from app.cli import build_parser, run
    from modules.sms.eligibility import APPROVED_DIGEST, PAYLOAD_FILE
    from modules.whatsapp import workflow
    async def forbidden(*args, **kwargs):
        raise AssertionError('check-only attempted browser execution')
    monkeypatch.setattr(workflow, 'run_human_assisted', forbidden)
    args = build_parser().parse_args(['sms-preflight', '--check-only', '--through-preview', '--payload', str(PAYLOAD_FILE),
        '--approve-payload-sha256', APPROVED_DIGEST, '--independent-attempt-id', str(uuid4())])
    result = await run(args)
    assert result['status'] == 'SMS_CHECK_PASSED'
    assert result['attempt_reserved'] is False
    assert 'SMS_CHECK_PASSED' in capsys.readouterr().out


def test_reservation_carries_validated_original_history_without_reconciliation():
    from modules.sms.eligibility import APPROVED_DIGEST, PAYLOAD_FILE
    from modules.sms.workflow import independent_attempt_record
    payload, digest = load_sms_payload(PAYLOAD_FILE, approved_digest=APPROVED_DIGEST)
    record = independent_attempt_record(uuid4(), payload, digest)
    assert record['historical_link']['payload_sha256'] != record['payload_sha256']
    assert record['historical_link']['reconciled'] is False
    assert len(record['historical_link']['sealed_evidence_sha256']) == 64


@pytest.mark.asyncio
async def test_reserialized_renewed_payload_cannot_bypass_exact_grant(tmp_path):
    from app.cli import build_parser, run
    from modules.sms.eligibility import PAYLOAD_FILE
    raw = json.dumps(json.loads(PAYLOAD_FILE.read_bytes())).encode()
    path = tmp_path / 'changed-bytes.json'; path.write_bytes(raw)
    args = build_parser().parse_args(['sms-preflight', '--through-preview', '--payload', str(path),
        '--approve-payload-sha256', sha256(raw).hexdigest(), '--independent-attempt-id', str(uuid4())])
    with pytest.raises(ConfigurationError, match='exact approved replacement grant'):
        await run(args)


@pytest.mark.parametrize("suffix", [".reserved", ".json"])
@pytest.mark.parametrize("digest_name", ["APPROVED_DIGEST", "PREVIOUS_APPROVED_DIGEST"])
def test_named_predecessor_does_not_bypass_later_incomplete_or_security_stop(tmp_path, monkeypatch, suffix, digest_name):
    from modules.sms import eligibility
    monkeypatch.setattr(eligibility, 'PRIVATE_STATE', tmp_path)
    folder = tmp_path / 'sms-preview/independent-attempts'; folder.mkdir(parents=True)
    later = folder / (str(uuid4()) + suffix)
    prior_digest = getattr(eligibility, digest_name)
    later.write_text(json.dumps({'payload_sha256': prior_digest, 'campaign_name': '25nov_sms_final_testing'}))
    verified = []
    def link(path, **kwargs):
        verified.append(path)
        if path == later.with_suffix('.json'):
            assert kwargs['expected_digest'] == prior_digest
            raise ConfigurationError('SMS historical claim/outcome/sealed evidence/cleanup agreement unverified')
        return {'reconciled': False}
    monkeypatch.setattr(eligibility, 'historical_link', link)
    with pytest.raises(ConfigurationError, match='historical claim'):
        eligibility.prerequisites(eligibility.PAYLOAD_FILE, eligibility.APPROVED_DIGEST, [uuid4()])
    assert len(verified) == 2
