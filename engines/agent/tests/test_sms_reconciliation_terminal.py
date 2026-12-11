import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from modules.sms.preflight import Preflight, sms_terminal_progress
from modules.whatsapp.campaign_list_diagnostic import CampaignListDiagnostic
from modules.whatsapp.contract import V2Stop


async def test_operator_reconciliation_binds_confirmed_tab_for_readback(monkeypatch):
    import runpy
    from pathlib import Path

    script = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts/sms-reconcile-25nov.py'))
    callback = script['read_only_callback']
    browser = SimpleNamespace()
    binding = SimpleNamespace(require_current=AsyncMock())

    async def observe(owned_browser, owned_binding, *_):
        assert owned_browser.setup_binding is owned_binding is binding
        raise V2Stop('FIXTURE_BASELINE_STOP', owner='browser')

    monkeypatch.setitem(callback.__globals__, 'observe_list', observe)
    monkeypatch.setitem(callback.__globals__, 'inspection_hold', AsyncMock())
    reconcile = callback(SimpleNamespace(create_url='https://netcore.example/tenant/campaign/sms',
                                         tenant='tenant', campaign_name='fixture'))
    assert (await reconcile(browser, binding, None))['status'] == 'FIXTURE_BASELINE_STOP'


async def test_unresolved_name_stops_before_payload_prompt(monkeypatch):
    run = Preflight(60, payload=SimpleNamespace(campaign_name='24nov_testing', tenant='bajajfinservmarket'))
    protect = AsyncMock()
    console = Mock()
    monkeypatch.setattr(run, 'console', console)
    with pytest.raises(V2Stop, match='SMS_EXACT_NAME_CHECK_BLOCKED'):
        await run.approve_payload(SimpleNamespace(protect=protect), {
            'name_check': {'status': 'CAMPAIGN_LIST_READINESS_FAILED'},
        })
    protect.assert_not_awaited()
    console.assert_not_called()


def test_observed_document_get_binds_exact_query_and_primary_frame():
    host = 'tprappin2r.netcoresmartech.com'
    target = f'https://{host}/bajajfinservmarket/admin/index.php/campaign/unified?_smt_c=1'
    diagnostic = CampaignListDiagnostic(host, record_request_methods=True)
    diagnostic.primary_frame_id = 'owned'
    def request(url, method, frame):
        diagnostic.observe({'method': 'Network.requestWillBeSent', 'params': {
            'type': 'Document', 'frameId': frame, 'request': {'url': url, 'method': method}}})
    request(target, 'GET', 'owned')
    request(target.replace('=1', '=2'), 'GET', 'child')
    assert diagnostic.last_primary_document_get_url == target
    request(target, 'POST', 'owned')
    assert diagnostic.last_primary_document_get_url is None

    assert [row['method'] for row in diagnostic.requests] == ['GET', 'GET', 'POST']


def test_terminal_progress_omits_private_content():
    event = {'kind': 'sms_task_readback', 'stage': 'setup', 'field': 'tag',
             'status': 'VERIFIED', 'value': 'PRIVATE CUSTOMER DATA'}
    assert sms_terminal_progress(event) == '[OBSERVER] Setup tag verified.'
    assert sms_terminal_progress({'kind': 'browser_diagnostic', 'result': 'PRIVATE'}) is None


@pytest.mark.parametrize(('proven_get', 'fresh_commit', 'filter_applies', 'expected'), [
    (True, True, True, 'CAMPAIGN_NAME_UNUSED'),
    (True, True, False, 'CAMPAIGN_SEARCH_RESULTS_NOT_VERIFIED'),
    (False, True, True, 'CAMPAIGNS_RELOAD_OWNED_GET_DOCUMENT_UNVERIFIED'),
    (True, False, True, 'CAMPAIGNS_RELOAD_DOCUMENT_COMMIT_UNVERIFIED'),
])
async def test_overlay_recovery_is_bounded_and_preserves_query(
        monkeypatch, proven_get, fresh_commit, filter_applies, expected):
    from modules.whatsapp import reconciliation

    host = 'tprappin2r.netcoresmartech.com'
    url = f'https://{host}/bajajfinservmarket/admin/index.php/campaign/unified?_smt_c=1'
    diagnostic = CampaignListDiagnostic(host)
    diagnostic.last_primary_document_get_url = url if proven_get else url.replace('=1', '=2')
    owner = SimpleNamespace(document_generation=1)
    field = SimpleNamespace(count=AsyncMock(return_value=1), is_visible=AsyncMock(return_value=True),
                            fill=AsyncMock(), input_value=AsyncMock(return_value='24nov_testing'))
    state = dict(busy=False, table_count=0, visible_rows=0, no_results=False, explicitly_empty_campaigns=False,
                 search_count=0, search=None, search_trigger=None, search_trigger_count=0, search_value=None,
                 campaigns_link_count=0, engage_count=0, overlay_blocks_campaigns=True,
                 shape={'ready_state': 'complete', 'campaigns_heading': False, 'table_headers': []},
                 matches=[], further_pages=False)

    async def navigate(target):
        assert target == url
        if fresh_commit:
            owner.document_generation += 1
            state.update(overlay_blocks_campaigns=False, table_count=1, visible_rows=10,
                         search_count=1, search='input')

    async def fill(value, **kwargs):
        state['search_value'] = value
        if filter_applies:
            state.update(visible_rows=0, no_results=True)

    field.fill.side_effect = fill
    page = SimpleNamespace(url=AsyncMock(return_value=url), evaluate=AsyncMock(side_effect=lambda _: dict(state)),
                           locator=lambda _: field)
    browser = SimpleNamespace(page=page, policy=SimpleNamespace(permits=lambda value: value==url),
        budget=lambda:None, trace=SimpleNamespace(agent_event=Mock()), navigate=AsyncMock(side_effect=navigate),
        guard=SimpleNamespace(session_states={'session':owner}, primary_observable=lambda:True,
            send=AsyncMock(return_value={'frameTree':{'frame':{'url':url}}})))
    binding = SimpleNamespace(session='session', require_current=AsyncMock())
    monkeypatch.setattr(reconciliation, 'reject_security_negatives', AsyncMock())
    monkeypatch.setattr(reconciliation.asyncio, 'sleep', AsyncMock())
    result = await reconciliation.reconcile_campaign(browser,binding,SimpleNamespace(campaign_name='24nov_testing'),
        'test', None, check_unused=True, diagnostic=diagnostic, recover_overlay=True, announce=False)
    assert result['status']==expected
    assert browser.navigate.await_count == int(proven_get)
    assert field.fill.await_count == int(proven_get and fresh_commit)


@pytest.mark.skipif(os.getenv('RUN_SMS_RECONCILIATION_CHROMIUM') != '1', reason='Explicit headed loopback Chromium check')
async def test_observed_search_label_and_blocking_overlay_in_headed_chromium():
    from app.config import Config, OriginPolicy
    from app.trace import Trace
    from browser.stagehand_client import StagehandClient
    from modules.whatsapp.reconciliation import CAMPAIGN_LIST, campaign_list_ready
    from test_whatsapp_navigation_repair import navigation_server

    with navigation_server('valid') as server:
        trace = Trace()
        browser = StagehandClient(Config(os.environ['CHROMIUM_EXECUTABLE_PATH'], headless=False,
            login_url='about:blank', expected_host='127.0.0.1'), OriginPolicy({server.origin}), trace, fixture=True)
        try:
            await browser.start()
            await browser.navigate(server.dashboard)
            await browser.page.evaluate("""(() => {
                document.body.innerHTML = '<main aria-hidden="true">' +
                  '<input type="text" role="combobox" placeholder="Search by Name or ID">' +
                  '<input type="text" placeholder="Other"><table><thead><tr><th>Campaign Name</th></tr></thead>' +
                  '<tbody><tr><td>Existing</td></tr></tbody></table></main>' +
                  '<div class="cdk-overlay-backdrop">Overlay</div>';
            })()""")
            query = CAMPAIGN_LIST.replace('SETTINGS', '{"name":"24nov_testing","campaignsPath":"/unused"}')
            blocked = await browser.page.evaluate(query)
            assert blocked['overlay_blocks_campaigns'] and not campaign_list_ready(blocked)
            await browser.page.evaluate("(() => {document.querySelector('main').removeAttribute('aria-hidden'); document.querySelector('.cdk-overlay-backdrop').remove();})()")
            ready = await browser.page.evaluate(query)
            assert not ready['overlay_blocks_campaigns'] and campaign_list_ready(ready)
            assert ready['search_count'] == 1 and ready['shape']['search_basis'] == 'EXPLICIT_LABEL'
        finally:
            await browser.close()
        assert trace.cleanup_result == 'CLOSED_AND_PROFILE_REMOVED'

async def test_explicit_duplicate_readback_stops_without_new_attempt(monkeypatch):
    from modules.sms import workflow

    proof = {'stage': 'audience', 'stage_visible': False, 'duplicate_campaign_name': True}
    monkeypatch.setattr(workflow, 'read_stage', AsyncMock(return_value=proof))
    executor = SimpleNamespace(last_readbacks={})
    with pytest.raises(V2Stop, match='SMS_DUPLICATE_CAMPAIGN_NAME') as stop:
        await workflow.record_campaign_readback(executor, settle=True)
    assert stop.value.unsafe and stop.value.owner == 'authorization'
    assert executor.last_readbacks['audience'] == proof


@pytest.mark.skipif(os.getenv('RUN_SMS_RECONCILIATION_CHROMIUM') != '1', reason='Explicit headed loopback Chromium check')
async def test_duplicate_name_alert_is_sanitized_and_independent_of_stage_visibility():
    from app.config import Config, OriginPolicy
    from app.trace import Trace
    from browser.stagehand_client import StagehandClient
    from modules.sms.executor import SURFACE
    from test_whatsapp_navigation_repair import navigation_server

    with navigation_server('valid') as server:
        trace = Trace()
        browser = StagehandClient(Config(os.environ['CHROMIUM_EXECUTABLE_PATH'], headless=False,
            login_url='about:blank', expected_host='127.0.0.1'), OriginPolicy({server.origin}), trace, fixture=True)
        try:
            await browser.start()
            await browser.navigate(server.dashboard)
            await browser.page.evaluate('(() => {document.body.innerHTML = \'<main><h3>Setup</h3><div role="alert">A campaign with this name already exists</div></main>\';})()')
            query = SURFACE.replace('CONFIG', '{"stage":"audience"}')
            proof = await browser.page.evaluate(query)
            assert proof['duplicate_campaign_name'] and not proof['stage_visible']
            assert 'already exists' not in str(proof)
            await browser.page.evaluate("(() => {document.querySelector('[role=alert]').textContent = 'Tag already exists';})()")
            assert not (await browser.page.evaluate(query))['duplicate_campaign_name']
        finally:
            await browser.close()
        assert trace.cleanup_result == 'CLOSED_AND_PROFILE_REMOVED'
