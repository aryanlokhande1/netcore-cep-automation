import json
import os
from datetime import datetime
from typing import get_args
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from deep_agents.offline import SyntheticChatModel
from modules.sms.contract import SMSPreviewPayload
from modules.sms.executor import CAPABILITIES, STAGES
from modules.sms.skill import TASK_PROMPT, load_skill, load_strategy
from modules.sms.workflow import preview_claim, run_campaign_doer, run_stage_doer
from modules.whatsapp.contract import V2Stop


class SMSModelDouble(SyntheticChatModel):
    def _generate(self, messages, **kwargs):
        assert next(message.content for message in messages if isinstance(message, HumanMessage)) == TASK_PROMPT
        system = next(message for message in messages if isinstance(message, SystemMessage)).text
        requested = json.loads(system.split('SMS stage context ', 1)[1].splitlines()[0])
        previous = [message for message in messages if isinstance(message, ToolMessage)]
        fields = requested['fields_in_order']
        if any(not json.loads(message.content).get('ok') for message in previous):
            name, args = 'SMSStageReport', {'complete': False}
        elif not fields and 'observe_sms_stage' in self.bound_tool_names and len(previous) < 2:
            name, args = 'observe_sms_stage', {'approach': ('semantic', 'dom')[len(previous)]}
        elif len(previous) >= len(fields):
            name, args = 'SMSStageReport', {'complete': True}
        else:
            field = fields[len(previous)]
            name = next(action for stage, action, key in CAPABILITIES if stage == requested['stage'] and field == key)
            assert name in self.bound_tool_names
            args = {'field': field}
        self.calls += 1
        call = {'name': name, 'args': args, 'id': uuid4().hex, 'type': 'tool_call'}
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content='', tool_calls=[call]))])


class ContinuousSMSModelDouble(SyntheticChatModel):
    open_entry: bool = True
    dom_tag: bool = False
    visual_tag: bool = False
    semantic_next: bool = False
    incomplete_after_tag_miss: bool = False

    def _generate(self, messages, **kwargs):
        assert next(message.content for message in messages if isinstance(message, HumanMessage)) == TASK_PROMPT
        plan = [('open_sms_campaign', {})] if self.open_entry else []
        for stage, fields in STAGES.items():
            for field in fields:
                if field == 'tag' and self.dom_tag:
                    plan.extend((('set_sms_field', {'field': 'tag'}), ('inspect_sms_tag', {}), ('select_sms_tag_dom', {})))
                    continue
                if field == 'tag' and self.visual_tag:
                    plan.extend((('set_sms_field', {'field': 'tag'}), ('view_sms_tag_popup', {}),
                                 ('click_sms_tag_add', {'y': 40}), ('view_sms_tag_popup', {}),
                                 ('click_sms_tag_add', {'y': 80})))
                    continue
                action = next(action for candidate, action, key in CAPABILITIES if (candidate, key) == (stage, field))
                plan.append((action, {'field': field}))
            if stage != 'preview':
                plan.append(('advance_sms_stage', {}))
                if stage == 'setup' and self.semantic_next:
                    plan.append(('advance_sms_stage', {'approach': 'semantic'}))
        previous = [message for message in messages if isinstance(message, ToolMessage)
                    and message.name != 'SMSStageReport']
        index = len(previous)
        last = previous[-1].content if previous else '{}'
        if isinstance(last, list):
            assert any(item['type'] == 'image_url' for item in last)
            last = next(item['text'] for item in last if item['type'] == 'text')
        last = json.loads(last)
        recovery_miss = (self.dom_tag or self.visual_tag) and last.get('code') == 'SMS_TAG_OWNED_EXISTING_OPTION_UNVERIFIED'
        if (self.incomplete_after_tag_miss and recovery_miss
                and sum(isinstance(message, HumanMessage) for message in messages) == 1):
            self.calls += 1
            return ChatResult(generations=[ChatGeneration(message=AIMessage(
                content='', response_metadata={'status': 'incomplete'}))])
        transition_miss = self.semantic_next and last.get('code') == 'SMS_TRANSITION_CONTROL_NOT_BOUND'
        blocked = last.get('ok') is False and not (recovery_miss or transition_miss or
                  self.visual_tag and last.get('code') == 'SMS_TAG_VISUAL_CASE_MISMATCH')
        name, arguments = (plan[index] if index < len(plan) and not blocked
                           else ('SMSStageReport', {'complete': not blocked}))
        if transition_miss and sum(isinstance(message, HumanMessage) for message in messages) == 1:
            name, arguments = 'SMSStageReport', {'complete': False}
        if name == 'click_sms_tag_add':
            scale = last['width'] / 228
            arguments = {'screenshot_id': last['screenshot_id'], 'x': 110 * scale, 'y': arguments['y'] * scale}
        assert name in self.bound_tool_names
        assert 'read_sms_stage' not in self.bound_tool_names
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content='', tool_calls=[
            {'name': name, 'args': arguments, 'id': uuid4().hex, 'type': 'tool_call'}]))])


FIXTURE = r'''(payload=>{
 const select = (label, wanted) => `<label>${label}<select><option value="none">--</option><option value="exact">${wanted}</option></select></label>`;
 const radio = label => `<label><input type="radio">${label}</label>`;
 const button = (name, more='') => `<button type="button" ${more}>${name}</button>`;
 const el = key => `${payload[key]}`;
 const advancing = button('Next Step','data-action="advance"');
 const tags = payload.custom_tags ? `<div><div><div><div><mat-label>Add tags</mat-label></div></div></div>
   <mat-chip-grid></mat-chip-grid><input role="combobox" aria-haspopup="listbox"
     aria-expanded="false" data-action="tag-open"></div>` : select('Add tags',el('tag'));
 const setupNext = payload.semantic_next ?
   `<span id="next-label" hidden>Next Step</span><button type="button" aria-labelledby="next-label" data-action="advance">→</button>` : advancing;
 const setup = `<label>Campaign name<input></label>${tags}${radio('GA tracking')}${payload.header_next?'':setupNext}`;
 const audience = `${radio(el('audience_type'))}${select('Included audience',el('include_audience'))}${radio('Exclude')}${advancing}`;
 const card = id => `<article data-template-id="${id}" aria-label="${el('template')}">
   <h3>${el('template')}</h3>${button('⋮','aria-label="More options" class="more" data-action="menu"')}
   ${button('Use','hidden data-action="use"')}</article>`;
 const content = `${select('Channel',el('channel'))}${select('Sender ID',el('sender_id'))}${select('Custom domain',el('custom_domain'))}
   <div id="selected"></div>${advancing}<div style="height:900px"></div>${card(19)}${card(payload.template_id)}`;
 const schedule = `${radio(el('send_type'))}<label>Date<input type="date"></label><label>Time<input type="time"></label>
   ${payload.view_timezone ? `<label>Timezone<select><option>${el('view_timezone')}</option></select></label>`:''}${radio('Frequency cap')}
   ${button('Apply','data-action="apply"')}<section aria-label="Schedule summary"></section>${button('Preview','data-action="preview"')}`;
 const preview = `<dl>${[['Campaign name','campaign_name'],['Tag','tag'],['Audience mode','audience_type'],
   ['Included audience','include_audience'],['Channel','channel'],['Sender ID','sender_id'],['Custom domain','custom_domain'],
   ['Template','template'],['Template ID','template_id'],['Send mode','send_type'],['Scheduled datetime','schedule_datetime'],
   ['Timezone','timezone']].map(([label,key])=>`<dt>${label}</dt><dd>${el(key)}</dd>`).join('')}
   <dt>Campaign ID</dt><dd>91458</dd></dl>${button('Save & Publish','data-action="prohibited"')}`;
 const steps = [['Setup',setup],['Audience',audience],['Content',content],['Schedule',schedule],['Preview',preview]];
 let step=0; window.smsActions=[]; window.tagOpenClicks=0; window.tagPickClicks=0;
 document.addEventListener('pointermove',event=>{window.smsPointer=[event.target.closest('article')?.dataset.templateId??null,
   event.clientX,event.clientY]});
 const render = ()=>{document.body.innerHTML=step===0 ?
   `<h1>Setup</h1>${payload.header_next?`<header>${button('Finish Later','data-action="prohibited"')}${advancing}</header>`:''}
   <form>${steps[0][1]}</form>` :
   payload.destination_panel ? `<nav><button aria-current="step">${step+1}. ${steps[step][0]}</button></nav>` +
       `<div role="tabpanel">${steps[step][1]}</div>` :
       `<main><h1>${steps[step][0]}</h1>${steps[step][1]}</main>`;
   document.querySelector('main,form,[role=tabpanel]').style.cssText='display:grid;gap:8px;justify-items:start';
   window.scrollTo(0,0);
 };
 const styles=document.createElement('style');
 styles.textContent='article .more {visibility:hidden} article:hover .more {visibility:visible} article {border:1px solid black}';
 document.head.append(styles);
 document.addEventListener('click',event=>{
   const action=event.target.dataset.action;
   if (!action) return;
   if (action==='tag-open') {
     if (++window.tagOpenClicks===1 && payload.tag_open_miss) return;
     event.target.setAttribute('aria-controls','tag-options');
     event.target.setAttribute('aria-expanded','true');
     let option=payload.child_tag_action
       ? `<mat-option role="option"><span>${el('tag')}</span><button type="button" data-action="tag-pick">+</button></mat-option>`
       : `<mat-option role="option" data-action="tag-pick">${el('tag')}</mat-option>`;
     if(payload.glyph_tag)option=`<mat-option role="option" style="display:block;width:300px;height:40px">
       <span>${el('tag')}</span><mat-icon data-action="tag-pick"${payload.glyph_aria_hidden?' aria-hidden="true"':''} style="display:inline-block;margin-left:220px">add</mat-icon></mat-option>`;
     if(payload.dom_tag)option=`<div style="height:40px"><span>Test</span><button
       style="position:absolute;left:80px;top:6px;width:20px" type="button" data-action="prohibited">+</button></div>
       <div style="height:40px"><span>${el('tag')}</span><button
       style="position:absolute;left:80px;top:46px;width:20px" type="button" data-action="tag-pick">+</button></div>`;
     if(payload.nested_tag)option=`<div role="listbox">${option}</div>`;
     document.body.insertAdjacentHTML('beforeend',`<div id="tag-options" role="listbox">${option}</div>`);
     if(payload.dom_tag)document.querySelector('#tag-options').style.cssText=
       'position:fixed;left:20px;top:190px;width:180px;background:white;z-index:1000';
     return;
   }
   if (action==='tag-pick') {
     window.tagPickClicks++;
     document.querySelector('mat-chip-grid').innerHTML=`<mat-chip-row>${el('tag')}</mat-chip-row>`;
     document.querySelector('#tag-options').remove();
     document.querySelector('[role=combobox]').setAttribute('aria-expanded','false');
     return;
   }
   const card=event.target.closest('article');
   window.smsActions.push([action,card?.dataset.templateId ?? null]);
   if (action==='advance'||action==='preview') {step++;
     if(payload.destination_panel && step===1){document.body.textContent='Loading'; setTimeout(render,2900);}
     else render();
   }
   if (action==='menu') card.querySelector('[data-action=use]').hidden=false;
   if (action==='use') { const selected=document.getElementById('selected');
     selected.dataset.selectedTemplateId=card.dataset.templateId;
     selected.textContent=card.getAttribute('aria-label'); }
   if (action==='apply') { const date=document.querySelector('input[type=date]').value;
     const time=document.querySelector('input[type=time]').value;
     document.querySelector('[aria-label="Schedule summary"]').textContent=`${date}T${time}:00+05:30`; }
 });
 render();
})(PAYLOAD)'''


@pytest.mark.asyncio
@pytest.mark.parametrize('prior_claim', [False, True])
async def test_campaign_never_opens_scope_with_pending_payload_approval(tmp_path, monkeypatch, prior_claim):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from app.trace import Trace
    from modules.sms import workflow
    from modules.sms.executor import SMSExecutor
    from modules.sms.preflight import Preflight
    from modules.whatsapp import reconciliation

    payload = SMSPreviewPayload.model_validate({name: get_args(field.annotation)[0]
                                                for name, field in SMSPreviewPayload.model_fields.items()})
    browser = SimpleNamespace(trace=Trace(), page=None, navigate=AsyncMock())
    run = Preflight(30, payload=payload, digest='d' * 64, campaign_iteration=1)
    decision = AsyncMock(return_value='timeout')
    monkeypatch.setattr(run, 'operator_seconds', lambda browser: 30)
    monkeypatch.setattr(run, 'console', lambda browser: SimpleNamespace(confirm_sms_payload=decision))
    monkeypatch.setattr(workflow, 'PRIVATE_STATE', tmp_path / 'private')
    monkeypatch.setattr(workflow, 'verify_future_schedule', lambda *_, **__: None)
    monkeypatch.setattr(SMSExecutor, 'protect',
                        AsyncMock(return_value=('target', 'session', 1, 2, 'frame', 'loader')))
    claim = workflow.preview_claim_path(workflow.PRIVATE_STATE, payload)
    if prior_claim:
        claim.parent.mkdir(parents=True)
        claim.write_text('previous attempt', encoding='utf-8')
        reconcile = AsyncMock(return_value={'status': 'CAMPAIGN_NAME_ALREADY_USED'})
    else:
        reconcile = AsyncMock(side_effect=AssertionError('New SMS creation must skip name lookup'))
    monkeypatch.setattr(reconciliation, 'reconcile_campaign', reconcile)
    scope = Mock()
    model = Mock()
    doer = AsyncMock()
    monkeypatch.setattr(workflow, 'open_step', scope)
    monkeypatch.setattr(workflow, 'openai_model', model)
    monkeypatch.setattr(workflow, 'run_campaign_doer', doer)

    result = await run(browser, object(), tmp_path, settings=None, budget=None)

    if prior_claim:
        reconcile.assert_not_awaited()
        decision.assert_not_awaited()
        assert result['status'] == 'PRIOR_SMS_PREVIEW_REQUIRES_READ_ONLY_RECONCILIATION'
        assert result['failure']['owner'] == 'uncertain_write'
        assert claim.read_text(encoding='utf-8') == 'previous attempt'
    else:
        reconcile.assert_not_awaited()
        decision.assert_awaited_once()
        assert result['status'] == 'SMS_PAYLOAD_APPROVAL_TIMEOUT'
        assert result['failure']['owner'] == 'authorization'
        assert result['payload_approval']['accepted'] is False
    assert result['campaign_mutations_dispatched'] == 0
    assert result['preview_dispatched'] is False
    scope.assert_not_called()
    model.assert_not_called()
    doer.assert_not_awaited()
    browser.navigate.assert_not_awaited()


def test_preview_claim_blocks_duplicate_dispatch(tmp_path, monkeypatch):
    from app.trace import Trace
    from modules.sms import workflow

    monkeypatch.setattr(workflow, 'verify_future_schedule', lambda *_, **__: None)
    payload = SMSPreviewPayload.model_validate({name: get_args(field.annotation)[0]
                                                for name, field in SMSPreviewPayload.model_fields.items()})
    trace = Trace()
    preview_claim(tmp_path, payload, 'd' * 64, trace)
    with pytest.raises(V2Stop, match='PRIOR_SMS_PREVIEW_REQUIRES_READ_ONLY_RECONCILIATION'):
        preview_claim(tmp_path, payload, 'd' * 64, Trace())


@pytest.mark.asyncio
@pytest.mark.skipif(os.getenv('RUN_SMS_DOM_FIXTURE') != '1', reason='Explicit loopback Chromium test')
@pytest.mark.parametrize(('view_timezone', 'expected_stop', 'custom_tags'), [
    ('Asia/Calcutta', None, False),
    ('Asia/Calcutta', None, True),
    ('Asia/Colombo', 'SMS_SCHEDULING_TIMEZONE_MISMATCH', False),
    (None, 'SMS_SCHEDULING_TIMEZONE_UNVERIFIED', False),
])
async def test_sms_model_harness_through_preview_in_headed_chromium(monkeypatch, view_timezone, expected_stop, custom_tags):
    from app.browser_mcp_client import StepTools, open_step
    from app.config import Config, OriginPolicy
    from app.trace import Trace
    from browser.protected_tabs import bind_confirmed_primary_tab
    from browser.stagehand_client import StagehandClient
    from deep_agents.permissions import InferenceBudget
    from modules.sms.executor import SMSExecutor, SMSObserver
    from modules.sms.vision import sms_screenshot
    from modules.sms import workflow
    from test_whatsapp_navigation_repair import navigation_server

    trace = Trace()
    trace.enable_agent_trace()
    payload = SMSPreviewPayload.model_validate({name: get_args(field.annotation)[0]
                                                for name, field in SMSPreviewPayload.model_fields.items()})
    model = ContinuousSMSModelDouble(open_entry=False)
    budget = InferenceBudget(20)
    claims = []
    monkeypatch.setattr(workflow, 'verify_future_schedule', lambda *_, **__: None)
    with navigation_server('valid') as server:
        browser = StagehandClient(Config(os.environ['CHROMIUM_EXECUTABLE_PATH'], headless=False,
            login_url='about:blank', expected_host='127.0.0.1', max_actions=300, timeout_seconds=90),
            OriginPolicy({server.origin}), trace, fixture=True)
        try:
            await browser.start()
            await browser.page.goto(server.dashboard)
            await browser.page.evaluate(FIXTURE.replace('PAYLOAD', json.dumps(
                {**payload.model_dump(), 'view_timezone': view_timezone, 'custom_tags': custom_tags})))
            executor = SMSExecutor(browser, bind_confirmed_primary_tab(browser), payload, route=server.dashboard,
                                   clock=lambda: datetime.fromisoformat('2026-11-24T16:00:00+05:30'))
            executor.early_progression_approved = True
            if not expected_stop:
                scope = StepTools('doer', 'setup', frozenset({'observe_sms_stage'}))
                async with open_step(executor, scope, task_doer=True) as client:
                    assert list(client.tools) == ['observe_sms_stage']
                    probe_model = SMSModelDouble()
                    assert await run_stage_doer(probe_model, executor, client, trace, budget, read_only=True)
                    assert probe_model.calls == 3
                observer = SMSObserver(executor, tag_investigation=True)
                scope = StepTools('observer', 'setup', frozenset({'inspect_sms_tag'}))
                async with open_step(observer, scope, independent_observer=True) as client:
                    tag = await client.read('inspect_sms_tag')
                assert tag['complete']
                expected_control = 'input' if custom_tags else 'select'
                assert tag['controls'][0]['tag'] == expected_control
                assert expected_control in {item['tag'] for item in tag['nearby_controls'][0]['controls']}
                assert tag['binding_kind'] == ('chip_combobox' if custom_tags else 'native_select')
                assert tag['native_binding_found'] is not custom_tags
                if custom_tags:
                    checks = tag['binding_checks']
                    assert checks['effective_text_type'] and not checks['legacy_explicit_text_type']
                    assert checks['setup_form_owner'] and checks['chip_grid_owner'] and checks['target_fresh']
                    assert checks['initial_binding'] and not checks['popup_owned'] and not checks['exact_option_visible']
                    scope = StepTools('doer', 'setup', frozenset({'inspect_sms_tag'}))
                    async with open_step(executor, scope, task_doer=True) as client:
                        assert list(client.tools) == ['inspect_sms_tag']
                        assert (await client.read('inspect_sms_tag'))['binding_checks'] == checks
                assert executor.mutation_count == 0
                assert (await sms_screenshot(observer)).startswith(b'\x89PNG\r\n\x1a\n')
                await browser.page.evaluate("""(() => {
                    const host = document.body.appendChild(document.createElement('div'));
                    host.id = 'closed-crop-fixture';
                    host.attachShadow({mode:'closed'}).textContent = 'Private fixture';
                })()""")
                assert await sms_screenshot(observer) is None
                denial = [e['agent_execution'] for e in trace.events if
                          e.get('agent_execution', {}).get('code') == 'SMS_PIXEL_SCOPE_UNVERIFIED'][-1]
                assert (denial['complete'], denial['unknown_roots'], denial['denied_roots']) == (True, 0, 1)
                await browser.page.evaluate("document.getElementById('closed-crop-fixture').remove()")
                if custom_tags:
                    await browser.page.evaluate("""(() => {
                        const input=document.querySelector('[role=combobox]');
                        input.value='test';
                        input.setAttribute('aria-expanded','true');
                        document.body.insertAdjacentHTML('beforeend',
                          '<div id="unowned-fixture-list" role="listbox"><mat-option role="option">test</mat-option></div>');
                    })()""")
                    tag = await observer.inspect_tag()
                    assert not tag['owned_exact_option_visible'] and not tag['selected_tag_matches_payload']
                    assert not (await observer.executor.readback())['fields']['tag']
                    await browser.page.evaluate("document.querySelector('[role=combobox]').value = ''")
                    scope = StepTools('doer', 'setup', frozenset({'set_sms_field'}))
                    async with open_step(executor, scope, task_doer=True) as client:
                        blocked = await client.read('set_sms_field', {'field': 'tag'})
                    assert blocked['code'] == 'SMS_TAG_OWNED_EXISTING_OPTION_UNVERIFIED'
                    assert executor.mutation_count == 0 and not executor.terminal
                    await browser.page.evaluate("""(() => {
                        document.querySelector('[role=combobox]').setAttribute('aria-expanded','false');
                        document.getElementById('unowned-fixture-list').remove();
                    })()""")
            executor.continuous = True
            executor.payload_approval_ref = 'approved-payload'
            executor.approved_session = (await executor.protect())[:3]
            executor.before_first_write = lambda: None
            executor.before_transition = lambda destination: None
            executor.before_preview = lambda: claims.append(True)
            scope = StepTools('doer', executor.mcp_scope_stage,
                              frozenset(tool.name for tool in executor.registered_tools()))
            async with open_step(executor, scope, task_doer=True) as client:
                assert 'read_sms_stage' not in client.tools
                assert (await client.read('set_sms_field', {'field': 'channel'}))['code'] == 'SMS_ACTION_OUTSIDE_SCOPE'
                with pytest.raises(V2Stop, match='MCP_BROWSER_DISPATCH_FAILED'):
                    await client.read('set_sms_field', {'field': 'campaign_name', 'value': 'unapproved'})
                if expected_stop:
                    with pytest.raises(V2Stop, match=expected_stop):
                        await run_campaign_doer(model, executor, client, trace, budget, load_skill(), load_strategy())
                    assert executor.stage == 'schedule'
                    assert executor.last_readbacks['schedule']['timezone']['displayed_iana'] == view_timezone
                    assert await browser.page.evaluate("Array.from(document.querySelectorAll('input[type=date],input[type=time]'), e=>e.value)") == ['', '']
                    assert claims == []
                    return
                try:
                    await run_campaign_doer(model, executor, client, trace, budget, load_skill(), load_strategy())
                except V2Stop as failure:
                    blocked = [event['agent_execution']['code'] for event in trace.events
                               if event.get('agent_execution', {}).get('kind') == 'sms_task_action_blocked']
                    pointer = await browser.page.evaluate('window.smsPointer ?? null')
                    pytest.fail(f'{failure.code} in {executor.stage}: {await executor.readback()!r}, {blocked!r}, pointer={pointer!r}')
            results = executor.last_readbacks
            assert list(results) == list(STAGES)
            assert all(all(facts['fields'].values()) for facts in results.values())
            assert results['preview']['preview']['campaign_id'] == '91458'
            assert all(value['matched'] for key, value in results['preview']['preview'].items() if key != 'campaign_id')
            assert claims == [True]
            assert await browser.page.evaluate('window.smsActions') == [
                ['advance', None], ['advance', None], ['menu', '16683'], ['use', '16683'],
                ['advance', None], ['apply', None], ['preview', None]]
            assert model.calls == 14
            execution = [event['agent_execution'] for event in trace.events if 'agent_execution' in event]
            assert len([event for event in execution if event['kind'] == 'sms_task_readback']) == 10
            png = await sms_screenshot(executor)
            assert png and png.startswith(b'\x89PNG\r\n\x1a\n'), json.dumps([e['agent_execution'] for e in trace.events
                if e.get('agent_execution', {}).get('kind') == 'sms_teacher_screenshot_unavailable'])
        finally:
            await browser.close()


@pytest.mark.asyncio
@pytest.mark.skipif(os.getenv('RUN_SMS_DOM_FIXTURE') != '1', reason='Explicit loopback Chromium test')
@pytest.mark.parametrize('tag_method', ['owned', 'owned_reopen', 'destination_panel', 'dom', 'dom_incomplete', 'visual'])
async def test_continuous_campaign_doer_owns_mcp_entry_and_all_transitions(monkeypatch, tag_method):
    from app.browser_mcp_client import StepTools, open_step
    from app.config import Config, OriginPolicy
    from app.trace import Trace
    from browser.protected_tabs import bind_confirmed_primary_tab
    from browser.stagehand_client import StagehandClient
    from deep_agents.permissions import InferenceBudget
    from modules.sms.executor import SMSExecutor
    from test_whatsapp_navigation_repair import navigation_server

    trace = Trace(roles=('doer', 'observer', 'teacher'))
    trace.enable_agent_trace()
    payload = SMSPreviewPayload.model_validate({name: get_args(field.annotation)[0]
                                                for name, field in SMSPreviewPayload.model_fields.items()})
    payload = payload.model_copy(update={'tenant': 'tenant'})
    model = ContinuousSMSModelDouble(dom_tag=tag_method.startswith('dom'), visual_tag=tag_method == 'visual',
                                    semantic_next=tag_method == 'dom', incomplete_after_tag_miss=tag_method == 'dom_incomplete')
    claims = []
    first_writes = []
    with navigation_server('valid') as server:
        browser = StagehandClient(Config(os.environ['CHROMIUM_EXECUTABLE_PATH'], headless=False,
            login_url='about:blank', expected_host='127.0.0.1', max_actions=400, timeout_seconds=120),
            OriginPolicy({server.origin}), trace, fixture=True)
        try:
            await browser.start()
            await browser.page.goto(server.dashboard)
            navigate = browser.navigate

            async def navigate_to_fixture(url):
                await navigate(url)
                await browser.page.evaluate(FIXTURE.replace('PAYLOAD', json.dumps(
                    {**payload.model_dump(), 'view_timezone': 'Asia/Calcutta', 'custom_tags': True,
                     'child_tag_action': True, 'nested_tag': tag_method.startswith('owned'),
                     'dom_tag': tag_method.startswith('dom') or tag_method == 'visual', 'tag_open_miss': tag_method == 'owned_reopen',
                     'destination_panel': tag_method == 'destination_panel',
                     'header_next': tag_method.startswith('owned'), 'semantic_next': tag_method == 'dom'})))

            monkeypatch.setattr(browser, 'navigate', navigate_to_fixture)
            executor = SMSExecutor(browser, bind_confirmed_primary_tab(browser), payload,
                                   route=server.dashboard, continuous=True,
                                   clock=lambda: datetime.fromisoformat('2026-11-24T16:00:00+05:30'))
            executor.before_first_write = lambda: first_writes.append(executor.mutation_count)
            executor.before_transition = claims.append
            executor.before_preview = lambda: None
            scope = StepTools('doer', executor.mcp_scope_stage,
                              frozenset(tool.name for tool in executor.registered_tools()))
            async with open_step(executor, scope, task_doer=True) as client:
                assert (await client.read('set_sms_field', {'field': 'tag'}))['code'] == 'SMS_ACTION_OUTSIDE_SCOPE'
                await browser.page.evaluate("document.body.innerHTML = '<main>Loading SMS form</main>'")
                executor.stage = 'setup'
                empty = await client.read('observe_sms_stage', {'approach': 'dom'})
                assert empty['ok'] and not empty['stage_visible'] and empty['fields'] == {}
                assert empty['shape']['visible_landmarks'] == 1
                before = executor.mutation_count
                denied = await client.read('set_sms_field', {'field': 'tag'})
                assert denied['code'] == 'SMS_PAYLOAD_APPROVAL_REQUIRED' and executor.mutation_count == before
                denied_transition = await client.read('advance_sms_stage')
                assert denied_transition['code'] == 'SMS_PAYLOAD_APPROVAL_REQUIRED'
                assert (await client.read('advance_sms_stage', {'approach': 'semantic'}))['code'] == (
                    'SMS_PAYLOAD_APPROVAL_REQUIRED')
                with pytest.raises(V2Stop, match='MCP_BROWSER_DISPATCH_FAILED'):
                    await client.read('advance_sms_stage', {'approach': 'coordinates'})
                assert (await client.read('select_sms_tag_dom'))['code'] == 'SMS_PAYLOAD_APPROVAL_REQUIRED'
                assert (await client.read('click_sms_tag_add', {'screenshot_id': 'none', 'x': 0, 'y': 0}))['code'] == (
                    'SMS_PAYLOAD_APPROVAL_REQUIRED')
                assert executor.stage == 'setup' and executor.mutation_count == before
                assert first_writes == claims == []
                executor.stage = 'entry'
                executor.early_progression_approved = True
                executor.payload_approval_ref = 'approved-payload'
                executor.approved_session = ('stale-target', 'stale-session', 1)
                with pytest.raises(V2Stop, match='SMS_PAYLOAD_APPROVAL_SESSION_CHANGED') as stale:
                    await executor.protect()
                assert stale.value.unsafe
                executor.approved_session = None
                executor.approved_session = (await executor.protect())[:3]
                await run_campaign_doer(model, executor, client, trace, InferenceBudget(30),
                                        load_skill(), load_strategy())
                assert (await client.read('advance_sms_stage'))['code'] == 'SMS_ACTION_OUTSIDE_SCOPE'
            with pytest.raises(V2Stop, match='MCP_STEP_SCOPE_REVOKED'):
                await client.read('observe_sms_stage', {'approach': 'dom'})
            assert executor.last_verified_stage == 'preview'
            assert set(executor.last_readbacks) == STAGES.keys()
            assert all(all(facts['fields'].values()) for facts in executor.last_readbacks.values())
            assert executor.last_readbacks['preview']['preview']['campaign_id'] == '91458'
            assert claims == ['audience', 'content', 'schedule', 'preview']
            assert first_writes == [0]
            assert await browser.page.evaluate('window.smsActions') == [
                ['advance', None], ['advance', None], ['menu', '16683'], ['use', '16683'],
                ['advance', None], ['apply', None], ['preview', None]]
            assert await browser.page.evaluate('window.tagOpenClicks') == (2 if tag_method == 'owned_reopen' else 1)
            assert await browser.page.evaluate('window.tagPickClicks') == 1
            assert model.calls == {'owned': 15, 'owned_reopen': 15, 'destination_panel': 15, 'dom': 19, 'dom_incomplete': 18,
                                   'visual': 19}[tag_method]
        finally:
            await browser.close()
        assert trace.cleanup_result == 'CLOSED_AND_PROFILE_REMOVED'

async def test_retry_safe_tag_preparation_requires_distinct_selection_method():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from modules.sms.executor import SMSExecutor
    from modules.whatsapp.contract import V2Stop

    sms = SMSExecutor.__new__(SMSExecutor)
    sms.stage, sms.continuous, sms.terminal, sms.early_progression_approved = 'setup', True, False, True
    sms.last_blocker, sms.tag_approach, sms.tag_preparation_dispatched = None, 'semantic', False
    sms.tag_attempts, sms.discovery_states, sms.content_diagnostic = set(), set(), False
    sms.possible_persistence, sms.mutation_count = False, 0
    sms.before_first_write = Mock()
    sms.browser = SimpleNamespace(trace=SimpleNamespace(agent_event=Mock()))
    sms.snapshot = AsyncMock(return_value=({'stage_visible': True, 'fields': {'tag': {'matched': False}}}, 'doc'))
    operation = AsyncMock()

    async def no_option(field, entry, document):
        await sms.prepare_tag_picker('search', operation)
        raise V2Stop('SMS_TAG_OWNED_EXISTING_OPTION_UNVERIFIED', owner='recognition')

    sms.set_field = no_option
    first = await sms.mutate('set_sms_field', 'tag')
    assert first['code'] == 'SMS_TAG_OWNED_EXISTING_OPTION_UNVERIFIED'
    assert not sms.terminal and not sms.possible_persistence and sms.mutation_count == 0
    sms.before_first_write.assert_not_called()
    repeated = await sms.mutate('set_sms_field', 'tag')
    assert repeated['code'] == 'SMS_TAG_USE_DISTINCT_SELECTION_METHOD'
    operation.assert_awaited_once()
    sms.tag_approach = 'dom'
    sms.tag_attempts.add('dom')
    with pytest.raises(V2Stop, match='SMS_STUCK_AFTER_TWO_VALID_APPROACHES') as stop:
        sms.blocked_field('select_sms_tag_dom', 'tag', 'SMS_TAG_DOM_ADD_TARGET_UNVERIFIED', {})
    assert not stop.value.unsafe
    assert operation.await_count == 1
