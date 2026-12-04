"""Bounded Schedule field recovery inside the continuous Campaign Doer's MCP call."""
import asyncio
import json
from time import monotonic

from browser.observed_control import observed_node
from browser.operator_console import OperatorConsole
from modules.rcs.calendar import RCS_SCHEDULE_VIEW
from modules.rcs.channel_profile import RCS
from modules.rcs.contract import STAGE_FIELDS, schedule_time
from modules.whatsapp.contract import SetupStop, V2Stop
from modules.whatsapp.schedule_draft import _zone_matches


HANDOFF_GUARD = r'''(()=>{
 const s=HANDOFF_SETTINGS,read=()=>CALENDAR_READ_EXPRESSION;
 if(window.__netcoreRcsScheduleRecovery)return false;
 const state={blocked:0,clicks:0,changes:0},prior=new Map();let openedByDate=false,applyAuthorized=false;
 const node=q=>q?document.querySelector(q):null;
 const within=(target,q)=>!!q&&!!node(q)?.contains(target);
 const stamp=value=>String(value||'').replace(/\s+/g,' ').trim().toLowerCase().replace(/\b0(\d)\b/g,'$1');
 const monthOk=w=>w&&w.year===s.year&&s.months.includes(w.month);
 const complete=w=>monthOk(w)&&w.day_selected&&/^\d{1,2}$/.test(w.hour_value??'')&&
   /^\d{1,2}$/.test(w.minute_value??'')&&Number(w.hour_value)===s.hour&&Number(w.minute_value)===s.minute;
 const permit=event=>{
   const target=event.target instanceof Element?event.target:null;
   if(!target||event.type==='submit')return false;
   if(s.phase==='mode')return (within(target,s.control)||within(target,s.target))&&
     (!['input','change'].includes(event.type)||node(s.control)?.checked===true);
   const facts=read(),w=facts.widget;
   if(within(target,facts.date?.selector)&&['input','change','beforeinput'].includes(event.type))
     return applyAuthorized&&s.approved_displays.some(value=>stamp(value)===stamp(node(facts.date.selector)?.value));
   if(facts.popup_count===0){
     const allowed=event.type==='click'&&within(target,facts.date?.selector);
     if(allowed){openedByDate=true;applyAuthorized=false;}
     return allowed;
   }
   if(!openedByDate||facts.popup_count!==1||!w)return false;
   const parts=['year_control','month_control','hour','minute'];
   for(const part of parts){
     const control=node(w[part]?.selector);
     if(!control?.contains(target))continue;
     if(!prior.has(control))prior.set(control,control.value);
     if(['input','change','beforeinput'].includes(event.type)&&control.tagName==='SELECT'){
       const value=control.selectedOptions[0]?.textContent.trim().toLowerCase();
       const valid=part==='month_control'?s.months.includes(value):/^\d{1,4}$/.test(value||'')&&
         Number(value)===(part==='year_control'?s.year:part==='hour'?s.hour:s.minute);
       if(!valid){control.value=prior.get(control);return false;}
       prior.set(control,control.value);
     }
     return true;
   }
   if(within(target,w.apply?.selector)){
     const allowed=event.type==='click'&&complete(w);if(allowed)applyAuthorized=true;return allowed;
   }
   if(within(target,w.day?.selector))return event.type==='click'&&monthOk(w);
   return event.type==='click'&&['next','previous','hour_option','minute_option'].some(key=>within(target,w[key]?.selector));
 };
 const handler=event=>{
   if(!permit(event)||state.clicks>=(s.phase==='mode'?4:40)){
     state.blocked++;event.preventDefault();event.stopImmediatePropagation();return;
   }
   if(event.type==='click')state.clicks++;
   if(event.type==='change')state.changes++;
 };
 const events=['click','keydown','beforeinput','input','change','submit'];
 for(const name of events)document.addEventListener(name,handler,true);
 state.remove=()=>{for(const name of events)document.removeEventListener(name,handler,true);delete window.__netcoreRcsScheduleRecovery;};
 window.__netcoreRcsScheduleRecovery=state;return true;
})()'''


class ScheduleRecovery:
    channel = RCS

    def __init__(self, tools):
        self.tools = tools
        self.channel = getattr(tools, 'channel', RCS)
        self.approaches = []
        self.handoff_used = False
        self.deadline = None

    async def confirm(self, console, prompt_id, instruction, *, done=False):
        remaining = (self.deadline or monotonic() + 40) - monotonic()
        if remaining < 1:
            raise V2Stop(self.channel.c('SCHEDULE_HANDOFF_TIMEOUT'), owner='authorization', unsafe=True)
        try:
            return await asyncio.wait_for(console.confirm_sms_handoff(prompt_id,
                instruction + f' Remaining handoff time: {int(remaining)} seconds.',
                max(1, int(remaining)), done=done), remaining)
        except asyncio.TimeoutError:
            raise V2Stop(self.channel.c('SCHEDULE_HANDOFF_TIMEOUT'), owner='authorization', unsafe=True) from None

    async def current(self, document):
        tools = self.tools
        if tools.pending or tools.stage != 'schedule' or await tools.protect() != document:
            raise V2Stop(self.channel.c('SCHEDULE_RECOVERY_SCOPE_CHANGED'), owner='authorization', unsafe=True)
        for _ in range(5):
            facts = await tools.read()
            if (facts.get('stage') != 'schedule' or not facts.get('visible')
                    or 'MISMATCH' in facts.get('summary_status', {}).values()):
                raise V2Stop(self.channel.c('SCHEDULE_RECOVERY_STATE_UNVERIFIED'), owner='recognition')
            if facts.get('schedule_readiness', {}).get('ready'):
                return facts
            await asyncio.sleep(.35)
        raise V2Stop(self.channel.c('SCHEDULE_CONTROLS_NOT_STABLE'), owner='recognition')

    async def accessibility(self, field):
        tools = self.tools
        facts, document = await tools.observer.sample()
        selector = facts['fields'].get('send_later', {}).get('control') if field == 'send_later' else (
            (await tools.calendar.view()).get('date') or {}).get('selector')
        if not selector:
            tools.event('schedule_accessibility_binding', field=field, ok=False, reason='control_unbound')
            return False
        identity = await observed_node(tools.browser, selector)
        tree = await tools.browser.guard.send('Accessibility.getFullAXTree', {'depth':12}, document[1])
        if await tools.protect() != document:
            raise V2Stop(self.channel.c('ACCESSIBILITY_DOCUMENT_CHANGED'), owner='browser', unsafe=True)
        expected = 'send later' if field == 'send_later' else 'select date and time'
        role = 'radio' if field == 'send_later' else 'textbox'
        matches = [node for node in tree.get('nodes', []) if not node.get('ignored')
                   and node.get('role', {}).get('value') == role
                   and str(node.get('name', {}).get('value', '')).strip(' :*').casefold() == expected]
        valid = (len(matches) == 1 and matches[0].get('backendDOMNodeId') == identity[-1]
                 and await observed_node(tools.browser, selector) == identity)
        tools.event('schedule_accessibility_binding', field=field, ok=valid, matching_nodes=len(matches))
        return valid

    async def send_later(self):
        tools = self.tools
        document = await tools.protect()
        for approach in ('dom', 'accessibility'):
            if approach in self.approaches:
                continue
            for attempt in range(2 if approach == 'dom' else 1):
                facts = await self.current(document)
                if facts['fields'].get('send_later'):
                    return await tools.selected('send_later')
                if approach not in self.approaches:
                    self.approaches.append(approach)
                if approach == 'accessibility' and not await self.accessibility('send_later'):
                    break
                try:
                    await tools.act('send_later', 'target', lambda loc:loc.click(timeout=tools.timeout_ms), pending=True,
                                    pointer=True)
                    return await tools.selected('send_later')
                except (V2Stop, SetupStop) as error:
                    stale = error.code in (self.channel.c('TARGET_STALE'),'STALE_CONTROL_REFERENCE',
                                           'CONTROL_IDENTITY_NOT_UNIQUE','ACTION_LOCATOR_NOT_UNIQUE')
                    if not stale or tools.pending or getattr(error, 'unsafe', False):
                        raise
                    # Revalidate the actual protected state before another bind; no dispatch occurred.
                    await self.current(document)
                    tools.event('schedule_binding_recovery', field='send_later', approach=approach,
                                attempt=attempt + 1, dispatch_status='NOT_DISPATCHED', code=error.code)
        return await self.handoff()

    async def calendar_failure(self, error):
        if self.tools.pending or error.unsafe:
            raise error
        document = await self.tools.protect()
        await self.current(document)
        self.tools.event('schedule_calendar_recovery', code=error.code, dispatch_status='NOT_DISPATCHED')
        # The existing calendar procedure is the DOM approach. Inspect the independent AX target next.
        for approach in ('dom', 'accessibility'):
            if approach not in self.approaches:
                self.approaches.append(approach)
        await self.accessibility('schedule')
        return await self.handoff()

    async def phase(self, phase, verify):
        tools = self.tools
        document = await tools.protect()
        console = OperatorConsole(event_sink=lambda event:tools.browser.trace.agent_event(
            'operator_decision', role='controller', **event))
        scheduled = schedule_time(tools.payload)
        instruction = ('Select only Send later. Do not change the TTL or any other control.' if phase == 'mode' else
                       f'Apply only {scheduled.strftime("%d %B %Y %H:%M")} {tools.payload["schedule"]["timezone"]}. '
                       'Leave the actual default TTL unchanged. Do not click Save, Save and Preview, Publish, Activate or Send.')
        prompt_id = 'rcs_schedule_' + phase
        if await self.confirm(console, prompt_id, instruction) not in (True, 'yes'):
            raise V2Stop(self.channel.c('OPERATOR_STOP'), owner='authorization', unsafe=True)
        await self.current(document)
        await tools.guard_writes(document)
        facts, _ = await tools.observer.sample()
        row = facts['fields'].get('send_later', {})
        if phase == 'mode':
            tools.require(row.get('control') and row.get('target'), self.channel.c('SCHEDULE_HANDOFF_TARGET_UNBOUND'))
        else:
            view = await tools.calendar.view()
            tools.require(view.get('date') and view.get('send_later') and view.get('popup_count') == 0
                          and len(view.get('timezone', [])) == 1
                          and _zone_matches(view['timezone'][0], tools.payload['schedule']['timezone']),
                          self.channel.c('SCHEDULE_HANDOFF_CALENDAR_UNBOUND'))
        settings = {'phase':phase,'control':row.get('control'),'target':row.get('target'),
                    'year':scheduled.year,'hour':scheduled.hour,'minute':scheduled.minute,
                    'months':[scheduled.strftime('%b').lower(),scheduled.strftime('%B').lower()],
                    'approved_displays':[scheduled.strftime(pattern) for pattern in (
                        '%b %d, %Y %I:%M %p','%B %d, %Y %I:%M %p','%b %d, %Y %H:%M',
                        '%Y-%m-%d %H:%M','%Y-%m-%dT%H:%M','%B %d, %Y %H:%M',
                        '%d %B %Y %I:%M %p','%d %b %Y %I:%M %p','%d %B %Y %H:%M','%d %b %Y %H:%M')]}
        expression = HANDOFF_GUARD.replace('HANDOFF_SETTINGS', json.dumps(settings)).replace(
            'CALENDAR_READ_EXPRESSION', RCS_SCHEDULE_VIEW.replace('SETTINGS', json.dumps(tools.calendar.settings)))
        tools.claim()  # Manual field events may persist; retain the existing durable claim.
        tools.require(await tools.browser.page.evaluate(expression) is True, self.channel.c('SCHEDULE_HANDOFF_GUARD_UNAVAILABLE'))
        tools.pending = True
        tools.operator_assisted = True
        try:
            if await self.confirm(console, prompt_id, instruction, done=True) not in (True, 'yes'):
                raise V2Stop(self.channel.c('OPERATOR_STOP'), owner='authorization', unsafe=True)
            if await tools.protect() != document:
                raise V2Stop(self.channel.c('SCHEDULE_HANDOFF_DOCUMENT_CHANGED'), owner='authorization', unsafe=True)
            tools.require(await tools.browser.page.evaluate(
                'window.__netcoreRcsScheduleRecovery?.blocked') == 0, self.channel.c('SCHEDULE_HANDOFF_SCOPE_VIOLATION'))
            result = await verify()
            tools.require(await tools.browser.page.evaluate(
                'window.__netcoreRcsScheduleRecovery?.blocked') == 0, self.channel.c('SCHEDULE_HANDOFF_SCOPE_VIOLATION'))
            stats = await tools.browser.page.evaluate('(()=>{const s=window.__netcoreRcsScheduleRecovery;'
                'return {clicks:s.clicks,changes:s.changes,blocked:s.blocked}})()')
            for _ in range(stats['clicks']):
                tools.count_action()
            tools.event('schedule_operator_actions', phase=phase, **stats)
            return result
        finally:
            if await tools.protect() == document:
                await tools.browser.page.evaluate('window.__netcoreRcsScheduleRecovery?.remove()')

    async def handoff(self):
        tools = self.tools
        if getattr(tools, 'autonomous_mode', False):
            tools.event('schedule_autonomous_stop', dispatch_status='OUTCOME_UNVERIFIED' if tools.pending else 'NOT_DISPATCHED',
                        approaches=list(self.approaches), operator_assistance_permitted=False)
            from modules.rcs.tools import autonomous_exhaustion
            raise autonomous_exhaustion(tools.pending, tools.channel)
        if self.handoff_used or tools.pending:
            raise V2Stop(self.channel.c('SCHEDULE_RECOVERY_EXHAUSTED'), owner='recognition', unsafe=True)
        deadline = getattr(tools, 'tool_deadline', None)
        if deadline is not None and deadline - monotonic() < 20:
            # No manual interaction started: let the same Doer request the composed field
            # again with a fresh MCP call window, without rerunning exhausted approaches.
            return {'ok':False,'code':self.channel.c('SCHEDULE_HANDOFF_READY'),'retry_safe':True,'terminal':False}
        self.deadline = deadline or monotonic() + 40
        self.handoff_used = True
        document = await tools.protect()
        current = await self.current(document)
        tools.event('schedule_operator_handoff', dispatch_status='NOT_DISPATCHED', approaches=self.approaches)
        if not current['fields'].get('send_later'):
            await self.phase('mode', lambda:tools.selected('send_later'))
            current = await tools.read()
        # Capture the complete actual original expiry after Send later exposes its controls.
        # December 30 or explanatory duration text is never a substitute for this readback.
        if self.channel.ttl and not current['fields'].get('ttl'):
            current = await tools.recover_ttl()
        tools.require(not self.channel.ttl or current['fields'].get('ttl') and tools.observer.original_ttl is not None,
                      self.channel.c('SCHEDULE_HANDOFF_DEFAULT_TTL_UNVERIFIED'))
        if not current['fields'].get('schedule'):
            async def verified_schedule():
                await tools.calendar.verify()
                result = await tools.read()
                tools.require(all(result['fields'].get(key) for key in STAGE_FIELDS['schedule'])
                              and 'MISMATCH' not in result.get('summary_status', {}).values(),
                              self.channel.c('SCHEDULE_HANDOFF_READBACK_UNVERIFIED'))
                return result
            await self.phase('date', verified_schedule)
        tools.pending = False
        tools.control_revision += 1
        tools.event('schedule_operator_verified', ok=True, operator_assisted=True)
        return {'ok':True,'independently_verified':True,'operator_assisted':True}
