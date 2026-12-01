import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.trace import Trace
from modules.sms import workflow
from modules.sms.review import ordered_evidence
from test_rcs_ttl import local_browser


@pytest.mark.asyncio
@pytest.mark.parametrize('terminal_field', ['tag', 'campaign_name'])
async def test_uncertain_tag_capture_remains_readonly_and_reaches_teacher(tmp_path, monkeypatch, terminal_field):
    trace = Trace()
    trace.enable_agent_trace()
    tag = {'binding_checks': {'selected_chip_count': 0, 'popup_owned': False},
           'selected_tag_matches_payload': False}
    inspector = AsyncMock(return_value=(SimpleNamespace(tag_region='owned-grid'), tag))
    monkeypatch.setattr(workflow, 'read_tag', inspector)
    executor = SimpleNamespace(
        browser=SimpleNamespace(trace=trace), stage='setup', teacher_crops={},
        failure_observation=AsyncMock(return_value=({'field': terminal_field, 'earliest_unresolved': {'field': terminal_field}}, 'owned-control')),
        last_readbacks={}, model_catalogs={'setup': {}}, payload_approval_ref='approved',
        possible_persistence=True, content_diagnostic=False)
    failure = {'owner': 'observer', 'unsafe': True, 'field': 'tag', 'action': 'set_sms_field',
               'predicate': 'SMS_WRITE_READBACK_MISMATCH'}
    evidence = {'failure': failure, 'guidance_application': {}, 'loaded_skill': {}, 'loaded_strategy': {}}
    run = SimpleNamespace(campaign_iteration=1, digest='approved-hash', authorized_teacher_screenshots=False)
    await workflow.capture_campaign_evidence(run, executor, tmp_path, evidence, None, None, None, None)
    inspector.assert_awaited_once_with(executor)
    sealed = json.loads((tmp_path / 'sms-attempt-evidence.json').read_text())
    assert sealed['observer']['tag'] == tag
    assert sealed['failure']['unsafe'] is True
    assert sealed['possible_persistence'] is True
    assert callable(run.after_campaign_cleanup)


@pytest.mark.asyncio
@pytest.mark.parametrize('surface', ['protect', 'evaluate'])
async def test_tag_diagnostic_cleanup_propagates_security_failures(surface):
    from modules.sms.tags import finish_tag_diagnostics
    from modules.whatsapp.contract import V2Stop
    stop = V2Stop('SMS_PAYLOAD_APPROVAL_SESSION_CHANGED', owner='authorization', unsafe=True)
    executor = SimpleNamespace(tag_diagnostic_document='doc', terminal=True,
        protect=AsyncMock(side_effect=stop) if surface == 'protect' else AsyncMock(return_value='doc'),
        browser=SimpleNamespace(page=SimpleNamespace(evaluate=AsyncMock(side_effect=stop)), trace=Trace()))
    with pytest.raises(V2Stop, match='SMS_PAYLOAD_APPROVAL_SESSION_CHANGED'):
        await finish_tag_diagnostics(executor)
    assert executor.terminal is True


def test_teacher_keeps_causal_tag_checkpoints_under_event_pressure():
    from modules.sms.review import bounded_campaign_evidence
    trace = Trace()
    trace.enable_agent_trace()
    refs = []
    for checkpoint in ('before_dispatch', 'after_dispatch'):
        refs.append(trace.agent_event('sms_tag_selection_evidence', role='observer', stage='setup', field='tag',
            checkpoint=checkpoint, binding_checks={'selected_chip_count': 0}, tag_history={'clicks': [{'trusted': True}]}))
    for number in range(60):
        trace.agent_event('sms_tag_selection_evidence', role='observer', stage='setup', field='tag',
            checkpoint='readback', sample=number, binding_checks={'selected_chip_count': 0})
    evidence = ordered_evidence(trace, {}, continuous=True)
    evidence['current_strategy'] = {'sha256': 'a' * 64}
    bounded = bounded_campaign_evidence(evidence, 5000)
    assert set(refs) <= {row['id'] for row in bounded['chronological_events']}


@pytest.mark.asyncio
async def test_safe_tag_binding_miss_allows_one_fresh_rebind():
    from modules.sms.executor import SMSExecutor
    from modules.whatsapp.contract import V2Stop
    executor = SMSExecutor.__new__(SMSExecutor)
    executor.stage, executor.continuous, executor.terminal = 'setup', True, False
    executor.early_progression_approved = True
    executor.tag_attempts, executor.discovery_states = set(), set()
    executor.tag_preparation_dispatched = False
    executor.mutation_count = 0
    executor.engineering_recovery_seconds = 0
    executor.browser = SimpleNamespace(trace=Trace())
    facts = {'stage_visible': True, 'fields': {'tag': {'matched': False, 'enabled': True}}}
    executor.snapshot = AsyncMock(return_value=(facts, 'doc'))
    executor.stage_operations = lambda: ['observe_sms_stage', 'inspect_sms_tag', 'set_sms_field']
    executor.set_field = AsyncMock(side_effect=V2Stop('SMS_TARGET_NOT_CURRENTLY_VISIBLE', owner='recognition'))
    first = await executor.mutate('set_sms_field', 'tag')
    assert first['retry_safe'] and first['dispatch_status'] == 'NOT_DISPATCHED'
    assert first['supported_recovery'] == ['observe_sms_stage', 'inspect_sms_tag', 'set_sms_field']
    assert executor.tag_attempts == set()
    second = await executor.mutate('set_sms_field', 'tag')
    assert second['retry_safe'] and executor.tag_attempts == {'owned_option'}
    third = await executor.mutate('set_sms_field', 'tag')
    assert third['code'] == 'SMS_TAG_USE_DISTINCT_SELECTION_METHOD'
    assert executor.set_field.await_count == 2 and not executor.terminal


def test_failed_tag_dispatch_preserves_actual_predicate_and_operation():
    from modules.sms.workflow import capture_failure
    from modules.whatsapp.contract import V2Stop
    executor = SimpleNamespace(stage='setup', terminal=True, possible_persistence=True,
        preview_dispatched=False, transition_source_document=None,
        last_blocker='SMS_TAG_OWNED_EXISTING_OPTION_UNVERIFIED', browser=SimpleNamespace(trace=Trace()),
        tag_dispatch={'field': 'tag', 'action': 'select_sms_tag_dom', 'sub_operation': 'tag_dom',
                      'dispatch_status': 'DISPATCHED'})
    evidence = {}
    capture_failure(evidence, V2Stop('SMS_WRITE_READBACK_MISMATCH', owner='observer', unsafe=True), executor)
    assert evidence['failure']['predicate'] == 'SMS_WRITE_READBACK_MISMATCH'
    assert evidence['failure']['action'] == 'select_sms_tag_dom'
    assert evidence['failure']['field'] == 'tag'


def test_teacher_retains_tag_dispatch_and_readback_samples():
    trace = Trace()
    trace.enable_agent_trace()
    for phase in ('before_dispatch', 'readback'):
        trace.agent_event('sms_tag_selection_evidence', role='observer', stage='setup', field='tag',
                          checkpoint=phase, dispatch_status='NOT_DISPATCHED' if phase == 'before_dispatch' else 'DISPATCHED',
                          binding_checks={'selected_chip_count': 0}, target_identity={'target_is_row': False},
                          predicate='EXACT_OWNED_SELECTED_CHIP', sample=1)
    packet = ordered_evidence(trace, {}, continuous=True)
    rows = packet['chronological_events']
    assert len(rows) == 2
    assert rows[0]['target_identity'] == {'target_is_row': False}
    assert rows[1]['predicate'] == 'EXACT_OWNED_SELECTED_CHIP'
    assert rows[1]['dispatch_status'] == 'DISPATCHED'


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['glyph', 'glyph_aria_hidden', 'button', 'plain', 'late', 'disappears', 'search_only', 'substring', 'dom', 'presearched', 'native', 'mcp', 'visual'])
async def test_tag_target_and_independent_readback_in_chromium(local_browser, mode):
    from datetime import datetime
    from pathlib import Path
    from browser.protected_tabs import bind_confirmed_primary_tab
    from modules.sms.contract import SMSPreviewPayload
    from modules.sms.executor import SMSExecutor
    from modules.whatsapp.contract import V2Stop
    from test_sms_workflow import FIXTURE

    browser = local_browser
    browser.trace.enable_agent_trace()
    payload = SMSPreviewPayload.model_validate_json(Path('modules/sms/payload.json').read_bytes())
    route = await browser.page.url()
    await browser.page.evaluate(FIXTURE.replace('PAYLOAD', json.dumps({**payload.model_dump(),
        'custom_tags': mode != 'native', 'glyph_tag': mode not in {'button', 'plain', 'dom'},
        'child_tag_action': mode == 'button', 'dom_tag': mode in {'dom', 'visual'},
        'glyph_aria_hidden': mode == 'glyph_aria_hidden'})))
    if mode in {'late', 'disappears', 'search_only', 'substring'}:
        await browser.page.evaluate(r'''(mode=>{
          document.addEventListener('click',event=>{
            if(event.target.dataset.action!=='tag-pick')return;
            if(mode==='disappears'){
              setTimeout(()=>document.querySelector('mat-chip-grid').replaceChildren(),20);return;
            }
            event.stopImmediatePropagation();
            document.querySelector('#tag-options').remove();
            document.querySelector('[role=combobox]').setAttribute('aria-expanded','false');
            if(mode==='search_only')return;
            setTimeout(()=>{document.querySelector('mat-chip-grid').innerHTML=
              `<mat-chip-row>${mode==='substring'?'test extra':'test'}</mat-chip-row>`;},mode==='late'?1800:0);
          },true);
        })(''' + json.dumps(mode) + ')')
    executor = SMSExecutor(browser, bind_confirmed_primary_tab(browser), payload, route=route,
        continuous=True, clock=lambda: datetime.fromisoformat('2026-11-30T12:00:00+05:30'))
    executor.stage, executor.early_progression_approved = 'setup', True
    executor.payload_approval_ref = 'fixture-payload-grant'
    executor.approved_session = (await executor.protect())[:3]
    claims = []
    executor.before_first_write = lambda: claims.append(executor.mutation_count)
    assert (await executor.mutate('set_sms_field', 'campaign_name'))['ok']
    if mode == 'presearched':
        await browser.page.locator('[role=combobox]').click()
        await browser.page.locator('[role=combobox]').fill('test')
        await browser.page.evaluate("const n=document.querySelector('[role=combobox]');n.replaceWith(n.cloneNode(true))")
    if mode in {'disappears', 'search_only', 'substring'}:
        with pytest.raises(V2Stop, match='SMS_WRITE_READBACK_MISMATCH'):
            await executor.mutate('set_sms_field', 'tag')
        assert executor.terminal and executor.possible_persistence
        with pytest.raises(V2Stop):
            executor.validate_mcp_operation('set_sms_field', {'field': 'tag'})
    else:
        if mode == 'mcp':
            from app.browser_mcp_client import StepTools, open_step
            scope = StepTools('doer', executor.mcp_scope_stage, frozenset(t.name for t in executor.registered_tools()))
            async with open_step(executor, scope, task_doer=True) as client:
                assert {'select_sms_tag_dom', 'view_sms_tag_popup', 'click_sms_tag_add'} <= client.tools.keys()
                assert (await client.read('set_sms_field', {'field': 'sender_id'}))['code'] == 'SMS_ACTION_OUTSIDE_SCOPE'
                result = await client.read('set_sms_field', {'field': 'tag'})
        else:
            result = await executor.mutate('set_sms_field', 'tag')
        if mode == 'dom':
            assert result['retry_safe'] is True
            assert not executor.terminal
            result = await executor.select_tag_dom()
        if mode == 'visual':
            assert result['retry_safe'] is True and not executor.terminal
            await executor.view_tag_popup()
            shot = executor.tag_screenshot
            assert shot is not None
            x, y = await browser.page.evaluate("(()=>{const r=document.querySelector('#tag-options div:nth-child(2) button').getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]})()")
            left, top, width, height, _ = shot['region']
            result = await executor.click_tag_add(shot['id'], float((x-left)*shot['size'][0]/width),
                                                   float((y-top)*shot['size'][1]/height))
        assert result['ok'] and not executor.terminal, result
        assert (await executor.readback())['fields']['tag'] is True
    assert claims == [0]
    if mode == 'native':
        return
    events = [row['agent_execution'] for row in browser.trace.events if row.get('agent_execution', {}).get('kind')
              == 'sms_tag_selection_evidence']
    before = next(row for row in events if row['checkpoint'] == 'before_dispatch')
    assert before['binding_checks']['query_matches_payload'] is True
    history = next(row['tag_history'] for row in events if row['checkpoint'] == 'after_dispatch')
    assert len(history['clicks']) == 1 and history['clicks'][0]['trusted']
    assert history['clicks'][0]['bound_target_hit'] is True
    assert before['target_identity']['target_is_row'] is (mode == 'plain')
    if mode == 'disappears':
        assert any(row['selected_chip_count'] == 1 for row in history['states'])
        assert history['states'][-1]['selected_chip_count'] == 0


@pytest.mark.asyncio
async def test_decorative_glyph_actionability_keeps_row_accessibility_and_ownership(local_browser):
    from modules.whatsapp.observation import TAG_CHIP_HELPERS

    facts = await local_browser.page.evaluate(r'''(() => {''' + TAG_CHIP_HELPERS + r'''
      const host = document.createElement('div');
      document.body.append(host);
      const row = (glyph, rowAttrs='') => {
        host.insertAdjacentHTML('beforeend', `<mat-option role="option" ${rowAttrs}
          style="display:block;width:300px;height:40px"><span>test</span>${glyph}</mat-option>`);
        const n = host.lastElementChild;
        return [n, n.querySelector('mat-icon')];
      };
      const check = ([n, glyph]) => {
        const chip = chipParts(n, '+');
        return {bound: chip.reason, label: chip.label, row_visible: chipVisible(n),
                target_actionable: chipVisible(n) && tagActionWithinRow(n, chip.glyph || glyph)};
      };
      const outside = document.createElement('mat-icon');
      outside.textContent = 'add';
      document.body.append(outside);
      const plain = row('<mat-icon>add</mat-icon>');
      return {
        decorative: check(row('<mat-icon aria-hidden="true">add</mat-icon>')),
        hidden_row: check(row('<mat-icon aria-hidden="true">add</mat-icon>', 'aria-hidden="true"')),
        inert_glyph: check(row('<mat-icon aria-hidden="true" inert>add</mat-icon>')),
        invisible_glyph: check(row('<mat-icon aria-hidden="true" style="visibility:hidden">add</mat-icon>')),
        disabled_glyph: check(row('<mat-icon aria-hidden="true" aria-disabled="true">add</mat-icon>')),
        outside_row: tagActionWithinRow(plain[0], outside),
        self_target: tagActionWithinRow(plain[0], plain[0]),
      };
    })()''')
    assert facts['decorative'] == {'bound': 'BOUND', 'label': 'test', 'row_visible': True, 'target_actionable': True}
    assert facts['hidden_row']['row_visible'] is False and facts['hidden_row']['target_actionable'] is False
    for case in ('inert_glyph', 'invisible_glyph', 'disabled_glyph'):
        assert facts[case]['target_actionable'] is False, case
    assert facts['outside_row'] is False and facts['self_target'] is False
