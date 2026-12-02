from types import SimpleNamespace

import pytest

from modules.sms.workflow import verified_stage
from test_rcs_ttl import local_browser


def test_preview_requires_evidence_for_omitted_approved_fields():
    facts = {'stage': 'preview', 'stage_visible': True,
             'preview': {'campaign_name': {'displayed': True, 'matched': True}}}
    assert not verified_stage(facts)


def test_preview_accepts_prior_independent_fields_but_rejects_displayed_conflict():
    from modules.sms.executor import FIELDS
    facts = {'stage': 'preview', 'stage_visible': True,
             'prior_verified_fields': {key: True for key in [*FIELDS, 'timezone', 'template_id']},
             'preview': {'campaign_name': {'displayed': True, 'matched': True}}}
    assert verified_stage(facts)
    facts['preview']['send_type'] = {'displayed': True, 'matched': False}
    assert not verified_stage(facts)


def test_handoff_requires_bounded_autonomous_exhaustion():
    from modules.sms.workflow import recovery_exhausted
    assert not recovery_exhausted('SMS_STAGE_FIELD_UNVERIFIED', 'schedule', [])
    assert not recovery_exhausted('SMS_STUCK_NO_MEANINGFUL_PROGRESS', 'schedule', [])
    events = [{'agent_execution': {'kind': 'sms_no_meaningful_progress', 'stage': 'schedule',
                                 'role': 'observer', 'unchanged_calls': 6}},
              {'agent_execution': {'kind': 'shared_browser_observation', 'stage': 'schedule'}}]
    assert not recovery_exhausted('SMS_STUCK_NO_MEANINGFUL_PROGRESS', 'schedule', events)
    events += [{'agent_execution': {'kind': 'sms_task_action_blocked', 'stage': 'schedule',
                'action': 'apply_sms_schedule', 'field': 'schedule_datetime', 'retry_safe': True}}]
    for basis in ['dom', 'dom']:
        events.append({'agent_execution': {'kind': 'shared_browser_observation', 'stage': 'schedule',
            'stage_visible': True, 'basis': basis, 'earliest_unresolved': {'field': 'schedule_datetime'}}})
    assert not recovery_exhausted('SMS_STUCK_NO_MEANINGFUL_PROGRESS', 'schedule', events)
    events[-1]['agent_execution']['basis'] = 'semantic'
    assert recovery_exhausted('SMS_STUCK_NO_MEANINGFUL_PROGRESS', 'schedule', events)
    events.append({'agent_execution': {'kind': 'sms_task_readback', 'stage': 'schedule',
                                      'field': 'send_type', 'status': 'VERIFIED'}})
    assert not recovery_exhausted('SMS_STUCK_NO_MEANINGFUL_PROGRESS', 'schedule', events)


async def test_schedule_readiness_observes_five_seconds_on_same_document(monkeypatch):
    from modules.sms import schedule
    now = [0.0]
    monkeypatch.setattr(schedule, 'monotonic', lambda: now[0])
    async def sleep(seconds): now[0] += seconds
    monkeypatch.setattr(schedule.asyncio, 'sleep', sleep)
    async def evaluate(expression): return True
    async def node(*args): return ('root',)
    monkeypatch.setattr(schedule, 'observed_node', node)
    samples = []
    async def snapshot():
        samples.append(now[0])
        return {'stage_visible': True, 'scope_available': True,
                'observation_anchor': '#schedule', 'fields': {'send_type': {'selector': '#later', 'enabled': True}}}, ('owned',)
    executor = SimpleNamespace(stage='schedule', snapshot=snapshot,
                               browser=SimpleNamespace(page=SimpleNamespace(evaluate=evaluate),
                                                       trace=SimpleNamespace(agent_event=lambda *a, **k: None)))
    await schedule.require_schedule_ready(executor)
    assert now[0] >= 5 and len(samples) >= 2


async def test_schedule_readiness_rejects_changed_document(monkeypatch):
    from modules.sms import schedule
    from modules.whatsapp.contract import V2Stop
    now = [0.0]
    monkeypatch.setattr(schedule, 'monotonic', lambda: now[0])
    async def sleep(seconds): now[0] += seconds
    monkeypatch.setattr(schedule.asyncio, 'sleep', sleep)
    async def evaluate(expression): return True
    async def node(*args): return ('root',)
    monkeypatch.setattr(schedule, 'observed_node', node)
    async def snapshot():
        return {'stage_visible': True, 'scope_available': True, 'observation_anchor': '#schedule',
                'fields': {'send_type': {'selector': '#later', 'enabled': True}}}, ('owned' if now[0] == 0 else 'changed',)
    executor = SimpleNamespace(stage='schedule', snapshot=snapshot,
                               browser=SimpleNamespace(page=SimpleNamespace(evaluate=evaluate)))
    with pytest.raises(V2Stop, match='SMS_SCHEDULE_DOCUMENT_CHANGED'):
        await schedule.require_schedule_ready(executor)


async def test_schedule_readiness_resets_after_busy_or_replaced_scope(monkeypatch):
    from modules.sms import schedule
    now = [0.0]
    busy_until = [1.0]
    root = [1]
    monkeypatch.setattr(schedule, 'monotonic', lambda: now[0])
    async def sleep(seconds): now[0] += seconds
    async def evaluate(expression): return now[0] >= busy_until[0]
    async def node(*args): return ('root', root[0])
    async def snapshot():
        return {'stage_visible': True, 'scope_available': True, 'observation_anchor': '#schedule',
                'fields': {'send_type': {'enabled': True}}}, ('owned',)
    monkeypatch.setattr(schedule.asyncio, 'sleep', sleep)
    monkeypatch.setattr(schedule, 'observed_node', node)
    executor = SimpleNamespace(stage='schedule', snapshot=snapshot,
        browser=SimpleNamespace(page=SimpleNamespace(evaluate=evaluate),
                                trace=SimpleNamespace(agent_event=lambda *a, **k: None)))
    await schedule.require_schedule_ready(executor)
    assert now[0] >= 6
    # A cached document does not bypass a replaced Schedule root.
    root[0] += 1
    started = now[0]
    await schedule.require_schedule_ready(executor)
    assert now[0] - started >= 5


async def test_payload_calendar_application_in_actual_chromium(local_browser):
    import json
    from datetime import datetime
    from modules.sms.contract import SMSPreviewPayload
    from modules.sms.executor import SMSExecutor
    from modules.sms.schedule import SMSCalendar, require_schedule_ready
    from browser.protected_tabs import bind_confirmed_primary_tab
    browser = local_browser
    html = '''<main id="schedule"><h2>Schedule</h2>
      <label><input type="radio" checked>Send later</label>
      <section><label for="when">Select date and time</label><input id="when" readonly value="Nov 30, 2026 00:00"></section>
      <section><label for="zone">Time zone</label><select id="zone"><option>Asia/Kolkata</option></select></section>
      <section id="summary">When to send: Nov 30, 2026 00:00 Time zone: Asia/Kolkata</section>
      <button id="publish">Save &amp; Publish</button></main>'''
    await browser.page.evaluate('(html=>{document.body.innerHTML=html;location.hash="schedule"})(' + json.dumps(html) + ')')
    await browser.page.evaluate(r'''(()=>{
      const date=document.querySelector('#when');
      date.onclick=()=>{
        const popup=document.createElement('div');popup.id='calendar';
        popup.innerHTML='<span id="month">November</span><span id="year">2026</span>'+ 
          '<button aria-label="Next month">&gt;</button><span>Sun</span><span>Mon</span><span>Tue</span>'+ 
          '<button id="day">2</button><label>Hour<select id="hour"><option>00</option><option>16</option></select></label>'+
          '<label>Minute<select id="minute"><option>00</option><option>30</option></select></label>'+ 
          '<button id="apply">Apply</button><button>Discard</button>';
        document.body.append(popup);
        popup.querySelector('[aria-label]').onclick=()=>{document.querySelector('#month').textContent='December'};
        popup.querySelector('#day').onclick=e=>{e.target.setAttribute('aria-selected','true')};
        popup.querySelector('#apply').onclick=()=>{
          date.value='Dec 02, 2026 16:00';
          document.querySelector('#summary').textContent='When to send: Dec 02, 2026 16:00 Time zone: Asia/Kolkata';
          popup.remove();
        };
      };
      window.publishClicks=0;document.querySelector('#publish').onclick=()=>window.publishClicks++;
    })()''')
    from modules.sms.contract import RENEWED_FROM_SCHEDULE

    # This fixture reproduces the historical 2 December grid (day button "2"); pin its approved schedule.
    payload = SMSPreviewPayload.model_validate({**{name: __import__('typing').get_args(field.annotation)[0]
                                                   for name, field in SMSPreviewPayload.model_fields.items()},
                                                'schedule_datetime': RENEWED_FROM_SCHEDULE})
    executor = SMSExecutor(browser, bind_confirmed_primary_tab(browser), payload,
                           route=(await browser.page.url()).split('#')[0],
                           clock=lambda: datetime.fromisoformat('2026-11-30T00:00:00+05:30'))
    executor.stage = 'schedule'
    executor.operator_schedule_readback = True
    executor.before_first_write = lambda **kwargs: None
    await require_schedule_ready(executor)
    document = await executor.protect()
    await SMSCalendar(executor, document).apply()
    assert (await executor.readback())['fields']['schedule_datetime'] is True
    assert await browser.page.evaluate('window.publishClicks') == 0
    assert executor.mutation_count == 5  # opener, month, day, hour, Apply


async def test_schedule_handoff_guard_preserves_unrelated_fields_in_actual_chromium(local_browser):
    import json
    from modules.sms.handoff import HANDOFF_GUARD
    browser = local_browser
    await browser.page.evaluate('''(()=>{document.body.innerHTML=`<main id="scope"><label for="mode">Send later</label>
      <input id="mode" type="radio"><input id="date" readonly><input id="unrelated" type="date" value="2026-12-30">
      <input id="native" type="date" value="2026-11-30"><button id="publish">Save &amp; Publish</button>
      <button id="apply">Apply</button></main>`;
      window.published=0;window.opened=0;window.applied=0;
      document.querySelector('#publish').onclick=()=>window.published++;
      document.querySelector('#date').onclick=()=>window.opened++;
      document.querySelector('#apply').onclick=()=>window.applied++;
    })()''')
    settings = {'scope': '#scope', 'stage': 'schedule', 'year': 2026, 'months': ['dec', 'december'],
                'hour': 16, 'minute': 0, 'zones': ['Asia/Kolkata'], 'date': '2026-12-01', 'time': '16:00',
                'deadline': 9999999999999}
    surface = '({stage_visible:true,fields:{send_type:{selector:"#mode",matched:true},schedule_datetime:{date:{selector:"#native"}}}})'
    calendar = '({date:{selector:"#date"},send_later:true,timezone:["Asia/Kolkata"],widget:null})'
    assert await browser.page.evaluate(f'{HANDOFF_GUARD}({json.dumps(settings)},()=>{surface},()=>{calendar})')
    await browser.page.locator('#date').click()
    await browser.page.locator('#publish').click()
    await browser.page.locator('#unrelated').click()
    await browser.page.locator('#apply').click()
    assert await browser.page.evaluate('window.opened') == 1
    assert await browser.page.evaluate('window.published+window.applied') == 0
    assert await browser.page.evaluate('document.querySelector("#unrelated").value') == '2026-12-30'
    # Rejected changes are still recorded as changes; they can never imply a safe retry.
    assert await browser.page.evaluate('''(()=>{const n=document.querySelector('#native');n.value='2027-01-01';
      n.dispatchEvent(new Event('change',{bubbles:true,cancelable:true}));
      return window.__netcoreSMSHandoff.changed&&window.__netcoreSMSHandoff.rejected.unapproved_schedule_value===1})()''')
    await browser.page.evaluate('window.__netcoreSMSHandoff.release()')


async def test_preview_verifies_only_after_owned_same_document_path_change(local_browser, monkeypatch):
    import json
    from hashlib import sha256
    from typing import get_args

    from browser.protected_tabs import bind_confirmed_primary_tab
    from modules.sms import executor as sms
    from modules.sms.contract import SMSPreviewPayload
    from modules.whatsapp.contract import V2Stop

    browser = local_browser
    browser_route = await browser.page.url()
    path = '/bajajfinservmarket/admin/index.php/loopback-preview'
    # The archive contains a path hash, not path text. Use a synthetic path with
    # the same exact-path matching contract on the local Chromium fixture.
    monkeypatch.setattr(sms, 'OBSERVED_PREVIEW_PATH_SHA256', sha256(path.encode()).hexdigest(), raising=False)
    payload = SMSPreviewPayload.model_validate({
        name: get_args(field.annotation)[0] for name, field in SMSPreviewPayload.model_fields.items()
    })
    task = sms.SMSExecutor(browser, bind_confirmed_primary_tab(browser), payload, route=browser_route)
    task.stage = 'schedule'
    source = await task.protect()
    task.stage = 'preview'
    task.transition_source_document = source
    task.preview_dispatched = task.terminal = True
    initial = await task.readback()
    assert initial['stage_visible'] is False

    async def render(markup, route=path):
        await browser.page.evaluate(
            '(([html,path])=>{history.replaceState(null,"",path);document.body.innerHTML=html})(' +
            json.dumps([markup, route]) + ')'
        )

    prior = {key: True for key in [*sms.FIELDS, 'timezone', 'template_id']}
    await render('<main><h2>Schedule</h2></main>')
    assert not verified_stage(await task.readback())
    assert task.preview_observation['shape']['ready_state'] in {'interactive', 'complete'}

    overview = '<main><h2>Campaign Preview</h2><dl><dt>Campaign name</dt><dd>{}</dd></dl>{}</main>'
    await render(overview.format(payload.campaign_name, ''))
    good = await task.readback()
    assert verified_stage({**good, 'prior_verified_fields': prior})
    assert task.preview_route_sample['same_as_dispatch_document']

    # A route change during a sample forces a fresh read in the same document.
    from urllib.parse import urlsplit
    await render('<main><h2>Schedule</h2></main>', urlsplit(browser_route).path)
    protect = task.protect
    async def change_after_first_sample(**options):
        bound = await protect(**options)
        if bound == source:
            await render(overview.format(payload.campaign_name, ''))
        return bound
    with monkeypatch.context() as scope:
        scope.setattr(task, 'protect', change_after_first_sample)
        assert verified_stage({**(await task.readback()), 'prior_verified_fields': prior})
    task.terminal = False
    assert (await task.readback())['stage_visible']  # Retain scope for final read-only Observer calls.
    await render(overview.format(payload.campaign_name, '<dl><dt>Send mode</dt><dd>Send now</dd></dl>'))
    assert not verified_stage({**(await task.readback()), 'prior_verified_fields': prior})
    await render(overview.format(payload.campaign_name, ''), path + '/other')
    with pytest.raises(V2Stop, match='SMS_STAGE_ROUTE_UNVERIFIED'):
        await task.readback()
    await render(overview.format(payload.campaign_name, ''))
    task.preview_dispatched = False
    with pytest.raises(V2Stop, match='SMS_STAGE_ROUTE_UNVERIFIED'):
        await task.readback()
    task.preview_dispatched = True
    task.transition_source_document = (*source[:3], source[3] + 1, *source[4:])
    with pytest.raises(V2Stop, match='SMS_STAGE_ROUTE_UNVERIFIED'):
        await task.readback()
    assert task.mutation_count == 0


async def test_dispatched_preview_seals_read_only_diagnosis_and_stops_batch(tmp_path):
    import json
    from unittest.mock import AsyncMock

    from app.trace import Trace
    from modules.sms.workflow import capture_campaign_evidence, run_learning_iterations

    route = {'route_matches': False, 'same_as_dispatch_document': True}
    page = {'stage_visible': False, 'still_at_source': True}
    trace = Trace()
    trace.enable_agent_trace()
    live_probe = AsyncMock()
    task = SimpleNamespace(browser=SimpleNamespace(trace=trace), stage='preview', preview_dispatched=True,
                           preview_route_sample=route, preview_observation=page, teacher_crops={},
                           failure_observation=live_probe, last_readbacks={'schedule': {'stage_visible': True}},
                           model_catalogs={}, payload_approval_ref='approval', possible_persistence=True)
    failure = {'code': 'SMS_PREVIEW_READBACK_UNVERIFIED', 'stage': 'preview', 'owner': 'observer',
               'unsafe': True, 'category': 'UNCERTAIN_CAMPAIGN_PERSISTENCE'}
    evidence = {'failure': failure, 'preview_dispatched': True, 'guidance_application': {},
                'loaded_skill': {}, 'loaded_strategy': {}, 'payload_approval': {
                    'accepted': True, 'independent_attempt_id': 'example', 'duplicate_uncertainty_accepted': True,
                }}
    run = SimpleNamespace(campaign_iteration=1, digest='approved')
    await capture_campaign_evidence(run, task, tmp_path, evidence, None, None, None, None)

    sealed = json.loads((tmp_path / 'sms-attempt-evidence.json').read_bytes())
    assert sealed['observer']['terminal'] == {'route': route, 'last_page_sample': page}
    assert sealed['observer']['capture_gaps'] == ['SMS_PREVIEW_DESTINATION_DOM_UNVERIFIED']
    assert sealed['observer']['schedule']['stage_visible'] is True
    assert sealed['failure'] == failure and sealed['possible_persistence'] is True
    assert evidence['teacher_review']['status'] == 'NOT_INVOKED_PREVIEW_RECONCILIATION_REQUIRED'
    assert not hasattr(run, 'after_campaign_cleanup')
    live_probe.assert_not_awaited()

    iteration = AsyncMock(return_value={'status': failure['code'], 'cleanup': 'CLOSED_AND_PROFILE_REMOVED',
        'login_verification': 'OPERATOR_CONFIRMED', 'independent_attempt_id': 'example',
        'independent_claim_and_evidence_preserved': True, 'dashboard_handoff_evidence': evidence})
    attempts = await run_learning_iterations(iteration, 2, independent_batch=True)
    iteration.assert_awaited_once_with(1)
    assert 'FAILURE_SAFETY_UNESTABLISHED' in attempts[0]['iteration_retry']['blockers']
