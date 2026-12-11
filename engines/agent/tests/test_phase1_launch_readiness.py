"""Focused Phase 1 launch-readiness corrections: grants, receipts, retry safety,
SMS history, launch identities and autonomous Login evidence. No live browser."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.config import ConfigurationError
from modules.login.autonomous import LOGIN_ONLY_SCOPE, PREVIEW_SCOPE, CampaignLaunchGrant
from modules.whatsapp.contract import V2Stop


def grant_args(**changes):
    values = dict(autonomous_campaign=True, authorized_live=True, authorized_inference=True,
                  accept_test_drafts=True, launch_tenant='bajajfinservmarket',
                  launch_expires_at=(datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(),
                  approve_payload_sha256='a' * 64)
    values.update(changes)
    return NS(**values)


# 1. Per-iteration grants within one ceiling ---------------------------------------------

@pytest.mark.asyncio
async def test_each_iteration_gets_fresh_grant_bound_to_its_own_browser_under_one_ceiling():
    args = grant_args()
    first = CampaignLaunchGrant.from_args(args, channel='rcs', digest='a' * 64, attempt_id=uuid4())
    second = CampaignLaunchGrant.from_args(args, channel='rcs', digest='a' * 64, attempt_id=uuid4())
    assert first is not second and first.expires_at == second.expires_at  # never extended
    one, two = NS(), NS()
    binding_one, binding_two = NS(require_current=AsyncMock()), NS(require_current=AsyncMock())
    await first.bind(one, binding_one)
    await second.bind(two, binding_two)
    with pytest.raises(V2Stop, match='BINDING_CHANGED'):
        await second.require(one, binding_one, second.digest, second.attempt_id)
    with pytest.raises(V2Stop, match='ALREADY_BOUND'):
        await first.bind(two, binding_two)


def test_expired_ceiling_at_iteration_creation_is_a_clean_pre_dispatch_stop():
    with pytest.raises(V2Stop) as stop:
        CampaignLaunchGrant.from_args(grant_args(launch_expires_at='2000-01-01T00:00:00+00:00'),
                                      channel='sms', digest='a' * 64, attempt_id=uuid4())
    assert stop.value.code == 'AUTONOMOUS_LAUNCH_GRANT_EXPIRED'
    assert stop.value.owner == 'authorization' and stop.value.unsafe is False


def test_mid_run_expiry_keeps_existing_authorization_stop():
    grant = CampaignLaunchGrant.from_args(grant_args(), channel='sms', digest='a' * 64, attempt_id=uuid4())
    grant.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    with pytest.raises(V2Stop) as stop:
        grant.require_unexpired()
    assert stop.value.owner == 'authorization' and stop.value.unsafe is True


def test_rcs_not_started_iteration_is_recorded_unreserved_and_ends_batch():
    from modules.rcs.workflow import iteration_not_started, usage_rows
    error = V2Stop('AUTONOMOUS_LAUNCH_GRANT_EXPIRED', owner='authorization')
    report = iteration_not_started(2, 'id', error, 0)
    assert report['status'] == 'RCS_ITERATION_NOT_STARTED' and report['attempt_reserved'] is False
    assert report['cleanup'] == 'BROWSER_NOT_STARTED' and report['failure']['dispatch_status'] == 'NOT_DISPATCHED'
    assert all(row['requests'] == 0 for row in usage_rows(report))


@pytest.mark.asyncio
async def test_sms_not_started_iteration_ends_batch_with_named_blocker():
    from modules.sms.workflow import run_learning_iterations

    failure = {'code': 'AUTONOMOUS_LAUNCH_GRANT_EXPIRED', 'owner': 'authorization', 'unsafe': False,
               'category': 'SECURITY_OR_AUTHORIZATION'}
    calls = []

    async def iteration(number):
        calls.append(number)
        return {'status': 'SMS_ITERATION_NOT_STARTED', 'cleanup': 'BROWSER_NOT_STARTED', 'failure': failure,
                'dashboard_handoff_evidence': {'failure': failure}, 'independent_attempt_id': 'x'}

    attempts = await run_learning_iterations(iteration, 3, independent_batch=True)
    blockers = attempts[-1]['iteration_retry']['blockers']
    assert calls == [1] and 'ITERATION_NOT_STARTED' in blockers
    assert 'OWNED_BROWSER_CLEANUP_UNCONFIRMED' not in blockers


# 2. RCS receipts accept autonomous verification ------------------------------------------

def test_rcs_historical_receipt_accepts_autonomous_and_operator_but_not_unverified():
    from modules.rcs.workflow import historical_login_receipt
    assert historical_login_receipt({'login_verification': 'AUTHENTICATED_AND_VERIFIED', 'authentication_verified': True})
    assert historical_login_receipt({'login_verification': 'OPERATOR_CONFIRMED'})
    assert not historical_login_receipt({'login_verification': 'AUTHENTICATED_AND_VERIFIED', 'authentication_verified': False})
    assert not historical_login_receipt({'login_verification': None})


def test_rcs_budget_stop_eligibility_accepts_autonomous_receipt(tmp_path, monkeypatch):
    from modules.rcs import workflow
    run_id = 'a' * 32
    monkeypatch.setattr(workflow, 'ROOT', tmp_path)
    folder = tmp_path / 'outputs/human-assisted' / ('login-whatsapp-' + run_id)
    folder.mkdir(parents=True)
    (folder / 'terminal-events.jsonl').write_text(json.dumps({
        'run_id': run_id, 'kind': 'model_boundary_rejected', 'role': 'doer', 'phase': 'rcs_campaign',
        'code': 'TOTAL_TOKEN_BUDGET_EXHAUSTED'}) + '\n')
    record = {'status': 'RCS_DOER_INTERRUPTED', 'failure': {'owner': 'unknown'}, 'dispatch_uncertain': False,
              'task_doer_invoked': True, 'run_id': run_id,
              'login_verification': 'AUTHENTICATED_AND_VERIFIED', 'authentication_verified': True}
    assert workflow.recorded_budget_stop(record)
    assert not workflow.recorded_budget_stop({**record, 'authentication_verified': False})


# 3. Autonomous exhaustion: safe unless dispatched ----------------------------------------

def rcs_tools():
    from modules.rcs.tools import CampaignTools
    obj = object.__new__(CampaignTools)
    obj.observer = NS(stage='schedule')
    obj.stop = None; obj.pending = False; obj.control_revision = 0; obj.failures = {}; obj.events = []
    obj.current_tool = 'set_rcs_field'; obj.schedule_rejected_calls = 0
    obj.event = lambda action, **kwargs: obj.events.append({'action': action, **kwargs})
    return obj


@pytest.mark.asyncio
@pytest.mark.parametrize('pending', [False, True])
async def test_rcs_autonomous_exhaustion_retry_safety_follows_dispatch(pending):
    from modules.rcs.tools import autonomous_exhaustion
    obj = rcs_tools()
    obj.pending = pending

    async def handler(**kwargs):
        raise autonomous_exhaustion(obj.pending)

    result = await obj.invoke('observe_rcs', handler, {'focus': 'schedule', 'approach': 'dom'})
    assert result['terminal'] is True and obj.stop == {key: result[key] for key in obj.stop}
    if pending:
        assert result['code'] == 'RCS_DISPATCH_OUTCOME_UNVERIFIED'
        assert result['owner'] == 'uncertain_write' and result['retry_safe'] is False
    else:
        assert result['code'] == 'RCS_AUTONOMOUS_RECOVERY_EXHAUSTED'
        assert result['owner'] == 'recognition' and result['retry_safe'] is True


# 4. SMS historical eligibility --------------------------------------------------------------

IDENTITY = {'tenant': 'bajajfinservmarket', 'campaign_name': '25nov_sms_final_testing', 'create_url': 'approved'}


def history(tmp_path, *, failure, status, stage='setup', execution=(), claimed=True, attempt=None):
    attempt = attempt or str(uuid4())
    claim = {'status': 'PREVIEW_ATTEMPT_CLAIMED', 'action': 'Campaign mutation', 'run_id': 'a' * 32,
             'payload_sha256': 'b' * 64, 'independent_attempt_id': attempt}
    reservation = {'independent_attempt_id': attempt, 'payload_sha256': 'b' * 64, **IDENTITY}
    sealed = {'run_id': 'a' * 32, 'payload_sha256': 'b' * 64, 'failure': failure, 'stage': stage,
              'execution': list(execution)}
    if not claimed:
        reservation['status'] = 'SMS_INDEPENDENT_ATTEMPT_RESERVED'
        sealed.update(independent_attempt_id=attempt, possible_persistence=False)
    outcome = {'run_id': 'a' * 32, 'payload_sha256': 'b' * 64, 'independent_attempt_id': attempt, 'status': status,
               'cleanup': 'CLOSED_AND_PROFILE_REMOVED', 'failure': failure,
               'dashboard_handoff_evidence': {'status': status, 'failure': failure, 'payload_approval': {
                   'accepted': True, 'duplicate_uncertainty_accepted': True, 'payload_sha256': 'b' * 64,
                   'independent_attempt_id': attempt, **IDENTITY},
                   'attempt_evidence': {'file': 'sms-attempt-evidence.json',
                                        'sha256': sha256(json.dumps(sealed).encode()).hexdigest()}}}
    if not claimed:
        outcome['dashboard_handoff_evidence'].update(campaign_mutations_dispatched=0, possible_persistence=False,
                                                     preview_dispatched=False)
    summary = {'cleanup_diagnostic': {'state': 'CONFIRMED', 'process_exit_confirmed': True,
                                      'profile_removed': True, 'transport_closed': True}}
    path = tmp_path / (attempt + '.json')
    if claimed:
        path.write_text(json.dumps(claim))
    path.with_suffix('.reserved').write_text(json.dumps(reservation))
    folder = tmp_path / 'outputs/human-assisted' / ('login-whatsapp-' + 'a' * 32)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'sms-result.json').write_text(json.dumps(outcome))
    (folder / 'sms-attempt-evidence.json').write_text(json.dumps(sealed))
    (tmp_path / 'outputs' / ('a' * 32 + '-summary.json')).write_text(json.dumps(summary))
    return path


def link(path, tmp_path, **options):
    from modules.sms.eligibility import historical_link
    return historical_link(path, root=tmp_path, expected_digest='b' * 64, expected_identity=IDENTITY, **options)


def test_sms_verified_preview_supports_later_independent_attempt_without_reconciling(tmp_path):
    path = history(tmp_path, failure=None, status='SMS_PREVIEW_VERIFIED', stage='preview')
    before = {p: p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    assert link(path, tmp_path)['reconciled'] is False
    assert before == {p: p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}


def test_sms_settled_safe_stop_supports_later_independent_attempt(tmp_path):
    failure = {'code': 'SMS_CAMPAIGN_STOPPED_BEFORE_PREVIEW', 'owner': 'recognition', 'unsafe': False,
               'category': 'UNRESOLVED_CONTROL', 'stage': 'content'}
    assert link(history(tmp_path, failure=failure, status=failure['code']), tmp_path)['reconciled'] is False


@pytest.mark.parametrize('change', [None, 'redacted_identity', 'mutation_count', 'security'])
def test_sms_claimed_stop_uses_sealed_mutations_and_redacted_uuid(tmp_path, change):
    attempt = '06174198-112f-4a2b-8ea1-1cb0bdf734df'
    code = 'SMS_NEW_SAFE_TERMINAL_STOP'
    failure = {'code': code, 'owner': 'controller', 'unsafe': False,
               'category': 'SECURITY_OR_AUTHORIZATION' if change == 'security' else 'NEW_TERMINAL_CATEGORY'}
    path = history(tmp_path, failure=failure, status=code, attempt=attempt,
                   execution=[{'kind': 'sms_campaign_mutation_dispatched'}])
    directory = tmp_path / 'outputs/human-assisted' / ('login-whatsapp-' + 'a' * 32)
    seal_path, result_path = (directory / name for name in ('sms-attempt-evidence.json', 'sms-result.json'))
    seal, result = (json.loads(file.read_bytes()) for file in (seal_path, result_path))
    redacted = '[private]' + attempt[8:]
    seal.update(independent_attempt_id=redacted, possible_persistence=True)
    raw = json.dumps(seal).encode()
    seal_path.write_bytes(raw)
    evidence = result['dashboard_handoff_evidence']
    evidence['payload_approval']['independent_attempt_id'] = redacted + ('0' if change == 'redacted_identity' else '')
    evidence['attempt_evidence']['sha256'] = sha256(raw).hexdigest()
    evidence.update(possible_persistence=True, preview_dispatched=False,
                    campaign_mutations_dispatched=2 if change == 'mutation_count' else 1)
    result_path.write_text(json.dumps(result))
    if change is None:
        with pytest.raises(ConfigurationError):
            link(path, tmp_path)
        assert link(path, tmp_path, accept_test_drafts=True)['reconciled'] is False
    else:
        with pytest.raises(ConfigurationError):
            link(path, tmp_path, accept_test_drafts=True)


@pytest.mark.parametrize('owner,category,code', [
    ('controller', 'EXECUTION_STOPPED', 'SMS_SCHEDULE_PREVIEW_REQUEST_RESERVE'),
    ('controller', 'RESOURCE_EXHAUSTION', 'TOTAL_TOKEN_BUDGET_EXHAUSTED'),
    ('provider', 'TRANSIENT_PROVIDER_ERROR', 'PROVIDER_READ_TIMEOUT'),
])
def test_sms_sealed_controller_or_provider_stop_allows_explicit_independent_creation(tmp_path, owner, category, code):
    failure = {'code': code, 'owner': owner, 'unsafe': False, 'category': category, 'stage': 'content'}
    path = history(tmp_path, failure=failure, status=code, stage='content',
                   execution=[{'kind': 'sms_campaign_mutation_dispatched', 'field': 'sender_id'}])
    before = {p: p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    with pytest.raises(ConfigurationError):
        link(path, tmp_path)
    assert link(path, tmp_path, accept_test_drafts=True)['reconciled'] is False
    assert before == {p: p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}


@pytest.mark.parametrize('dispatched', [False, True])
def test_sms_unclaimed_controller_stop_requires_zero_sealed_mutations(tmp_path, dispatched):
    from modules.sms.eligibility import unclaimed_reservation_link

    code = 'SMS_SCHEDULE_PREVIEW_REQUEST_RESERVE'
    failure = {'code': code, 'owner': 'controller', 'unsafe': False, 'category': 'EXECUTION_STOPPED'}
    execution = [{'kind': 'sms_campaign_mutation_dispatched'}] if dispatched else []
    path = history(tmp_path, failure=failure, status=code, claimed=False, execution=execution)
    options = {'root': tmp_path, 'expected_digest': 'b' * 64, 'expected_identity': IDENTITY}
    if dispatched:
        with pytest.raises(ConfigurationError):
            unclaimed_reservation_link(path.with_suffix('.reserved'), **options)
    else:
        assert unclaimed_reservation_link(path.with_suffix('.reserved'), **options)['claimed'] is False


@pytest.mark.parametrize('case', ['authorization', 'uncertain', 'unsafe', 'unsafe_row', 'preview_mismatch',
                                  'preview_stage', 'controller_unsafe', 'controller_security', 'controller_bad_status'])
def test_sms_unsettled_or_security_history_still_blocks(tmp_path, case):
    failure = {'code': 'SMS_X', 'owner': 'recognition', 'unsafe': False, 'category': 'UNRESOLVED_CONTROL'}
    status, stage, execution = 'SMS_X', 'setup', ()
    if case == 'authorization':
        failure.update(owner='authorization', category='SECURITY_OR_AUTHORIZATION')
    if case == 'uncertain':
        failure.update(category='UNCERTAIN_FIELD_MUTATION')
    if case == 'unsafe':
        failure.update(unsafe=True)
    if case == 'unsafe_row':
        execution = [{'field': 'sender_id', 'unsafe': True}]
    if case == 'preview_mismatch':
        failure, status = None, 'SMS_CAMPAIGN_STOPPED_BEFORE_PREVIEW'
    if case == 'preview_stage':
        failure, status, stage = None, 'SMS_PREVIEW_VERIFIED', 'schedule'
    if case.startswith('controller_'):
        failure.update(owner='controller', category='EXECUTION_STOPPED')
        if case == 'controller_unsafe':
            execution = [{'field': 'sender_id', 'unsafe': True}]
        if case == 'controller_security':
            failure.update(category='SECURITY_OR_AUTHORIZATION')
        if case == 'controller_bad_status':
            status = 'SMS_OTHER_STOP'
    with pytest.raises(ConfigurationError):
        link(history(tmp_path, failure=failure, status=status, stage=stage, execution=execution), tmp_path,
             accept_test_drafts=True)


# 6. Autonomous Login predicates and Login-only diagnostic --------------------------------

def test_landmark_stop_preserves_named_predicate_map():
    from modules.login.autonomous import LANDMARK_PREDICATES, authentication_stop
    facts = dict.fromkeys(LANDMARK_PREDICATES, True)
    facts['application_navigation'] = None
    stop = authentication_stop('AUTONOMOUS_AUTHENTICATION_LANDMARKS_INSUFFICIENT', facts, sample=1)
    diagnostic = stop.diagnostic
    assert diagnostic['failed_predicates'] == ['application_navigation']
    assert diagnostic['predicates']['document_rendered'] is True and diagnostic['sample'] == 1
    assert stop.owner == 'authentication' and stop.unsafe is True


def test_handoff_failure_retains_sanitized_predicate_booleans_only():
    from modules.login.autonomous import authentication_stop
    error = authentication_stop('AUTONOMOUS_AUTHENTICATION_PROTECTED_TENANT_DOCUMENT_REQUIRED',
                                {'tenant_dashboard_route': False, 'https': True, 'sdk_page_active': 'yes'}, sample=0)
    assert error.diagnostic['failed_predicates'] == ['tenant_dashboard_route', 'sdk_page_active']
    assert error.diagnostic['predicates'] == {'tenant_dashboard_route': False, 'https': True, 'sdk_page_active': False}


@pytest.mark.asyncio
async def test_login_only_grant_cannot_authorize_campaign_and_dashboard_stops_without_actions():
    from modules.rcs.workflow import LoginOnlyDashboard
    grant = CampaignLaunchGrant.login_only(grant_args(accept_test_drafts=False, approve_payload_sha256=None))
    assert grant.scope == LOGIN_ONLY_SCOPE and grant.digest is None and grant.channel == 'login'
    browser, binding = NS(trace=NS(agent_event=lambda *a, **k: None)), NS(require_current=AsyncMock())
    await grant.bind(browser, binding)
    with pytest.raises(V2Stop, match='SCOPE_EXCEEDED'):
        await grant.require(browser, binding, 'a' * 64, grant.attempt_id)
    callback = LoginOnlyDashboard()
    with pytest.raises(V2Stop, match='LOGIN_ONLY_GRANT_REQUIRED'):
        await callback(browser, binding, None)
    callback.launch_grant = grant
    evidence = await callback(browser, binding, None)
    assert evidence == {'status': 'AUTONOMOUS_LOGIN_VERIFIED', 'last_verified_step': 'LOGIN_INDEPENDENTLY_VERIFIED',
                        'task_doer_invoked': False, 'campaign_actions': 0}
    preview = CampaignLaunchGrant.from_args(grant_args(), channel='rcs', digest='a' * 64, attempt_id=uuid4())
    assert preview.scope == PREVIEW_SCOPE
    callback.launch_grant = preview
    with pytest.raises(V2Stop, match='LOGIN_ONLY_GRANT_REQUIRED'):
        await callback(browser, binding, None)


@pytest.mark.parametrize('changes', [{'authorized_live': False}, {'authorized_inference': False},
                                     {'launch_tenant': 'other'}, {'autonomous_campaign': False},
                                     {'launch_expires_at': '2026-12-01T10:00:00'}])
def test_login_only_grant_requires_explicit_authority(changes):
    with pytest.raises(V2Stop):
        CampaignLaunchGrant.login_only(grant_args(**changes))


@pytest.mark.asyncio
async def test_rcs_run_requires_explicit_fresh_attempt_uuid(monkeypatch):
    from app.cli import build_parser
    from modules.rcs import workflow
    monkeypatch.setattr(workflow, 'validate_startup_configuration', lambda handoff: {})
    monkeypatch.setattr(workflow, 'summarize_startup_failure', lambda *a, **k: None)
    args = build_parser().parse_args(['rcs', '--approve-payload-sha256', 'a' * 64, '--check-only'])
    with pytest.raises(ConfigurationError, match='explicit fresh RCS attempt'):
        await workflow.run(args)
    login = build_parser().parse_args(['rcs', '--approve-payload-sha256', 'a' * 64, '--autonomous-login-only',
                                       '--autonomous-campaign', '--check-only', '--attempt-id', str(uuid4())])
    with pytest.raises(ConfigurationError, match='no campaign attempt UUID'):
        await workflow.run(login)


@pytest.mark.asyncio
async def test_login_only_cli_check_stops_before_protected_session(monkeypatch, capsys):
    from app.cli import build_parser
    from modules.rcs import workflow

    monkeypatch.setattr(workflow, 'validate_startup_configuration', lambda handoff: {})
    live = AsyncMock(side_effect=AssertionError('check-only attempted protected session startup'))
    monkeypatch.setattr(workflow, 'run_human_assisted', live)
    args = build_parser().parse_args(['rcs', '--approve-payload-sha256', 'a' * 64, '--autonomous-login-only',
                                      '--autonomous-campaign', '--check-only'])
    await workflow.run(args)
    assert 'AUTONOMOUS_LOGIN_ONLY' in capsys.readouterr().out
    live.assert_not_awaited()


@pytest.mark.parametrize(('change', 'expected'), [
    ('rejected', False), ('unchanged_bytes', False), ('unrelated', False),
    ('wrong_parent', False), ('targeted', True), ('uncertain', False),
])
def test_rcs_safe_recognition_stop_requires_meaningful_learning_to_restart(change, expected):
    from modules.rcs.workflow import can_repeat_iteration

    loaded = 'a' * 64
    update = {'state': 'VALIDATED', 'parent_sha256': loaded, 'sha256': 'b' * 64,
              'field': 'schedule', 'evidence_kind': 'failed_approach'}
    report = {'status': 'RCS_SCHEDULE_REPEATED_REJECTED_CALL', 'cleanup': 'CLOSED_AND_PROFILE_REMOVED',
              'login_verification': 'AUTHENTICATED_AND_VERIFIED', 'authentication_verified': True,
              'task_doer_invoked': True, 'dispatch_uncertain': False, 'persistence_claim': True,
              'failure': {'owner': 'recognition', 'code': 'RCS_SCHEDULE_REPEATED_REJECTED_CALL',
                          'terminal': True, 'retry_safe': True},
              'last_recoverable_failure': {'stage': 'schedule', 'arguments': {'field': 'schedule'}},
              'strategy_sha256': loaded,
              'teacher_review': {'status': 'WORKING_STRATEGY_UPDATED', 'strategy': update}}
    if change == 'rejected':
        report['teacher_review'] = {'status': 'RCS_TEACHER_PROPOSAL_REJECTED'}
    elif change == 'unchanged_bytes':
        update['sha256'] = loaded
    elif change == 'unrelated':
        update['field'] = 'bot_name'
    elif change == 'wrong_parent':
        update['parent_sha256'] = 'c' * 64
    elif change == 'uncertain':
        report['dispatch_uncertain'] = True
    assert can_repeat_iteration(report, autonomous=True, independent=True) is expected


def test_sms_dispatched_preview_verification_failure_requires_reconciliation(tmp_path):
    failure = {'code': 'SMS_PREVIEW_READBACK_UNVERIFIED', 'stage': 'preview', 'owner': 'observer',
               'unsafe': True, 'category': 'UNCERTAIN_CAMPAIGN_PERSISTENCE'}
    event = {'kind': 'sms_campaign_mutation_dispatched', 'dispatch_kind': 'PREVIEW_PERSISTENCE_UNVERIFIED'}
    path = history(tmp_path, failure=failure, status=failure['code'], stage='preview', execution=[event])
    directory = tmp_path / 'outputs/human-assisted' / ('login-whatsapp-' + 'a' * 32)
    seal_path, result_path = (directory / name for name in ('sms-attempt-evidence.json', 'sms-result.json'))
    seal, result = (json.loads(file.read_bytes()) for file in (seal_path, result_path))
    seal.update(independent_attempt_id=result['independent_attempt_id'], possible_persistence=True)
    sealed_raw = json.dumps(seal).encode()
    seal_path.write_bytes(sealed_raw)
    evidence = result['dashboard_handoff_evidence']
    evidence['attempt_evidence']['sha256'] = sha256(sealed_raw).hexdigest()
    evidence.update(possible_persistence=True, preview_dispatched=True, campaign_mutations_dispatched=1)
    result_path.write_text(json.dumps(result))
    with pytest.raises(ConfigurationError, match='requires read-only reconciliation'):
        link(path, tmp_path, accept_test_drafts=True)
