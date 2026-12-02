"""Adapt the established custom calendar procedure to the RCS session."""
import json

from browser.observed_control import observed_node, stagehand_locator
from modules.rcs.contract import schedule_time
from modules.whatsapp.contract import V2Stop
from browser.calendar_targets import schedule_display
from modules.whatsapp.schedule_draft import SCHEDULE_VIEW, ScheduleDraft, _parse_display, _summary_matches, _zone_matches


RCS_SCHEDULE_VIEW = SCHEDULE_VIEW.replace(
    r'[a-z]{3,9} \d{1,2}, \d{4}|\d{4}-\d\d-\d\d',
    r'[a-z]{3,9} \d{1,2}, \d{4}|\d{1,2} [a-z]{3,9} \d{4}|\d{4}-\d\d-\d\d',
).replace(
    'widget={month,year,month_candidates:',
    """const monthControl=months.length===1?months[0].closest('select,[role=combobox]'):null;
   const yearControl=years.length===1?years[0].closest('select,[role=combobox]'):null;
   widget={month_control:describe(monthControl),year_control:describe(yearControl),month,year,month_candidates:""",
)


class CalendarPayload:
    def __init__(self, payload):
        self.payload = payload
        self.timezone = payload['schedule']['timezone']

    def scheduled_local(self):
        return schedule_time(self.payload)

    def check_schedule(self):
        return self.scheduled_local()


class Calendar(ScheduleDraft):
    def __init__(self, executor):
        self.executor = executor
        self.browser = executor.browser
        self.payload = CalendarPayload(executor.payload)
        self.operation_timeout_ms = 2500
        super().__init__(self)

    async def view(self):
        before = await self.executor.protect()
        data = await self.page.evaluate(RCS_SCHEDULE_VIEW.replace('SETTINGS', json.dumps(self.settings)))
        if await self.executor.protect() != before:
            raise V2Stop('RCS_CALENDAR_DOCUMENT_CHANGED', owner='browser', unsafe=True)
        if not data or data.get('code'):
            raise V2Stop('RCS_CALENDAR_SURFACE_UNRESOLVED', owner='recognition')
        return data

    async def choose_calendar_header(self, key, labels, facts):
        target = facts['widget'].get(key)
        if not target or target['tag'] != 'SELECT':
            return facts
        document = await self.executor.protect()
        selector = target['selector']
        identity = await observed_node(self.browser, selector)
        locator = await stagehand_locator(self.browser, selector, identity)
        options = await self.page.evaluate(r"""(s=>{
          const e=document.querySelector(s.selector);
          return e?.tagName==='SELECT'?[...e.options].filter(o=>!o.disabled&&
            s.labels.includes(o.textContent.trim().toLowerCase())).map(o=>o.value):[];
        })(SETTINGS)""".replace('SETTINGS', json.dumps({'selector': selector, 'labels': labels})))
        if len(options) != 1 or (await self.view()).get('widget', {}).get(key) != target:
            self.stop('RCS_CALENDAR_HEADER_OPTION_UNRESOLVED')
        await self.executor.guard_writes(document)
        if await observed_node(self.browser, selector) != identity:
            self.stop('RCS_CALENDAR_HEADER_TARGET_CHANGED')
        self.executor.claim()
        self.executor.count_action()
        self.executor.pending = True
        await locator.select_option(options, timeout=self.operation_timeout_ms)
        self.executor.event('calendar_' + key)
        return await self.poll(lambda data: bool(data.get('widget')) and
            (str(data['widget']['year']) if key == 'year_control' else data['widget']['month']) in labels)

    async def set_date(self, facts):
        from calendar import month_abbr, month_name

        if self.calendar_month(facts)[0] != self.expected.year:
            facts = await self.choose_calendar_header('year_control', [str(self.expected.year)], facts)
        if self.calendar_month(facts)[1] != self.expected.month:
            facts = await self.choose_calendar_header('month_control',
                [month_abbr[self.expected.month].lower(), month_name[self.expected.month].lower()], facts)
        return await super().set_date(facts)

    async def set_time_part(self, field, expected, facts):
        target = (facts.get('widget') or {}).get(field) or {}
        current = (facts.get('widget') or {}).get(field + '_value')
        if current is not None and not str(current).isdigit():
            self.stop('RCS_CALENDAR_TIME_VALUE_UNREADABLE')
        native_change = target.get('tag') == 'SELECT' and (current is None or int(current) != expected)
        if native_change:
            await self.executor.guard_writes(await self.executor.protect())
            self.executor.claim()
            self.executor.count_action()
            self.executor.pending = True
        verified = await super().set_time_part(field, expected, facts)
        if native_change:
            self.executor.event('calendar_' + field + '_option', value=expected)
        return verified

    async def apply(self):
        self.payload.check_schedule()
        facts = await self.view()
        if not facts['send_later']:
            raise V2Stop('RCS_SEND_LATER_REQUIRED', owner='recognition')
        if len(facts['timezone']) != 1 or not _zone_matches(facts['timezone'][0], self.zone):
            raise V2Stop('RCS_SCHEDULE_TIMEZONE_UNVERIFIED', owner='recognition')
        if not facts['popup_count'] and schedule_display(facts['date_value']) == self.expected:
            verified = await self.verify()
            self.executor.pending = False
            return verified
        if not facts['popup_count']:
            facts = await self.click_and_check('date', facts, lambda f: f['popup_count'] == 1)
        if facts['popup_count'] != 1:
            raise V2Stop('RCS_CALENDAR_NOT_OPEN', owner='recognition')
        facts = await self.set_date(facts)
        facts = await self.set_time_part('hour', self.expected.hour, facts)
        facts = await self.set_time_part('minute', self.expected.minute, facts)
        picker = facts.get('widget')
        if (not picker or self.calendar_month(facts) != (self.expected.year, self.expected.month)
                or not picker['day_selected'] or picker['hour_value'] is None or picker['minute_value'] is None
                or int(picker['hour_value']) != self.expected.hour or int(picker['minute_value']) != self.expected.minute):
            raise V2Stop('RCS_CALENDAR_VALUES_UNVERIFIED', owner='recognition')
        await self.click('apply', facts)
        verified = await self.verify()
        self.executor.pending = False
        return verified

    async def click(self, key, facts, *, method='native'):
        target = self.target(facts, key)
        if not target or not target.get('selector'):
            self.stop('SCHEDULE_' + key.upper() + '_NOT_BOUND')
        selector = target['selector']
        identity = await observed_node(self.browser, selector)
        locator = await stagehand_locator(self.browser, selector, identity)
        if self.target(await self.view(), key) != target or await observed_node(self.browser, selector) != identity:
            self.stop('SCHEDULE_' + key.upper() + '_TARGET_CHANGED')
        await self.executor.guard_writes(await self.executor.protect())
        self.executor.claim()
        self.executor.count_action()
        self.executor.pending = True
        await locator.click(timeout=self.operation_timeout_ms)
        self.executor.event('calendar_' + key)

    async def click_and_check(self, key, initial, predicate, *, unchanged=None):
        await self.click(key, initial)
        self.executor.event('browser_wait', operation='calendar ' + key)
        return await self.poll(predicate)

    def predicates(self, facts, summary_rows=None):
        """Independent committed-schedule predicates (shared SMS display rules, live a99d9fc/9453a84f)."""
        rows = summary_rows or {}
        summary_value = schedule_display(rows.get('schedule')) if rows.get('schedule') else None
        return {
            'picker_closed': not facts['popup_count'],
            'field_display_recognized': schedule_display(facts['date_value']) is not None,
            'field_matches': schedule_display(facts['date_value']) == self.expected,
            'send_later': bool(facts['send_later']),
            'single_timezone': len(facts['timezone']) == 1,
            'timezone_matches': len(facts['timezone']) == 1 and _zone_matches(facts['timezone'][0], self.zone),
            # The labeled Summary row, or the older same-line "Time zone:" summary form.
            'summary_matches': (summary_value == self.expected and (not rows.get('timezone')
                                or _zone_matches(rows['timezone'], self.zone)))
                               or _summary_matches(facts['summary'], self.expected, self.zone),
        }

    async def verify(self, *, wait=True, summary_rows=None):
        facts = await (self.poll(lambda f: not f['popup_count'] and schedule_display(f['date_value']) == self.expected)
                       if wait else self.view())
        checks = self.predicates(facts, summary_rows)
        if not all(checks.values()):
            self.executor.browser.trace.agent_event(
                'rcs_schedule_readback_predicates', role='observer', stage='schedule', **checks,
                timezone_count=len(facts['timezone']), summary_regions=len(facts['summary']))
            raise V2Stop('RCS_SCHEDULE_READBACK_UNVERIFIED', owner='recognition')
        return {'date': self.expected.date().isoformat(), 'time': self.expected.strftime('%H:%M'), 'timezone': self.zone}
