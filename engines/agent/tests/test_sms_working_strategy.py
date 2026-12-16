import hashlib

import pytest

from app.trace import Trace
from modules.sms.executor import CAPABILITIES
from modules.sms.review import RecoveryHypothesis, ordered_evidence, validate_hypothesis
from modules.sms.skill import load_strategy, record_strategy_loaded, record_strategy_outcome, save_working_strategy
from modules.whatsapp.contract import V2Stop


SCOPE = {'stage': 'setup', 'action': 'set_sms_field', 'field': 'tag'}
FAILURE = {'code': 'SMS_STUCK_AFTER_TWO_VALID_APPROACHES', 'owner': 'recognition', 'unsafe': False}
DIGEST = 'd' * 64


def trace():
    result = Trace()
    result.enable_agent_trace()
    return result


def proposal():
    source = trace()
    blocked = source.agent_event('sms_task_action_blocked', role='doer', code='SMS_STAGE_FIELD_UNVERIFIED',
                                 retry_safe=True, **SCOPE)
    diagnostic = source.agent_event('sms_tag_investigation_readback', role='observer', stage='setup',
                                    complete=True, binding_kind='chip_combobox',
                                    selected_tag_matches_payload=False)
    hypothesis = RecoveryHypothesis(action_ref=blocked, observation_ref=diagnostic,
                                    recovery='inspect_tag')
    return source, hypothesis


def validate(source, hypothesis, failure=FAILURE, capabilities=CAPABILITIES):
    events = ordered_evidence(source, {})['chronological_events']
    return validate_hypothesis(hypothesis, events, capabilities, failure)


def test_failed_action_can_validate_and_load_exact_working_bytes(tmp_path):
    source, hypothesis = proposal()
    parent = load_strategy(root=tmp_path)
    step = validate(source, hypothesis)
    updated = save_working_strategy(source, DIGEST, step, parent=parent, root=tmp_path)

    loaded = load_strategy(root=tmp_path)
    raw = (tmp_path / 'candidates' / updated['version'] / 'strategy.md').read_bytes()
    assert loaded.content.encode('utf-8') == raw
    assert hashlib.sha256(raw).hexdigest() == loaded.digest == updated['content_sha256']
    assert loaded.metadata['source_run'] == source.run_id
    assert loaded.metadata['parent_sha256'] == parent.digest
    assert loaded.metadata['approved'] is False
    assert updated['status'] == 'VALIDATED_FOR_USE'
    assert 'inspect_sms_tag' in loaded.content
    assert not (tmp_path / 'approved').exists()
    assert save_working_strategy(source, DIGEST, step, parent=loaded, root=tmp_path) is None


@pytest.mark.parametrize('bad_case', ['uncertain', 'unauthorized', 'executor', 'unknown_action', 'unknown_evidence',
                                      'wrong_method'])
def test_hypothesis_rejects_unsafe_scope_or_unsupported_evidence(bad_case):
    source, hypothesis = proposal()
    failure, capabilities = FAILURE.copy(), CAPABILITIES
    if bad_case == 'uncertain':
        failure['unsafe'] = True
    elif bad_case == 'unauthorized':
        failure['owner'] = 'authorization'
    elif bad_case == 'executor':
        failure['owner'] = 'executor'
    elif bad_case == 'unknown_action':
        capabilities = set()
    elif bad_case == 'unknown_evidence':
        hypothesis.observation_ref = 'absent'
    elif bad_case == 'wrong_method':
        hypothesis.recovery = 'semantic'
    with pytest.raises(ValueError):
        validate(source, hypothesis, failure, capabilities)


@pytest.mark.parametrize('verified', [True, False])
def test_lifecycle_requires_later_independent_linked_readback_and_rolls_back_rejected(tmp_path, verified):
    source, hypothesis = proposal()
    parent = load_strategy(root=tmp_path)
    save_working_strategy(source, DIGEST, validate(source, hypothesis), parent=parent, root=tmp_path)
    loaded = load_strategy(root=tmp_path)
    attempt = trace()
    record_strategy_loaded(loaded, attempt, root=tmp_path)
    assert record_strategy_outcome(loaded, attempt, root=tmp_path) is None
    attempt.agent_event('sms_doer_tag_inspection', role='doer', stage='setup', binding_kind='chip_combobox')
    action = attempt.agent_event('sms_task_action', role='doer', status='EXECUTED', **SCOPE)
    if verified:
        attempt.agent_event('sms_task_readback', role='observer', status='VERIFIED', action_ref=action, **SCOPE)
    else:
        attempt.agent_event('sms_task_readback', role='doer', status='VERIFIED', action_ref=action, **SCOPE)
    assert record_strategy_outcome(loaded, attempt, root=tmp_path) == ('VERIFIED' if verified else 'REJECTED')
    assert load_strategy(root=tmp_path).digest == (loaded.digest if verified else parent.digest)


def test_tampered_active_working_bytes_do_not_silently_fall_back(tmp_path):
    source, hypothesis = proposal()
    parent = load_strategy(root=tmp_path)
    saved = save_working_strategy(source, DIGEST, validate(source, hypothesis), parent=parent, root=tmp_path)
    (tmp_path / 'candidates' / saved['version'] / 'strategy.md').write_bytes(b'tampered')
    with pytest.raises(V2Stop, match='SMS_WORKING_STRATEGY_UNVERIFIED'):
        load_strategy(root=tmp_path)


@pytest.mark.parametrize(('recovery', 'method', 'kind', 'facts'), [
    ('dom_tag', 'select_sms_tag_dom', 'sms_doer_tag_inspection', {'scoped_dom_exact_add': True}),
    ('visual_tag', 'click_sms_tag_add', 'sms_tag_visual_evidence',
     {'status': 'CAPTURED', 'owned_popup': True, 'exact_search': True, 'exact_ax_option': True}),
])
def test_tag_recovery_needs_available_distinct_action_and_linked_observer(tmp_path, recovery, method, kind, facts):
    source = trace()
    source.agent_event('sms_mcp_catalog', role='doer', stage='sms_campaign',
                       tool_names=[method, 'view_sms_tag_popup'])
    blocked = source.agent_event('sms_task_action_blocked', role='doer',
                                 code='SMS_TAG_OWNED_EXISTING_OPTION_UNVERIFIED', retry_safe=True, **SCOPE)
    observation = source.agent_event(kind, role='doer', stage='setup', **facts)
    with pytest.raises(ValueError, match='SMS_TAG_RECOVERY_MUST_CHANGE_SELECTION_METHOD'):
        validate(source, RecoveryHypothesis(action_ref=blocked, observation_ref=observation, recovery='inspect_tag'))
    hypothesis = RecoveryHypothesis(action_ref=blocked, observation_ref=observation, recovery=recovery)
    save_working_strategy(source, DIGEST, validate(source, hypothesis), parent=load_strategy(root=tmp_path), root=tmp_path)
    loaded = load_strategy(root=tmp_path)
    assert method in loaded.content
    attempt = trace()
    record_strategy_loaded(loaded, attempt, root=tmp_path)
    action = {**SCOPE, 'action': method}
    attempt.agent_event(kind, role='doer', stage='setup', **facts)
    ref = attempt.agent_event('sms_task_action', role='doer', status='EXECUTED', **action)
    attempt.agent_event('sms_task_readback', role='observer', status='VERIFIED', action_ref=ref, **action)
    assert record_strategy_outcome(loaded, attempt, root=tmp_path) == 'VERIFIED'



@pytest.mark.asyncio
@pytest.mark.parametrize('owner,reported_state,expected_update,oversized', [
    ('recognition', 'verified', True, False), ('executor', 'verified', False, False),
    ('recognition', 'unobserved', False, False), ('recognition', 'verified', True, True),
])
async def test_teacher_review_automatically_publishes_only_authorized_recovery(
        tmp_path, monkeypatch, owner, reported_state, expected_update, oversized):
    import json
    from types import SimpleNamespace

    from app.model_settings import ModelSettings
    from deep_agents.evidence import tokens
    from deep_agents.permissions import InferenceBudget
    from modules.sms import review

    source, hypothesis = proposal()
    parent = load_strategy(root=tmp_path)
    supplied_strategy = (SimpleNamespace(digest=parent.digest, content='prior strategy instruction ' * 10000)
                         if oversized else parent)

    async def respond(inputs, config):
        packet = json.loads(inputs['messages'][0]['content'])
        assert packet['failure']['owner'] == owner
        assert packet['current_strategy']['sha256'] == parent.digest
        assert ('text' not in packet['current_strategy']) == oversized
        assert tokens(inputs['messages'][0]) <= 4000
        assert SCOPE in packet['field_actions']
        assert {'sms_task_action_blocked', 'sms_tag_investigation_readback'} <= {
            event['kind'] for event in packet['chronological_events']
        }
        return {'structured_response': {
            'diagnosis': 'A scoped tag observation supplies a different procedure.',
            'evidence_refs': [hypothesis.action_ref, hypothesis.observation_ref],
            'setup_state': reported_state,
            'classification': 'MODEL_STRATEGY',
            'hypothesis': hypothesis.model_dump(),
            'lessons': [],
            'preparation': None,
            'efficiency': 'Skip repeated tag observations once the scoped readback is recorded.',
        }}

    monkeypatch.setattr(review, 'openai_model', lambda *args: object())
    monkeypatch.setattr(review, 'create_teacher', lambda *args, **kwargs: (SimpleNamespace(ainvoke=respond), None))
    monkeypatch.setattr(review, 'load_strategy', lambda: load_strategy(root=tmp_path))
    monkeypatch.setattr(review, 'save_working_strategy',
                        lambda *args, **kwargs: save_working_strategy(*args, **kwargs, root=tmp_path))
    verdict = await review.review_preflight(
        source, ModelSettings(), InferenceBudget(role_limits={'teacher': 1}), tmp_path, {
            'setup': {'stage': 'setup', 'stage_visible': True, 'scope_available': True,
                      'bound_controls': ['campaign_name', 'tag'], 'fields': {'campaign_name': True, 'tag': False}}},
        task_digest=DIGEST, strategy=supplied_strategy, failure={**FAILURE, 'owner': owner},
    )
    if reported_state == 'unobserved':
        assert verdict['status'] == 'ANALYSIS_REJECTED'
        assert verdict['rejection_predicates'] == ['TEACHER_SETUP_STATE_MISMATCH']
        assert verdict['proposal']['hypothesis'] == hypothesis.model_dump()
    else:
        assert verdict['status'] == 'ANALYZED'
    assert bool(verdict.get('working_strategy')) is expected_update
    assert (load_strategy(root=tmp_path).digest != parent.digest) is expected_update
    if owner == 'executor':
        assert verdict['classification'] == 'CODE_FIX_REQUIRED'



@pytest.mark.asyncio
async def test_complete_compacted_teacher_request_fits_dispatch_boundary(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    from app.model_settings import ModelSettings
    from deep_agents.telemetry import MeteredChatOpenAI
    from modules.sms import review
    from modules.sms.workflow import campaign_budgets

    source, hypothesis = proposal()
    settings = ModelSettings()
    _, budget = campaign_budgets(settings)

    class LocalTeacher(MeteredChatOpenAI):
        async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
            self._get_request_payload(messages, stop=stop, **kwargs)
            response = {'diagnosis': 'The prior control binding was incomplete.',
                        'evidence_refs': [hypothesis.action_ref], 'setup_state': 'unobserved',
                        'classification': 'UI_EVIDENCE_GAP', 'hypothesis': None, 'lessons': [],
                        'preparation': None, 'efficiency': 'No shorter procedure is supported by the evidence.'}
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=json.dumps(response)))])

    model = LocalTeacher(model='gpt-6-luna', api_key='fixture', use_responses_api=True,
                         max_tokens=settings.teacher_output).bind_meter(source, budget, 'teacher')
    monkeypatch.setattr(review, 'openai_model', lambda *_: model)
    strategy = SimpleNamespace(digest='d' * 64, content='prior strategy instruction ' * 10000)
    verdict = await review.review_preflight(source, settings, budget, tmp_path, {}, strategy=strategy, failure=FAILURE)
    assert verdict['status'] == 'ANALYZED'
    assert source.boundary_diagnostics[0]['input_bound_with_margin'] <= settings.teacher_input
    assert source.boundary_diagnostics[0]['provider_native_schema']


@pytest.mark.asyncio
async def test_focused_teacher_capture_does_not_scroll_an_offscreen_tag(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from modules.sms import vision

    @asynccontextmanager
    async def metadata(*args):
        yield object()

    browser = SimpleNamespace(
        trace=trace(), guard=SimpleNamespace(send=AsyncMock()), policy=SimpleNamespace(origins={'https://example.invalid'}),
        page=SimpleNamespace(evaluate=AsyncMock(side_effect=[None, {'complete': True}])),
    )
    observer = SimpleNamespace(browser=browser, tag_region='fixture-tag',
                               protect=AsyncMock(return_value=('target', 'owned', 1, 'document', 'frame')))
    monkeypatch.setattr(vision, 'observed_node', AsyncMock(return_value=('target', 'owned', 1)))
    monkeypatch.setattr(vision, 'metadata_channel', metadata)
    monkeypatch.setattr(vision, 'shadow_inventory', AsyncMock(return_value={'inventory_complete': True}))

    assert await vision.sms_screenshot(observer) is None
    browser.guard.send.assert_not_called()
    event = browser.trace.events[-1]['agent_execution']
    assert event['kind'] == 'sms_teacher_screenshot_unavailable'
    assert event['code'] == 'SMS_FOCUSED_REGION_NOT_VISIBLE'

@pytest.mark.asyncio
async def test_teacher_crop_privacy_and_viewport_on_loopback_chromium():
    import os
    from types import SimpleNamespace

    if os.getenv('RUN_SMS_DOM_FIXTURE') != '1':
        pytest.skip('Explicit loopback Chromium test')

    from app.config import Config, OriginPolicy
    from browser.observed_control import protected_document
    from browser.protected_tabs import bind_confirmed_primary_tab
    from browser.stagehand_client import StagehandClient
    from modules.sms.vision import sms_screenshot
    from test_whatsapp_navigation_repair import navigation_server

    report = trace()
    with navigation_server('valid') as server:
        browser = StagehandClient(
            Config(os.environ['CHROMIUM_EXECUTABLE_PATH'], headless=False, login_url='about:blank',
                   expected_host='127.0.0.1', max_actions=60, timeout_seconds=60),
            OriginPolicy({server.origin}), report, fixture=True,
        )
        try:
            await browser.start()
            await browser.page.goto(server.dashboard)
            binding = bind_confirmed_primary_tab(browser)
            browser.setup_binding = binding
            browser.setup_page = browser.page

            async def protect():
                await binding.require_current(browser)
                return protected_document(browser)

            observer = SimpleNamespace(browser=browser, protect=protect, tag_region='#sms-crop')
            await browser.page.evaluate("""(() => {
                const region = document.createElement('div');
                region.id = 'sms-crop';
                region.style = 'position:absolute;left:60px;top:75px;width:120px;height:70px';
                document.body.append(region);
            })()""")
            assert (await sms_screenshot(observer)).startswith(b'\x89PNG\r\n\x1a\n')

            await browser.page.evaluate("""(() => {
                const host = document.body.appendChild(document.createElement('div'));
                host.id = 'sms-closed-region';
                host.attachShadow({mode:'closed'}).textContent = 'Private fixture';
            })()""")
            assert await sms_screenshot(observer) is None
            denial = report.events[-1]['agent_execution']
            assert (denial['code'], denial['denied_roots']) == ('SMS_PIXEL_SCOPE_UNVERIFIED', 1)

            await browser.page.evaluate("""(() => {
                document.getElementById('sms-closed-region').remove();
                document.getElementById('sms-crop').style.top = (innerHeight * 2) + 'px';
            })()""")
            before = await browser.page.evaluate('window.scrollY')
            assert await sms_screenshot(observer) is None
            assert await browser.page.evaluate('window.scrollY') == before
            assert report.events[-1]['agent_execution']['code'] == 'SMS_FOCUSED_REGION_NOT_VISIBLE'
        finally:
            await browser.close()
