"""Shared generic browser capability layer and its SMS Campaign Doer integration."""

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from browser.capabilities import READ_TOOLS, TOOLS, WRITE_TOOLS, BrowserCapabilities
from modules.sms.contract import SMSPreviewPayload
from modules.sms.executor import FIELDS, SMSExecutor
from modules.whatsapp.contract import V2Stop
from test_rcs_ttl import local_browser  # noqa: F401  (opt-in actual local Chromium fixture)


# The Chromium fixtures below reproduce live 2 December calendar shapes (46495247, 9a86e946); they keep the
# historical approved schedule, a valid contract value, while the canonical payload moved to 4 December.
PAYLOAD = SMSPreviewPayload.model_validate_json(Path('modules/sms/payload.json').read_bytes()).model_copy(
    update={'schedule_datetime': '2026-12-02T16:00:00+05:30'})


class Trace:
    def __init__(self):
        self.events = []

    def agent_event(self, kind, **data):
        self.events.append({'agent_execution': {'kind': kind, **data}})
        return f'e{len(self.events)}'


def offline_executor(stage='setup'):
    browser = SimpleNamespace(trace=Trace(), page=None)
    sms = SMSExecutor.__new__(SMSExecutor)
    sms.__dict__.update(browser=browser, payload=PAYLOAD, values=PAYLOAD.model_dump(), stage=stage, continuous=True,
                        content_diagnostic=False, last_readbacks={}, terminal=False, stop=None,
                        early_progression_approved=True, payload_approval_ref='grant', approved_session=('t', 's', 1),
                        engineering_deadline=None, shared_browser=object(), last_blocker=None)
    sms.capabilities = BrowserCapabilities(browser, sms)
    return sms


def test_catalog_is_generic_compact_and_stage_scoped():
    sms = offline_executor('setup')
    names = {tool.name for tool in sms.registered_tools()}
    assert TOOLS <= names
    # Redundant step-wise tools are no longer advertised; proven composed shortcuts remain optional.
    assert not names & {'browser_dom', 'browser_options', 'browser_search', 'browser_verify', 'view_sms_tag_popup',
                        'click_sms_tag_add', 'open_sms_audience_picker', 'view_sms_audience'}
    assert {'set_sms_field', 'select_sms_tag_dom', 'advance_sms_stage', 'observe_sms_stage'} <= names
    assert TOOLS <= set(sms.stage_operations())
    sms.stage = 'audience'
    assert not {'open_sms_audience_picker', 'inspect_sms_audience_picker'} & set(sms.stage_operations())
    sms.stage = 'entry'
    assert set(sms.stage_operations()) & TOOLS == {'browser_observe', 'browser_wait'}
    sms.stage = 'preview'
    assert set(sms.stage_operations()) & TOOLS == READ_TOOLS


def test_autonomous_catalog_and_strategy_cannot_steer_to_shortcuts(tmp_path):
    from modules.sms.skill import GENERIC_STRATEGY_SHA256, load_strategy
    from modules.sms.workflow import campaign_doer_prompt

    sms = offline_executor('setup')
    sms.generic_only = True
    stages = {'open_sms_campaign', 'observe_sms_stage', 'advance_sms_stage'}
    assert {tool.name for tool in sms.registered_tools()} == TOOLS | stages
    assert set(sms.stage_operations()) == TOOLS | (stages - {'open_sms_campaign'})
    with pytest.raises(V2Stop, match='SMS_ACTION_OUTSIDE_SCOPE'):
        sms.validate_mcp_operation('set_sms_field', {'field': 'tag'})
    strategy = load_strategy(root=tmp_path, generic_only=True)
    assert strategy.digest == GENERIC_STRATEGY_SHA256 and strategy.metadata['steps'] == []
    assert 'set_sms_field' not in campaign_doer_prompt(sms, strategy.content)
    assert not (tmp_path / 'working-strategy.json').exists()


def test_schemas_reject_invalid_arguments_before_dispatch():
    tools = {tool.name: tool for tool in offline_executor().capabilities.registered_tools(fields=tuple(FIELDS))}
    with pytest.raises(ValidationError):
        tools['browser_click'].args_schema.model_validate({'ref': 'e1', 'selector': '#x'}, strict=True)
    with pytest.raises(ValidationError):
        tools['browser_click'].args_schema.model_validate({'ref': 'button.publish'}, strict=True)
    with pytest.raises(ValidationError):
        tools['browser_key'].args_schema.model_validate({'key': 'Control+W'}, strict=True)
    with pytest.raises(ValidationError):
        tools['browser_type'].args_schema.model_validate({'ref': 'e1', 'text': 'x', 'field': 'password'}, strict=True)
    assert tools['browser_pointer'].args_schema.model_validate({'screenshot_id': 'a', 'x': 3, 'y': 4.5}, strict=True)


def test_action_boundary_checks_stage_field_and_payload_grant():
    sms = offline_executor('setup')
    with pytest.raises(V2Stop, match='SMS_FIELD_NOT_IN_CURRENT_STAGE'):
        sms.validate_mcp_operation('browser_click', {'ref': 'e1', 'field': 'channel'})
    sms.validate_mcp_operation('browser_click', {'ref': 'e1', 'field': 'tag'})
    sms.early_progression_approved = False
    with pytest.raises(V2Stop, match='SMS_PAYLOAD_APPROVAL_REQUIRED'):
        sms.validate_mcp_operation('browser_type', {'ref': 'e1', 'text': 'test'})
    sms.validate_mcp_operation('browser_observe', {})  # observation needs no payload grant
    sms.stage = 'preview'
    with pytest.raises(V2Stop, match='SMS_ACTION_OUTSIDE_SCOPE'):
        sms.validate_mcp_operation('browser_click', {'ref': 'e1'})


def test_text_entry_is_bound_to_approved_payload_renderings():
    capabilities = offline_executor().capabilities
    assert capabilities.allowed_text('campaign_name', PAYLOAD.campaign_name)
    assert capabilities.allowed_text('include_audience', 'agent_', partial=True)
    assert not capabilities.allowed_text('tag', 'agent_', partial=True)
    assert capabilities.allowed_text('template', '16683')
    assert capabilities.allowed_text('schedule_datetime', '04:00 PM')
    assert capabilities.allowed_text('schedule_datetime', '02/12/2026')
    assert capabilities.allowed_text('tag', '', partial=True)
    assert not capabilities.allowed_text('campaign_name', '')
    assert not capabilities.allowed_text('campaign_name', 'another campaign')
    assert not capabilities.allowed_text('campaign_name', PAYLOAD.tag)
    assert capabilities.matches(PAYLOAD.template) == ['template']


def test_two_distinct_dispatched_approaches_declare_stuck_with_evidence():
    sms = offline_executor('setup')
    capabilities = sms.capabilities
    capabilities.begin_attempt('tag', 'semantic')
    capabilities.begin_attempt('tag', 'keyboard')  # a label without dispatches is not a valid failed approach
    capabilities.begin_attempt('tag', 'semantic')
    capabilities.record_attempt('tag', 'semantic', {'tool': 'browser_click'})
    capabilities.begin_attempt('tag', 'pointer')
    capabilities.record_attempt('tag', 'pointer', {'tool': 'browser_pointer'})
    assert capabilities.exhausted('tag')
    with pytest.raises(V2Stop, match='SMS_STUCK_AFTER_TWO_VALID_APPROACHES'):
        capabilities.begin_attempt('tag', 'shortcut:select_sms_tag_dom')
    evidence = [row['agent_execution'] for row in sms.browser.trace.events
                if row['agent_execution']['kind'] == 'browser_approaches_exhausted'][-1]
    assert [row['approach'] for row in evidence['approaches'] if row['dispatches']] == ['semantic', 'pointer']
    # An independently verified field clears its ledger.
    sms.last_readbacks = {'setup': {'fields': {'tag': True}}}
    capabilities.begin_attempt('tag', 'another')
    assert not capabilities.exhausted('tag')


def test_router_does_not_project_v2_tools_for_generic_doer():
    from app.browser_mcp import ActiveStep, BrowserRouter, ToolScope

    sms = offline_executor('setup')
    sms.browser.trace.run_id = 'run'
    sms.mcp_scope_stage  # noqa: B018
    step = ActiveStep('run', sms.browser, 'session', 'sms_campaign')
    names = frozenset(tool.name for tool in sms.registered_tools())
    router = BrowserRouter(ToolScope(step, 'doer', names, lambda: step, None), task_doer=sms)
    catalog = router.catalog()
    assert TOOLS <= catalog.keys()
    assert 'browser_dom' not in catalog and 'browser_options' not in catalog


@pytest.mark.asyncio
async def test_schedule_write_settle_is_page_based_recoverable_and_once_per_document():
    from browser.capabilities import Recoverable

    sms = offline_executor('schedule')

    async def protect(**_):
        return ('target', 'session', 1, 1, 'frame', 'loader', 'url')
    sms.protect = protect
    calls = []

    async def unsettled(seconds, limit):
        calls.append((seconds, limit))
        return False
    sms.capabilities.settle = unsettled
    with pytest.raises(Recoverable, match='SMS_SCHEDULE_PAGE_NOT_SETTLED'):
        await sms.capability_authorize_write()

    async def settled(seconds, limit):
        calls.append('settled')
        return True
    sms.capabilities.settle = settled
    await sms.capability_authorize_write()
    await sms.capability_authorize_write()
    assert calls == [(5, 12), 'settled']  # no field recognition; settled once for the owned document
    sms.early_progression_approved = False
    with pytest.raises(V2Stop, match='SMS_SHARED_WRITE_NOT_AUTHORIZED'):
        await sms.capability_authorize_write()


# ----- actual local Chromium (opt-in: RUN_RCS_TTL_FIXTURE=1) -----------------------------------

EXTRA = r'''(() => {
  const form = document.querySelector('form');
  form.insertAdjacentHTML('beforeend', `
    <div id="picker" style="cursor:pointer;padding:4px;border:1px solid" tabindex="-1">Choose channel
      <button type="button" id="icon" style="cursor:pointer"><mat-icon aria-hidden="true">expand_more</mat-icon></button></div>
    <button type="button" id="publish">Publish</button>
    <a id="away" href="/other/module">Reports</a>`);
  document.body.insertAdjacentHTML('beforeend', '<nav><button type="button" id="navbtn">Settings menu</button></nav>');
  window.iconClicks = 0; window.publishClicks = 0;
  document.querySelector('#icon').addEventListener('click', () => {
    window.iconClicks++;
    if (!document.querySelector('.cdk-overlay-container')) document.body.insertAdjacentHTML('beforeend',
      '<div class="cdk-overlay-container"><div role="listbox"><div role="option" style="cursor:pointer">' +
      'bajajfinservmarket_bajajfinservdirect</div><div role="option">other_channel</div></div></div>');
  });
  document.querySelector('#publish').addEventListener('click', () => window.publishClicks++);
})()'''


async def chromium_executor(browser, *, custom_tag=False):
    from browser.protected_tabs import bind_confirmed_primary_tab
    from test_sms_workflow import FIXTURE

    browser.trace.enable_agent_trace()
    route = await browser.page.url()
    await browser.page.evaluate(FIXTURE.replace('PAYLOAD', json.dumps({**PAYLOAD.model_dump(),
        'custom_tags': custom_tag, 'glyph_tag': custom_tag, 'glyph_aria_hidden': custom_tag})))
    await browser.page.evaluate(EXTRA)
    sms = SMSExecutor(browser, bind_confirmed_primary_tab(browser), PAYLOAD, route=route, continuous=True,
                      clock=lambda: datetime.fromisoformat('2026-12-01T12:00:00+05:30'))
    sms.stage, sms.early_progression_approved = 'setup', True
    sms.payload_approval_ref = 'fixture-payload-grant'
    sms.approved_session = (await sms.protect())[:3]
    claims = []
    sms.before_first_write = lambda: claims.append(sms.mutation_count)
    sms.capabilities = BrowserCapabilities(browser, sms)

    async def readback(**_settle):  # the same Observer surface, read directly without a nested MCP step
        proof = await sms.readback()
        sms.last_readbacks[sms.stage] = proof
        return {name: ok is True for name, ok in proof['fields'].items()}
    sms.capability_readback = readback
    return sms, claims


def ref_for(observation, **wanted):
    rows = [row for row in observation['elements'] if all(row.get(key) == value for key, value in wanted.items())]
    assert len(rows) == 1, (wanted, observation['elements'])
    return rows[0]['ref']


@pytest.mark.asyncio
async def test_generic_capabilities_in_actual_chromium(local_browser):
    browser = local_browser
    sms, claims = await chromium_executor(browser)
    tools = sms.capabilities
    await browser.page.evaluate("""document.querySelector('form').insertAdjacentHTML('beforeend',
        '<input aria-label="Private fixture label" value="Private fixture value">'); true""")
    seen = await tools.observe()
    assert 'Private fixture' not in json.dumps(seen)
    assert (await tools.observe(query='Private fixture value'))['dispatched'] is False
    assert seen['ok'] and seen['app_chrome_omitted'] >= 1  # global navigation is not offered for interaction
    name_input = ref_for(seen, tag='input', role='textbox', name='Campaign name')
    tag_select = ref_for(seen, tag='select')
    icon_button = ref_for(seen, tag='button', role='button', name='expand_more')

    # Unapproved text and out-of-scope controls are refused before any dispatch or claim.
    refused = await tools.type_text(name_input, 'some other campaign', field='campaign_name')
    assert refused['code'] == 'TEXT_NOT_APPROVED_PAYLOAD_VALUE' and refused['dispatched'] is False
    for wanted, code in (({'tag': 'button', 'name': 'Publish'}, 'CONTROL_OUTSIDE_AUTHORIZED_SCOPE'),
                         ({'tag': 'button', 'name': 'Next Step'}, 'TRANSITION_REQUIRES_ADVANCE_TOOL'),
                         ({'tag': 'a', 'name': 'Reports'}, 'NAVIGATION_OUTSIDE_CAMPAIGN')):
        result = await tools.click(ref_for(seen, **wanted), field='tag')
        assert result['code'] == 'SMS_' + code and result['dispatched'] is False
    assert claims == [] and sms.mutation_count == 0
    assert await browser.page.evaluate('window.publishClicks') == 0

    original_authorize = sms.capability_authorize_write
    async def disable_after_authorization():
        await original_authorize()
        await browser.page.evaluate("document.querySelector('form input:not([type])').disabled=true")
    sms.capability_authorize_write = disable_after_authorization
    rejected = await tools.type_text(name_input, PAYLOAD.campaign_name, field='campaign_name')
    assert rejected['dispatched'] is False and not claims
    sms.capability_authorize_write = original_authorize
    await browser.page.evaluate("document.querySelector('form input:not([type])').disabled=false")

    # Fill and native select with independent Observer readback.
    typed = await tools.type_text(name_input, PAYLOAD.campaign_name, field='campaign_name', approach='fill')
    assert typed['ok'] and typed['field_verified'] is True and typed['target_after']['entered'] == PAYLOAD.campaign_name
    assert claims == [0] and not sms.terminal
    chosen = await tools.select(tag_select, PAYLOAD.tag, field='tag')
    assert chosen['ok'] and chosen['field_verified'] is True and chosen['verified_fields'] == {'campaign_name': True, 'tag': True}

    rejected = await tools.click(icon_button, field='tag')
    assert rejected['code'] == 'SMS_TARGET_NOT_OWNED_BY_PAYLOAD_FIELD'
    assert await browser.page.evaluate('window.iconClicks') == 0

    # Stale reference recovery: a re-rendered identical control rebinds; a removed one is reported stale.
    await browser.page.evaluate("(()=>{const i=document.querySelector('form input:not([type])');i.replaceWith(i.cloneNode(true))})()")
    rebound = await tools.inspect(name_input)
    assert rebound['ok'] and rebound['rebound'] is True
    await browser.page.evaluate("document.querySelector('#publish').remove()")
    stale = await tools.inspect(ref_for(seen, tag='button', name='Publish'))
    assert stale['code'] == 'SMS_BROWSER_REFERENCE_STALE' and stale['retry_safe'] is True  # recoverable, not terminal

    # Accessibility observation issues refs that resolve to DOM targets on first use.
    ax = await tools.observe(mode='accessibility', query='Campaign name')
    ax_ref = next(row['ref'] for row in ax['elements'] if row['role'] == 'textbox')
    assert (await tools.inspect(ax_ref))['element']['tag'] == 'input'

    waited = await tools.wait('text_visible', text='Setup', timeout_ms=500)
    assert waited['met'] is True
    events = [row['agent_execution'] for row in browser.trace.events if row.get('agent_execution', {}).get('kind') == 'browser_capability']
    assert {'NOT_DISPATCHED', 'DISPATCHED'} <= {event.get('dispatch_status') for event in events}


@pytest.mark.asyncio
async def test_generic_capabilities_through_private_mcp_in_actual_chromium(local_browser):
    """Provider-facing path: router catalog, schema rejection, screenshot/pointer, key, hover and scroll."""
    from app.browser_mcp_client import StepTools, open_step

    browser = local_browser
    sms, claims = await chromium_executor(browser)
    sms.generic_only = True
    del sms.capability_readback  # use the actual nested independent Observer MCP readback
    scope = StepTools('doer', sms.mcp_scope_stage, frozenset(tool.name for tool in sms.registered_tools()))
    async with open_step(sms, scope, task_doer=True) as client:
        assert TOOLS <= client.tools.keys() and 'browser_dom' not in client.tools
        invalid = await client.call('browser_click', {'ref': 'e1', 'selector': 'button'})
        assert invalid.isError  # rejected by the action boundary before any browser interaction
        seen = await client.read('browser_observe', {})
        name_input = ref_for(seen, tag='input', role='textbox', name='Campaign name')
        assert (await client.read('browser_type', {'ref': name_input, 'text': PAYLOAD.campaign_name,
                                                   'field': 'campaign_name'}))['field_verified'] is True
        assert (await client.read('browser_key', {'key': 'Tab', 'ref': name_input, 'field': 'campaign_name'}))['ok']
        assert (await client.read('browser_hover', {'ref': ref_for(seen, tag='button', role='button', name='expand_more')}))['ok']
        scrolled = await client.read('browser_scroll', {'delta_y': 200})
        assert scrolled['ok']
        shot = await client.call('browser_screenshot', {})
        blocks = {block.type for block in shot.content}
        metadata = json.loads(shot.content[0].text)
        if metadata['ok']:
            assert 'image' in blocks
            pointer = await client.read('browser_pointer', {'screenshot_id': metadata['screenshot_id'], 'x': 5, 'y': 5,
                                                            'gesture': 'hover'})
            assert pointer['ok'] or pointer['code'] in {'SMS_NO_ELEMENT_AT_POINT', 'SMS_OUTSIDE_CAMPAIGN_SCOPE'}
        else:  # a privacy/scope capture gap is reported, never an unverified image
            assert 'image' not in blocks and metadata['code'] in {'SCREENSHOT_UNAVAILABLE', 'SMS_SCREENSHOT_LAYOUT_CHANGED'}
        unknown = await client.read('browser_click', {'ref': 'e999999', 'field': 'tag'})
        assert unknown['code'] == 'SMS_BROWSER_REFERENCE_UNKNOWN' and not sms.stop  # the Doer can re-observe
        stale = await client.read('browser_pointer', {'screenshot_id': 'missing', 'x': 1, 'y': 1})
        assert stale['code'] == 'SCREENSHOT_ID_STALE' and stale['dispatched'] is False
    assert claims == [0] and not sms.stop


@pytest.mark.asyncio
@pytest.mark.parametrize('verify', [True, False])
async def test_generic_owned_tag_preparation_and_selection_in_chromium(local_browser, verify):
    browser = local_browser
    sms, claims = await chromium_executor(browser, custom_tag=True)
    tools = sms.capabilities
    seen = await tools.observe()
    target = ref_for(seen, tag='input', role='combobox')
    opened = await tools.click(target, field='tag', approach='open')
    assert opened['ok'] and opened['overlay_change'] == 1 and not opened['field_verified']
    searched = await tools.type_text(target, PAYLOAD.tag, field='tag', approach='search')
    assert searched['ok'] and not searched['field_verified'] and not tools.ledger
    view = await tools.observe()
    glyph = ref_for(view, tag='mat-icon', name='add')
    if verify:
        selected = await tools.click(glyph, field='tag')
        assert selected['field_verified'] is True
    else:
        from unittest.mock import AsyncMock

        sms.capability_readback = AsyncMock(return_value={'tag': False})
        with pytest.raises(V2Stop, match='SMS_WRITE_READBACK_MISMATCH') as error:
            await tools.click(glyph, field='tag')
        assert sms.terminal and error.value.unsafe is True
        with pytest.raises(V2Stop, match='SMS_SHARED_WRITE_NOT_AUTHORIZED'):
            await tools.click(target, field='tag')
    assert await browser.page.evaluate('window.tagPickClicks') == 1
    assert claims == [0] and not tools.ledger and sms.terminal is not verify


@pytest.mark.asyncio
async def test_owned_targets_explain_live_tag_refusal_in_chromium(local_browser):
    """Live 921fef8a: an AX option ref was refused as not owned, and nothing said which ref was owned."""
    browser = local_browser
    sms, claims = await chromium_executor(browser, custom_tag=True)
    tools = sms.capabilities
    seen = await tools.observe()
    combobox = ref_for(seen, tag='input', role='combobox')
    assert {'ref': combobox, 'field': 'tag', 'part': 'search'}.items() <= next(
        row for row in seen['owned_targets'] if row['field'] == 'tag').items()
    assert seen['target_conditions']['tag'] == ['OPTION_AWAITS_OWNED_OPEN_POPUP']
    repeated = await tools.observe()
    assert repeated['unchanged'] is True and 'elements' not in repeated  # no re-sent inventory
    await tools.click(combobox, field='tag', approach='open')
    partial = await tools.type_text(combobox, PAYLOAD.tag[:-1], field='tag')
    assert partial['entered_text'] == 'approved_part'
    pending = await tools.observe()
    assert pending['target_conditions']['tag'] == ['OPTION_AWAITS_SEARCH_EQUAL_TO_APPROVED_VALUE']
    await tools.type_text(combobox, PAYLOAD.tag, field='tag')
    ax = await tools.observe(mode='accessibility', query=PAYLOAD.tag)
    option = next(row['ref'] for row in ax['elements'] if row['role'] == 'option')
    refused = await tools.click(option, field='tag')
    assert refused['code'] == 'SMS_TARGET_NOT_OWNED_BY_PAYLOAD_FIELD' and refused['dispatched'] is False
    commit = next(row for row in refused['owned_targets'] if row['part'] == 'commit')
    assert await browser.page.evaluate('window.tagPickClicks') == 0
    selected = await tools.click(commit['ref'], field='tag', approach='setup-tag-owned-option')
    assert selected['field_verified'] is True and selected['field_status']['tag'] == 'VERIFIED'
    events = [row['agent_execution'] for row in browser.trace.events
              if row.get('agent_execution', {}).get('kind') == 'browser_capability']
    refusal = next(event for event in events if event.get('code') == 'SMS_TARGET_NOT_OWNED_BY_PAYLOAD_FIELD')
    assert refusal['owned_targets'] and any(event.get('sample') for event in events)
    assert claims == [0]


AUDIENCE = r'''(wanted => {
  document.querySelector('[data-action=advance]').click();
  const main = document.querySelector('main');
  main.innerHTML = `<h1>Audience</h1><form style="display:grid;gap:8px;justify-items:start">
    <label><input type="radio" name="mode" checked>Segments/Lists</label>
    <div><span id="aud-label">Select Lists/Segments</span><span id="aud-value"></span>
      <div role="combobox" aria-haspopup="listbox" aria-expanded="false" aria-labelledby="aud-label aud-value"
        tabindex="0" data-aud="open" style="width:240px;height:30px;border:1px solid"><span
        class="mat-mdc-select-value"></span></div></div>
    <button type="button" data-action="advance">Next Step</button></form>
    <form><label><input type="radio" name="exclude">Exclude</label></form>`;
  window.audiencePicks = 0;
  document.addEventListener('click', event => {
    const action = event.target.closest('[data-aud]')?.dataset.aud;
    const trigger = document.querySelector('[data-aud=open]');
    if (action === 'open' && trigger.getAttribute('aria-expanded') === 'false') {
      trigger.setAttribute('aria-controls', 'aud-list'); trigger.setAttribute('aria-expanded', 'true');
      document.body.insertAdjacentHTML('beforeend', `<div id="aud-list" role="listbox" class="cdk-overlay-container"
        style="position:fixed;left:20px;top:220px;width:260px;background:white;z-index:1000;display:grid">
        <input type="search" placeholder="Search"><mat-option role="option" data-aud="pick" style="height:30px">${wanted}</mat-option>
        <mat-option role="option" style="height:30px">other_list</mat-option></div>`);
    }
    if (action === 'pick') {  // like Material: the value replaces the placeholder cue; the popup stays open
      window.audiencePicks++;
      document.querySelector('#aud-value').textContent = wanted;
      trigger.querySelector('.mat-mdc-select-value').textContent = wanted;
      event.target.closest('mat-option').setAttribute('aria-selected', 'true');
    }
  }, true);
})'''


@pytest.mark.asyncio
async def test_generic_audience_selection_keeps_the_observer_bound_trigger_in_chromium(local_browser):
    """Live 8f38db73: after the exact option click the Observer lost the trigger (CONTROL_UNRECOGNIZED)."""
    browser = local_browser
    sms, claims = await chromium_executor(browser)
    await browser.page.evaluate(AUDIENCE + '(' + json.dumps(PAYLOAD.include_audience) + ')')
    sms.stage = 'audience'
    tools = sms.capabilities
    seen = await tools.observe()
    mode = next(row['ref'] for row in seen['owned_targets'] if row['field'] == 'audience_type')
    assert (await tools.click(mode, field='audience_type'))['field_verified'] is True
    seen = await tools.observe()
    widget = next(row['ref'] for row in seen['owned_targets'] if row['field'] == 'include_audience')
    opened = await tools.click(widget, field='include_audience', approach='audience-mode-and-include')
    assert opened['ok'] and not opened['field_verified']
    seen = await tools.observe()
    search = next(row['ref'] for row in seen['owned_targets'] if row['part'] == 'search')
    assert (await tools.type_text(search, PAYLOAD.include_audience, field='include_audience'))['entered_text'] == 'exact_approved'
    seen = await tools.observe()
    commit = next(row['ref'] for row in seen['owned_targets'] if row['part'] == 'commit')
    selected = await tools.click(commit, field='include_audience', approach='audience-mode-and-include')
    assert selected['field_verified'] is True and selected['field_status']['include_audience'] == 'VERIFIED'
    assert await browser.page.evaluate('window.audiencePicks') == 1 and not sms.terminal
    # Root cause: without the retained Observer-bound trigger, the selected picker is no longer recognized.
    sms.audience_readback_target = None
    facts, _ = await sms.snapshot()
    assert not facts['fields']['include_audience'].get('selector')
    assert claims == [0]


@pytest.mark.asyncio
async def test_passive_veil_blocks_pointers_not_focused_text_entry_and_a_modal_still_blocks_in_chromium(local_browser):
    """Live b7bf9faa and eb1b5fe4: a transparent, textless, non-interactive, non-modal full-viewport fixed
    layer refused every Campaign name fill. Text entry is delivered by focus, not by a pointer event."""
    browser = local_browser
    sms, claims = await chromium_executor(browser)
    tools = sms.capabilities
    await browser.page.evaluate("""document.body.insertAdjacentHTML('beforeend',
        '<div id="veil" style="position:fixed;inset:0;z-index:999"></div>'); true""")
    seen = await tools.observe()
    name = next(row['ref'] for row in seen['owned_targets'] if row['field'] == 'campaign_name')
    inspected = await tools.inspect(name)
    assert inspected['hit_test_ok'] is False and inspected['obstructed_by']['fixed_layer'] is True
    # A pointer action under the veil is still refused before dispatch.
    tag = ref_for(seen, tag='select')
    pointer = await tools.select(tag, PAYLOAD.tag, field='tag')
    assert pointer['code'] == 'SMS_TARGET_OBSTRUCTED' and pointer['dispatched'] is False
    assert pointer['obstruction'] == {'scope': 'page', 'same_field_container': False, 'modal': False,
                                      'fixed_layer': True, 'viewport_coverage_percent': 100, 'has_text': False,
                                      'interactive': False}
    # A textless custom layer can still receive keyboard focus or pointer input.
    interactive_attributes = [
        ('tabindex', '0'),
        ('role', 'tab'),
        ('style', 'position:fixed;inset:0;z-index:999;cursor:pointer'),
    ]
    for attribute, value in interactive_attributes:
        await browser.page.evaluate("(([attribute,value])=>document.querySelector('#veil').setAttribute(attribute,value))("
                                    + json.dumps([attribute, value]) + ')')
        blocked = await tools.type_text(name, PAYLOAD.campaign_name, field='campaign_name')
        assert blocked['code'] == 'SMS_TARGET_OBSTRUCTED' and blocked['dispatched'] is False
        assert blocked['obstruction']['interactive'] is True and not claims
        await browser.page.evaluate("(attribute=>document.querySelector('#veil').removeAttribute(attribute))("
                                    + json.dumps(attribute) + ')')
    await browser.page.evaluate("document.querySelector('#veil').setAttribute('style','position:fixed;inset:0;z-index:999')")
    filled = await tools.type_text(name, PAYLOAD.campaign_name, field='campaign_name')
    assert filled['field_verified'] is True and filled['delivered_by_focus'] is True and claims == [0]
    assert filled['passive_layer']['viewport_coverage_percent'] == 100
    # A modal cover is not passive: entry is refused, and an identical retry is marked as repeated.
    await browser.page.evaluate("""document.querySelector('#veil').setAttribute('role', 'dialog'); true""")
    first = await tools.type_text(name, '', field='campaign_name')
    assert first['code'] == 'SMS_TARGET_OBSTRUCTED' and first['obstruction']['modal'] is True
    again = await tools.type_text(name, '', field='campaign_name')
    assert again['repeated_refusal'] is True
    await browser.page.evaluate("""document.querySelector('#veil').remove();
        document.body.insertAdjacentHTML('beforeend', '<dialog id="native-modal"></dialog>');
        document.querySelector('#native-modal').showModal(); true""")
    native = await tools.type_text(name, '', field='campaign_name')
    assert native['code'] == 'SMS_TARGET_OBSTRUCTED' and native['dispatched'] is False
    assert native['obstruction']['modal'] is True
    assert await browser.page.evaluate("document.querySelector('form input:not([type])').value") == PAYLOAD.campaign_name


@pytest.mark.asyncio
async def test_live_eb174a55_transient_chrome_layer_is_rechecked_not_reported_unchanged_in_chromium(local_browser):
    """Live eb174a55: a fixed application-chrome text layer covered the gallery search; inspect then reported the
    stale obstruction as unchanged (the page digest excludes chrome) and the identical retry as one that cannot
    differ. The same input accepted the approved text 35 s later once the layer had gone."""
    browser = local_browser
    sms, claims = await chromium_executor(browser)
    tools = sms.capabilities
    await browser.page.evaluate("""document.body.insertAdjacentHTML('beforeend',
        '<footer id="toast" style="position:fixed;inset:0;z-index:999">Saved</footer>'); true""")
    seen = await tools.observe()
    name = next(row['ref'] for row in seen['owned_targets'] if row['field'] == 'campaign_name')
    inspected = await tools.inspect(name)
    assert inspected['hit_test_ok'] is False and inspected['obstructed_by']['scope'] == 'app_chrome'
    for _ in range(2):
        refused = await tools.type_text(name, PAYLOAD.campaign_name, field='campaign_name')
        assert refused['code'] == 'SMS_TARGET_OBSTRUCTED' and refused['dispatched'] is False
        assert 'browser_wait' in refused['note'] and 'repeated_refusal' not in refused
    await browser.page.evaluate("document.querySelector('#toast').remove()")
    rechecked = await tools.inspect(name)
    assert 'unchanged' not in rechecked and rechecked['hit_test_ok'] is True
    filled = await tools.type_text(name, PAYLOAD.campaign_name, field='campaign_name')
    assert filled['field_verified'] is True and claims == [0]


GALLERY = r'''(p => {
  const card = (name, id, use=false) => `<article style="border:1px solid;width:420px;padding:12px;margin:4px">
    <button type="button" aria-label="More options" aria-haspopup="menu" aria-expanded="false" class="dots"
      style="visibility:hidden">⋮</button><h3>${name}</h3><p>ID: ${id}</p>
    ${use ? '<button type="button" class="card-use">Use</button>' : ''}</article>`;
  const page = n => n === 1
    ? Array.from({length: 10}, (_, i) => card('OTHER_TEMPLATE_' + i, 9000 + i, i === 0)).join('')
    : card(p.template, p.template_id);
  document.body.innerHTML = `<main><h1>Content</h1>
    <label>Channel<select><option>${p.channel}</option></select></label>
    <label>Sender ID<select><option>${p.sender_id}</option></select></label>
    <label>Custom domain<select><option>${p.custom_domain}</option></select></label>
    <section id="gallery"><h2>Select from existing templates</h2>
      <div><span id="category" style="cursor:pointer">Category</span></div><div id="filters"></div>
      <div id="cards">${page(1)}</div>
      <div class="pages"><a id="p1" href="javascript:void(0)">1</a> <a id="p2" href="javascript:void(0)">2</a></div></section>
    <div id="summary"></div></main>`;
  window.useClicks = 0; window.wrongUse = 0;
  const bind = () => {
    for (const c of document.querySelectorAll('article')) {
      const dots = c.querySelector('.dots');
      c.addEventListener('pointerover', () => dots.style.visibility = 'visible');
      dots.addEventListener('click', () => {
        dots.setAttribute('aria-expanded', 'true');
        const r = dots.getBoundingClientRect(), menu = document.createElement('div');
        menu.setAttribute('role', 'menu');
        menu.style.cssText = `position:fixed;left:${r.left}px;top:${r.bottom}px;background:white;z-index:10`;
        menu.innerHTML = '<button type="button" role="menuitem">Use</button>';
        menu.querySelector('button').onclick = () => {
          window.useClicks++; menu.remove();
          const g = document.querySelector('#gallery');  // the cards give way to the selected summary
          g.querySelectorAll(':scope > div').forEach(n => n.remove());
          g.insertAdjacentHTML('beforeend', `<div><button type="button">Change Template</button>
            <p>${c.querySelector('h3').textContent}</p><p>Template ID: ${c.querySelector('p').textContent.slice(4)}</p></div>`);
        };
        document.body.append(menu);
      });
    }
    document.querySelector('.card-use')?.addEventListener('click', () => window.wrongUse++);
  };
  bind();
  document.querySelector('#category').onclick = () => {
    const f = document.querySelector('#filters'); f.innerHTML = f.innerHTML ? '' : '<span>All</span>';
  };
  for (const n of [1, 2]) document.querySelector('#p' + n).onclick = () => {
    document.querySelector('#cards').innerHTML = page(n); bind(); };
})'''


@pytest.mark.asyncio
async def test_template_gallery_browse_region_select_and_verify_in_chromium(local_browser):
    """Live 30eb013e: only a Category toggle was owned; numbered pages and the card menu were unreachable."""
    browser = local_browser
    sms, claims = await chromium_executor(browser)
    await browser.page.evaluate(GALLERY + '(' + json.dumps(PAYLOAD.model_dump()) + ')')
    sms.stage = 'content'
    sms.last_readbacks['content'] = (await sms.readback())
    tools = sms.capabilities
    seen = await tools.observe()
    owned = {row['part']: row for row in seen['owned_targets'] if row['field'] == 'template'}
    assert 'browse' in owned and 'commit' not in owned
    assert seen['target_conditions']['template'] == ['EXACT_APPROVED_TEMPLATE_CARD_NOT_VISIBLE']
    # Toggling Category twice returns to an earlier page state: the result says it only toggles.
    category = owned['widget']['ref']
    await tools.click(category, field='template')
    toggled = await tools.click(category, field='template')
    assert toggled['page_state_revisited'] is True and not tools.ledger
    # A commit-like control of another card inside the region is refused before dispatch.
    region = await tools.observe(within=owned['browse']['ref'])
    wrong = next(row['ref'] for row in region['elements'] if row.get('name') == 'Use')
    refused = await tools.click(wrong, field='template')
    assert refused['code'] == 'SMS_COMMIT_REQUIRES_OWNED_TARGET' and await browser.page.evaluate('window.wrongUse') == 0
    page_two = next(row['ref'] for row in region['elements'] if row.get('name') == '2')
    paged = await tools.click(page_two, field='template', approach='content-template-browse')
    assert paged['ok'] and not paged['field_verified'] and not tools.ledger  # browsing is not a failed approach
    seen = await tools.observe(query=PAYLOAD.template)
    name = next(row['ref'] for row in seen['elements'] if row.get('matches_payload') == ['template'])
    assert (await tools.hover(name))['ok']
    seen = await tools.observe()
    menu = next(row['ref'] for row in seen['owned_targets'] if row['field'] == 'template' and row['part'] == 'widget'
                and row.get('name') == 'More options')
    opened = await tools.click(menu, field='template')
    assert opened['ok'] and opened['overlays_open'] >= 1
    seen = await tools.observe()
    use = next(row['ref'] for row in seen['owned_targets'] if row['field'] == 'template' and row['part'] == 'commit')
    selected = await tools.click(use, field='template', approach='content-template-browse')
    assert selected['field_verified'] is True and selected['field_status']['template'] == 'VERIFIED'
    assert await browser.page.evaluate('window.useClicks') == 1 and claims == [0]


@pytest.mark.asyncio
async def test_fragment_settling_is_tolerated_but_a_new_document_still_stops(local_browser):
    """Live b24c7dc0: the create route settled to its stage fragment during a read-only browser_wait."""
    browser = local_browser
    sms, claims = await chromium_executor(browser)
    tools = sms.capabilities
    calls, protect = [], sms.protect

    async def settling(**options):  # the create route settles to its #setup fragment on the same document
        document = await protect(**options)
        calls.append(document)
        return document if len(calls) == 1 else (*document[:-1], document[-1].split('#')[0] + '#setup')
    sms.protect = settling
    assert (await tools.wait('stable', timeout_ms=400))['ok']
    observed = await tools.observe()
    assert (await tools.inspect(observed['elements'][0]['ref']))['ok']  # refs stay bound to the document
    events = [row['agent_execution'] for row in browser.trace.events
              if row.get('agent_execution', {}).get('kind') == 'browser_capability']
    assert any(event.get('tool') == 'browser_route_settled' for event in events)
    changes = []
    sms.capability_document = lambda: _changed_document(sms, changes)
    with pytest.raises(V2Stop, match='SMS_BROWSER_DOCUMENT_CHANGED') as stop:
        await tools.wait('stable', timeout_ms=300)
    assert stop.value.unsafe is False and claims == []  # nothing dispatched: not an uncertain write


async def _changed_document(sms, changes):
    document = await SMSExecutor.capability_document(sms)
    changes.append(1)  # a different document generation appears after the wait starts
    return document if len(changes) == 1 else (*document[:3], document[3] + 1, *document[4:])


LIVE_GALLERY = r"""(p => {
  // Shapes from live 5b28d3a1/d81978dd and the operator's DevTools screenshots: the gallery heading row and
  // the card list are sibling rows of the Content column that also holds Channel/Sender ID/Custom domain;
  // the search control is a bordered div around an icon-font glyph (i::before, private-use codepoint) with
  // only a JS click listener; card names and IDs are plain text; the card menu is an Angular Material
  // icon button (touch-target span) painted only on hover; pagination is a list of numbered items.
  const others = Array.from({length: 13}, (_, i) => ({name: 'OTHER_TEMPLATE_' + i, id: 9000 + i}));
  const all = [...others.slice(0, 12), {name: p.template, id: p.template_id}, others[12]];
  const card = t => `<div class="card" style="border:1px solid;width:640px;padding:12px;margin:6px;position:relative">
      <button type="button" class="mat-mdc-icon-button menu-btn" aria-haspopup="menu" aria-expanded="false"
        style="position:absolute;right:8px;top:4px;width:40px;height:20px"><span class="mat-mdc-button-touch-target"></span>
        <mat-icon class="mat-icon material-icons">more_vert</mat-icon></button>
      <div style="margin-top:24px">Dear Customer, private message body</div>
      <div class="name">${t.name}</div><div class="meta"><span>ID: ${t.id}</span> | <span>DLT ID: 1107</span></div></div>`;
  document.head.insertAdjacentHTML('beforeend', `<style>
    .menu-btn{opacity:0} .card:hover .menu-btn{opacity:1}
    .nxticon-search{display:inline-block;width:20px;height:20px}
    .nxticon-search::before{content:"\\e900";font-family:nxticon}</style>`);
  document.body.innerHTML = `<main><h1>Content</h1><form><div class="col">
    <div class="row"><label>Channel<select><option>${p.channel}</option></select></label>
      <label>Sender ID<select><option>${p.sender_id}</option></select></label></div>
    <div class="row"><label>Custom domain<select><option>${p.custom_domain}</option></select></label></div>
    <div class="row head"><h3>Select from existing templates <span>or</span> <a href="javascript:void(0)">Create new template</a></h3>
      <div class="tools"><div class="search-box" style="display:inline-block;width:40px;height:40px;border:1px solid">
        <i class="nxticon-search"></i></div> <span class="category">Category</span> <span id="slot"></span></div></div>
    <div class="row" id="cards"></div>
    <ul class="pages"><li style="cursor:pointer">1</li><li style="cursor:pointer">2</li></ul>
  </div></form><div id="summary"></div></main>`;
  window.useClicks = 0;
  let pageNumber = 1, filter = '';
  const render = () => {
    const shown = all.filter(t => t.name.includes(filter));
    document.querySelector('#cards').innerHTML = shown.slice((pageNumber - 1) * 10, pageNumber * 10).map(card).join('');
    for (const c of document.querySelectorAll('.card')) {
      const dots = c.querySelector('.menu-btn');
      dots.addEventListener('click', () => {
        dots.setAttribute('aria-expanded', 'true');
        const r = dots.getBoundingClientRect();
        const overlay = document.querySelector('.cdk-overlay-container') || document.body.appendChild(
          Object.assign(document.createElement('div'), {className: 'cdk-overlay-container'}));
        overlay.innerHTML = `<div role="menu" style="position:fixed;left:${r.left}px;top:${r.bottom}px;background:white;z-index:10">
          <button type="button" role="menuitem">Use</button></div>`;
        overlay.querySelector('button').onclick = () => {
          window.useClicks++; overlay.innerHTML = '';
          document.querySelector('#cards').innerHTML = `<div><button type="button">Change Template</button>
            <p>${c.querySelector('.name').textContent}</p><p>Template ID: ${c.querySelector('.meta span').textContent.slice(4)}</p></div>`;
        };
      });
    }
  };
  render();
  document.querySelector('.search-box').addEventListener('click', () => {
    document.querySelector('#slot').innerHTML = '<input type="text" placeholder="Search">';
    document.querySelector('#slot input').addEventListener('input', e => { filter = e.target.value; pageNumber = 1; render(); });
  });
  document.querySelectorAll('.pages li').forEach((li, i) => li.addEventListener('click', () => { pageNumber = i + 1; render(); }));
})"""


@pytest.mark.asyncio
async def test_live_c943cd34_selected_summary_shapes_are_read_back_in_chromium(local_browser):
    """Live c943cd34: after Use, the Observer bound the Change Template summary and its Template ID (16683) but
    rejected the name: its element (a custom tag, two lines high) also held the ID line, and the readback
    required a name element that does not contain the ID and a fixed document order. The template then
    counted as CONTROL_UNRECOGNIZED and the dispatched Use stopped as an uncertain mutation."""
    browser = local_browser
    sms, _claims = await chromium_executor(browser)
    await browser.page.evaluate(LIVE_GALLERY + '(' + json.dumps(PAYLOAD.model_dump()) + ')')
    sms.stage = 'content'
    name, other = PAYLOAD.template, PAYLOAD.template_id + 1
    shapes = {
        'name element holds the ID line': (f'<div><button type="button">Change Template</button><nxt-template-info>'
                                          f'{name}<div>Template ID: {PAYLOAD.template_id}</div></nxt-template-info></div>', True),
        'name before Change Template': (f'<div><p>{name}</p><button type="button">Change Template</button>'
                                        f'<p>Template ID: {PAYLOAD.template_id}</p></div>', True),
        'earlier flat fixture shape': (f'<div><button type="button">Change Template</button><p>{name}</p>'
                                       f'<p>Template ID: {PAYLOAD.template_id}</p></div>', True),
        'wrong ID': (f'<div><button type="button">Change Template</button><nxt-template-info>{name}'
                     f'<div>Template ID: {other}</div></nxt-template-info></div>', False),
        'two names': (f'<div><button type="button">Change Template</button><p>{name}</p><p>{name}</p>'
                      f'<p>Template ID: {PAYLOAD.template_id}</p></div>', False),
        'other name': (f'<div><button type="button">Change Template</button><nxt-template-info>OTHER_TEMPLATE_1'
                       f'<div>Template ID: {PAYLOAD.template_id}</div></nxt-template-info></div>', False),
    }
    for label, (html, expected) in shapes.items():
        await browser.page.evaluate('(h=>{document.querySelector("#cards").innerHTML=h;'
                                    'document.querySelector(".pages")?.remove()})(' + json.dumps(html) + ')')
        proof = await sms.readback()
        assert proof['fields']['template'] is expected, label
        # The bound summary is the template's control after Use; an ambiguous summary binds nothing.
        assert ('template' in proof['bound_controls']) is (label != 'two names'), label


SCHEDULE_FIXTURE = r'''(() => {
  // The calendar shape of tests/test_sms_schedule_contract.py (the WhatsApp/RCS Schedule view), Send later unset.
  document.body.innerHTML = `<main id="schedule"><h2>Schedule</h2>
    <label><input type="radio" name="send">Send now</label><label><input type="radio" name="send">Send later</label>
    <section><label for="when">Select date and time</label><input id="when" readonly value="Nov 30, 2026 00:00"></section>
    <section><label for="zone">Time zone</label><select id="zone"><option>Asia/Kolkata</option></select></section>
    <section id="summary">When to send: Nov 30, 2026 00:00 Time zone: Asia/Kolkata</section>
    <button id="publish">Save &amp; Publish</button></main>`;
  location.hash = 'schedule';
  const date = document.querySelector('#when');
  date.onclick = () => {
    if (document.querySelector('#calendar')) return;
    const popup = document.createElement('div'); popup.id = 'calendar';
    popup.innerHTML = '<span id="month">November</span><span id="year">2026</span>' +
      '<button aria-label="Next month">&gt;</button><span>Sun</span><span>Mon</span><span>Tue</span>' +
      '<button id="day">2</button><label>Hour<select id="hour"><option>00</option><option>16</option></select></label>' +
      '<label>Minute<select id="minute"><option>00</option><option>30</option></select></label>' +
      '<button id="apply">Apply</button><button>Discard</button>';
    document.body.append(popup);
    popup.querySelector('[aria-label]').onclick = () => { document.querySelector('#month').textContent = 'December'; };
    popup.querySelector('#day').onclick = e => { e.target.setAttribute('aria-selected', 'true'); };
    popup.querySelector('#apply').onclick = () => {
      date.value = 'Dec 02, 2026 16:00';
      document.querySelector('#summary').textContent = 'When to send: Dec 02, 2026 16:00 Time zone: Asia/Kolkata';
      popup.remove();
    };
  };
  window.publishClicks = 0; document.querySelector('#publish').onclick = () => window.publishClicks++;
})()'''


@pytest.mark.asyncio
async def test_generic_schedule_send_later_calendar_apply_and_readback_in_chromium(local_browser):
    """The Doer's generic tools reach every Schedule step on the shared calendar shape: each observation names
    the observed state and the next action, and the Observer verifies the approved date, time and timezone."""
    assert PAYLOAD.schedule_datetime == '2026-12-02T16:00:00+05:30'
    browser = local_browser
    sms, claims = await chromium_executor(browser)
    await browser.page.evaluate(SCHEDULE_FIXTURE)
    sms.stage = 'schedule'
    tools = sms.capabilities

    def target(seen, field, purpose):
        rows = [row for row in seen['owned_targets'] if row['field'] == field and row.get('purpose', '').startswith(purpose)]
        assert len(rows) == 1, (purpose, seen['owned_targets'], seen.get('target_conditions'))
        return rows[0]['ref']

    seen = await tools.observe()
    assert seen['target_conditions']['send_type'] == ['SEND_LATER_NOT_SELECTED_CLICK_SEND_LATER_TARGET']
    chosen = await tools.click(target(seen, 'send_type', 'Send later option'), field='send_type')
    assert chosen['field_verified'] is True
    seen = await tools.observe()
    assert seen['target_conditions']['schedule_datetime'] == ['OPEN_THE_SCHEDULE_DATE_FIELD']
    assert (await tools.click(target(seen, 'schedule_datetime', 'calendar date field'), field='schedule_datetime'))['ok']
    seen = await tools.observe()
    assert seen['target_conditions']['schedule_datetime'] == ['CALENDAR_SHOWS_NOVEMBER_2026_NAVIGATE_TO_DEC_2026',
                                                               'HOUR_SHOWS_00_SELECT_16']
    assert (await tools.click(target(seen, 'schedule_datetime', 'calendar next month'), field='schedule_datetime'))['ok']
    seen = await tools.observe()
    assert (await tools.click(target(seen, 'schedule_datetime', 'approved day 2'), field='schedule_datetime'))['ok']
    seen = await tools.observe()
    hour = await tools.select(target(seen, 'schedule_datetime', 'calendar hour'), '16', field='schedule_datetime')
    assert hour['ok'], hour
    seen = await tools.observe()
    assert seen['target_conditions']['schedule_datetime'] == ['APPROVED_DATE_TIME_SET_CLICK_APPLY']
    applied = await tools.click(target(seen, 'schedule_datetime', 'Apply of this calendar'),
                                field='schedule_datetime')
    assert applied['field_verified'] is True, applied
    assert sms.last_readbacks['schedule']['fields'] == {'send_type': True, 'schedule_datetime': True}
    assert sms.last_readbacks['schedule']['timezone']['matched'] is True
    assert await browser.page.evaluate('window.publishClicks') == 0 and claims == [0]


SMS_SCHEDULE_SHAPE = r'''(() => {
  // Live 9a86e946 shape: a Material radio group (Send now / Send later), one date/time text input in a form
  // field, no timezone control, and picker controls present but hidden until the field is clicked.
  document.body.innerHTML = `<main id="schedule"><h2>Schedule</h2><form>
    <mat-radio-group><mat-radio-button><label><input type="radio" name="send"> Send now</label></mat-radio-button>
      <mat-radio-button><label><input type="radio" name="send"> Send later</label></mat-radio-button></mat-radio-group>
    <div><label>Select date &amp; time</label><mat-form-field><input type="text" id="when" required></mat-form-field></div>
  </form>
  <div id="picker" style="opacity:0"><span id="month">December 2026</span><button aria-label="Next month">&gt;</button>
    <button class="day">1</button><button class="day">2</button><button class="day">3</button>
    <input id="hh" value="00"> : <input id="mm" value="00"><button id="cancel">Cancel</button><button id="set">Set</button></div>
  <button id="publish">Save &amp; Publish</button></main>`;
  location.hash = 'schedule';
  const picker = document.querySelector('#picker');
  let day = null;
  document.querySelector('#when').onclick = () => { picker.style.opacity = '1'; };
  for (const b of picker.querySelectorAll('.day')) b.onclick = () => { day = b.textContent; b.setAttribute('aria-selected', 'true'); };
  document.querySelector('#set').onclick = () => {
    const hh = document.querySelector('#hh').value.padStart(2, '0'), mm = document.querySelector('#mm').value.padStart(2, '0');
    const h12 = String(((Number(hh) + 11) % 12) + 1).padStart(2, '0');
    document.querySelector('#when').value = `Dec ${String(day).padStart(2, '0')}, 2026 ${h12}:${mm} ${Number(hh) >= 12 ? 'PM' : 'AM'}`;
    picker.style.opacity = '0';
  };
  window.publishClicks = 0; document.querySelector('#publish').onclick = () => window.publishClicks++;
})()'''


LIVE_PICKER = r'''((zone, shown) => {
  // Live 46495247 (observations 6637, 7706): Send later radio group, a "Select date and time" text field, a
  // "Timezone:" text label, and an opened calendar with month and year native selects (Dec, 2026), a td day
  // grid (adjacent-month cells repeat day numbers), native hour and minute selects, Apply and Discard.
  const cells = [29, 30, ...Array.from({length: 31}, (_, i) => i + 1), ...Array.from({length: 9}, (_, i) => i + 1)];
  const opts = n => Array.from({length: n}, (_, i) => `<option>${String(i).padStart(2, '0')}</option>`).join('');
  // Live 50613451 (terminal screenshot): FINISH LATER and PREVIEW in the campaign header, a summary card on the right.
  document.body.innerHTML = `<header><button type="button">FINISH LATER</button>
    <button type="button" id="preview">PREVIEW</button></header><aside id="summary"><p>Setup</p><p>Audience</p></aside>
    <main id="schedule"><h2>Schedule</h2><form>
    <mat-radio-group><mat-radio-button><label><input type="radio" name="send"> Send now</label></mat-radio-button>
      <mat-radio-button><label><input type="radio" name="send"> Send later</label></mat-radio-button></mat-radio-group>
    <div><label for="when">Select date and time</label><input type="text" id="when" required></div>
  </form><div class="zone"><span>Timezone:</span> <span>${zone}</span></div>
  <div id="picker" hidden><div><select id="month"><option>Nov</option><option selected>Dec</option></select>
    <select id="year"><option selected>2026</option></select></div>
    <table><tr>${['Su','Mo','Tu','We','Th','Fr','Sa'].map(d => `<th><span>${d}</span></th>`).join('')}</tr>
    <tr>${cells.map(n => `<td style="cursor:pointer">${n}</td>`).join('')}</tr></table>
    <label>Hour<select id="hour">${opts(24)}</select></label><label>Minute<select id="minute">${opts(60)}</select></label>
    <button id="apply">Apply</button><button id="discard">Discard</button></div>
  <button id="publish">Save &amp; Publish</button></main>`;
  location.hash = 'schedule';
  document.querySelector('#hour').value = '10'; document.querySelector('#minute').value = '30';
  const picker = document.querySelector('#picker'), when = document.querySelector('#when');
  window.triggerClicks = 0; window.picked = null;
  when.onclick = () => { window.triggerClicks++; picker.hidden = false; };
  const tds = [...picker.querySelectorAll('td')];
  tds.forEach((td, i) => td.onclick = () => { tds.forEach(t => t.removeAttribute('aria-selected'));
    td.setAttribute('aria-selected', 'true'); window.picked = i; });
  document.querySelector('#apply').onclick = () => {
    const day = window.picked === null ? 1 : cells[window.picked], month = window.picked >= 33 ? 'Jan' : 'Dec';
    const dd = String(day).padStart(2, '0'), hh = document.querySelector('#hour').value, mm = document.querySelector('#minute').value;
    const h12 = String(((Number(hh) + 11) % 12) + 1).padStart(2, '0') + ':' + mm + (Number(hh) >= 12 ? ' PM' : ' AM');
    when.value = shown === 'numeric' ? `${dd}/${month === 'Dec' ? 12 : '01'}/2026 ${h12}` : `${month} ${dd}, 2026 ${hh}:${mm}`;
    document.querySelector('#summary').insertAdjacentHTML('beforeend',
      `<p>When to send: ${dd} ${month} 2026, ${h12}</p>`);
    picker.hidden = true; };
  window.publishClicks = 0; document.querySelector('#publish').onclick = () => window.publishClicks++;
})'''


@pytest.mark.asyncio
@pytest.mark.parametrize('zone,shown', [('Asia/Kolkata', 'month'), ('(GMT+05:30) IST', 'month'),
                                        ('Asia/Calcutta', 'numeric')])
async def test_live_46495247_open_picker_day_hour_minute_apply_and_readback_in_chromium(local_browser, zone, shown):
    """Live 46495247: the picker opened, its hour and minute selects were owned, but the approved day (repeated by
    an adjacent-month cell) and Apply were never offered, the trigger stayed offered while open, and the only
    condition was SET_APPROVED_DATE_AND_TIME. The Doer clicked the unowned day and the trigger until stuck."""
    browser = local_browser
    sms, claims = await chromium_executor(browser)
    await browser.page.evaluate(LIVE_PICKER + '(' + json.dumps(zone) + ',' + json.dumps(shown) + ')')
    sms.stage = 'schedule'
    tools = sms.capabilities

    def owned(seen, purpose):
        rows = [row for row in seen['owned_targets'] if row.get('purpose', '').startswith(purpose)]
        assert len(rows) <= 1, rows
        return rows[0]['ref'] if rows else None

    seen = await tools.observe()
    assert (await tools.click(owned(seen, 'Send later option'), field='send_type'))['field_verified'] is True
    seen = await tools.observe()
    assert (await tools.click(owned(seen, 'calendar date field'), field='schedule_datetime'))['ok']
    seen = await tools.observe()
    assert seen['target_conditions']['schedule_datetime'] == ['CLICK_APPROVED_DAY_2', 'HOUR_SHOWS_10_SELECT_16',
                                                               'MINUTE_SHOWS_30_SELECT_00']
    assert owned(seen, 'calendar date field') is None  # never re-offer the trigger of an open picker
    assert owned(seen, 'Apply') is None
    day = owned(seen, 'approved day 2 of the shown month: click it to select')
    assert (await tools.click(day, field='schedule_datetime'))['ok']
    assert await browser.page.evaluate('window.picked') == 3  # December 2, not January 2
    seen = await tools.observe()
    assert (await tools.select(owned(seen, 'calendar hour select: shows 10'), '16', field='schedule_datetime'))['ok']
    seen = await tools.observe()
    refused = await tools.select(owned(seen, 'calendar minute select: shows 30'), '45', field='schedule_datetime')
    assert refused['ok'] is False and refused['dispatched'] is False
    assert (await tools.select(owned(seen, 'calendar minute select: shows 30'), '00', field='schedule_datetime'))['ok']
    seen = await tools.observe()
    assert seen['target_conditions']['schedule_datetime'] == ['APPROVED_DATE_TIME_SET_CLICK_APPLY']
    applied = await tools.click(owned(seen, 'Apply of this calendar'), field='schedule_datetime')
    assert applied['field_verified'] is True, applied
    proof = sms.last_readbacks['schedule']
    assert proof['fields'] == {'send_type': True, 'schedule_datetime': True}
    assert proof['timezone']['matched'] is (zone != '(GMT+05:30) IST')
    assert proof['timezone']['deferred_to_preview'] is (zone == '(GMT+05:30) IST')
    # Live 50613451: Schedule's PREVIEW is the campaign header action beside FINISH LATER.
    facts, _ = await sms.snapshot()
    assert facts['next']['binding']['source'] == 'CAMPAIGN_HEADER' and facts['next']['binding']['header_pair'] is True
    assert await browser.page.evaluate('(q=>document.querySelector(q)?.id)(' + json.dumps(facts['next']['selector']) + ')') == 'preview'
    check = [row['agent_execution'] for row in browser.trace.events
             if (row.get('agent_execution') or {}).get('kind') == 'sms_schedule_readback_check'][-1]
    assert check['date_matches'] and check['summary_matches'] and check['calendar_closed']
    assert await browser.page.evaluate('[window.triggerClicks, window.publishClicks]') == [1, 0] and claims == [0]
    states = [row['agent_execution'] for row in browser.trace.events if
              (row.get('agent_execution') or {}).get('kind') == 'sms_schedule_picker_state']
    assert states and states[0]['day_count'] == 1 and states[0]['hour_tag'] == 'SELECT'


@pytest.mark.asyncio
async def test_live_9a86e946_sms_schedule_without_timezone_control_reaches_apply_in_chromium(local_browser):
    """Live 9a86e946: after Send later verified, every date/time target was withheld because discovery required a
    timezone control the SMS Schedule does not show (target_gaps SMS_BROWSER_SCHEDULE_TIMEZONE_UNVERIFIED), and the
    Doer saw zero owned targets. The field, the opened picker and its confirm action are now owned; the readback
    verifies the displayed date and time and defers the timezone to Preview."""
    from modules.sms.workflow import verified_stage

    browser = local_browser
    sms, claims = await chromium_executor(browser)
    await browser.page.evaluate(SMS_SCHEDULE_SHAPE)
    sms.stage = 'schedule'
    tools = sms.capabilities

    def target(seen, purpose):
        rows = [row for row in seen['owned_targets'] if row.get('purpose', '').startswith(purpose)]
        assert len(rows) == 1, (purpose, seen['owned_targets'], seen.get('target_conditions'), seen.get('target_gaps'))
        return rows[0]['ref']

    seen = await tools.observe()
    assert (await tools.click(target(seen, 'Send later option'), field='send_type'))['field_verified'] is True
    seen = await tools.observe()
    assert not seen.get('target_gaps') and seen['target_conditions']['schedule_datetime'] == ['OPEN_THE_SCHEDULE_DATE_FIELD']
    assert (await tools.click(target(seen, 'date and time field'), field='schedule_datetime'))['ok']
    seen = await tools.observe()
    assert seen['target_conditions']['schedule_datetime'] == ['PICKER_OPEN_SET_APPROVED_DAY_HOUR_MINUTE_THEN_CONFIRM']
    picker = target(seen, 'open date/time picker')
    inside = (await tools.observe(within=picker))['elements']
    two = next(row['ref'] for row in inside if row.get('name') == '2')
    hour, minute = [row['ref'] for row in inside if row.get('tag') == 'input']
    assert (await tools.click(two, field='schedule_datetime'))['ok']
    assert (await tools.type_text(hour, '16', field='schedule_datetime'))['ok']
    assert (await tools.type_text(minute, '00', field='schedule_datetime'))['ok']
    refused = await tools.type_text(hour, '17', field='schedule_datetime')  # only approved values
    assert refused['ok'] is False and refused['dispatched'] is False
    seen = await tools.observe()
    confirmed = await tools.click(target(seen, 'confirm the picked date and time'), field='schedule_datetime')
    assert confirmed['field_verified'] is True, confirmed
    proof = sms.last_readbacks['schedule']
    assert proof['fields'] == {'send_type': True, 'schedule_datetime': True}
    assert proof['timezone']['matched'] is False and proof['timezone']['deferred_to_preview'] is True
    assert await browser.page.evaluate('window.publishClicks') == 0 and claims == [0]
    # The deferred timezone must then be displayed and matched at Preview.
    preview = {'stage': 'preview', 'stage_visible': True, 'prior_verified_fields': {
        name: True for name in ('campaign_name', 'tag', 'audience_type', 'include_audience', 'channel', 'sender_id',
                                'custom_domain', 'template', 'template_id', 'send_type', 'schedule_datetime')}}
    shown = {'campaign_name': {'displayed': True, 'matched': True}}
    assert not verified_stage({**preview, 'preview': shown})
    assert verified_stage({**preview, 'preview': {**shown, 'timezone': {'displayed': True, 'matched': True}}})
    assert not verified_stage({**preview, 'preview': {**shown, 'timezone': {'displayed': True, 'matched': False}}})


@pytest.mark.asyncio
async def test_live_shaped_gallery_icon_search_text_cards_and_hover_menu_in_chromium(local_browser):
    """Live 5b28d3a1/d81978dd: the browse region was never offered (the gallery's common container also held
    Channel and Sender ID), card text was not observable, and the icon-only search had no name."""
    browser = local_browser
    sms, claims = await chromium_executor(browser)
    await browser.page.evaluate(LIVE_GALLERY + '(' + json.dumps(PAYLOAD.model_dump()) + ')')
    sms.stage = 'content'
    sms.last_readbacks['content'] = (await sms.readback())
    tools = sms.capabilities
    seen = await tools.observe()
    browse = [row['ref'] for row in seen['owned_targets'] if row['field'] == 'template' and row['part'] == 'browse']
    assert browse, seen['owned_targets']
    # The gallery's common container holds Channel/Sender ID: the earlier whole-region rule offered nothing.
    assert await browser.page.evaluate('(q=>!!document.querySelector(q).querySelector("select"))('
                                       + json.dumps(sms.capability_template_state['gallery_region']) + ')')
    for ref in browse:  # no browse part contains another field's control
        assert not await browser.page.evaluate('(q=>!!document.querySelector(q).querySelector("select"))('
                                               + json.dumps(tools.refs[ref]['selector']) + ')')
    icon = next(row for row in seen['elements'] if row.get('icon_hint') == 'search')
    handlers = (await tools.inspect(icon['ref']))['event_handlers']['handlers']
    assert any(row['level'] >= 1 and 'click' in row['events'] for row in handlers)  # the glyph's parent listens
    # Plain card text is readable on request: not on page 1, then found after paging a list item.
    empty = await tools.observe(query=PAYLOAD.template)
    assert not empty['elements']
    search_regions = [row for row in empty['owned_targets'] if row['field'] == 'template' and row['part'] == 'browse'
                      and any(icon['icon_hint'] == 'search' for icon in row.get('icon_candidates', []))]
    assert len(search_regions) == 1
    search_icons = [row for row in search_regions[0]['icon_candidates'] if row['icon_hint'] == 'search']
    assert len(search_icons) == 1 and search_icons[0]['in_viewport']
    repeated = await tools.observe(query=PAYLOAD.template)
    assert repeated['unchanged'] and repeated['owned_targets'] == empty['owned_targets']
    page_two = next(row['ref'] for row in (await tools.observe(within=browse[-1]))['elements'] if row.get('name') == '2')
    paged = await tools.click(page_two, field='template', approach='content-template-browse')
    assert paged['ok'] and paged['page_changed'] and not tools.ledger
    found = await tools.observe(query=PAYLOAD.template)
    assert [row['kind'] for row in found['elements'] if row.get('matches_payload') == ['template']] == ['text']
    # The icon-only search: click the glyph (handled by its parent) and type the approved name.
    assert (await tools.click(search_icons[0]['ref'], field='template', approach='content-template-search'))['ok']
    seen = await tools.observe()
    search = ref_for(seen, tag='input', name='Search')
    typed = await tools.type_text(search, PAYLOAD.template, field='template', approach='content-template-search')
    assert typed['ok'] and typed['entered_text'] == 'exact_approved' and not typed['field_verified']
    # The card menu is painted only on hover: refused while concealed, usable after hovering the card text.
    seen = await tools.observe()
    menu = next((row for row in seen['owned_targets'] if row['field'] == 'template' and row['part'] == 'widget'
                 and row.get('name') == 'more_vert'), None)
    assert menu, (seen['owned_targets'], seen.get('target_conditions'), sms.capability_template_state['binding_checks'])
    assert next(row for row in seen['elements'] if row['ref'] == menu['ref']).get('concealed') is True
    hidden = await tools.click(menu['ref'], field='template')
    assert hidden['code'] == 'SMS_TARGET_NOT_VISIBLE' and hidden['dispatched'] is False
    name = next(row['ref'] for row in (await tools.observe(query=PAYLOAD.template))['elements']
                if row.get('kind') == 'text' and row.get('matches_payload') == ['template'])
    assert (await tools.hover(name))['ok']
    seen = await tools.observe()
    menu = next(row['ref'] for row in seen['owned_targets'] if row['field'] == 'template' and row['part'] == 'widget'
                and row.get('name') == 'more_vert')
    opened = await tools.click(menu, field='template')
    assert opened.get('overlays_open', 0) >= 1, opened
    seen = await tools.observe()
    use = next(row['ref'] for row in seen['owned_targets'] if row['field'] == 'template' and row['part'] == 'commit')
    selected = await tools.click(use, field='template', approach='content-template-search')
    assert selected['field_verified'] is True and await browser.page.evaluate('window.useClicks') == 1
    assert claims == [0]
    summary = tools.progress_summary()
    assert summary['recent_calls'] and {'browser_hover', 'browser_type'} <= {row['tool'] for row in summary['recent_calls']}


@pytest.mark.asyncio
async def test_nested_scroll_container_positions_and_untried_exploration_in_chromium(local_browser):
    """The Doer never scrolled in live runs; nested containers and remaining range are now observable."""
    browser = local_browser
    sms, _ = await chromium_executor(browser)
    await browser.page.evaluate("""document.body.style.margin = '0'; document.body.innerHTML =
      '<div id="app" style="height:100vh;overflow:hidden"><div id="main" style="height:100%;overflow:auto">' +
      '<div style="height:3000px;position:relative"><h2>Setup</h2>' +
      '<button id="far" style="position:absolute;top:2500px">Far</button></div></div></div>'; true""")
    tools = sms.capabilities
    seen = await tools.observe()
    container = next(row for row in seen['elements'] if row.get('kind') == 'scrollable')
    assert container['scroll'] == {'top': 0, 'max': await browser.page.evaluate(
        "(m=>m.scrollHeight-m.clientHeight)(document.querySelector('#main'))")}
    assert seen['page_scroll']['max_y'] == 0
    moved = await tools.scroll(delta_y=600)  # the page does not scroll: its single main container does
    assert moved['scrolled_element'] == 'container' and moved['moved'] and moved['position'] == 600
    assert moved['remaining_down'] == container['scroll']['max'] - 600
    far = next(row['ref'] for row in seen['elements'] if row.get('tag') == 'button')
    into = await tools.scroll(far)
    assert into['target_in_viewport'] is True and into['target_was_in_viewport'] is False and into['moved']
    end = await tools.scroll(container['ref'], delta_y=2000)
    assert end.get('remaining_down') == 0, end
    stuck = await tools.scroll(container['ref'], delta_y=500)
    assert stuck['moved'] is False and 'note' in stuck
    again = await tools.observe()
    repeat = await tools.observe()
    assert repeat['unchanged'] is True and 'browser_screenshot' in repeat['untried_on_this_page']
    assert again['ok'] and tools.progress_summary()['repeated_identical_calls'] >= 1


@pytest.mark.asyncio
async def test_doer_screenshot_survives_icon_font_glyphs_and_running_animations_in_chromium(local_browser):
    """Live 5b28d3a1/d81978dd/eb1b5fe4: every Doer screenshot was refused (generated icon content and
    running animations), so visual exploration was impossible."""
    browser = local_browser
    sms, _ = await chromium_executor(browser)
    await browser.page.evaluate(r"""(() => {
      document.head.insertAdjacentHTML('beforeend', `<style>
        .nxticon-search{display:inline-block;width:20px;height:20px}
        .nxticon-search::before{content:"\\e900";font-family:nxticon}
        @keyframes pulse{from{transform:scale(1)}to{transform:scale(1.2)}}
        .chat-bubble{position:fixed;right:8px;bottom:8px;width:60px;height:30px;animation:pulse 1s infinite alternate}</style>`);
      document.querySelector('form').insertAdjacentHTML('beforeend', '<i class="nxticon-search"></i>');
      document.body.insertAdjacentHTML('beforeend', '<div class="chat-bubble"></div>');
    })()""")
    content, _ = await sms.capabilities.screenshot()
    metadata = json.loads(content[0]['text'])
    assert metadata['ok'] is True and content[1]['image_url']['url'].startswith('data:image/png;base64,')
    kinds = [row['agent_execution'] for row in browser.trace.events if 'agent_execution' in row]
    isolated = [row for row in kinds if row['kind'] == 'sms_doer_crop_isolated']
    assert isolated and isolated[0]['generated_content_hidden'] is False  # icons stay visible; animations paused


# Live 9e7ddaaa and the operator's screenshots: the search glyph toggles a text input (with a clear icon)
# beside Category; results filter only after Enter; the card is an sms-template-thumbnail whose Material
# menu button is painted on hover; the menu lists Use, Edit and Duplicate as mat-mdc-menu-item buttons.
LIVE_GALLERY_TOGGLE = LIVE_GALLERY.replace(
    """  document.querySelector('.search-box').addEventListener('click', () => {
    document.querySelector('#slot').innerHTML = '<input type="text" placeholder="Search">';
    document.querySelector('#slot input').addEventListener('input', e => { filter = e.target.value; pageNumber = 1; render(); });
  });""",
    """  document.querySelector('.search-box').addEventListener('click', () => {
    const slot = document.querySelector('#slot');
    if (slot.innerHTML) { slot.innerHTML = ''; filter = ''; render(); return; }  // the glyph toggles search closed
    slot.innerHTML = '<input type="text"><i class="nxticon-close" style="display:inline-block;width:16px;height:16px"></i>';
    slot.querySelector('input').addEventListener('keydown', e => {
      if (e.key === 'Enter') { filter = e.target.value; pageNumber = 1; render(); } });
  });""").replace('class="card"', 'class="card sms-template-thumbnail"').replace(
    """<div role="menu" style=""", """<div role="menu" id="mat-menu-panel-1" style=""").replace(
    """<button type="button" role="menuitem">Use</button></div>`;""",
    """<button type="button" role="menuitem" class="mat-mdc-menu-item"><span class="mat-mdc-menu-item-text">Use</span></button>
          <button type="button" role="menuitem" class="mat-mdc-menu-item"><span class="mat-mdc-menu-item-text">Edit</span></button>
          <button type="button" role="menuitem" class="mat-mdc-menu-item"><span class="mat-mdc-menu-item-text">Duplicate</span></button></div>`;
        dots.setAttribute('aria-controls', 'mat-menu-panel-1');""")


@pytest.mark.asyncio
async def test_live_9e7ddaaa_search_toggle_enter_hover_menu_use_in_chromium(local_browser):
    """Live 9e7ddaaa: five glyph clicks opened and closed the search input, which was never an owned target,
    so browser_type never followed. The revealed input is now the owned gallery search."""
    assert LIVE_GALLERY_TOGGLE.count('mat-mdc-menu-item-text') == 3 and 'keydown' in LIVE_GALLERY_TOGGLE
    browser = local_browser
    sms, claims = await chromium_executor(browser)
    await browser.page.evaluate(LIVE_GALLERY_TOGGLE + '(' + json.dumps(PAYLOAD.model_dump()) + ')')
    sms.stage = 'content'
    sms.last_readbacks['content'] = (await sms.readback())
    tools = sms.capabilities
    seen = await tools.observe()
    icon = next(row['ref'] for row in seen['owned_targets'] if row['field'] == 'template' and row['part'] == 'browse'
                for row in row.get('icon_candidates', ()) if row['icon_hint'] == 'search')
    assert (await tools.click(icon, field='template', approach='content-template-gallery-search'))['ok']
    # Observing with a text query, as the live Doer did, still names the opened search input and what it awaits.
    seen = await tools.observe(query=PAYLOAD.template)
    search = next(row['ref'] for row in seen['owned_targets'] if row['field'] == 'template' and row['part'] == 'search')
    assert 'TEMPLATE_SEARCH_OPEN_TYPE_APPROVED_NAME' in seen['target_conditions']['template']
    early = await tools.key('Enter', search, field='template')  # Enter needs the exact approved text first
    assert early['code'] == 'SMS_KEY_NOT_SAFE_FOR_BOUND_CONTROL' and early['dispatched'] is False
    typed = await tools.type_text(search, PAYLOAD.template, field='template', approach='content-template-gallery-search')
    assert typed['ok'] and typed['entered_text'] == 'exact_approved'
    assert not (await tools.observe(query=PAYLOAD.template))['target_conditions']['template'] == []
    named = await tools.observe(query=PAYLOAD.template)
    assert named['target_conditions']['template'] == ['APPROVED_NAME_ENTERED_PRESS_ENTER_THEN_OBSERVE_RESULTS']
    entered = await tools.key('Enter', search, field='template', approach='content-template-gallery-search')
    assert entered['ok'] and entered['page_changed']
    assert await browser.page.evaluate("document.querySelectorAll('.card').length") == 1
    # Live c5e9faee: the exact card's menu was owned but unnamed; the model now sees what it is and what to do.
    seen = await tools.observe(query=PAYLOAD.template)
    assert seen['target_conditions']['template'] == ['EXACT_CARD_FOUND_CLICK_ITS_THREE_DOT_MENU_TARGET']
    menu = next(row for row in seen['owned_targets'] if row['field'] == 'template'
                and row.get('purpose', '').startswith('three-dot menu of the exact approved card'))
    assert 'click it with field=template' in menu['purpose']
    # Live eb174a55: after a no-op hover the repeated observation pointed only at exploration. With a named
    # condition it now says to take the listed action.
    repeat = await tools.observe(query=PAYLOAD.template)
    assert repeat['unchanged'] is True and repeat['target_conditions'] == seen['target_conditions']
    assert 'target_conditions name the next action on a listed owned target: take it.' in repeat['note']
    # Hover the concealed menu location directly (top right of the card), then open the menu and click Use.
    assert menu.get('concealed') is True
    assert (await tools.hover(menu['ref']))['ok']
    opened = await tools.click(menu['ref'], field='template', approach='content-template-gallery-search')
    assert opened['ok'] and opened['overlays_open'] >= 1
    seen = await tools.observe()
    assert seen['target_conditions']['template'] == ['USE_AVAILABLE_CLICK_USE_TARGET']
    use = next(row['ref'] for row in seen['owned_targets'] if row['field'] == 'template' and row['part'] == 'commit'
               and row['purpose'].startswith('Use in the exact card menu'))
    selected = await tools.click(use, field='template', approach='content-template-gallery-search')
    assert selected['field_verified'] is True and await browser.page.evaluate('window.useClicks') == 1
    assert claims == [0]
