"""Evidence-based eligibility of a fresh SMS test attempt after an uncertain dispatched stop."""

import json
from pathlib import Path

import pytest

from modules.rcs import contract as rcs_contract
from modules.sms import eligibility
from modules.sms.contract import SCHEDULE, load_sms_payload
from modules.sms.eligibility import _contained_uncertainty

ROUTE_STOP = {'code': 'SMS_STAGE_ROUTE_UNVERIFIED', 'owner': 'browser', 'unsafe': True, 'stage': 'preview',
              'category': 'UNCERTAIN_CAMPAIGN_PERSISTENCE'}


def context(**changes):
    row = {'primary_document_coherent': True, 'sdk_page_active': True, 'expected_host': True, 'top_level_frame': True,
           'primary_session_alias': 1, 'primary_target_alias': 2, 'generation': 1, 'document_generation': 3}
    return {'kind': 'browser_diagnostic', 'component': 'LOGIN_CONTEXT', 'diagnostic': {**row, **changes}}


def seal(*after, before=True, extra=()):
    rows = [context()] if before else []
    rows += [{'kind': 'sms_campaign_mutation_dispatched', 'dispatch_kind': 'PREVIEW_PERSISTENCE_UNVERIFIED'}, *after,
             *extra]
    return {'execution': rows}


PREVIEW = {'preview_dispatched': True}


def test_contained_preview_route_change_permits_a_fresh_test_attempt():
    # Live 3aa002bf shape: a new document generation in the same protected session and target on the expected host.
    assert _contained_uncertainty(ROUTE_STOP, seal(context(document_generation=4)), PREVIEW) is True


@pytest.mark.parametrize('after', [
    (),  # nothing observed after the dispatch
    (context(primary_target_alias=3),),  # another target
    (context(primary_session_alias=2),),  # another session
    (context(generation=2),),  # the guard was re-created
    (context(expected_host=False),),  # left the approved host
    (context(primary_document_coherent=False),),
    (context(top_level_frame=False),),
    (context(document_generation=4), context(expected_host=False)),  # any later escape counts
])
def test_uncontained_or_unobserved_dispatch_stays_blocked(after):
    assert _contained_uncertainty(ROUTE_STOP, seal(*after), PREVIEW) is False


def test_missing_pre_dispatch_identity_or_security_stop_blocks():
    assert _contained_uncertainty(ROUTE_STOP, seal(context(), before=False), PREVIEW) is False
    security = {'kind': 'sms_task_outcome', 'owner': 'security', 'code': 'SECURITY_CHALLENGE'}
    assert _contained_uncertainty(ROUTE_STOP, seal(context(), extra=(security,)), PREVIEW) is False
    field_stop = {'code': 'SMS_WRITE_READBACK_MISMATCH', 'owner': 'observer', 'category': 'UNCERTAIN_FIELD_MUTATION'}
    authorization = {'kind': 'x', 'category': 'SECURITY_OR_AUTHORIZATION'}
    assert _contained_uncertainty(field_stop, seal(extra=(authorization,)), {}) is False


def test_field_stop_without_dispatch_change_keeps_existing_policy():
    field_stop = {'code': 'SMS_WRITE_READBACK_MISMATCH', 'owner': 'observer', 'category': 'UNCERTAIN_FIELD_MUTATION'}
    assert _contained_uncertainty(field_stop, seal(), {'preview_dispatched': False}) is True
    transport = {**ROUTE_STOP, 'code': 'MCP_TRANSPORT_FAILED'}
    assert _contained_uncertainty(transport, seal(), {'preview_dispatched': False}) is False


def test_schedule_only_renewal_digests_and_lineage():
    payload, digest = load_sms_payload(eligibility.PAYLOAD_FILE, approved_digest=eligibility.APPROVED_DIGEST)
    assert payload.schedule_datetime == SCHEDULE == '2026-12-04T16:00:00+05:30'
    assert digest == 'fee6581370e03caff978c3f2c3120ea2c0a2748f684f99e6d4daf5426a41ab65'
    assert eligibility.RENEWED_FROM_DIGEST in eligibility.PRIOR_APPROVED_DIGESTS
    assert eligibility.PREVIOUS_APPROVED_DIGEST in eligibility.PRIOR_APPROVED_DIGESTS
    data, rcs_digest = rcs_contract.load_payload(rcs_contract.PAYLOAD_FILE, rcs_contract.APPROVED_DIGEST)
    assert rcs_digest == 'a63d849b70e80213a657686cf2e3b7652891a66ec99ad9edca755b2f2d7dbf3f'
    assert data['schedule'] == {'type': 'send_later', 'date': '2026-12-04', 'time': '16:00',
                                'timezone': 'Asia/Kolkata', 'ttl': 'preserve_default'}
    assert '6b102144ec2a7bb208b488504880dc662b5ce0f22016d2f59f9477d5f1af38fe' in rcs_contract.SCHEDULE_RENEWAL_FROM
    for script, value in (('run-sms.ps1', digest), ('run-rcs.ps1', rcs_digest)):
        assert value in Path('scripts', script).read_text(encoding='utf-8')
    assert json.loads(Path('modules/sms/payload.json').read_bytes())['schedule_datetime'] == SCHEDULE
