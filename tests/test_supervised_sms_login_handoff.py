"""Local regression of the real Login agent and supervised SMS graph."""

import os
import sys
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.messages import AIMessage

from app.cli import build_parser
from app.config import Config
from app.model_settings import ModelSettings
from app.state import Result
from browser.operator_console import OperatorConsole
from deep_agents.offline import SyntheticChatModel
from learning.skill_storage.registry import SkillStore
from modules.whatsapp import workflow
from modules.whatsapp.contract import SETUP_URL


class LoginModel(SyntheticChatModel):
    """Four Login actions. A fifth turn would be only a structured report."""

    entry_url: str = Config.login_url

    def _generate(self, messages, **kwargs):
        self.calls += 1
        actions = [
            ('read_approved_skill', {}),
            ('navigate_approved', {'url': self.entry_url}),
            ('inspect_page', {}),
            ('submit_login', dict.fromkeys(
                ('account_reference', 'username_reference', 'password_reference', 'submit_reference'), 'opaque')),
        ]
        name, arguments = actions[self.calls - 1]
        return ChatResult(generations=[ChatGeneration(message=AIMessage(
            content='', tool_calls=[{'name': name, 'args': arguments, 'id': str(self.calls)}]))])


@pytest.fixture
def local_server(request):
    if request.node.callspec.params['scenario'] != 'headed_chromium':
        yield None
        return
    if os.getenv('RUN_SMS_DOM_FIXTURE') != '1':
        pytest.skip('Explicit headed loopback Chromium verification')
    from test_whatsapp_navigation_repair import navigation_server

    with navigation_server('valid') as server:
        yield server


@pytest.mark.asyncio
@pytest.mark.parametrize('scenario,expected', [
    ('normal', 'LOCAL_HANDOFF'),
    ('autonomous', 'LOCAL_HANDOFF'),
    ('autonomous_insufficient', 'BLOCKED_SECURITY_OR_SCOPE'),
    ('headed_chromium', 'LOCAL_HANDOFF'),
    ('budget_after_submit', 'LOCAL_HANDOFF'),
    ('budget_before_submit', 'BLOCKED_LOGIN_RESOURCE_EXHAUSTED'),
    ('budget_before_submit_challenge', 'BLOCKED_SECURITY_OR_SCOPE'),
    ('wrong_tenant', 'BLOCKED_SECURITY_OR_SCOPE'),
    ('still_at_sign_in', 'BLOCKED_SECURITY_OR_SCOPE'),
    ('double_submit', 'BLOCKED_SECURITY_OR_SCOPE'),
    ('wrong_origin', 'BLOCKED_SECURITY_OR_SCOPE'),
    ('guard_lost', 'BLOCKED_SECURITY_OR_SCOPE'),
    ('unobservable_tab', 'BLOCKED_SECURITY_OR_SCOPE'),
    ('challenge', 'BLOCKED_SECURITY_OR_SCOPE'),
    ('latched_challenge', 'BLOCKED_SECURITY_OR_SCOPE'),
    ('rejected', 'BLOCKED_SECURITY_OR_SCOPE'),
    ('expired', 'BLOCKED_SECURITY_OR_SCOPE'),
    ('uncertain_submit', 'BLOCKED_SECURITY_OR_SCOPE'),
    ('invalid_scan', 'BLOCKED_SECURITY_OR_SCOPE'),
    ('unsafe_context', 'BLOCKED_SECURITY_OR_SCOPE'),
    ('changed_after_confirmation', 'BLOCKED_SECURITY_OR_SCOPE'),
    ('declined', 'OPERATOR_TENANT_DECLINED'),
])
async def test_supervised_sms_login_checkpoint(monkeypatch, tmp_path, local_server, scenario, expected):
    import browser.discovery
    import browser.stagehand_client
    import modules.login.credentials
    from app.state import Observation
    from deep_agents.live_tools import LoginCompletionGate
    from evals.local_browser_baseline import settled
    from langchain_core.tools import tool

    login_url = local_server.origin + '/start' if local_server else Config.login_url
    route = local_server.origin + '/bajajfinservmarket/admin/index.php/' if local_server else SETUP_URL.split('/campaign/', 1)[0]
    model = LoginModel(entry_url=login_url)
    stagehand_client = browser.stagehand_client.StagehandClient
    original_tools = workflow.HandoffLoginTools
    monkeypatch.setattr(workflow, 'ROOT', tmp_path)
    monkeypatch.setattr(sys, 'stdin', NS(isatty=lambda: True))
    config = Config(os.environ['CHROMIUM_EXECUTABLE_PATH'] if local_server else 'LOCAL', live_login_enabled=True)
    if local_server:
        config = replace(config, login_url=login_url, expected_host='127.0.0.1')
        monkeypatch.setattr(workflow, 'operator_tenant_route_allowed', lambda url: url == route)
    else:
        monkeypatch.setattr(browser.discovery, 'login_page_context', AsyncMock(return_value={
            'expected_host': True, 'primary_document_coherent': scenario != 'unsafe_context', 'sdk_page_active': True,
        }))
    monkeypatch.setattr(Config, 'load', classmethod(lambda cls: config))
    monkeypatch.setattr(ModelSettings, 'load', classmethod(lambda cls: ModelSettings(api_key='LOCAL_ONLY')))
    monkeypatch.setattr(workflow, 'openai_model', lambda *a, **kw: model)
    origins = {local_server.origin} if local_server else {Config.login_url.rstrip('/'), 'https://' + Config.expected_host}
    monkeypatch.setattr(workflow, 'authorize_live', lambda *a: NS(origins=origins))
    monkeypatch.setattr(modules.login.credentials.LocalCredentials, 'load', classmethod(lambda cls: object()))
    monkeypatch.setattr(modules.login.credentials, 'CredentialBroker', lambda *a: object())
    observation = AsyncMock(return_value=Observation(allowed=True, expected_host=True))

    class Browser:
        def __init__(self, config, policy, trace, **kwargs):
            self.config, self.policy, self.trace = config, policy, trace
            self.evidence = NS(reviewed=True) if scenario == 'budget_after_submit' else None
            self.fixture = False
            self.login_submissions = 0
            self.login_security_negatives = {}
            self.close_started = False
            self.verification_details = {'reason': 'AUTHENTICATED_STATE_NOT_INDEPENDENTLY_VERIFIED'}
            flags = dict.fromkeys(('credential_form', 'challenge', 'rejected', 'expired', 'account_restricted'), False)
            if scenario in flags:
                flags[scenario] = True
            if scenario.startswith('budget_before_submit'):
                flags.update(credential_form=True, challenge=scenario.endswith('challenge'))
            self.page = NS(page_id='local-owned', url=AsyncMock(return_value=route),
                           evaluate=AsyncMock(return_value={'flags': flags if scenario != 'invalid_scan' else {}}))
            self.browser = NS(context=NS(active_page=AsyncMock(return_value=self.page)))
            self.guard = NS(primary_session='session', session_states={'session': NS(
                target='target', session='session', generation=1)}, current_sessions={'target': 'session'},
                navigation_observer=None, blocking_hosts=set(), failed=False, primary_observable=lambda: scenario != 'unobservable_tab')
            self.observe = observation

        async def start(self):
            self.page.url.return_value = Config.login_url

        async def navigate(self, url):
            assert url == Config.login_url

        def lifecycle_context(self):
            return {'process_state': 'ALIVE', 'owned_close_started': self.close_started}

        async def close(self):
            self.close_started = True
            self.trace.cleanup_result = 'CLOSED_AND_PROFILE_REMOVED'

    class LoginTools(original_tools):
        def registered_tools(self):
            if scenario == 'budget_after_submit':
                self.completion_middleware = lambda: LoginCompletionGate(self)

            @tool
            async def inspect_page() -> dict:
                """Return the four opaque fixture references."""
                self.references = {kind: {'key': kind} for kind in ('account', 'username', 'password', 'submit')}
                return {'ok': True}

            @tool
            async def submit_login(account_reference: str, username_reference: str, password_reference: str,
                                   submit_reference: str) -> dict:
                """Record a single completed fixture submission."""
                assert self.browser.login_submissions == 0
                if local_server:
                    self.browser.claim_login_submission()
                    await self.browser.navigate(route)
                    await settled(self.browser, self.browser.guard.primary_session)
                    self.browser.trace.fact('SUBMITTED_ONCE')
                    return {'ok': True}
                self.browser.login_submissions += 2 if scenario == 'double_submit' else 1
                if scenario != 'uncertain_submit':
                    self.browser.trace.fact('SUBMITTED_ONCE')
                self.browser.page.url.return_value = {
                    'wrong_tenant': route.replace('bajajfinservmarket', 'different'),
                    'wrong_origin': 'https://unexpected.invalid/',
                    'still_at_sign_in': Config.login_url,
                }.get(scenario, route)
                self.browser.guard.failed = scenario == 'guard_lost'
                if scenario == 'latched_challenge':
                    self.browser.login_security_negatives['challenge'] = True
                return {'ok': True}

            return [super().registered_tools()[0], inspect_page, submit_login]

    monkeypatch.setattr(workflow, 'HandoffLoginTools', LoginTools)
    instances = []

    def recorded_browser(*args, **kwargs):
        if local_server:
            kwargs.update(fixture=True, live_permit=None)
            instance = stagehand_client(*args, **kwargs)
        else:
            instance = Browser(*args, **kwargs)
        instances.append(instance)
        return instance

    async def confirm(tenant, seconds):
        assert tenant == 'bajajfinservmarket' and seconds > 0
        if scenario == 'changed_after_confirmation':
            instances[0].guard.current_sessions['target'] = 'other'
        return 'no' if scenario == 'declined' else 'yes'

    monkeypatch.setattr(browser.stagehand_client, 'StagehandClient', recorded_browser)
    prompt = AsyncMock(side_effect=confirm)
    monkeypatch.setattr(OperatorConsole, 'confirm_sms_login', prompt)

    async def campaign(browser, binding, _directory, **kwargs):
        await binding.require_current(browser)
        return {'status': 'LOCAL_HANDOFF', 'last_verified_step': 'OPERATOR_CONFIRMED'}

    campaign = AsyncMock(side_effect=campaign)
    args = build_parser().parse_args(['sms-preflight', '--authorized-live', '--authorized-inference'])
    args.phase2_sms = args.operator_confirmed_login = args.dashboard_handoff_only = True
    args.task_api_budget = 0
    args.login_api_budget = args.total_api_budget = 3 if scenario.startswith('budget_before_submit') else 4
    if scenario.startswith('autonomous'):
        from datetime import datetime, timedelta, timezone
        from uuid import uuid4
        from modules.login.autonomous import CampaignLaunchGrant
        from modules.whatsapp.contract import V2Stop
        import modules.login.autonomous
        args.autonomous_campaign = args.accept_test_drafts = True
        args.launch_tenant = 'bajajfinservmarket'
        args.approve_payload_sha256 = 'a'*64
        args.launch_expires_at = (datetime.now(timezone.utc)+timedelta(minutes=15)).isoformat()
        args.launch_grant = CampaignLaunchGrant.from_args(args,channel='sms',digest='a'*64,attempt_id=uuid4())
        async def autonomous_proof(browser,binding,grant):
            assert browser.login_submissions == 1
            if scenario == 'autonomous_insufficient':
                raise V2Stop('AUTONOMOUS_AUTHENTICATION_LANDMARKS_INSUFFICIENT',owner='authentication',unsafe=True)
            await grant.bind(browser,binding)
            return {'verification':'AUTHENTICATED_AND_VERIFIED','authentication_verified':True,
                'page_context':{'primary_document_coherent':True,'sdk_page_active':True}}
        monkeypatch.setattr(modules.login.autonomous,'verify_autonomous_login',autonomous_proof)
        monkeypatch.setattr(sys,'stdin',NS(isatty=lambda:False))
    result = await workflow.run_human_assisted(args, after_dashboard_handoff=campaign)

    assert result['status'] == expected, result.get('failure')
    assert result['authentication_verified'] is (scenario == 'autonomous')
    assert result['cleanup'] == 'CLOSED_AND_PROFILE_REMOVED'
    assert model.calls == args.login_api_budget
    assert prompt.await_count == int(scenario in {'normal', 'headed_chromium', 'budget_after_submit', 'declined', 'changed_after_confirmation'})
    assert campaign.await_count == int(expected == 'LOCAL_HANDOFF')
    if scenario.startswith('autonomous'):
        assert result['evidence_configuration'] == 'AUTONOMOUS_DASHBOARD_OBSERVATION'
    outcome = result['login_doer_outcome']
    assert outcome['skill_loaded'] is True
    snapshot = SkillStore().snapshot()
    artifact = tmp_path / 'outputs' / 'human-assisted' / ('login-whatsapp-' + result['run_id'])
    assert (artifact / 'loaded-login-skill.md').read_bytes() == snapshot.content.encode()
    assert outcome['skill_content_sha256'] == sha256(snapshot.content.encode()).hexdigest()
    assert outcome['skill_digest'] == snapshot.digest
    if scenario == 'budget_after_submit':
        assert outcome['verification'] == str(Result.UNEXPECTED_PAGE)
        assert outcome['error'] == 'MODEL_BUDGET_EXHAUSTED'
    if scenario in {'normal', 'headed_chromium'}:
        assert outcome['error'] is None
        assert outcome['reason_code'] == 'INDEPENDENT_LOGIN_EVIDENCE_NOT_CONFIGURED'
        observation.assert_not_awaited()

    expected_failures = {
        'budget_before_submit': ('MODEL_BUDGET_EXHAUSTED', False),
        'budget_before_submit_challenge': ('AUTHENTICATION_OR_SECURITY_STOP', True),
        'wrong_tenant': ('OPERATOR_TENANT_ROUTE_NOT_ALLOWED', True),
        'wrong_origin': ('SUPERVISED_LOGIN_ORIGIN_UNEXPECTED', True),
        'still_at_sign_in': ('SUPERVISED_LOGIN_STILL_AT_SIGN_IN', True),
        'guard_lost': ('CURRENT_PROTECTED_LOGIN_DOCUMENT_UNAVAILABLE', True),
        'unobservable_tab': ('OPERATOR_CONFIRMED_TAB_UNAVAILABLE', True),
        'challenge': ('AUTHENTICATION_OR_SECURITY_STOP', True),
        'rejected': ('AUTHENTICATION_OR_SECURITY_STOP', True),
        'expired': ('AUTHENTICATION_OR_SECURITY_STOP', True),
        'latched_challenge': ('POST_LOGIN_SECURITY_NEGATIVE', True),
        'uncertain_submit': ('LOGIN_DOER_SINGLE_SUBMISSION_NOT_ESTABLISHED', True),
        'double_submit': ('LOGIN_DOER_SINGLE_SUBMISSION_NOT_ESTABLISHED', True),
        'invalid_scan': ('SECURITY_OBSERVATION_INVALID', True),
        'unsafe_context': ('SUPERVISED_LOGIN_SESSION_NOT_STABLE', True),
        'changed_after_confirmation': ('OPERATOR_CONFIRMED_TAB_OR_SESSION_CHANGED', True),
    }
    if scenario in expected_failures:
        assert (result['failure']['code'], result['failure']['unsafe']) == expected_failures[scenario]
    if scenario in {'challenge', 'latched_challenge', 'rejected', 'expired'}:
        assert result['failure']['failed_predicates'] == [scenario.removeprefix('latched_')]
    if scenario == 'budget_before_submit_challenge':
        assert result['failure']['failed_predicates'] == ['challenge']
    if local_server:
        assert local_server.posts == 0
        assert not instances[0].profile.exists()
