"""Stage navigation recognized from the owned document's URL, apart from page values (live 4 December runs).

Retained traces: SMS 9ccdebfc/a3d65904 progressed #setup -> #audience -> #content -> #schedule on one create path
and Save and Preview moved to campaign/email_campaign/preview with a changed query; WhatsApp d7961fc8 reached
campaign/whatsapp_campaign/preview and RCS 0e50131c campaign/campaign/preview, both after their stage fragments.
The Observer's existing protected URL check (tenant, policy, coherent frame/loader, channel stage route) decides
arrival; these tests cover how that arrival is recorded and kept apart from readiness, identity, field
verification and persistence. Doubles unless marked local Chromium (opt-in RUN_RCS_TTL_FIXTURE=1); none of this
is live Netcore evidence.
"""

import asyncio
import json
from types import SimpleNamespace

import pytest

from learning.evidence_ledger import preview_outcome
from modules.rcs import contract as rcs_contract
from modules.rcs import tools as rcs_tools
from modules.rcs.channel_profile import RCS
from modules.rcs.observer import Observer
from modules.rcs.tools import CampaignTools, ObserverMCP
from modules.whatsapp import campaign_contract as wa_contract
from modules.whatsapp.campaign_channel import WHATSAPP
from modules.whatsapp.contract import V2Stop
from modules.whatsapp.destination import destination_route
from test_rcs_ttl import local_browser  # noqa: F401  (opt-in actual local Chromium fixture)
from test_whatsapp_campaign_channel import PAYLOAD, Trace

BASE = 'https://tprappin2r.netcoresmartech.com/bajajfinservmarket/admin/index.php/campaign'
RCS_CREATE = rcs_contract.ROUTE.split('#')[0]
WA_CREATE = wa_contract.ROUTE


# ----- observed URL shapes per channel ------------------------------------------------------------------------

def test_channel_routes_follow_the_observed_progressions():
    for stage in ('audience', 'content', 'schedule'):
        assert rcs_contract.campaign_route(f'{RCS_CREATE}#{stage}', stage)
        assert wa_contract.campaign_route(f'{WA_CREATE}#{stage}', stage)
        assert not rcs_contract.campaign_route(f'{RCS_CREATE}#{stage}', 'preview')
    # Preview paths observed live (query keys channel,id), each admitted only for its own channel shape.
    assert rcs_contract.campaign_route(BASE + '/campaign/preview?channel=rcs&id=9', 'preview')
    assert wa_contract.campaign_route(BASE + '/whatsapp_campaign/preview?id=9', 'preview')
    assert wa_contract.campaign_route(BASE + '/email_campaign/preview?channel=whatsapp&id=9', 'preview')
    assert not rcs_contract.campaign_route(BASE + '/whatsapp_campaign/preview?id=9', 'preview')
    assert not rcs_contract.campaign_route(BASE.replace('bajajfinservmarket', 'other') + '/campaign/preview?id=9',
                                           'preview')


def test_destination_route_describes_without_values():
    fact = destination_route(BASE + '/email_campaign/preview?channel=sms&id=53974', 'preview', reached=True,
                             source=WA_CREATE + '#schedule')
    assert fact == {'stage': 'preview', 'route_reached': True, 'fragment': None, 'source_fragment': 'schedule',
                    'preview_path': True, 'query_keys': ['channel', 'id']}
    assert '53974' not in json.dumps(fact)
    step = destination_route(WA_CREATE + '#audience', 'audience', reached=True, source=WA_CREATE + '#setup')
    assert step['fragment'] == 'audience' and step['source_fragment'] == 'setup' and not step['preview_path']
    assert destination_route(None, 'preview', reached=True)['route_reached'] is False


# ----- Observer inspect: arrival from the protected URL, never from extracted values --------------------------

def mcp(url, stage, *, source=None, visible=False, preview=None, channel=WHATSAPP):
    observer = Observer.__new__(Observer)
    observer.__dict__.update(channel=channel, payload=PAYLOAD, original_ttl=None, stage=stage, last={})
    facts = {'visible_stage': visible, 'preview': preview or {}, 'preview_ready': True, 'fields': {},
             'summary': {}, 'message_populated': False, 'validation_count': 0, 'summary_status': {},
             'ga_diagnostics': {}, 'popup': {'count': 0}}

    async def sample(allow_source=None):
        return facts, ('t', 's', 1, 1, 'f', 'l', url)

    observer.sample = sample
    executor = SimpleNamespace(channel=channel, observer=observer, browser=None, transition_source=source)
    return ObserverMCP(executor)


@pytest.mark.asyncio
async def test_preview_route_is_reached_even_when_no_value_is_extracted():
    source = WA_CREATE + '#schedule'
    result = await mcp(BASE + '/whatsapp_campaign/preview?id=9', 'preview', source=source).inspect()
    assert result['route']['route_reached'] is True and result['visible'] is False
    assert result['page_ready'] is True and result['campaign_identity_verified'] is False
    assert result['preview_verified'] is False  # arrival is never verification
    # Still at the dispatch source: not reached.
    pending = await mcp(source, 'preview', source=source).inspect()
    assert pending['pending_transition'] and pending['route']['route_reached'] is False
    # Identity needs the identified page and the exact approved name.
    named = await mcp(BASE + '/whatsapp_campaign/preview?id=9', 'preview', source=source, visible=True,
                      preview={'campaign_name': True}).inspect()
    assert named['campaign_identity_verified'] is True and named['preview_verified'] is True


@pytest.mark.asyncio
async def test_stage_route_is_recorded_on_next_step_destinations():
    result = await mcp(WA_CREATE + '#audience', 'audience', source=WA_CREATE + '#setup').inspect()
    assert result['route'] == {'stage': 'audience', 'route_reached': True, 'fragment': 'audience',
                               'source_fragment': 'setup', 'preview_path': False, 'query_keys': []}


# ----- the post-dispatch outcome ---------------------------------------------------------------------------------

def tools_for(channel, reads, *, payload=PAYLOAD):
    tools = CampaignTools.__new__(CampaignTools)
    async def no_open_picker(picker=None):   # advance() first closes a picker left open; none is here
        return {'fields': {}}, None
    observer = SimpleNamespace(stage='schedule', last={}, payload=payload, owned_tab_current=lambda: True,
                               sample=no_open_picker)
    trace = Trace()
    tools.__dict__.update(channel=channel, browser=SimpleNamespace(trace=trace, page=None), payload=payload,
                          values=channel.approved_values(payload), observer=observer, stop=None, pending=False,
                          events=[], operation_source='model', current_tool=None, capabilities=None,
                          control_revision=0, transition_source=None, picker_observations={},
                          last_tool_failure=None, transition_obstruction=None, stage='schedule',
                          verified_stages={}, stage_progress=None, preview_verified=False, preview_reached=None,
                          transition_dispatch_source='model', applied_strategy=[])
    queue = list(reads)

    async def read():
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item

    async def protect():
        return ('doc',)

    async def dispatch(original, allow_popup):
        tools.pending = True
        return 'dispatched', ('t', 's', 1, 1, 'f', 'l', WA_CREATE + '#schedule')

    async def noop(*args, **kwargs):
        return None

    tools.read, tools.protect, tools.dispatch_transition, tools.guard_writes = read, protect, dispatch, noop
    tools.record_strategy_application = lambda *args, **kwargs: None
    return tools


SOURCE = {'stage': 'schedule', 'visible': True, 'summary_status': {}, 'message_populated': True,
          'fields': {name: True for name in WHATSAPP.stage_fields['schedule']}}
PREVIEW_ROUTE = {'stage': 'preview', 'route_reached': True, 'fragment': None, 'source_fragment': 'schedule',
                 'preview_path': True, 'query_keys': ['channel', 'id']}


@pytest.fixture(autouse=True)
def fast_sleep(monkeypatch, request):
    if 'local_browser' in request.fixturenames:
        return  # actual Chromium needs real waits (asyncio.sleep is the global function)
    real = asyncio.sleep

    async def sleep(delay, *args, **kwargs):
        await real(0)
    monkeypatch.setattr(rcs_tools.asyncio, 'sleep', sleep)


@pytest.mark.asyncio
async def test_route_reached_preview_without_identity_is_not_an_uncertain_dispatch():
    unidentified = {'stage': 'preview', 'visible': False, 'fields': {'campaign_name': False}, 'page_ready': True,
                    'campaign_identity_verified': False, 'unverified_fields': ['campaign_name'],
                    'preview_verified': False, 'route': PREVIEW_ROUTE}
    tools = tools_for(WHATSAPP, [SOURCE, unidentified])
    with pytest.raises(V2Stop) as stop:
        await tools.advance()
    assert stop.value.code == 'WHATSAPP_PREVIEW_IDENTITY_UNVERIFIED' and stop.value.unsafe and stop.value.terminal
    assert tools.pending is False  # the Save and Preview outcome is known; it is never replayed
    assert tools.preview_reached['route_reached'] is True and tools.preview_reached['page_ready'] is True
    assert tools.preview_reached['campaign_identity_verified'] is False
    assert tools.preview_reached['fields_verified'] is False and tools.stage_progress == 'PREVIEW_ROUTE_REACHED'
    actions = [event['action'] for event in tools.events]
    assert actions.count('destination_route_reached') == 1
    arrival = next(event for event in tools.events if event['action'] == 'destination_route_reached')
    assert arrival['dispatch_status'] == 'DESTINATION_ROUTE_REACHED' and arrival['query_keys'] == ['channel', 'id']
    assert next(event for event in tools.events if event['action'] == 'preview_reached')[
        'dispatch_status'] == 'DESTINATION_ROUTE_REACHED'


@pytest.mark.asyncio
async def test_identified_preview_keeps_each_predicate_and_stays_retry_safe():
    identified = {'stage': 'preview', 'visible': True, 'fields': {'campaign_name': True, 'waba': False},
                  'page_ready': True, 'campaign_identity_verified': True, 'unverified_fields': ['waba'],
                  'preview_verified': False, 'route': PREVIEW_ROUTE, 'display': {'waba': 'UNREADABLE'}}
    tools = tools_for(WHATSAPP, [SOURCE, identified])
    with pytest.raises(V2Stop) as stop:
        await tools.advance()
    assert stop.value.code == 'WHATSAPP_PREVIEW_FIELDS_UNVERIFIED' and not stop.value.unsafe
    assert tools.preview_reached == {'route_reached': True, 'page_ready': True, 'campaign_identity_verified': True,
                                     'fields_verified': False, 'unverified_fields': ['waba'], 'not_displayed': [],
                                     'display': {'waba': 'UNREADABLE'}}


@pytest.mark.asyncio
async def test_no_route_arrival_stays_an_uncertain_dispatch():
    still = {'stage': 'preview', 'visible': False, 'pending_transition': True,
             'route': {**PREVIEW_ROUTE, 'route_reached': False}}
    tools = tools_for(WHATSAPP, [SOURCE, still])
    with pytest.raises(V2Stop) as stop:
        await tools.advance()
    assert stop.value.code == 'WHATSAPP_DESTINATION_READBACK_UNVERIFIED' and stop.value.unsafe
    assert tools.pending is True and tools.preview_reached is None
    assert next(event for event in tools.events if event['action'] == 'destination_unverified')[
        'route_reached'] is False


@pytest.mark.asyncio
async def test_next_step_route_without_ready_page_is_recorded_and_still_stops():
    route = {'stage': 'preview', 'route_reached': True, 'fragment': 'preview'}
    tools = tools_for(WHATSAPP, [SOURCE, {'stage': 'preview', 'visible': False, 'route': route}])
    tools.observer.stage = 'content'
    content = {**SOURCE, 'stage': 'content', 'fields': {name: True for name in WHATSAPP.stage_fields['content']}}
    schedule = {'stage': 'schedule', 'visible': False, 'route': {'stage': 'schedule', 'route_reached': True,
                                                                  'fragment': 'schedule'}}
    tools.read = tools_for(WHATSAPP, [content, schedule]).read
    with pytest.raises(V2Stop) as stop:
        await tools.advance()
    assert stop.value.code == 'WHATSAPP_DESTINATION_READBACK_UNVERIFIED'
    unverified = next(event for event in tools.events if event['action'] == 'destination_unverified')
    assert unverified['route_reached'] is True and unverified['page_ready'] is False


@pytest.mark.asyncio
async def test_setup_readiness_retries_a_read_only_observer_failure_on_the_owned_tab():
    """Live 8c800f3a: the Observer read raised during a document swap at campaign entry; the transition loop
    already retried this read, the Setup readiness loop stopped the run."""
    visible = {'stage': 'setup', 'visible': True, 'fields': {}}
    tools = tools_for(WHATSAPP, [V2Stop('MCP_BROWSER_DISPATCH_FAILED', owner='tool', unsafe=True), visible])

    async def document(*args, **kwargs):
        return ('t', 's', 1)

    async def false(*args, **kwargs):
        return False
    tools.browser.navigate = false
    tools.observer.protect = tools.protect = document
    tools.dismiss_update_banner, tools.dismiss_setup_popup = false, false
    result = await tools.open()
    assert result['ok'] and any(event['action'] == 'observer_read_retry' for event in tools.events)
    # Not on the owned tab: no retry.
    tools = tools_for(WHATSAPP, [V2Stop('MCP_BROWSER_DISPATCH_FAILED', owner='tool', unsafe=True), visible])
    tools.observer.owned_tab_current = lambda: False
    assert not tools.observer_read_retryable(V2Stop('MCP_BROWSER_DISPATCH_FAILED', owner='tool'))
    assert not tools.observer_read_retryable(V2Stop('WHATSAPP_PROTECTED_ROUTE_CHANGED', owner='authorization'))


# ----- ledger -------------------------------------------------------------------------------------------------

def test_ledger_keeps_route_page_identity_and_fields_apart():
    spec = SimpleNamespace(readback_kind='whatsapp_stage_readback')
    events = [{'kind': 'whatsapp_stage_readback', 'stage': 'preview', 'visible': False, 'fields': {}, 'id': 'r1'},
              {'kind': 'whatsapp_browser_operation', 'action': 'preview_reached', 'route_reached': True,
               'page_ready': True, 'campaign_identity_verified': False}]
    outcome = preview_outcome(events, spec)
    assert outcome['identified'] is False and outcome['route_reached'] is True
    assert outcome['page_ready'] is True and outcome['identity_verified'] is False and outcome['verified'] is False
    sms = preview_outcome([{'kind': 'sms_preview_outcome', 'preview_reached': True, 'route_reached': True,
                            'page_ready': True, 'campaign_identity_verified': True, 'preview_fields_verified': False,
                            'unmatched_displayed': ['send_type'], 'not_displayed': ['channel'], 'id': 's1'}],
                          SimpleNamespace(readback_kind='sms_stage_readback'))
    assert sms['identified'] and sms['identity_verified'] and sms['fields'] == {'channel': 'NOT_DISPLAYED',
                                                                               'send_type': 'UNRESOLVED'}
    unrecognized = preview_outcome([{'kind': 'sms_preview_outcome', 'preview_reached': True, 'route_reached': True,
                                     'page_ready': False, 'preview_fields_verified': False}],
                                   SimpleNamespace(readback_kind='sms_stage_readback'))
    assert unrecognized['route_reached'] and not unrecognized['identified']


def test_sealed_sms_a3d65904_preview_is_reached_identified_and_one_field_unmatched():
    from pathlib import Path

    path = Path('outputs/human-assisted/login-whatsapp-a3d6590482944ab6b19885f51793bd00/agent-trace.json')
    if not path.exists():
        pytest.skip('sealed live evidence not present')
    events = json.loads(path.read_text(encoding='utf-8'))['events']
    outcome = preview_outcome(events, SimpleNamespace(readback_kind='sms_stage_readback'))
    assert outcome['identified'] and outcome['route_reached'] and not outcome['verified']
    assert [name for name, state in outcome['fields'].items() if state == 'UNRESOLVED'] == ['send_type']


# ----- the composed pointer click uses the capability hit test (actual local Chromium) -------------------------

COVERED = ('<main><label><input id="later" type="radio" name="when">Send later</label></main>'
           '<div id="layer" style="position:fixed;inset:0;z-index:9"></div>')


def pointer_tools(browser, monkeypatch):
    from browser.capabilities import BrowserCapabilities

    channel = SimpleNamespace(capability_approved_texts=lambda: [('send_later', 'Send later')],
                              capability_stage_names=lambda: ['Setup', 'Audience', 'Content', 'Schedule', 'Preview'])
    capabilities = SimpleNamespace(policy=lambda mode, selector: BrowserCapabilities.policy(
        SimpleNamespace(channel=channel), mode, selector),
        evaluate=lambda script, config: browser.page.evaluate(script + '(' + json.dumps(config) + ')'))
    tools = tools_for(WHATSAPP, [SOURCE])  # the shared Netcore shell; RCS binds the same code
    tools.capabilities = capabilities

    async def protect():
        return 'doc'
    tools.protect = protect
    monkeypatch.setattr(rcs_tools, 'OBSTRUCTION_WAIT_SECONDS', 3)
    return tools


@pytest.mark.asyncio
async def test_composed_click_waits_out_a_passive_layer_and_refuses_a_persistent_one(local_browser, monkeypatch):
    page = local_browser.page
    tools = pointer_tools(local_browser, monkeypatch)
    await page.evaluate('(html=>{document.body.innerHTML=html})(' + json.dumps(COVERED) + ')')
    assert (await tools.pointer_precheck('#later'))['code'] == 'TARGET_OBSTRUCTED'
    # A passive loading layer that goes away: waited out read-only, then dispatch may proceed.
    await page.evaluate("setTimeout(()=>document.getElementById('layer').remove(),700)")
    await tools.await_pointer_target('send_later', '#later', 'doc')
    assert [event['action'] for event in tools.events][-1] == 'target_obstruction_cleared'
    # A layer that persists: refused before any claim or dispatch (retry-safe recognition stop).
    await page.evaluate('(html=>{document.body.innerHTML=html})(' + json.dumps(COVERED) + ')')
    with pytest.raises(V2Stop) as stop:
        await tools.await_pointer_target('send_later', '#later', 'doc')
    assert stop.value.code == 'WHATSAPP_TARGET_OBSTRUCTED' and not stop.value.unsafe and tools.pending is False
    # A layer with text (for example a dialog-like notice) is not waited out.
    await page.evaluate('(html=>{document.body.innerHTML=html})(' + json.dumps(
        COVERED.replace('></div>', '>Please wait</div>')) + ')')
    tools.events.clear()
    with pytest.raises(V2Stop):
        await tools.await_pointer_target('send_later', '#later', 'doc')
    assert tools.events[0]['passive'] is False
    # Uncovered: nothing to wait for.
    await page.evaluate('(html=>{document.body.innerHTML=html})(' + json.dumps(COVERED.split('<div')[0]) + ')')
    assert (await tools.pointer_precheck('#later')).get('code') != 'TARGET_OBSTRUCTED'


# ----- strategy rendering, Observer failure evidence, Preview row diagnostics ------------------------------------

def test_an_empty_preview_section_renders_the_read_only_boundary():
    """Live a3d65904 (strategy 90828aaa): a Teacher revision removed the seed's Preview note and the empty section
    read "discover, act and verify". The boundary is now rendered by code, not kept as a removable note."""
    from learning.procedural import PREVIEW_BOUNDARY, render, stage_view
    from modules.sms import learning as sms_learning

    strategy = sms_learning.load_generic_strategy()
    document, _ = sms_learning.strategy_document(strategy)
    document = json.loads(json.dumps(document))
    document['stage_notes']['preview'] = []
    document['procedures'] = [row for row in document['procedures'] if row['stage'] != 'preview']
    text = render(document, version='v', channel=sms_learning.CHANNEL)
    preview = text.split('### Preview', 1)[1].split('\n\n', 1)[0]
    assert PREVIEW_BOUNDARY in preview and 'act' not in preview.replace('read-only', '')
    view = stage_view(document, version='v', digest='0' * 64, stage='preview', channel=sms_learning.CHANNEL)
    assert PREVIEW_BOUNDARY in view and 'discover, act' not in view
    # Other empty stages keep the discovery line.
    document['stage_notes']['setup'] = []
    document['procedures'] = [row for row in document['procedures'] if row['stage'] != 'setup']
    assert 'No learned procedure yet' in render(document, version='v', channel=sms_learning.CHANNEL)


@pytest.mark.asyncio
async def test_observer_failure_records_the_exception_class_never_its_message():
    from app.browser_mcp import BrowserRouter

    trace = Trace()
    router = BrowserRouter.__new__(BrowserRouter)
    tool = SimpleNamespace(name='read_rcs_application', operation='read_rcs_application', roles=frozenset({'observer'}),
                           schema={'properties': {}}, validate=lambda values: None)

    async def fails(arguments):
        raise RuntimeError('Execution context was destroyed: secret detail')
    tool.invoke = fails

    async def current():
        return None
    router.__dict__.update(lock=asyncio.Lock(), trace=trace, task_doer=None, observer=object(),
                           scope=SimpleNamespace(require_current=current, step=SimpleNamespace(stage='rcs_observer')))
    router.catalog = lambda: {tool.name: tool}
    router._current = lambda: True
    result = await router.dispatch('read_rcs_application', {})
    assert result.isError and result.structuredContent['category'] == 'OBSERVER_HANDLER_ERROR'
    event = trace.events[-1]
    assert event['kind'] == 'mcp_observer_failure' and event['error_type'] == 'RuntimeError'
    assert 'secret' not in json.dumps(event)


@pytest.mark.asyncio
async def test_shared_row_with_trailing_text_is_counted_not_guessed(local_browser):
    """Live a3d65904: "When to send:" sat in a two-label row with its value followed by more unlabeled text
    (SHARED_CONTAINER). The value is still not guessed; the trailing count is recorded for diagnosis."""
    from test_preview_pairing_m8 import pairs

    page = local_browser.page
    html = ('<div><span>Template ID:</span><span>77</span><span>When to send:</span><span>Send later</span>'
            '<span>Dec 04, 2026 04:00 PM</span></div>')
    await page.evaluate('(html=>{document.body.innerHTML=html})(' + json.dumps(html) + ')')
    from modules.whatsapp.observation import PREVIEW_PAIR_HELPERS

    rows = await page.evaluate('(()=>{' + PREVIEW_PAIR_HELPERS + ' return previewPairsIn(document.body,'
                               'e=>e.getClientRects().length>0).map(p=>[p.key,p.reason,p.value,p.trailing_unlabeled]);})()')
    assert rows == [['template id', 'READ_ALTERNATING', '77', 0], ['when to send', 'SHARED_CONTAINER', None, 1]]
    assert pairs  # the m8 helper stays the reference for the other layouts
