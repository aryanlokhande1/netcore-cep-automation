"""RCS adapter for the shared generic browser capabilities (``browser/capabilities.py``).

The continuous RCS Campaign Doer uses the same observe/inspect/click/type/select/key tools as
SMS. This adapter supplies only what is RCS-specific: the protected RCS document, the owned
targets of each RCS field (from the existing RCS surface and the shared calendar view), the
persistence claim around each dispatch, and the independent RCS Observer readback.

Not advertised for RCS: ``browser_screenshot`` and ``browser_pointer``. RCS visual evidence
keeps its own privacy-checked path (``observe_rcs`` approach=visual and ``rcs_pointer``).
"""

import asyncio
from datetime import datetime
from time import monotonic
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from langchain_core.tools import StructuredTool

from browser.calendar_targets import calendar_targets, schedule_calendar_view
from browser.capabilities import _normalize  # the policy compares normalized option text
from modules.rcs.channel_profile import RCS
from modules.rcs.contract import schedule_time
from modules.rcs.job import RCS_MEDIUM
from modules.whatsapp.contract import V2Stop

# Generic tools RCS supports with exactly these semantics (see module docstring).
RCS_CAPABILITY_TOOLS = frozenset({'browser_observe', 'browser_inspect', 'browser_scroll', 'browser_wait',
                                  'browser_click', 'browser_type', 'browser_select', 'browser_hover', 'browser_key'})
GENERIC_LABELS = frozenset({
    'form', 'page', 'control', 'overlay', 'app_chrome', 'button', 'clickable', 'focusable', 'editable', 'message',
    'icon', 'label', 'text', 'search', 'radio', 'checkbox', 'switch', 'listbox', 'menu', 'dialog', 'grid', 'number',
    'date', 'time', 'on', 'off', 'list', 'add', 'expand_more', 'more_horiz', 'more_vert', 'advanced', 'summary',
    'publish', 'settings', 'finish later', 'save & publish', 'activate', 'send', 'launch', 'next step',
    'save and preview', 'previous month', 'next month', 'hour', 'minute', 'apply', 'setup', 'audience', 'content',
    'schedule', 'preview', 'send later', 'send now', 'time to live', 'ttl', 'lists/segments', 'template',
})



def approved_when(payload):
    """The approved send time in the tenant zone (renderings only; writes still require a future time)."""
    schedule = payload['schedule']
    return datetime.fromisoformat(f'{schedule["date"]}T{schedule["time"]}').replace(tzinfo=ZoneInfo(schedule['timezone']))


class RCSCapabilityAdapter:
    """Mixin for ``modules.rcs.tools.CampaignTools``."""

    capabilities = None
    channel = RCS  # the channel profile; RCS unless the workflow binds another

    # ----- identity, scope and vocabulary ------------------------------------------------------

    def capability_code(self, code):
        return self.channel.c(code)

    async def capability_document(self):
        return await self.protect()

    def capability_read_only(self):
        return self.stage in {'entry', 'preview'} or bool(self.stop)

    def capability_stage_fields(self):
        return tuple(name for name in self.channel.stages.get(self.stage, ()) if name not in self.channel.read_only_fields)

    def capability_stage_names(self):
        return tuple(self.channel.stages)

    def capability_approved_texts(self):
        texts = [(name, value) for name, values in self.values.items()
                 for value in (values if isinstance(values, list) else [values]) if isinstance(value, str) and value]
        if 'utm_medium' in self.channel.fields and 'utm_medium' not in self.channel.read_only_fields:
            texts.append(('utm_medium', RCS_MEDIUM))
        texts.append(('send_later', 'Send later'))
        when = approved_when(self.payload)
        hour12 = when.strftime('%I:%M %p')
        for rendering in {when.strftime(fmt) for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y', '%d-%m-%Y', '%d %b %Y',
                                                          '%b %d, %Y', '%d %B %Y', '%B %d, %Y', '%H:%M')} | {
                              hour12, hour12.lstrip('0'), when.strftime('%B %Y'), when.strftime('%b %Y')}:
            texts.append(('schedule', rendering))
        texts.extend(('schedule', rendering) for rendering in {
            str(when.day), str(when.hour), when.strftime('%H'), str(when.minute), when.strftime('%M')})
        return texts

    def capability_public_labels(self):
        import calendar

        when = approved_when(self.payload)
        return GENERIC_LABELS | {label.casefold() for field in self.channel.fields.values() for label in field.labels} | {
            *(name.lower() for name in (*calendar.month_abbr[1:], *calendar.month_name[1:])),
            *(str(value) for value in range(1, 32)), *(f'{value:02d}' for value in range(60)), str(when.year)}

    def capability_same_document(self, before, after):
        """Same protected document whose URL changed only in its fragment (for example the create
        route settling to #setup). Both identities were already route-validated by protect()."""
        return (self.stage != 'entry' and before[:-1] == after[:-1]
                and urlsplit(before[-1])._replace(fragment='') == urlsplit(after[-1])._replace(fragment=''))

    # ----- ownership --------------------------------------------------------------------------

    async def capability_action_targets(self, field, document):
        return (await self.capability_field_targets(field, document))['targets']

    async def capability_field_targets(self, field, document):
        """Permit only the field's Observer-bound control, its owned popup search and exact approved option."""
        from browser.capabilities import Recoverable

        if field in self.channel.read_only_fields or field not in self.channel.stages.get(self.stage, ()):
            raise Recoverable(self.channel.c('BROWSER_FIELD_NOT_WRITABLE_IN_STAGE'), field=field)
        facts, current = await self.observer.sample(picker=field)
        if current[:-1] != document[:-1]:
            raise V2Stop(self.channel.c('STAGE_DOCUMENT_CHANGED'), owner='browser', unsafe=True)
        if not facts.get('visible_stage'):
            raise Recoverable(self.channel.c('BROWSER_FIELD_SCOPE_UNVERIFIED'), field=field)
        verified = {name: self.observer.selected(facts, name) for name in self.channel.stages[self.stage]}
        if self.channel.unresolved_prerequisites(field, verified):
            raise Recoverable(self.channel.c('BROWSER_FIELD_PREREQUISITE_UNVERIFIED'), field=field)
        row = facts['fields'].get(field) or {}
        kind = self.channel.fields[field].kind
        wanted = self.values.get(field)
        targets, pending = {}, []

        def add(binding, part='widget', values=None, purpose=None):
            selector = binding.get('selector') if isinstance(binding, dict) else binding
            if selector:
                targets[selector] = {'part': part, 'values': values, **({'purpose': purpose} if purpose else {})}

        control = row.get('target') or row.get('control')
        if kind == 'calendar':
            when = schedule_time(self.payload)
            view = await self.browser.page.evaluate(schedule_calendar_view(when)) or {}
            calendar_view = view.get('widget') or {}
            if not calendar_view:
                add(view.get('date'), purpose='calendar date field: click once to open the calendar')
                pending.append('OPEN_THE_SCHEDULE_DATE_FIELD' if view.get('date') else 'SCHEDULE_DATE_FIELD_NOT_BOUND')
            elif calendar_targets(calendar_view, when, add, pending, record=lambda **state: (
                    self.browser.trace.agent_event(self.channel.kind('schedule_picker_state'), role='observer', stage='schedule',
                                                   field=field, **state))):
                pending.append('APPROVED_DATE_TIME_SET_CLICK_APPLY')
        elif not row:
            if field == 'google_analytics_tracking' and facts.get('ga_expand'):
                add(facts['ga_expand'], 'browse', purpose='expand the section that holds Google Analytics tracking')
                pending.append('EXPAND_SECTION_TO_BIND_SWITCH')
            else:
                pending.append('FIELD_CONTROL_NOT_RECOGNIZED')
        elif kind == 'text':
            add(control, 'commit', purpose='approved text input')
        elif kind == 'retained':
            if row.get('selected') is not True and not row.get('target'):
                await asyncio.sleep(2)                       # the page may still be filling or enabling it
                facts, current = await self.observer.sample(picker=field)
                if current[:-1] != document[:-1]:
                    raise V2Stop(self.channel.c('STAGE_DOCUMENT_CHANGED'), owner='browser', unsafe=True)
                row = facts['fields'].get(field) or {}
            if row.get('selected') is True:
                pending.append('POPULATED_BY_NETCORE_KEEP_THE_VALUE')
            elif not row:
                pending.append('FIELD_CONTROL_NOT_RECOGNIZED')
            elif not row.get('target'):
                raise V2Stop(self.channel.c('MEDIUM_BLANK_AND_NOT_EDITABLE'), owner='application')
            else:
                add(row['target'], 'commit', values=[_normalize(RCS_MEDIUM)],
                    purpose=f'blank: fill {RCS_MEDIUM} once')
        elif kind in {'radio', 'switch'}:
            if row.get('selected') is True:
                pending.append('ALREADY_IN_APPROVED_STATE_OBSERVE_TO_VERIFY')
            else:
                add(control, 'commit', purpose='click once: currently differs from the approved state')
        elif kind in {'picker', 'tag'}:
            picker = row.get('picker') or {}
            if row.get('native'):
                add(control, 'commit', values=[_normalize(value) for value in (wanted if isinstance(wanted, list) else [wanted])],
                    purpose='native select: browser_select the approved option')
            else:
                add(control, 'search' if kind == 'tag' else 'widget', purpose='picker opener')
                add(picker.get('search'), 'search', purpose='owned search inside the open popup')
                # With more approved values still to select, this one cannot verify the field yet: it is a step of the
                # selection, and only the last value is the committing write whose readback must verify.
                more = (picker.get('missing') or 0) > 1
                add(picker.get('option'), 'widget' if more else 'commit',
                    purpose='exact approved option, with more values to follow: click once, then observe' if more
                    else 'exact approved option: click once')
                if not picker.get('popup'):
                    pending.append('OPTION_AWAITS_OWNED_OPEN_POPUP')
                elif not picker.get('option'):
                    pending.append('TYPE_APPROVED_VALUE_IN_OWNED_SEARCH' if picker.get('search')
                                   and not picker.get('searched') else 'EXACT_APPROVED_OPTION_NOT_VISIBLE')
        elif kind == 'gallery':
            gallery = row.get('gallery') or {}
            add(gallery.get('toggle'), 'browse', purpose='open the template search')
            add(gallery.get('search'), 'search', purpose='template search: fill the approved name, then press Enter')
            add(gallery.get('card'), 'browse', purpose='the approved template\'s card: hover it to show its menu button')
            add(gallery.get('menu'), 'widget', purpose='the card\'s menu button: click it to open the menu')
            add(gallery.get('use'), 'commit', purpose='Use this template: click once')
            pending.append('ANOTHER_TEMPLATE_IS_SELECTED' if gallery.get('change') and not row.get('selected') else
                           'TEMPLATE_VERIFIED' if gallery.get('change') else
                           'CLICK_USE' if gallery.get('use') else
                           'CLICK_THE_CARD_MENU_BUTTON' if gallery.get('menu') else
                           'HOVER_THE_CARD_TO_SHOW_ITS_MENU' if gallery.get('card') else
                           'SEARCHED_WAIT_FOR_THE_EXACT_CARD' if gallery.get('searched') else
                           'SEARCH_THE_APPROVED_TEMPLATE_NAME')
        if self.stage == 'schedule' and field == 'send_later':
            readiness = self.observer.schedule_readiness(facts, current)
            if not readiness.get('ready'):
                targets.clear()
                pending.append('SCHEDULE_CONTROLS_SETTLING_WAIT_THEN_OBSERVE')
        if (await self.protect())[:-1] != document[:-1]:
            raise V2Stop(self.channel.c('STAGE_DOCUMENT_CHANGED'), owner='browser', unsafe=True)
        return {'targets': targets, 'pending': pending}

    # ----- independent Observer ---------------------------------------------------------------

    def capability_verified_fields(self):
        last = self.observer.last
        return ({name: ok is True for name, ok in last.get('fields', {}).items()}
                if last.get('stage') == self.stage else {})

    def capability_field_status(self):
        last = self.observer.last
        if last.get('stage') != self.stage or not last.get('visible'):
            return None
        bound = set(last.get('bound_controls') or ())
        if last.get('schedule_check'):  # the committed schedule was read; its predicates failed
            bound.add('schedule')
        return {name: ('VERIFIED' if ok is True else 'VALUE_NOT_VERIFIED' if name in bound else 'CONTROL_UNRECOGNIZED')
                for name, ok in last.get('fields', {}).items()}

    async def capability_readback(self, *, settle_field=None):
        """Independent readback; with settle_field, bounded read-only settling (nothing is re-dispatched)."""
        facts = await self.read()
        spec = self.channel.fields.get(settle_field)
        deadline = monotonic() + (15 if spec is not None and spec.kind == 'gallery' else 4)  # Use loads the template
        while (settle_field and facts.get('fields', {}).get(settle_field) is not True
               and monotonic() < deadline and not self.stop):
            await asyncio.sleep(.35)
            facts = await self.read()
        if facts.get('stage') != self.stage or not facts.get('visible'):
            return {}
        return {name: ok is True for name, ok in facts.get('fields', {}).items()}

    # ----- writes -----------------------------------------------------------------------------

    async def capability_authorize_write(self):
        if self.stop or self.stage in {'entry', 'preview'} or self.claim is None:
            raise V2Stop(self.channel.c('SHARED_WRITE_NOT_AUTHORIZED'), owner='authorization')
        await self.protect()  # grant expiry, owned tab, tenant route and document coherence

    async def capability_dispatch(self, prepare, *, field, tool, interaction):
        """Claim-guarded generic dispatch; the protected document is rechecked afterwards."""
        document = await self.protect()
        await self.guard_writes(document)
        operation = await prepare()
        self.claim()
        self.count_action()
        self.pending = True
        self.image = None
        self.event('dispatch', field=field, operation=interaction, tool=tool, source='generic_capability')
        try:
            await operation()
        except Exception:
            raise V2Stop(self.channel.c('WRITE_OUTCOME_UNCERTAIN'), owner='uncertain_write', unsafe=True) from None
        await asyncio.sleep(.3)
        current = await self.protect()
        if current[:-1] != document[:-1]:
            raise V2Stop(self.channel.c('STAGE_DOCUMENT_CHANGED'), owner='browser', unsafe=True)

    def capability_finish_write(self):
        # The capability completed its effect check and independent field readback.
        self.pending = False
        self.control_revision += 1

    # ----- visual (not advertised for RCS; see module docstring) ------------------------------

    async def capability_visual_anchor(self):
        return None

    async def capability_screenshot(self, selector, *, stage_view):
        return None

    def capability_last_capture_gap(self):
        return self.channel.c('GENERIC_SCREENSHOT_NOT_ADVERTISED_USE_OBSERVE_RCS_VISUAL')

    # ----- tool registration ------------------------------------------------------------------

    def capability_tools(self):
        """The supported generic tools, with any stop converted into this Doer's terminal result."""
        writable = tuple(name for name in self.channel.fields if name not in self.channel.read_only_fields)
        tools = []
        for tool in self.capabilities.registered_tools(fields=writable):
            if tool.name not in RCS_CAPABILITY_TOOLS:
                continue
            tools.append(StructuredTool.from_function(
                coroutine=self._guarded_capability(tool.name, tool.coroutine), name=tool.name,
                description=tool.description.replace('advance_sms_stage', self.channel.tool('advance_rcs')),
                args_schema=tool.args_schema))
        return tools

    def _guarded_capability(self, name, coroutine):
        async def invoke(**arguments):
            if self.stop:
                return self.stop
            if self.stage == 'entry':
                return {'ok': False, 'code': self.channel.c('TOOL_OUTSIDE_STAGE'), 'stage': self.stage,
                        'next': self.channel.tool('open_rcs_campaign')}
            self.current_tool = name
            terminal = True
            try:
                return await coroutine(**arguments)
            except V2Stop as error:
                code, owner, unsafe = error.code, error.owner, error.unsafe
                terminal = unsafe or getattr(error, 'terminal', False) is True or owner != 'recognition'
            except (TypeError, AttributeError, KeyError, NameError, NotImplementedError):
                code, owner, unsafe = 'CODE_FIX_REQUIRED', 'executor', True
            finally:
                self.current_tool = None
            if self.pending and owner not in {'uncertain_write', 'application'}:
                self.event('failed_predicate', code=code, field=arguments.get('field'))
                code, owner, unsafe = self.channel.c('DISPATCH_OUTCOME_UNVERIFIED'), 'uncertain_write', True
                terminal = True
            if not terminal:
                # Same rule as the composed tools: a safe recognition miss before any dispatch is the Doer's to
                # recover (another approach or tool); unsafe, uncertain and non-recognition stops end the Doer.
                result = {'ok': False, 'code': code, 'owner': owner, 'terminal': False, 'retry_safe': True,
                          'stage': self.stage}
                self.event(name, arguments={key: value for key, value in arguments.items()
                                            if key in {'field', 'approach'}}, **result)
                return result
            self.stop = {'ok': False, 'code': code, 'owner': owner, 'terminal': True, 'retry_safe': not unsafe}
            self.event(name, arguments={key: value for key, value in arguments.items() if key in {'field', 'approach'}},
                       **self.stop)
            return self.stop
        return invoke
