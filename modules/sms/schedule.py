"""SMS Schedule readiness and guarded reuse of the existing calendar reader."""

import asyncio
import calendar
import json
from datetime import datetime
from time import monotonic

from browser.observed_control import observed_node
from modules.whatsapp.contract import V2Stop
from modules.whatsapp.schedule_draft import ScheduleDraft, _parse_display, _summary_matches


async def require_schedule_ready(executor):
    """Observe a protected Schedule for five seconds before its first write."""
    if executor.stage != 'schedule':
        raise V2Stop('SMS_SCHEDULE_STAGE_REQUIRED', owner='authorization')
    facts, document = await executor.snapshot()
    deadline = monotonic() + 12
    since = None
    anchor = None
    root_identity = None
    while True:
        selector = facts.get('observation_anchor')
        mode = facts.get('fields', {}).get('send_type', {})
        schedule = facts.get('fields', {}).get('schedule_datetime', {})
        controls = [mode, *(schedule.get(key, {}) for key in ('date', 'time'))]
        bound_controls = [control for control in controls if control.get('selector')]
        ready = (facts.get('stage_visible') and facts.get('scope_available') and selector
                 and (mode.get('enabled') is True or mode.get('matched') is True)
                 and all(control.get('enabled') is True for control in bound_controls[1:]
                         if mode.get('matched') is True))
        current_identity = None
        if ready:
            ready = await executor.browser.page.evaluate(r'''(q=>{
              const roots=document.querySelectorAll(q), root=roots.length===1?roots[0]:null;
              const visible=n=>!!n&&n.getClientRects().length>0&&getComputedStyle(n).visibility==='visible';
              return document.readyState==='complete'&&visible(root)&&!root.closest('[inert],[aria-hidden=true]')&&
                root.getAttribute('aria-busy')!=='true'&&
                ![...root.querySelectorAll('[aria-busy=true],[role=progressbar]')].some(visible);
            })(''' + json.dumps(selector) + ')') is True
            if ready:
                current_identity = (await observed_node(executor.browser, selector), tuple([
                    (control['selector'], await observed_node(executor.browser, control['selector']))
                    for control in bound_controls]))
        cached = getattr(executor, 'schedule_ready_identity', None)
        if (ready and getattr(executor, 'schedule_ready_document', None) == document
                and cached == current_identity):
            return
        if not ready:
            executor.schedule_ready_document = None
            since = None
        elif selector != anchor or root_identity != current_identity:
            anchor, root_identity = selector, current_identity
            since = monotonic() if anchor else None
        elif since is None:
            since = monotonic()
        if since is not None and monotonic() - since >= 5:
            executor.schedule_ready_document = document
            executor.schedule_ready_identity = root_identity
            executor.browser.trace.agent_event('sms_schedule_ready', role='observer', stage='schedule',
                                              observed_seconds=monotonic() - since)
            return
        if monotonic() >= deadline:
            raise V2Stop('SMS_SCHEDULE_READINESS_UNVERIFIED', owner='recognition')
        await asyncio.sleep(.25)
        facts, current = await executor.snapshot()
        if current != document:
            raise V2Stop('SMS_SCHEDULE_DOCUMENT_CHANGED', owner='browser', unsafe=True)


class SMSCalendar(ScheduleDraft):
    """Reuse calendar recognition/navigation; all SMS inputs use its claimed write gate.

    This class is internal to apply_sms_schedule. It does not register the inherited
    separately authorized WhatsApp draft/save operations as SMS capabilities.
    """

    def __init__(self, executor, document):
        self.tools = executor
        self.browser = executor.browser
        self.page = self.browser.page
        self.document = document
        self.expected = datetime.fromisoformat(executor.payload.schedule_datetime).replace(tzinfo=None)
        self.zone = executor.payload.timezone
        self.settings = {'day': self.expected.day, 'hour': self.expected.hour, 'minute': self.expected.minute,
                         'months': list(calendar.month_abbr)[1:] + list(calendar.month_name)[1:]}

    def stop(self, code, **facts):
        code = 'SMS_' + code if not code.startswith('SMS_') else code
        self.browser.trace.agent_event('sms_schedule_control_unresolved', role='observer', stage='schedule',
                                      code=code, **facts)
        raise V2Stop(code, owner='recognition')

    async def view(self):
        from modules.sms.executor import schedule_calendar_view

        if self.tools.stage != 'schedule' or await self.tools.protect() != self.document:
            raise V2Stop('SMS_SCHEDULE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
        facts = await self.page.evaluate(schedule_calendar_view(datetime.fromisoformat(
            self.tools.payload.schedule_datetime)))
        if await self.tools.protect() != self.document:
            raise V2Stop('SMS_SCHEDULE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
        if not isinstance(facts, dict) or facts.get('code'):
            self.stop('SCHEDULE_VIEW_UNAVAILABLE')
        if not facts.get('send_later') or facts.get('timezone') not in ([self.zone], ['Asia/Calcutta']):
            self.stop('SCHEDULE_MODE_OR_TIMEZONE_UNVERIFIED')
        return facts

    async def click(self, key, facts, *, method='native'):
        if method != 'native':
            self.stop('SCHEDULE_DISPATCH_REPLAY_FORBIDDEN')
        target = self.target(facts, key)
        if not target or not target.get('selector'):
            self.stop('SCHEDULE_' + key.upper() + '_NOT_BOUND')
        entry = {**target, 'enabled': True}
        loc, identity = await self.tools.locator(entry, self.document)
        fresh = await self.view()
        if self.target(fresh, key) != target or await observed_node(self.browser, target['selector']) != identity:
            self.stop('SCHEDULE_' + key.upper() + '_TARGET_CHANGED')
        if key == 'apply':
            self.require_values(fresh)
        await self.tools.write(lambda: loc.click(timeout=3000), interaction='schedule_' + key)

    async def click_and_check(self, key, initial, predicate, *, unchanged=None):
        # An unverified dispatched event is never replayed using another method.
        await self.click(key, initial)
        return await self.poll(predicate)

    async def prepare(self):
        facts = await self.view()
        if facts.get('popup_count'):
            self.stop('SCHEDULE_PICKER_OPEN_BEFORE_FIELD_ACTION')
        if not facts.get('date') or facts.get('date_count') != 1:
            self.stop('SCHEDULE_DATE_TIME_CONTROL_NOT_UNIQUE')
        stage, document = await self.tools.snapshot()
        anchor = stage.get('observation_anchor')
        if document != self.document or not stage.get('stage_visible') or not anchor:
            self.stop('SCHEDULE_SCOPE_UNVERIFIED')
        owned = await self.page.evaluate('(s=>{const root=document.querySelector(s.root),'
                                         'date=document.querySelector(s.date);return !!root&&!!date&&root.contains(date)})('
                                         + json.dumps({'root': anchor, 'date': facts['date']['selector']}) + ')')
        if owned is not True:
            self.stop('SCHEDULE_DATE_CONTROL_OUTSIDE_SCOPE')
        await self.click('date', facts)
        opened = await self.poll(lambda item: item.get('popup_count') == 1)
        if opened.get('popup_count') != 1:
            self.stop('SCHEDULE_DATE_PICKER_OPEN_NOT_VERIFIED')
        return opened

    async def set_time_part(self, field, expected, facts):
        widget = facts.get('widget') or {}
        target = widget.get(field)
        if not target:
            self.stop('SCHEDULE_' + field.upper() + '_CONTROL_NOT_BOUND')
        raw = widget.get(field + '_value')
        if str(raw).isdigit() and int(raw) == expected:
            return facts
        if target.get('tag') != 'SELECT':
            return await super().set_time_part(field, expected, facts)
        loc, identity = await self.tools.locator({**target, 'enabled': True}, self.document)
        options = await self.page.evaluate(r'''(s=>[...document.querySelector(s.q).options].filter(
          o=>!o.disabled&&/^\d{1,2}$/.test(o.textContent.trim())&&Number(o.textContent.trim())===s.n
          ).map(o=>o.value))(''' + json.dumps({'q': target['selector'], 'n': expected}) + ')')
        fresh = await self.view()
        if (len(options) != 1 or self.target(fresh, field) != target
                or await observed_node(self.browser, target['selector']) != identity):
            self.stop('SCHEDULE_' + field.upper() + '_OPTION_NOT_UNIQUE')
        await self.tools.write(lambda: loc.select_option(options, timeout=3000), interaction='schedule_' + field)
        after = await self.poll(lambda item: str((item.get('widget') or {}).get(field + '_value')).isdigit()
                                and int(item['widget'][field + '_value']) == expected)
        if str((after.get('widget') or {}).get(field + '_value')) not in {str(expected), f'{expected:02d}'}:
            self.stop('SCHEDULE_' + field.upper() + '_READBACK_MISMATCH')
        return after

    def require_values(self, facts):
        picker = facts.get('widget') or {}
        if (not picker or self.calendar_month(facts) != (self.expected.year, self.expected.month)
                or not picker.get('day_selected')
                or str(picker.get('hour_value')) not in {str(self.expected.hour), f'{self.expected.hour:02d}'}
                or str(picker.get('minute_value')) not in {str(self.expected.minute), f'{self.expected.minute:02d}'}):
            self.stop('SCHEDULE_PICKER_READBACK_INCOMPLETE')
        if datetime.fromisoformat(self.tools.payload.schedule_datetime) <= self.tools.clock():
            raise V2Stop('SMS_SCHEDULE_NOT_IN_FUTURE', owner='authorization')

    async def apply(self):
        facts = await self.prepare()
        facts = await self.set_date(facts)
        facts = await self.set_time_part('hour', self.expected.hour, facts)
        facts = await self.set_time_part('minute', self.expected.minute, facts)
        self.require_values(facts)
        await self.click('apply', facts)
        facts = await self.poll(lambda item: item.get('popup_count') == 0)
        if (facts.get('popup_count') or _parse_display(facts.get('date_value')) != self.expected
                or not _summary_matches(facts.get('summary', []), self.expected, self.zone)):
            raise V2Stop('SMS_SCHEDULE_APPLIED_READBACK_UNVERIFIED', owner='observer', unsafe=True)
        await self.tools.confirm_write('schedule_datetime')
