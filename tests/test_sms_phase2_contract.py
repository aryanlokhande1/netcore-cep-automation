import pytest

from modules.sms.executor import SMSExecutor
from modules.whatsapp.contract import V2Stop


def test_continuous_catalog_is_stable_across_stages():
    executor = SMSExecutor.__new__(SMSExecutor)
    executor.continuous = True
    executor.stage = 'entry'
    initial = {tool.name: tool.args_schema.model_json_schema() for tool in executor.registered_tools()}
    executor.stage = 'setup'
    assert {tool.name: tool.args_schema.model_json_schema() for tool in executor.registered_tools()} == initial
    assert {'open_sms_campaign', 'advance_sms_stage', 'observe_sms_stage', 'inspect_sms_tag'} <= initial.keys()


def test_mutation_scope_rejects_wrong_stage_before_browser_access():
    executor = SMSExecutor.__new__(SMSExecutor)
    executor.continuous = True
    executor.stage = 'setup'
    executor.terminal = False
    executor.early_progression_approved = True
    with pytest.raises(V2Stop, match='SMS_ACTION_OUTSIDE_SCOPE'):
        executor.validate_mcp_operation('set_sms_field', {'field': 'sender_id'})


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['settles', 'wrong_tenant', 'changed_document', 'inactive_tab', 'write_pending'])
async def test_sms_route_resamples_only_a_stable_approved_tab(monkeypatch, case):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from modules.sms import executor as sms
    from modules.sms.contract import CREATE_URL

    document = ('target', 'session', 1, 4, 'frame', 'loader')
    changed = (*document[:3], 5, *document[4:])
    url = CREATE_URL.replace('/bajajfinservmarket/', '/other/') if case == 'wrong_tenant' else CREATE_URL
    context = AsyncMock(side_effect=[
        {'sdk_page_active': case != 'inactive_tab', 'primary_document_coherent': False},
        {'sdk_page_active': True, 'primary_document_coherent': True},
    ])
    identity = Mock(side_effect=[document, changed if case == 'changed_document' else document, document])
    security = AsyncMock()
    monkeypatch.setattr(sms, 'login_page_context', context)
    monkeypatch.setattr(sms, 'protected_document', identity)
    monkeypatch.setattr(sms, 'reject_security_negatives', security)
    executor = SMSExecutor.__new__(SMSExecutor)
    executor.approved_session = document[:3]
    executor.stage, executor.continuous, executor.terminal = 'setup', True, case == 'write_pending'
    executor.route = CREATE_URL
    executor.binding = SimpleNamespace(require_current=AsyncMock())
    executor.browser = SimpleNamespace(page=SimpleNamespace(url=AsyncMock(return_value=url)),
                                       policy=SimpleNamespace(permits=lambda _: True), budget=Mock())
    if case == 'settles':
        assert await executor.protect() == (*document, url)
        assert context.await_count == 2
        security.assert_awaited_once()
    else:
        with pytest.raises(V2Stop, match='SMS_STAGE_ROUTE_UNVERIFIED') as stopped:
            await executor.protect()
        assert stopped.value.unsafe
        context.assert_awaited_once()
        security.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(('cleanup', 'confirmed', 'unsafe', 'working', 'count'), [
    ('CLOSED_AND_PROFILE_REMOVED', 'OPERATOR_CONFIRMED', False, True, 3),
    ('UNVERIFIED', 'OPERATOR_CONFIRMED', False, True, 1),
    ('CLOSED_AND_PROFILE_REMOVED', 'NOT_OBSERVED', False, True, 1),
    ('CLOSED_AND_PROFILE_REMOVED', 'OPERATOR_CONFIRMED', True, True, 1),
    ('CLOSED_AND_PROFILE_REMOVED', 'OPERATOR_CONFIRMED', False, False, 1),
])
async def test_learning_loop_respects_cleanup_authorization_and_retry_policy(cleanup, confirmed, unsafe, working, count):
    from modules.sms.workflow import run_learning_iterations

    starts = []

    async def run_iteration(number):
        starts.append(number)
        return {'cleanup': cleanup, 'login_verification': confirmed,
                'dashboard_handoff_evidence': {
                    'failure': {'unsafe': unsafe, 'owner': 'recognition'},
                    'teacher_review': {'working_strategy': {'status': 'VALIDATED_FOR_USE'} if working else None}}}

    attempts = await run_learning_iterations(run_iteration, 3)
    assert len(attempts) == count
    assert starts == list(range(1, count + 1))
    blockers = attempts[-1]['iteration_retry']['blockers']
    assert ('RETRY_SAFETY_UNESTABLISHED' in blockers) is unsafe
    assert ('NO_VALIDATED_WORKING_STRATEGY' in blockers) is (not working)
    assert attempts[-1]['iteration_retry']['eligible'] is False


def test_campaign_limits_cannot_consume_teacher_reserve():
    from app.model_settings import ModelSettings
    from modules.sms.workflow import campaign_budgets

    settings = ModelSettings(sms_doer_requests=2, sms_doer_input=1000, teacher_requests=2)
    doer, teacher = campaign_budgets(settings)
    for _ in range(2):
        doer.claim('doer')
        doer.reserve_tokens(500, settings.sms_doer_output)
    with pytest.raises(RuntimeError, match='MODEL_BUDGET_EXHAUSTED'):
        doer.claim('doer')
    with pytest.raises(RuntimeError, match='TOTAL_TOKEN_BUDGET_EXHAUSTED'):
        doer.reserve_tokens(1, 1)
    assert (teacher.requests, teacher.reserved_input, teacher.reserved_output) == (0, 0, 0)
    for _ in range(2):
        teacher.claim('teacher')
        teacher.reserve_tokens(settings.teacher_input, settings.teacher_output, role='teacher')


def test_prior_possible_persistence_requires_confirmed_cleanup_and_exact_absence(tmp_path):
    import json
    from modules.sms.workflow import record_settled_claim, release_reconciled_claim

    claim = tmp_path / 'claim.json'
    run_id, digest = 'a' * 32, 'b' * 64
    claim.write_text(json.dumps({'run_id': run_id, 'payload_sha256': digest, 'action': 'Next Step'}), encoding='utf-8')
    evidence = {'possible_persistence': True, 'failure': {'unsafe': True, 'owner': 'observer'}}
    result = {'run_id': run_id, 'cleanup': 'CLOSED_AND_PROFILE_REMOVED', 'dashboard_handoff_evidence': evidence}
    record_settled_claim(claim, result, digest)
    with pytest.raises(V2Stop, match='PRIOR_SMS_PREVIEW_REQUIRES_READ_ONLY_RECONCILIATION') as stopped:
        release_reconciled_claim(claim, digest, 'CAMPAIGN_NAME_UNUSED')
    assert stopped.value.unsafe and claim.exists()
    evidence['failure']['unsafe'] = False
    record_settled_claim(claim, result, digest)
    with pytest.raises(V2Stop, match='PRIOR_SMS_PREVIEW_REQUIRES_READ_ONLY_RECONCILIATION'):
        release_reconciled_claim(claim, digest, 'CAMPAIGN_NAME_ALREADY_USED')
    assert claim.exists()
    assert release_reconciled_claim(claim, digest, 'CAMPAIGN_NAME_UNUSED') == run_id
    assert not claim.exists()
    assert (tmp_path / f'claim.{run_id}.json').exists()


@pytest.mark.asyncio
async def test_teacher_mcp_scope_has_only_supplied_read_only_diagnostics():
    from types import SimpleNamespace

    from langchain_core.tools import StructuredTool

    from app.browser_mcp import EmptyArguments
    from app.browser_mcp_client import StepTools, open_step
    from app.trace import Trace

    trace = Trace()
    document = ('target', 'session', 1, 2, 'frame', 'loader')
    browser = SimpleNamespace(trace=trace)

    async def protect():
        return document

    async def index():
        return {'event_ids': ['fixture-action']}

    handler = StructuredTool.from_function(coroutine=index, name='read_sms_review_evidence',
                                          description='Read evidence IDs', args_schema=EmptyArguments)
    diagnostics = SimpleNamespace(browser=browser, stage='setup', protect=protect, registered_tools=lambda: [handler])
    scope = StepTools('teacher', 'setup', frozenset({'read_sms_review_evidence', 'set_sms_field', 'advance_sms_stage'}))
    async with open_step(diagnostics, scope, document_identity=lambda _: document, independent_teacher=True) as client:
        assert list(client.tools) == ['read_sms_review_evidence']
        assert await client.read('read_sms_review_evidence') == {'event_ids': ['fixture-action']}
        with pytest.raises(V2Stop, match='MCP_STEP_TOOL_UNAVAILABLE'):
            await client.read('set_sms_field', {'field': 'tag'})
    with pytest.raises(V2Stop, match='MCP_STEP_SCOPE_REVOKED'):
        await client.read('read_sms_review_evidence')


@pytest.mark.asyncio
@pytest.mark.parametrize('independent', [False, True])
async def test_cli_reuses_login_handoff_per_authorized_iteration_without_evidence_file(
        tmp_path, monkeypatch, capsys, independent):
    import hashlib
    import json
    from datetime import datetime
    from typing import get_args

    from app import config
    from app.cli import build_parser, run
    from modules.sms import preflight
    from modules.sms.contract import SMSPreviewPayload
    from modules.whatsapp import workflow

    raw = json.dumps({name: get_args(field.annotation)[0] for name, field in SMSPreviewPayload.model_fields.items()})
    payload = tmp_path / 'payload.json'
    payload.write_bytes(raw.encode())
    sha256 = hashlib.sha256(raw.encode()).hexdigest()
    monkeypatch.delenv('NETCORE_EVIDENCE_FILE', raising=False)
    monkeypatch.setattr(config, 'PRIVATE_STATE', tmp_path / 'private')
    monkeypatch.setattr(preflight, 'verify_future_schedule', lambda: datetime.fromisoformat('2026-11-25T16:00:00+05:30'))
    started = []

    async def handoff(args, *, after_dashboard_handoff, before_dashboard_handoff):
        assert args.dashboard_handoff_only and args.operator_confirmed_login
        assert args.login_evidence_file is None and args.task_api_budget == 0
        attempt = after_dashboard_handoff.campaign_iteration
        assert before_dashboard_handoff.__self__ is after_dashboard_handoff
        started.append(attempt)
        artifacts = tmp_path / str(attempt)
        artifacts.mkdir()
        evidence = ({
            'failure': {'code': 'SMS_TAG_WIDGET_INITIAL_STATE_UNVERIFIED', 'owner': 'recognition', 'unsafe': False},
            'teacher_review': {'working_strategy': {'status': 'VALIDATED_FOR_USE'}},
        } if attempt == 1 and not independent else {})
        return {'run_id': str(attempt), 'login_verification': 'OPERATOR_CONFIRMED', 'authentication_verified': False,
                'status': 'SMS_TAG_WIDGET_INITIAL_STATE_UNVERIFIED' if evidence else 'SMS_PREVIEW_VERIFIED',
                'dashboard_handoff_evidence': evidence, 'cleanup': 'CLOSED_AND_PROFILE_REMOVED',
                'artifact_directory': str(artifacts)}

    monkeypatch.setattr(workflow, 'run_human_assisted', handoff)
    monkeypatch.setattr('sys.stdin.isatty', lambda: True)
    args = build_parser().parse_args(['sms-preflight', '--through-preview', '--iterations', '3',
        '--authorized-live', '--authorized-inference', '--payload', str(payload), '--approve-payload-sha256', sha256])
    args.total_api_budget = 1
    with pytest.raises(config.ConfigurationError, match='separate Login'):
        await run(args)
    assert not started
    args.total_api_budget = None
    monkeypatch.setattr('sys.stdin.isatty', lambda: False)
    with pytest.raises(config.ConfigurationError, match='interactive PowerShell'):
        await run(args)
    assert not started
    monkeypatch.setattr('sys.stdin.isatty', lambda: True)
    from modules.sms.workflow import preview_claim_path
    approved = SMSPreviewPayload.model_validate_json(raw)
    claim = preview_claim_path(config.PRIVATE_STATE, approved)
    claim.parent.mkdir(parents=True, exist_ok=True)
    claim.write_text('unsettled claim fixture', encoding='utf-8')
    from modules.whatsapp.contract import V2Stop
    with pytest.raises(V2Stop, match='PRIOR_SMS_PREVIEW_REQUIRES_READ_ONLY_RECONCILIATION'):
        await run(args)
    assert not started and claim.read_text(encoding='utf-8') == 'unsettled claim fixture'
    assert not claim.with_suffix('.lock').exists()
    if independent:
        attempt_id = 'b3020a20-2fc2-4878-80a1-ab5c9dfc9bbc'
        args = build_parser().parse_args(['sms-preflight', '--through-preview', '--iterations', '1',
            '--authorized-live', '--authorized-inference', '--payload', str(payload), '--approve-payload-sha256', sha256,
            '--independent-attempt-id', attempt_id])
        await run(args)
        report = json.loads((tmp_path / '1' / 'sms-result.json').read_bytes())
        assert report['independent_attempt_id'] == attempt_id
        with pytest.raises(V2Stop, match='SMS_INDEPENDENT_ATTEMPT_ALREADY_RESERVED'):
            await run(args)
        assert started == [1] and claim.read_text(encoding='utf-8') == 'unsettled claim fixture'
        assert not claim.with_suffix('.lock').exists()
        return
    claim.unlink()
    await run(args)
    assert started == [1, 2]
    output = capsys.readouterr().out
    assert '[ITERATION] 1/3 started.' in output
    assert '[RESULT] Iteration 2 SMS_PREVIEW_VERIFIED' in output
    assert '"dashboard_handoff_evidence"' not in output
    reports = [json.loads((tmp_path / str(n) / 'sms-result.json').read_bytes()) for n in started]
    assert all(attempt['login_verification'] == 'OPERATOR_CONFIRMED' and attempt['authentication_verified'] is False
               for attempt in reports)
    assert reports[-1]['status'] == 'SMS_PREVIEW_VERIFIED'
    assert all((tmp_path / str(n) / 'sms-persistence-network.json').is_file() for n in started)


def test_role_usage_excludes_local_rejections_and_counts_unknown_dispatch_separately():
    from types import SimpleNamespace

    from modules.sms.workflow import phase2_provider_usage

    trace = SimpleNamespace(
        boundary_diagnostics=[{'role': 'doer', 'invocation_id': 'sent'}, {'role': 'teacher', 'invocation_id': 'teacher'}],
        model_diagnostics=[
            {'role': 'doer', 'stage': 'MODEL_CALL', 'invocation_id': 'local-reject', 'status': 'FAILED'},
            {'role': 'doer', 'stage': 'MODEL_CALL', 'invocation_id': 'sent', 'status': 'FAILED'},
            {'role': 'teacher', 'stage': 'MODEL_CALL', 'invocation_id': 'teacher', 'status': 'RETURNED',
             'usage_recorded': True, 'input_tokens': 5, 'output_tokens': 2, 'total_tokens': 7, 'reasoning_tokens': 1},
        ],
    )
    doer = phase2_provider_usage(trace, role='doer')
    assert doer['requests'] is None and doer['dispatch_ready_requests'] == 1 and doer['total_tokens'] is None
    teacher = phase2_provider_usage(trace, role='teacher')
    assert teacher['requests'] == 1 and teacher['total_tokens'] == 7 and teacher['reasoning_tokens'] == 1
    assert teacher['cached_input_tokens'] is None


@pytest.mark.asyncio
@pytest.mark.parametrize('finish_status,incomplete_reason', [
    (None, None), ('incomplete', None), ('content_filter', None), ('incomplete', 'content_filter'),
])
async def test_incomplete_campaign_resumes_once_with_verified_state(monkeypatch, finish_status, incomplete_reason):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.trace import Trace
    from deep_agents.permissions import InferenceBudget
    from modules.sms import workflow

    executor = SimpleNamespace(stage='setup', stage_operations=lambda: ['advance_sms_stage'],
                               payload=SimpleNamespace(model_dump=lambda: {}), stop=None, terminal=False,
                               last_verified_stage='setup', last_blocker='SMS_TRANSITION_CONTROL_NOT_BOUND',
                               last_readbacks={'setup': {'fields': {'campaign_name': True, 'tag': True}}})

    trace = Trace()

    async def invoke(state, config):
        if 'Resume' in state['messages'][0]['content']:
            assert '"tag": true' in state['messages'][0]['content']
            assert 'advance_sms_stage' in state['messages'][0]['content']
            executor.last_verified_stage = 'preview'
        elif finish_status:
            trace.model_diagnostics.append({'role': 'doer', 'finish_status': finish_status,
                                            'incomplete_reason': incomplete_reason})
            raise RuntimeError('PROVIDER_RESPONSE_INCOMPLETE')

    run = AsyncMock(side_effect=invoke)
    monkeypatch.setattr(workflow, 'create_deep_agent', lambda **_: SimpleNamespace(ainvoke=run))
    monkeypatch.setattr(workflow, 'restrict_harness', lambda _: None)
    client = SimpleNamespace(tools={}, agent_tools=lambda *_, **__: [])
    guidance = SimpleNamespace(content='')
    if 'content_filter' in (finish_status, incomplete_reason):
        with pytest.raises(V2Stop, match='PROVIDER_RESPONSE_INCOMPLETE'):
            await workflow.run_campaign_doer(None, executor, client, trace, InferenceBudget(), guidance, guidance)
        assert run.await_count == 1
        return
    await workflow.run_campaign_doer(None, executor, client, trace, InferenceBudget(), guidance, guidance)
    assert run.await_count == 2
    assert run.await_args_list[0].args[1] == run.await_args_list[1].args[1]


@pytest.mark.asyncio
async def test_transition_counts_only_distinct_binding_misses(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from modules.sms import workflow
    from modules.sms.executor import SMSExecutor

    proof = {'stage': 'setup', 'stage_visible': True, 'fields': {'campaign_name': True, 'tag': True}}
    monkeypatch.setattr(workflow, 'record_campaign_readback', AsyncMock(return_value=proof))
    miss = V2Stop('SMS_TRANSITION_CONTROL_NOT_BOUND', owner='recognition')
    miss.transition_binding = {'source': None}
    advance = AsyncMock(side_effect=miss)
    executor = SimpleNamespace(stage='setup', terminal=False, before_preview=None, advance=advance,
                               transition_misses=set(), stage_operations=lambda: ['advance_sms_stage'])
    assert (await SMSExecutor.advance_campaign(executor))['remaining_approaches'] == ['semantic']
    assert (await SMSExecutor.advance_campaign(executor))['code'] == 'SMS_TRANSITION_USE_DISTINCT_BINDING'
    assert advance.await_count == 1
    with pytest.raises(V2Stop, match='SMS_STUCK_AFTER_TWO_VALID_APPROACHES') as stopped:
        await SMSExecutor.advance_campaign(executor, 'semantic')
    assert advance.await_count == 2 and not stopped.value.unsafe


@pytest.mark.asyncio
async def test_campaign_reasoning_limit_blocks_retry_even_with_validated_guidance(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from langgraph.errors import GraphRecursionError

    from app.trace import Trace
    from deep_agents.permissions import InferenceBudget
    from modules.sms import workflow

    async_invoke = AsyncMock(side_effect=GraphRecursionError('fixture reasoning limit'))
    monkeypatch.setattr(workflow, 'create_deep_agent', lambda **_: SimpleNamespace(ainvoke=async_invoke))
    monkeypatch.setattr(workflow, 'restrict_harness', lambda _: None)
    executor = SimpleNamespace(stage='setup', stage_operations=lambda: ['observe_sms_stage'],
                               payload=SimpleNamespace(model_dump=lambda: {}), stop=None, terminal=False,
                               last_verified_stage=None)
    client = SimpleNamespace(tools={}, agent_tools=lambda *_, **__: [])
    guidance = SimpleNamespace(content='')
    trace = Trace()
    with pytest.raises(V2Stop, match='DOER_REASONING_TURN_LIMIT') as stopped:
        await workflow.run_campaign_doer(None, executor, client, trace, InferenceBudget(), guidance, guidance)

    async def attempt(number):
        assert number == 1
        return {'cleanup': 'CLOSED_AND_PROFILE_REMOVED', 'login_verification': 'OPERATOR_CONFIRMED',
                'dashboard_handoff_evidence': {
                    'failure': {'code': stopped.value.code, 'owner': 'model', 'unsafe': False},
                    'teacher_review': {'working_strategy': {'status': 'VALIDATED_FOR_USE'}}}}

    assert len(await workflow.run_learning_iterations(attempt, 3)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('independent', [False, True])
async def test_failure_teacher_runs_after_doer_scope_revocation_before_handoff_returns(tmp_path, monkeypatch, independent):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.model_settings import ModelSettings
    from app.trace import Trace
    from modules.sms import review, skill, workflow
    from modules.whatsapp import reconciliation

    trace = Trace(roles=('doer', 'observer', 'teacher'))
    browser = SimpleNamespace(trace=trace, close_started=False)
    executor = SimpleNamespace(
        browser=browser, stage='entry', terminal=False, last_readbacks={}, last_verified_stage=None,
        preview_dispatched=False, mutation_count=0, possible_persistence=False, mcp_scope_stage='sms_campaign',
        registered_tools=lambda: [], protect=AsyncMock(return_value=('target', 'session', 1, 2, 'frame', 'loader')))
    payload = SimpleNamespace(create_url='https://fixture.invalid/tenant/sms', tenant='tenant', campaign_name='local-fixture')
    chronology = []

    @asynccontextmanager
    async def open_scope(*args, **kwargs):
        chronology.append('doer_open')
        try:
            yield None
        finally:
            chronology.append('doer_revoked')

    async def approve(current, evidence):
        evidence['payload_approval'] = {'accepted': True, 'evidence_ref': 'fixture-approval'}
        if independent:
            evidence['payload_approval'].update(independent_attempt_id=run.independent_attempt_id,
                                                duplicate_uncertainty_accepted=True)

    async def doer(*args):
        executor.stage = 'setup'
        if independent:
            executor.persistence_claim_basis = 'FIELD_EVENT_PERSISTENCE_UNVERIFIED'
            executor.before_first_write()
        raise V2Stop('SMS_TAG_WIDGET_INITIAL_STATE_UNVERIFIED', owner='recognition')

    async def teacher(trace, settings, budget, directory, observation, **kwargs):
        assert not browser.close_started
        assert chronology == ['doer_open', 'doer_revoked']
        assert observation['tag']['selected_tag_matches_payload'] is False
        assert kwargs['failure']['owner'] == 'recognition'
        chronology.append('teacher')
        return {'status': 'ANALYZED'}

    monkeypatch.setattr(workflow, 'PRIVATE_STATE', tmp_path / 'private')
    monkeypatch.setattr(workflow, 'verify_future_schedule', lambda: None)
    monkeypatch.setattr(workflow, 'SMSExecutor', lambda *args, **kwargs: executor)
    monkeypatch.setattr(workflow, 'open_step', open_scope)
    monkeypatch.setattr(workflow, 'openai_model', lambda *args, **kwargs: None)
    monkeypatch.setattr(workflow, 'run_campaign_doer', doer)
    monkeypatch.setattr(workflow, 'read_tag',
                        AsyncMock(return_value=(None, {'selected_tag_matches_payload': False})))
    monkeypatch.setattr(skill, 'load_strategy', skill._baseline_strategy)
    monkeypatch.setattr(review, 'review_preflight', teacher)
    monkeypatch.setattr(reconciliation, 'reconcile_campaign',
                        AsyncMock(return_value={'status': 'CAMPAIGN_NAME_UNUSED'}))
    run = SimpleNamespace(payload=payload, digest='a' * 64, campaign_iteration=1,
                          operator_confirmed_unused_name=None, approve_payload=approve, diagnostic=SimpleNamespace())
    if independent:
        from modules.whatsapp.unattended import claim_write

        run.independent_attempt_id = 'b3020a20-2fc2-4878-80a1-ab5c9dfc9bbc'
        historical = workflow.preview_claim_path(workflow.PRIVATE_STATE, payload)
        claim_write(historical, {'status': 'unresolved'}, 'fixture')
        historical_bytes = historical.read_bytes()
        record = workflow.independent_attempt_record(run.independent_attempt_id, payload, run.digest)
        scoped_claim = workflow.independent_attempt_claim_path(workflow.PRIVATE_STATE, run.independent_attempt_id)
        claim_write(scoped_claim.with_suffix('.reserved'), record, 'fixture')

    result = await workflow.finish_preview_workflow(run, browser, None, ModelSettings(), directory=tmp_path)
    assert chronology == ['doer_open', 'doer_revoked', 'teacher']
    assert result['status'] == 'SMS_TAG_WIDGET_INITIAL_STATE_UNVERIFIED'
    assert result['teacher_review']['status'] == 'ANALYZED'
    if independent:
        assert historical.read_bytes() == historical_bytes
        assert scoped_claim.is_file() and result['independent_attempt_id'] == run.independent_attempt_id
        reconciliation.reconcile_campaign.assert_not_awaited()

@pytest.mark.parametrize('valid, archived', [(True, True), (False, False)])
def test_read_only_absence_can_settle_an_unsafe_prior_attempt(tmp_path, monkeypatch, valid, archived):
    import json
    from modules.sms import workflow

    monkeypatch.setattr(workflow, 'ROOT', tmp_path)
    old_run, new_run, digest = 'a' * 32, 'b' * 32, 'c' * 64
    claim = tmp_path / 'claim.json'
    claim.write_text(json.dumps({'run_id': old_run, 'payload_sha256': digest,
                                 'action': 'Campaign mutation'}), encoding='utf-8')
    old_bytes = claim.read_bytes()

    def artifact(run_id, filename, data):
        path = tmp_path / 'outputs' / 'human-assisted' / ('login-whatsapp-' + run_id) / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding='utf-8')
        return path

    prior = artifact(old_run, 'sms-result.json', {
        'run_id': old_run, 'payload_sha256': digest, 'cleanup': 'CLOSED_AND_PROFILE_REMOVED',
        'failure': {'unsafe': True}, 'dashboard_handoff_evidence': {
            'payload_approval': {'accepted': True, 'tenant': 'bajajfinservmarket',
                                 'campaign_name': '25nov_testing', 'payload_sha256': digest}}})
    prior_bytes = prior.read_bytes()
    state = {'document_ready': True, 'busy': False, 'applied_input_exact': valid,
             'table_count': 1, 'exact_matches': [], 'visible_rows': 0,
             'explicit_no_results': True, 'further_pages': False}
    artifact(new_run, 'sms-operator-readback.json', {
        'run_id': new_run, 'prior_run': old_run, 'payload_sha256': digest,
        'mode': 'OPERATOR_READ_ONLY_RECONCILIATION', 'cleanup': 'CLOSED_AND_PROFILE_REMOVED',
        'login_verification': 'OPERATOR_CONFIRMED', 'status': 'CAMPAIGN_NAME_UNUSED',
        'task_doer_invoked': False, 'teacher_usage': {'requests': 0},
        'readback': {'tenant': 'bajajfinservmarket', 'campaign_name': '25nov_testing',
                     'protected_readback_complete': True, 'status': 'CAMPAIGN_NAME_UNUSED',
                     'baseline': {'document_ready': True, 'busy': False, 'search_unfiltered': True,
                                  'table_count': 1, 'visible_rows': 10, 'explicit_no_results': False},
                     'observations': [state, state]}})
    if archived:
        workflow.settle_read_only_claim(claim, digest, new_run)
        assert claim.with_name(f'claim.{old_run}.json').read_bytes() == old_bytes
        receipt = json.loads(claim.with_name(f'claim.{old_run}.settled').read_bytes())
        assert receipt['basis'] == 'INDEPENDENT_READ_ONLY_ABSENCE'
        assert receipt['reconciliation_run_id'] == new_run
        assert not claim.exists()
    else:
        with pytest.raises(V2Stop, match='SMS_READ_ONLY_SETTLEMENT_EVIDENCE_UNVERIFIED'):
            workflow.settle_read_only_claim(claim, digest, new_run)
        assert claim.read_bytes() == old_bytes
        assert not claim.with_name(f'claim.{old_run}.settled').exists()
    assert prior.read_bytes() == prior_bytes
