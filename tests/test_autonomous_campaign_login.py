from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from uuid import uuid4
import pytest
from modules.login.autonomous import CampaignLaunchGrant, LANDMARK_PREDICATES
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
    path = '/bajajfinservmarket/admin/index.php/campaign/unified'
    html = f'''<html><body><div>Campaign workspace</div><div><a href="{path}">Campaigns</a></div>
       <div><table><thead><tr><th scope="col">Campaign name</th></tr></thead>
       <tbody><tr><td>Private fixture row</td></tr></tbody></table></div></body></html>'''
    monkeypatch.setattr(local,'fixture_html',lambda mode:html)
    trace=Trace()
    with local.fixture_server() as (_,origin):
        browser=StagehandClient(Config(executable,headless=False,login_url='about:blank',
            expected_host='127.0.0.1',timeout_seconds=120,max_actions=200),OriginPolicy({origin}),trace,fixture=True)
        try:
            await browser.start()
            await browser.page.goto(origin+'/regular')
            await local.settled(browser,browser.guard.primary_session)
            from modules.login.autonomous import observe_autonomous_landmarks
            semantic = await observe_autonomous_landmarks(browser, NS(session=browser.guard.primary_session), path)
            assert all(semantic[key] is True for key in LANDMARK_PREDICATES)
            assert semantic['campaigns_link_ax'] and semantic['campaign_name_column_ax']
            assert 'Private fixture row' not in json.dumps(semantic)
            await browser.page.evaluate("document.querySelector('tbody td').innerText='Loading campaigns';true")
            denied = await browser.page.evaluate(LANDMARK_DOM.replace('SETTINGS', json.dumps({'path': path})))
            assert denied['campaign_name_column'] is True and denied['populated_campaign_list'] is False
            await browser.page.evaluate("document.querySelector('a').href='/other/admin/index.php/campaign/unified';true")
            denied = await browser.page.evaluate(LANDMARK_DOM.replace('SETTINGS', json.dumps({'path': path})))
            assert denied['campaigns_link'] is False
        finally:
            await browser.close()
    assert trace.cleanup_result=='CLOSED_AND_PROFILE_REMOVED'

@pytest.mark.asyncio
@pytest.mark.parametrize('failure', [None, *LANDMARK_PREDICATES, 'wrong_tenant_route', 'document_changed', 'challenge'])
async def test_complete_authentication_capability_is_fail_closed(monkeypatch,failure):
    from unittest.mock import AsyncMock, MagicMock
    from modules.login.autonomous import verify_autonomous_login
    from browser import discovery as discovery_module
    import modules.whatsapp.browser_baseline
    grant=CampaignLaunchGrant.from_args(args(),channel='sms',digest='a'*64,attempt_id=uuid4())
    facts = {key: key != failure for key in LANDMARK_PREDICATES[:-1]}
    async def evaluate(script):return dict(facts)
    async def send(method,params,session):
        if method=='Accessibility.getFullAXTree':
            return {'nodes': [{'ignored': failure == 'dashboard_ax', 'role': {'value': 'link'},
                               'name': {'value': 'Campaigns'}}]}
        raise AssertionError(method)
    url='https://tprappin2r.netcoresmartech.com/bajajfinservmarket/admin/index.php/campaign/unified'
    if failure=='wrong_tenant_route':url=url.replace('bajajfinservmarket','other')
    browser=NS(page=NS(url=AsyncMock(return_value=url),evaluate=evaluate),policy=NS(permits=lambda url:True),
        guard=NS(send=send), config=NS(expected_host='tprappin2r.netcoresmartech.com',
            login_ready_seconds=.04, login_poll_seconds=.005, login_stable_seconds=.005),
        trace=NS(agent_event=MagicMock()))
    binding=NS(session='owned',require_current=AsyncMock())
    context={'primary_document_coherent':True,'sdk_page_active':True,'document_generation':1}
    contexts=[context,{**context,'document_generation':2}] if failure=='document_changed' else None
    monkeypatch.setattr(discovery_module,
        'login_page_context',AsyncMock(side_effect=contexts,return_value=context))
    rejected = V2Stop('HUMAN_ACTION_REQUIRED', owner='authentication') if failure == 'challenge' else None
    security = AsyncMock(side_effect=rejected)
    monkeypatch.setattr(modules.whatsapp.browser_baseline, 'reject_security_negatives', security)
    if failure:
        with pytest.raises(V2Stop) as error:
            await verify_autonomous_login(browser, binding, grant)
        if failure in LANDMARK_PREDICATES:
            assert error.value.diagnostic['failed_predicates'] == [failure]
            assert error.value.diagnostic['readiness_timeout'] is True
        if failure == 'challenge':
            assert browser.trace.agent_event.call_count == 0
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


@pytest.mark.asyncio
@pytest.mark.parametrize('rendered', [True, False])
async def test_login_only_records_sanitized_settling_diagnostic(monkeypatch, tmp_path, rendered):
    import json
    from unittest.mock import AsyncMock, Mock
    from browser import discovery
    from browser.diagnostics import ScreenshotDiagnostics
    from modules.login import autonomous
    from modules.whatsapp import browser_baseline

    path = '/bajajfinservmarket/admin/index.php/campaign/unified'
    url = 'https://tprappin2r.netcoresmartech.com' + path + '?private-fixture-query'
    grant = CampaignLaunchGrant.login_only(args())
    browser = NS(page=NS(url=AsyncMock(return_value=url)), policy=NS(permits=lambda _: True),
                 config=NS(expected_host='tprappin2r.netcoresmartech.com', login_poll_seconds=.005,
                           login_stable_seconds=.01, login_ready_seconds=.15), trace=NS(agent_event=Mock()))
    binding = NS(require_current=AsyncMock())
    context = {'primary_document_coherent': True, 'sdk_page_active': True, 'document_generation': 1}
    monkeypatch.setattr(discovery, 'login_page_context', AsyncMock(return_value=context))
    monkeypatch.setattr(browser_baseline, 'reject_security_negatives', AsyncMock())
    incomplete = dict.fromkeys(autonomous.LANDMARK_PREDICATES, False)
    ready = dict.fromkeys(autonomous.LANDMARK_PREDICATES, True)
    samples = 0

    async def observe(*_):
        nonlocal samples
        samples += 1
        facts = ready if rendered and samples > 1 else incomplete
        return facts

    async def compare(*_, enabled, require_current):
        assert enabled
        await require_current()
        await require_current()
        return {'screenshot_status': 'SKIPPED_PRIVACY_SCOPE_UNAVAILABLE', 'raw': 'private fixture text'}

    monkeypatch.setattr(autonomous, 'observe_autonomous_landmarks', observe)
    monkeypatch.setattr(ScreenshotDiagnostics, 'compare', compare)
    if rendered:
        proof = await autonomous.verify_autonomous_login(browser, binding, grant, diagnostic_dir=tmp_path)
        assert proof['authentication_verified'] is True
    else:
        with pytest.raises(V2Stop, match='AUTONOMOUS_AUTHENTICATION_LANDMARKS_INSUFFICIENT'):
            await autonomous.verify_autonomous_login(browser, binding, grant, diagnostic_dir=tmp_path)
        assert grant._browser is None
    assert samples >= 3
    raw = (tmp_path / 'login-dashboard-diagnostic.json').read_text(encoding='utf-8')
    report = json.loads(raw)
    assert report['route']['path'] == path
    assert report['landmarks_stable'] is rendered
    assert report['screenshot'] == {'screenshot_status': 'SKIPPED_PRIVACY_SCOPE_UNAVAILABLE'}
    assert 'private' not in raw
