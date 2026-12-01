"""Focused Schedule recovery contract and pre-dispatch safety tests."""
from types import SimpleNamespace

import pytest

from modules.rcs.tools import CampaignTools
from modules.whatsapp.contract import V2Stop
from test_rcs_ttl import local_browser


def tools():
    obj=object.__new__(CampaignTools)
    obj.observer=SimpleNamespace(stage='schedule')
    obj.stop=None;obj.pending=False;obj.control_revision=0;obj.failures={};obj.events=[]
    obj.current_tool='set_rcs_field'
    obj.schedule_rejected_calls=0
    obj.event=lambda action,**kwargs:obj.events.append({'action':action,**kwargs})
    return obj


@pytest.mark.parametrize('focus',['schedule','send_later','ttl'])
@pytest.mark.parametrize('approach',['dom','accessibility'])
async def test_schedule_legitimate_focus_is_not_a_visual_permission(focus,approach):
    obj=tools()
    async def handler(**kwargs):return {'ok':True}
    result=await obj.invoke('observe_rcs',handler,{'focus':focus,'approach':approach})
    assert result['ok'] is True


async def test_named_target_predicates(monkeypatch):
    import modules.rcs.tools as module
    obj=tools();obj.browser=SimpleNamespace();obj.current_tool='set_rcs_field'
    async def node(*args):return ('owned',123)
    async def locator(*args):return object()
    monkeypatch.setattr(module,'observed_node',node);monkeypatch.setattr(module,'stagehand_locator',locator)
    async def refresh():return None
    with pytest.raises(V2Stop,match='RCS_TARGET_STALE'):
        await obj.target('#radio',('owned',),refresh)
    assert obj.events[-1]['failed_predicates']==['fresh_target_matches_binding']
    assert obj.events[-1]['dispatch_status']=='NOT_DISPATCHED'


def recovery_tools():
    obj=tools();obj.timeout_ms=2500
    obj.observer.original_ttl=object()
    obj.claim=lambda:None
    async def protect():return ('owned',)
    async def read():return {'stage':'schedule','visible':True,'fields':{'send_later':False,'schedule':False,'ttl':True},
                           'schedule_readiness':{'ready':True},'summary_status':{}}
    async def selected(field):return {'ok':True,'field':field,'independently_verified':True}
    obj.protect=protect;obj.read=read;obj.selected=selected
    return obj


async def test_stale_rebinds_once_then_uses_distinct_accessibility(monkeypatch):
    from modules.rcs.schedule_recovery import ScheduleRecovery
    obj=recovery_tools();recovery=ScheduleRecovery(obj);calls=[]
    async def act(*args,**kwargs):
        calls.append('act')
        if len(calls)<3:raise V2Stop('RCS_TARGET_STALE',owner='recognition')
    async def ax(field):return True
    obj.act=act;recovery.accessibility=ax
    result=await recovery.send_later()
    assert result['independently_verified']
    assert len(calls)==3
    assert recovery.approaches==['dom','accessibility']


async def test_uncertain_click_never_rebinds_or_hands_off():
    from modules.rcs.schedule_recovery import ScheduleRecovery
    obj=recovery_tools();recovery=ScheduleRecovery(obj);calls=[]
    async def act(*args,**kwargs):
        calls.append('act');obj.pending=True
        raise V2Stop('RCS_TARGET_STALE',owner='recognition')
    obj.act=act
    with pytest.raises(V2Stop):await recovery.send_later()
    assert calls==['act']
    assert not recovery.handoff_used


async def test_handoff_after_two_actual_approaches_only():
    from modules.rcs.schedule_recovery import ScheduleRecovery
    obj=recovery_tools();recovery=ScheduleRecovery(obj)
    async def act(*args,**kwargs):raise V2Stop('RCS_TARGET_STALE',owner='recognition')
    async def ax(field):return False
    async def handoff():
        assert recovery.approaches==['dom','accessibility']
        return {'ok':True,'operator_assisted':True}
    obj.act=act;recovery.accessibility=ax;recovery.handoff=handoff
    assert (await recovery.send_later())['operator_assisted']


async def test_changed_owned_document_never_retries():
    from modules.rcs.schedule_recovery import ScheduleRecovery
    obj=recovery_tools();recovery=ScheduleRecovery(obj);calls=[]
    async def act(*args,**kwargs):
        async def changed():return ('different',)
        obj.protect=changed;calls.append('act')
        raise V2Stop('RCS_TARGET_STALE',owner='recognition')
    obj.act=act
    with pytest.raises(V2Stop):await recovery.send_later()
    assert calls==['act']


async def test_rejected_visual_calls_stop_without_consuming_an_action_approach():
    obj=tools()
    signature=('schedule',0,'observe_rcs',(('approach','visual'),('focus','send_later')))
    obj.failures[signature]='RCS_VISUAL_PRIVACY_PREDICATE_FAILED'
    async def forbidden(**kwargs):raise AssertionError('cached call executed')
    args={'approach':'visual','focus':'send_later'}
    assert (await obj.invoke('observe_rcs',forbidden,args))['code']=='RCS_REPEAT_REQUIRES_DISTINCT_APPROACH'
    assert (await obj.invoke('observe_rcs',forbidden,args))['terminal']


async def test_repeated_invalid_schedule_focus_stops_before_browser_access():
    obj=tools()
    async def forbidden(**kwargs):raise AssertionError('invalid focus reached browser')
    args={'approach':'dom','focus':'campaign_name'}
    assert (await obj.invoke('observe_rcs',forbidden,args))['code']=='RCS_VISUAL_FOCUS_OUTSIDE_SCOPE'
    assert (await obj.invoke('observe_rcs',forbidden,args))['terminal']


async def test_safe_schedule_stale_result_is_not_permanently_blacklisted():
    obj=tools();attempts=[]
    async def handler(**kwargs):
        attempts.append(1)
        if len(attempts)==1:raise V2Stop('RCS_TARGET_STALE',owner='recognition')
        return {'ok':True}
    assert (await obj.invoke('set_rcs_field',handler,{'field':'send_later'}))['code']=='RCS_TARGET_STALE'
    assert not obj.failures
    assert (await obj.invoke('set_rcs_field',handler,{'field':'send_later'}))['ok']


async def test_progress_resets_rejected_calls_and_tool_window():
    obj=tools();obj.operation_source='model';obj.last_tool_failure=None
    obj.browser=SimpleNamespace(trace=SimpleNamespace(agent_event=lambda *args,**kwargs:None))
    obj.execution_state=lambda:{};obj.schedule_rejected_calls=1
    async def handler(**kwargs):
        obj.control_revision+=1
        return {'ok':True}
    await obj.call('observe_rcs',handler,{'focus':'schedule','approach':'dom'})
    assert obj.schedule_rejected_calls==0 and obj.tool_deadline is None


async def test_operator_assistance_is_not_recorded_as_autonomous_composed_success():
    obj=tools();obj.operation_source='model';obj.last_tool_failure=None
    obj.browser=SimpleNamespace(trace=SimpleNamespace(agent_event=lambda *args,**kwargs:None))
    obj.execution_state=lambda:{}
    async def handler(**kwargs):return {'ok':True,'independently_verified':True,'operator_assisted':True}
    result=await obj.call('set_rcs_field',handler,{'field':'send_later'})
    assert result['operator_assisted']
    assert not any(event['action']=='verified_composed_field' for event in obj.events)


async def test_handoff_defers_before_manual_actions_if_mcp_window_is_exhausted():
    from modules.rcs.schedule_recovery import ScheduleRecovery
    obj=recovery_tools();obj.tool_deadline=0
    recovery=ScheduleRecovery(obj);recovery.approaches=['dom','accessibility']
    result=await recovery.handoff()
    assert result['code']=='RCS_SCHEDULE_HANDOFF_READY'
    assert not obj.pending and not recovery.handoff_used


async def test_handoff_acknowledgement_cannot_replace_independent_values():
    from modules.rcs.schedule_recovery import ScheduleRecovery
    obj=recovery_tools();recovery=ScheduleRecovery(obj)
    async def read():return {'stage':'schedule','visible':True,'fields':{'send_later':True,'ttl':True,'schedule':False},
                            'schedule_readiness':{'ready':True},'summary_status':{}}
    async def verify():return {'date':'2026-12-01','time':'16:00'}
    async def phase(name,callback):
        obj.pending=True
        return await callback()
    obj.read=read;obj.calendar=SimpleNamespace(verify=verify);recovery.phase=phase
    with pytest.raises(V2Stop,match='READBACK_UNVERIFIED'):await recovery.handoff()
    assert obj.pending is True


async def test_native_dom_rebind_dispatches_only_once(local_browser,monkeypatch):
    import json
    from browser.observed_control import protected_document
    from browser.protected_tabs import bind_confirmed_primary_tab
    from modules.rcs.contract import STAGE_FIELDS
    from modules.rcs.surface import SURFACE
    from modules.rcs.schedule_recovery import ScheduleRecovery
    browser=local_browser
    await browser.page.evaluate('document.body.innerHTML=`<label id="mode-label" for="mode">Send later</label><input type="radio" id="mode">`;window.clicks=0;document.getElementById("mode").onclick=()=>window.clicks++')
    browser.setup_binding=bind_confirmed_primary_tab(browser)
    obj=tools();obj.browser=browser;obj.timeout_ms=2500;obj.image=None;obj.values={'send_later':True}
    settings={'stage':'schedule','fields':STAGE_FIELDS['schedule'],'values':{},'picker':None}
    async def protect():return protected_document(browser)
    async def sample(**kwargs):return await browser.page.evaluate(SURFACE.replace('SETTINGS',json.dumps(settings))),await protect()
    obj.protect=protect
    obj.observer=SimpleNamespace(stage='schedule',sample=sample,schedule_readiness=lambda *args:{'ready':True},
                                 selected=lambda facts,field:facts['fields'][field]['selected'])
    async def read():
        facts,_=await sample()
        return {'stage':'schedule','visible':True,'fields':{'send_later':facts['fields']['send_later']['selected']},
                'schedule_readiness':{'ready':True},'summary_status':{}}
    async def selected(field):
        assert (await read())['fields'][field]
        obj.pending=False
        return {'ok':True,'independently_verified':True}
    async def guard(document):assert document==await protect()
    obj.read=read;obj.selected=selected;obj.guard_writes=guard;obj.claim=lambda:None;obj.count_action=lambda:None
    original=obj.target;attempts=[]
    async def target(selector,document,getter):
        attempts.append(1)
        if len(attempts)==1:
            async def stale():return None
            return await original(selector,document,stale)
        return await original(selector,document,getter)
    obj.target=target
    result=await ScheduleRecovery(obj).send_later()
    assert result['independently_verified']
    assert await browser.page.evaluate('window.clicks')==1
    assert len(attempts)==2
    # The real scoped mode handoff also requires native readback after confirmation.
    from pathlib import Path
    import modules.rcs.schedule_recovery as module
    await browser.page.evaluate('document.getElementById("mode").checked=false')
    obj.payload=json.loads(Path('modules/rcs/payload.json').read_bytes())
    obj.calendar=SimpleNamespace(settings={'day':int(obj.payload['schedule']['date'][-2:]),
                                          'hour':16,'minute':0,'months':[]})
    class Console:
        def __init__(self,**kwargs):pass
        async def confirm_sms_handoff(self,*args,done=False,**kwargs):
            if done:await browser.page.locator('#mode-label').click()
            return True
    monkeypatch.setattr(module,'OperatorConsole',Console)
    assert (await ScheduleRecovery(obj).phase('mode',lambda:obj.selected('send_later')))['independently_verified']
    assert obj.operator_assisted and not obj.pending
    assert await browser.page.evaluate('!window.__netcoreRcsScheduleRecovery')


async def test_scoped_operator_guard_blocks_ttl_publish_and_wrong_apply(local_browser):
    import json
    from modules.rcs.schedule_recovery import HANDOFF_GUARD
    browser=local_browser
    await browser.page.evaluate('''(()=>{document.body.innerHTML=`<label id="label" for="radio">Send later</label><input type="radio" id="radio"><input id="ttl" value="unchanged"><input id="date" readonly><button id="publish">Save and Preview</button><button id="apply">APPLY</button><select id="hour"><option>15</option><option>16</option></select>`;
      window.published=0;window.applied=0;document.getElementById('publish').onclick=()=>window.published++;
      window.popupOpen=false;document.getElementById('date').onclick=()=>window.popupOpen=true;
      window.dateEvents=0;document.getElementById('date').oninput=()=>window.dateEvents++;
      document.getElementById('apply').onclick=()=>{window.applied++;window.popupOpen=false;
        const d=document.getElementById('date');d.value='Dec 1, 2026 16:00';d.dispatchEvent(new Event('input',{bubbles:true}));};})()''')
    settings={'phase':'mode','control':'#radio','target':'#label','year':2026,'hour':16,'minute':0,
              'months':['dec','december'],'approved_displays':['Dec 01, 2026 16:00']}
    expression=HANDOFF_GUARD.replace('HANDOFF_SETTINGS',json.dumps(settings)).replace('CALENDAR_READ_EXPRESSION','({})')
    assert await browser.page.evaluate(expression)
    await browser.page.locator('#label').click()
    await browser.page.locator('#ttl').click()
    await browser.page.locator('#publish').click()
    assert await browser.page.evaluate('document.getElementById("radio").checked')
    assert await browser.page.evaluate('window.published')==0
    assert await browser.page.evaluate('document.getElementById("ttl").value')=='unchanged'
    assert await browser.page.evaluate('window.__netcoreRcsScheduleRecovery.blocked')>=2
    await browser.page.evaluate('window.__netcoreRcsScheduleRecovery.remove()')
    settings['phase']='date'
    view='({popup_count:window.popupOpen?1:0,date:{selector:"#date"},widget:{year:2026,month:"dec",day_selected:true,hour_value:document.getElementById("hour").value,minute_value:"00",hour:{selector:"#hour"},apply:{selector:"#apply"}}})'
    expression=HANDOFF_GUARD.replace('HANDOFF_SETTINGS',json.dumps(settings)).replace('CALENDAR_READ_EXPRESSION',view)
    assert await browser.page.evaluate(expression)
    await browser.page.locator('#date').click()
    await browser.page.locator('#apply').click()
    assert await browser.page.evaluate('window.applied')==0
    await browser.page.locator('#hour').select_option(['16'])
    await browser.page.locator('#apply').click()
    assert await browser.page.evaluate('window.applied')==1
    assert await browser.page.evaluate('window.dateEvents')==1
    await browser.page.evaluate('window.__netcoreRcsScheduleRecovery.remove()')
