from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from uuid import uuid4
import pytest
from modules.login.autonomous import CampaignLaunchGrant
from modules.whatsapp.contract import V2Stop


def args(**changes):
    values = dict(autonomous_campaign=True, authorized_live=True, authorized_inference=True,
        accept_test_drafts=True, launch_tenant='bajajfinservmarket',
        launch_expires_at=(datetime.now(timezone.utc)+timedelta(minutes=15)).isoformat(),
        approve_payload_sha256='a'*64)
    values.update(changes)
    return NS(**values)


def test_exact_launch_grant_rejects_missing_or_expired_authority():
    for changes in ({'authorized_live':False}, {'authorized_inference':False},
                    {'accept_test_drafts':False}, {'launch_tenant':'other'},
                    {'launch_expires_at':'2000-01-01T00:00:00+00:00'},
                    {'approve_payload_sha256':'b'*64}):
        with pytest.raises(V2Stop):
            CampaignLaunchGrant.from_args(args(**changes), channel='sms', digest='a'*64, attempt_id=uuid4())


def test_exact_launch_grant_rejects_missing_uuid_and_channel():
    for channel, attempt in [('sms',None), ('whatsapp',uuid4())]:
        with pytest.raises(V2Stop):
            CampaignLaunchGrant.from_args(args(), channel=channel, digest='a'*64, attempt_id=attempt)


@pytest.mark.asyncio
async def test_grant_is_bound_to_own_browser_and_attempt():
    from unittest.mock import AsyncMock
    attempt = uuid4()
    grant = CampaignLaunchGrant.from_args(args(), channel='sms', digest='a'*64, attempt_id=attempt)
    binding = NS(require_current=AsyncMock())
    browser = NS()
    with pytest.raises(V2Stop):
        await grant.require(browser, binding, 'a'*64, attempt)
    await grant.bind(browser,binding)
    await grant.require(browser,binding,'a'*64,attempt)
    for b, digest, ident in [(NS(),'a'*64,attempt),(browser,'b'*64,attempt),(browser,'a'*64,uuid4())]:
        with pytest.raises(V2Stop):
            await grant.require(b,binding,digest,ident)

@pytest.mark.parametrize('missing', ['tenant_dom','application_shell','native_actionable_control','tenant_navigation','tenant_ax','shell_ax','navigation_ax'])
def test_authentication_landmarks_are_conjunctive(missing):
    from modules.login.autonomous import require_landmarks
    facts = dict.fromkeys(['tenant_dom','application_shell','native_actionable_control','tenant_navigation','tenant_ax','shell_ax','navigation_ax'], True)
    facts[missing] = False
    with pytest.raises(V2Stop) as error:
        require_landmarks(facts)
    assert error.value.diagnostic['failed_predicates'] == [missing]

@pytest.mark.asyncio
async def test_landmarks_in_actual_local_chromium(monkeypatch):
    import json
    from app.config import Config, OriginPolicy
    from app.trace import Trace
    from browser.stagehand_client import StagehandClient
    from browser.protected_tabs import bind_confirmed_primary_tab
    from modules.login.autonomous import LANDMARK_DOM
    from evals import local_browser_baseline as local
    from pathlib import Path
    executable=Config.load().executable
    if not Path(executable).is_file():
        pytest.skip('Actual local Chromium unavailable')
    html='''<html><body><header><span>bajajfinservmarket</span></header>
       <main><h1>Local application workspace</h1><button>Local action</button>
       <nav><a href="/bajajfinservmarket/admin/campaigns">Local destination</a></nav></main></body></html>'''
    monkeypatch.setattr(local,'fixture_html',lambda mode:html)
    trace=Trace()
    with local.fixture_server() as (_,origin):
        browser=StagehandClient(Config(executable,headless=False,login_url='about:blank',
            expected_host='127.0.0.1',timeout_seconds=120,max_actions=200),OriginPolicy({origin}),trace,fixture=True)
        try:
            await browser.start()
            await browser.page.goto(origin+'/regular')
            await local.settled(browser,browser.guard.primary_session)
            facts=await browser.page.evaluate(LANDMARK_DOM.replace('SETTINGS',json.dumps({'tenant':'bajajfinservmarket'})))
            assert all(facts[key] is True for key in ['tenant_dom','application_shell','native_actionable_control','tenant_navigation','scope_bounded'])
            from modules.login.autonomous import observe_autonomous_landmarks, require_landmarks
            semantic=await observe_autonomous_landmarks(browser,NS(session=browser.guard.primary_session),'bajajfinservmarket')
            require_landmarks(semantic)
            ax=await browser.guard.send('Accessibility.getFullAXTree',{},browser.guard.primary_session)
            visible=[n for n in ax['nodes'] if n.get('ignored') is False]
            assert any(n.get('name',{}).get('value')=='bajajfinservmarket' for n in visible)
            assert any(n.get('role',{}).get('value')=='main' for n in visible)
            await browser.page.evaluate("document.querySelector('header').remove();true")
            denied=await browser.page.evaluate(LANDMARK_DOM.replace('SETTINGS',json.dumps({'tenant':'bajajfinservmarket'})))
            assert denied['tenant_dom'] is False
        finally:
            await browser.close()
    assert trace.cleanup_result=='CLOSED_AND_PROFILE_REMOVED'

@pytest.mark.asyncio
@pytest.mark.parametrize('failure',[None,'tenant_dom','tenant_ax','shell_backend','link_backend','wrong_tenant_route','document_changed'])
async def test_complete_authentication_capability_is_fail_closed(monkeypatch,failure):
    from unittest.mock import AsyncMock, MagicMock
    from modules.login.autonomous import verify_autonomous_login
    from browser import discovery as discovery_module
    import modules.whatsapp.browser_baseline
    grant=CampaignLaunchGrant.from_args(args(),channel='sms',digest='a'*64,attempt_id=uuid4())
    facts=dict(tenant_dom=failure!='tenant_dom',application_shell=True,native_actionable_control=True,
        tenant_navigation=True,scope_bounded=True,shell_selector='main',link_selectors=['nav a'],link_names=['Local destination'])
    async def evaluate(script):return dict(facts)
    async def send(method,params,session):
        if method=='Runtime.evaluate':return {'result':{'objectId': 'main' if 'main' in params['expression'] else 'link'}}
        if method=='DOM.describeNode':return {'node':{'backendNodeId':1 if params['objectId']=='main' else 2}}
        if method=='Runtime.releaseObject':return {}
        if method=='Accessibility.getFullAXTree':
            return {'nodes':[
                {'ignored':False,'role':{'value':'main'},'backendDOMNodeId':9 if failure=='shell_backend' else 1},
                {'ignored':False,'role':{'value':'link'},'name':{'value':'Local destination'},'backendDOMNodeId':9 if failure=='link_backend' else 2},
                {'ignored':False,'role':{'value':'StaticText'},'name':{'value':'other' if failure=='tenant_ax' else 'bajajfinservmarket'}}]}
        raise AssertionError(method)
    url='https://tprappin2r.netcoresmartech.com/bajajfinservmarket/admin/index.php/campaign/unified'
    if failure=='wrong_tenant_route':url=url.replace('bajajfinservmarket','other')
    browser=NS(page=NS(url=AsyncMock(return_value=url),evaluate=evaluate),policy=NS(permits=lambda url:True),
        guard=NS(send=send),config=NS(login_stable_seconds=0),trace=NS(agent_event=MagicMock()))
    binding=NS(session='owned',require_current=AsyncMock())
    context={'primary_document_coherent':True,'sdk_page_active':True,'document_generation':1}
    contexts=[context,{**context,'document_generation':2}] if failure=='document_changed' else None
    monkeypatch.setattr(discovery_module,
        'login_page_context',AsyncMock(side_effect=contexts,return_value=context))
    monkeypatch.setattr(modules.whatsapp.browser_baseline,'reject_security_negatives',AsyncMock())
    if failure:
        with pytest.raises(V2Stop):await verify_autonomous_login(browser,binding,grant)
        assert grant._browser is None
    else:
        proof=await verify_autonomous_login(browser,binding,grant)
        assert proof['authentication_verified'] is True
        await grant.require(browser,binding,'a'*64,grant.attempt_id)

@pytest.mark.asyncio
async def test_expired_launch_blocks_login_submission_before_broker():
    from unittest.mock import AsyncMock
    from modules.whatsapp.login_handoff import HandoffLoginTools
    grant=CampaignLaunchGrant.from_args(args(),channel='sms',digest='a'*64,attempt_id=uuid4())
    broker=NS(submit=AsyncMock())
    browser=NS(config=NS(login_url='https://login.netcoresmartech.com/'), launch_grant=grant)
    tools=HandoffLoginTools(browser,broker)
    grant.expires_at=datetime.now(timezone.utc)-timedelta(seconds=1)
    with pytest.raises(V2Stop,match='AUTONOMOUS_LAUNCH_GRANT_EXPIRED'):
        await tools.submit('a','u','p','s')
    broker.submit.assert_not_awaited()
