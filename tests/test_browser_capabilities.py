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


PAYLOAD = SMSPreviewPayload.model_validate_json(Path('modules/sms/payload.json').read_bytes())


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
async def test_obstructed_fill_is_refused_with_diagnosable_facts_in_chromium(local_browser):
    """Live b7bf9faa: three identical fills were refused as obstructed by an unidentified div."""
    browser = local_browser
    sms, claims = await chromium_executor(browser)
    tools = sms.capabilities
    await browser.page.evaluate("""document.body.insertAdjacentHTML('beforeend',
        '<div id="veil" style="position:fixed;inset:0;z-index:999"></div>'); true""")
    seen = await tools.observe()
    name = next(row['ref'] for row in seen['owned_targets'] if row['field'] == 'campaign_name')
    first = await tools.type_text(name, PAYLOAD.campaign_name, field='campaign_name')
    assert first['code'] == 'SMS_TARGET_OBSTRUCTED' and first['dispatched'] is False
    assert first['obstruction'] == {'scope': 'page', 'same_field_container': False, 'modal': False,
                                    'fixed_layer': True, 'viewport_coverage_percent': 100, 'has_text': False,
                                    'interactive': False}
    assert 'repeated_refusal' not in first
    again = await tools.type_text(name, PAYLOAD.campaign_name, field='campaign_name')
    assert again['repeated_refusal'] is True
    inspected = await tools.inspect(name)
    assert inspected['hit_test_ok'] is False and inspected['obstructed_by']['fixed_layer'] is True
    await browser.page.evaluate("document.querySelector('#veil').remove()")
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
