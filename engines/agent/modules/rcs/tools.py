"""RCS browser procedures exposed through the private MCP router."""
import asyncio
import base64
import io
import json
import re
from time import monotonic
from typing import Literal
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from langchain_core.tools import StructuredTool
from PIL import Image, ImageDraw
from pydantic import Field
from stagehand.rpc_client import RPCError

from app.browser_mcp import EmptyArguments
from app.browser_mcp_client import StepTools, open_step
from browser.diagnostics import _MASK_PROBE
from browser.metadata_channel import metadata_channel
from browser.observed_control import lost_observed_node, observed_node, stagehand_locator
from browser.shadow_inventory import shadow_inventory
from browser.stagehand_client import BrowserBudgetExceeded
from modules.rcs.calendar import Calendar
from modules.rcs.channel_profile import RCS
from modules.rcs.capability_adapter import RCSCapabilityAdapter
from modules.rcs.contract import FIELDS, STAGES, schedule_time  # FIELDS: RCS shortcut schemas only
from modules.rcs.observer import Observer, context_lost
from modules.rcs.schedule_recovery import ScheduleRecovery
from modules.rcs.surface import TRANSITION_DISPATCH
from modules.sms.vision import closed_hosts_cannot_paint, nonpainting_host
from modules.whatsapp.browser_baseline import BaselineStop
from modules.whatsapp.contract import SetupStop, V2Stop
from modules.whatsapp.destination import destination_route
from modules.whatsapp.tools import V2BrowserTools

# Pre-dispatch transition failures (channel-independent suffixes; see predispatch_transition_failure).
PREDISPATCH_TRANSITION_SUFFIXES = ('TRANSITION_TARGET_STALE', 'TRANSITION_TARGET_UNBOUND', 'NEXT_STEP_OBSTRUCTED')
PREDISPATCH_TRANSITION_FAILURES = frozenset('RCS_' + suffix for suffix in PREDISPATCH_TRANSITION_SUFFIXES)


def predispatch_transition_failure(code, channel=RCS):
    return code in {channel.c(suffix) for suffix in PREDISPATCH_TRANSITION_SUFFIXES}
# Live c009388e: a fixed, opaque-origin notification iframe (top 100 px) covered the header Next Step for
# about 15 s. A covered, undispatched transition waits passively (no click, no hit-test bypass) for the
# cover to go, then rebinds and retries; a cover that stays is returned to the Doer as recoverable.
OBSTRUCTION_WAIT_SECONDS = 20
OBSTRUCTION_WAITS_PER_ADVANCE = 2
TRANSITION_HIT_CLEAR = r'''(selector => {
  const control = selector && document.querySelector(selector);
  if (!control) return false;
  const r = control.getBoundingClientRect();
  if (!r.width || !r.height) return false;
  const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return !!hit && control.contains(hit);
})'''
FIELD_NAMES = Literal.__getitem__(tuple(key for key, spec in FIELDS.items() if spec.kind != 'read'))
FOCUS_NAMES = Literal.__getitem__(tuple(FIELDS))
PICKER_NAMES = Literal.__getitem__(tuple(key for key, spec in FIELDS.items() if spec.kind in ('picker', 'tag')))
POINTER_FIELDS = Literal.__getitem__(PICKER_NAMES.__args__ + ('google_analytics_tracking',))


def autonomous_exhaustion(pending, channel=RCS):
    """Autonomous recovery cannot open assistance. A pending dispatch stays an
    uncertain write; a confirmed NOT_DISPATCHED exhaustion is a terminal stop
    for this Doer that remains retry-safe for a fresh authorized iteration."""
    if pending:
        return V2Stop(channel.c('DISPATCH_OUTCOME_UNVERIFIED'), owner='uncertain_write', unsafe=True)
    stop = V2Stop(channel.c('AUTONOMOUS_RECOVERY_EXHAUSTED'), owner='recognition', unsafe=False)
    stop.terminal = True
    return stop


class ObserveArgs(EmptyArguments):
    approach: Literal['dom', 'accessibility', 'visual'] = 'dom'
    focus: FOCUS_NAMES | None = Field(default=None,
        description='Schedule fields support DOM/accessibility focus independently of visual capture. TTL visual focus is unsupported.')


class ObserveDomArgs(EmptyArguments):
    approach: Literal['dom', 'accessibility'] = 'dom'


class FieldArgs(EmptyArguments):
    field: FIELD_NAMES


class PickerArgs(EmptyArguments):
    field: PICKER_NAMES
    step: Literal['open', 'inspect', 'keyboard_open', 'search', 'select', 'dismiss']


class PointerArgs(EmptyArguments):
    screenshot_id: str | None = Field(default=None, min_length=32, max_length=32)
    gesture: Literal['move', 'hover', 'wheel', 'click']
    x: int = Field(ge=0, le=4096)
    y: int = Field(ge=0, le=4096)
    delta_y: int = Field(default=0, ge=-1200, le=1200)
    field: POINTER_FIELDS | None = None


# The recommended method when the Observer recognizes no control for the field the Doer must resolve next.
UNRECOGNIZED_FIELD_METHOD = (
    'No control for this field is recognized on the current page, so observing or inspecting this page again '
    'cannot resolve it (see progress). Reveal it with a page-changing action: scroll the page or a scrollable '
    'container, expand an owned browse section, or browser_wait while the stage still loads; then observe once. '
    'If no such action remains, end your turn and report this field unresolved.')

def tool(name, schema, handler, description, middleware=None, *, visual=False, public=None):
    async def invoke(**arguments):
        validated = schema.model_validate(arguments).model_dump()
        result = await middleware(name, handler, validated) if middleware else await handler(**validated)
        if visual:
            content = result if isinstance(result, list) else [{'type': 'text', 'text': json.dumps(result)}]
            return content, {}
        return result

    return StructuredTool.from_function(coroutine=invoke, name=public or name, args_schema=schema, description=description,
                                        response_format='content_and_artifact' if visual else 'content')


def campaign_id(url):
    """The campaign's number, when the protected page's own URL names exactly one ("id=<digits>")."""
    values = parse_qs(urlsplit(url).query).get('id', [])
    return values[0] if len(values) == 1 and re.fullmatch(r'\d{1,20}', values[0]) else None


class ObserverMCP:
    channel = RCS

    mcp_scope_stage = 'rcs_observer'

    def __init__(self, executor):
        self.executor = executor
        self.channel = getattr(executor, 'channel', RCS)
        self.observer = executor.observer
        self.browser = executor.browser

    @property
    def stage(self):
        return self.observer.stage

    async def protect(self):
        return await self.observer.protect(allow_source=self.executor.transition_source)

    async def inspect(self):
        try:
            facts, document = await self.observer.sample(allow_source=self.executor.transition_source)
        except V2Stop as error:
            if error.code == self.channel.c('DUPLICATE_CAMPAIGN_NAME'):
                return {'stage': self.stage, 'terminal_code': error.code}
            raise
        scheduled = schedule_time(self.observer.payload)
        source = self.executor.transition_source
        if document[-1] == source:
            return {'stage': self.stage, 'visible': False, 'pending_transition': True,
                    'route': destination_route(document[-1], self.stage, reached=False, source=source)}
        # sample() admitted this document only through Observer.protect(): the owned document's URL (SDK and CDP
        # top frame agreeing, same frame and loader) on the tenant, permitted by policy and on this stage's channel
        # route. Away from the dispatch source, that is the destination route reached; it never depends on field
        # extraction.
        route = destination_route(document[-1], self.stage, source=source,
                                  reached=self.stage != 'entry' and self.channel.campaign_route(document[-1], self.stage))
        if self.stage == 'preview':
            result = {**self.observer.preview(facts, scheduled), 'route': route, 'campaign_id': campaign_id(document[-1])}
            self.observer.last = result
            return result
        result = {**self.observer.readback(facts), 'route': route, 'campaign_id': campaign_id(document[-1])}
        self.observer.last = result
        if self.stage == 'schedule':
            readiness = self.observer.schedule_readiness(facts, document)
            result['schedule_readiness'] = readiness
            if self.channel.ttl:  # TTL preservation is a channel capability (RCS), never a WhatsApp predicate
                ttl = self.observer.ttl_check(facts, scheduled, remember=readiness['ready'])
                result['ttl_diagnostics'] = ttl
                result['ttl'] = ttl.get('expiry')
                result['fields']['ttl'] = ttl['status'] == 'VERIFIED' and self.observer.original_ttl is not None
            if readiness['ready'] and result['fields']['send_later']:
                try:
                    result['schedule'] = await self.executor.calendar.verify(
                        wait=False, summary_rows=facts.get('summary_rows'))
                    result['fields']['schedule'] = True
                except V2Stop as error:
                    if error.unsafe:
                        raise
                    result['schedule_check'] = error.code
        return result

    def registered_tools(self):
        return [tool('read_rcs_application', EmptyArguments, self.inspect,
                     'Inspect actual stage, applied field values, Summary and Preview predicates.')]


SET_FIELD_DESCRIPTION = (
    'Proven procedure for one current-stage field (use it first): enters approved text, sets a switch or radio, or '
    'opens the field\'s own picker, searches and clicks the exact approved option (each one, when the field has '
    'several), closes the panel with Escape and returns the independent Observer readback. Never creates tags, lists '
    'or templates. When it fails it says why and nothing is retried: continue with the generic browser tools.')


class CampaignTools(RCSCapabilityAdapter):
    mcp_scope_stage = 'rcs_campaign'
    timeout_ms = 2500

    def __init__(self, browser, binding, payload, claim, *, dashboard, channel=RCS):
        self.channel = channel
        self.browser = browser
        self.payload = payload
        self.values = channel.approved_values(payload)
        self.observer = Observer(browser, binding, payload, dashboard=dashboard, channel=channel)
        self.calendar = Calendar(self)
        self.claim = claim
        self.pending = False
        self.transition_source = None
        self.stop = None
        self.preview_verified = False
        self.preview_reached = None  # Observer-identified Preview destination, recorded apart from field checks
        self.observer_client = None
        self.events = []
        self.image = None
        self.last_image_bytes = None
        self.failures = {}
        self.observations = {}
        self.schedule_recovery = ScheduleRecovery(self)
        self.schedule_rejected_calls = 0
        self.tool_deadline = None
        self.ttl_recovery_attempted = False
        self.stage_progress = None
        self.verified_stages = {}
        self.guarded_document = None
        self.control_revision = 0
        self.picker_open_dispatches = set()
        self.picker_keyboard_attempts = set()
        self.setup_popup_dismissed = False
        self.banner_attempted = False
        self.operation_source = 'model'
        self.current_tool = None
        self.picker_observations = {}
        self.last_tool_failure = None
        self.transition_obstruction = None
        self.operator_assisted = False
        self.obstruction_handoff_used = False
        self.loaded_strategy = {}
        self.learned_bot_strategy = None
        self.applied_working_strategy = []

    @property
    def stage(self):
        return self.observer.stage

    async def protect(self):
        grant = getattr(self, 'launch_grant', None)
        if grant is not None:
            grant.require_unexpired()
        return await self.observer.protect(allow_source=self.transition_source)

    def event(self, action, **details):
        # Rows carry the channel's public tool names (identity for RCS): sealed evidence, the Teacher packet
        # and the advertised catalog then agree.
        row = self.channel.public({'id': f'e{len(self.events) + 1}', 'action': action, 'stage': self.stage,
                                   'source': self.operation_source, 'parent_tool': self.current_tool, **details})
        self.events.append(row)
        role = 'observer' if action in ('readback', 'schedule_readback_predicates') else 'doer'
        self.browser.trace.agent_event(self.channel.kind('browser_operation'), role=role, **row)
        if action in ('picker_state', 'picker_open_verified', 'picker_open_unresolved') and self.stage in STAGES:
            self.picker_observations[(self.stage, details['field'])] = {key: details.get(key) for key in
                ('expanded', 'popup_owned', 'search_bound', 'focus_owned', 'exact_option_bound')}
        return row

    def execution_state(self):
        readback = self.observer.last
        current = readback if readback.get('stage') == self.stage else {}
        required = self.channel.stage_fields.get(self.stage, {})
        verified = [name for name in required if current.get('fields', {}).get(name) is True]
        remaining = [name for name in required if name not in verified]
        conflicts = [name for name, status in current.get('summary_status', {}).items() if status == 'MISMATCH']
        picker_state = {field: state for (stage, field), state in self.picker_observations.items()
                        if stage == self.stage and field in remaining}
        blocker = self.last_tool_failure
        if blocker and blocker['stage'] != self.stage:
            blocker = None
        ready = (bool(required) and bool(current.get('visible')) and not remaining and not conflicts
                 and (self.stage != 'content' or bool(current.get('message_populated')))
                 and not self.pending and not self.stop)
        exhausted = any(event['stage'] == self.stage and event['action'] == self.channel.tool('advance_rcs')
                        and event.get('source') == 'progression_fallback'
                        and predispatch_transition_failure(event.get('code'), self.channel) for event in self.events)
        # Why each remaining field is unresolved: the Observer's status for it (a recognized control whose value
        # does not verify yet, or no recognized control) and any unverified prerequisite.
        # The capability layer's status: the Observer's, reconciled with owned targets (one status for the Doer).
        reconciled = getattr(self.capabilities, 'field_status', None) or self.capability_field_status
        status = (reconciled() or {}) if self.capabilities is not None else {}
        unresolved = {}
        for name in remaining:
            awaits = self.channel.unresolved_prerequisites(name, current.get('fields', {}))
            unresolved[name] = {'observer': status.get(name, 'NOT_READ'), **({'awaits': awaits} if awaits else {})}
        recommendation = None
        if ready and not exhausted:
            recommendation = {'tool': 'advance_rcs', 'arguments': {}}
        elif self.stage == 'entry':
            recommendation = {'tool': 'open_rcs_campaign', 'arguments': {}}
        elif remaining and current.get('visible') and not conflicts and self.capabilities is not None:
            # Prefer the earliest field the Doer can act on now. A field with no recognized control cannot be
            # resolved by reading the same page again (live cefbef90: 76 requests, mostly observe/inspect cycles, on
            # an unrecognized Contact limit), only by a page change that reveals it.
            actionable = [name for name in remaining if unresolved[name]['observer'] != 'CONTROL_UNRECOGNIZED'
                          and 'awaits' not in unresolved[name]]
            target = actionable[0] if actionable else remaining[0]
            procedure_failed = any(key[0] == self.stage and key[2] == 'set_rcs_field'
                                   and dict(key[3]).get('field') == target for key in getattr(self, 'failures', {}))
            if (not procedure_failed and self.channel.fields[target].kind != 'gallery'
                    and unresolved[target]['observer'] != 'CONTROL_UNRECOGNIZED'):
                # The field's proven procedure first: one call opens, searches, picks the exact option(s), closes
                # the panel and returns the Observer readback. The generic tools are the recovery when it fails.
                recommendation = {'tool': 'set_rcs_field', 'arguments': {'field': target}}
            elif unresolved[target]['observer'] == 'CONTROL_UNRECOGNIZED':
                recommendation = {'field': target, 'method': UNRECOGNIZED_FIELD_METHOD}
            else:
                recommendation = {'field': target, 'method': 'set_rcs_field failed on this field (see '
                                  'last_unresolved_failure): browser_observe owned_targets and target_conditions '
                                  'for this field, act with field= set, and verify'}
        elif remaining and current.get('visible') and not conflicts:
            recommendation = {'tool': 'set_rcs_field', 'arguments': {'field': remaining[0]}}
            picker = picker_state.get(remaining[0], {})
            if blocker and blocker.get('field') == remaining[0] and picker.get('expanded') is False:
                recommendation = {'tool': 'rcs_picker', 'arguments': {'field': remaining[0], 'step': 'keyboard_open'}}
        if self.channel.ttl and self.stage == 'schedule' and current.get('visible') and current.get('fields', {}).get('send_later') is True and current.get('fields', {}).get('ttl') is not True:
            attempted = {event.get('arguments', {}).get('approach') for event in self.events
                         if event.get('stage') == self.stage and event.get('action') == self.channel.tool('observe_rcs')
                         and event.get('arguments', {}).get('focus') == 'ttl'}
            approach = next((mode for mode in ('dom', 'accessibility') if mode not in attempted), None)
            recommendation = ({'tool': 'observe_rcs', 'arguments': {'approach': approach, 'focus': 'ttl'}}
                              if approach and not self.stop and not self.pending else None)
        progress = {}
        if self.capabilities is not None:
            # Bounded memory of this stage. The Doer's context keeps only its last few tool exchanges, so without
            # this it cannot tell which observations and methods it already tried (the SMS Doer state carries
            # it; the shared runtime lacked it).
            progress = {'completed_stages': [name for name in STAGES if name in self.verified_stages],
                        'unresolved': unresolved, 'progress': self.capabilities.progress_summary()}
        return {'stage': self.stage, 'page_visible': bool(current.get('visible')), 'ready_to_advance': ready,
                'verified': verified, 'remaining': remaining, **progress, 'summary_conflicts': conflicts,
                'picker_state': picker_state, 'last_unresolved_failure': blocker,
                'transition_recovery_exhausted': exhausted, 'next': recommendation,
                'transition_obstruction': self.transition_obstruction,
                **({'schedule_readiness': current.get('schedule_readiness')} if self.stage == 'schedule' else {})}

    def record_strategy_application(self, field, approach, *, version=None):
        if version is None:
            if (self.loaded_strategy.get('field'), self.loaded_strategy.get('approach')) != (field, approach):
                return
            version = self.loaded_strategy['version']
        applied = {'version': version, 'field': field, 'approach': approach}
        if applied not in self.applied_working_strategy:
            self.applied_working_strategy.append(applied)
            self.browser.trace.agent_event(self.channel.kind('strategy_applied'), role='doer', stage=self.stage, **applied)

    async def call(self, name, handler, args):
        trace = self.browser.trace
        stage, source = self.stage, self.operation_source
        started = monotonic()
        revision = self.control_revision
        self.tool_deadline = started + 50  # Leave verification/cleanup room inside the existing 60s MCP timeout.
        self.current_tool = name
        self.event('tool_started', operation=name, arguments=args)
        trace.agent_event(self.channel.kind('tool_started'), role='doer', tool=self.channel.tool(name), arguments=args, stage=stage, source=source)
        try:
            result = await self.invoke(name, handler, args)
            if self.control_revision != revision:
                self.schedule_rejected_calls = 0
            outcome = result if isinstance(result, dict) else {'ok': True}
            if (name == 'set_rcs_field' and outcome.get('independently_verified')
                    and not outcome.get('operator_assisted')):
                self.event('verified_composed_field', field=args['field'], ok=True)
                self.record_strategy_application(args['field'], 'verified_composed_field')
            if outcome.get('ok') is False:
                self.last_tool_failure = {'stage': stage, 'tool': name, 'field': args.get('field'),
                                          'code': outcome.get('code'),
                                          'approved_field': args.get('field'),
                                          'failed_sub_operation': 'preserve_default_ttl' if str(outcome.get('code', '')).startswith(self.channel.c('TTL_')) else name,
                                          'dispatch_status': 'OUTCOME_UNVERIFIED' if self.pending else 'NOT_DISPATCHED',
                                          'supported_alternatives': [{'tool':'observe_rcs', 'arguments':{'approach':mode, 'focus':'ttl'}} for mode in ('dom','accessibility')] if str(outcome.get('code', '')).startswith(self.channel.c('TTL_')) else []}
            elif self.last_tool_failure and self.last_tool_failure.get('field') == args.get('field'):
                self.last_tool_failure = None
            trace.agent_event(self.channel.kind('tool_finished'), role='doer', tool=self.channel.tool(name), arguments=args, stage=stage, source=source,
                              duration_seconds=round(monotonic() - started, 2), ok=outcome.get('ok'),
                              code=outcome.get('code'), dispatch_uncertain=self.pending)
            return self.channel.public({**result, 'execution_state': self.execution_state()} if isinstance(result, dict) else result)
        finally:
            self.current_tool = None
            self.tool_deadline = None

    async def invoke(self, name, handler, args):
        if self.stop:
            return self.stop
        def rejected(code):
            if self.stage == 'schedule':
                self.schedule_rejected_calls += 1
                if self.schedule_rejected_calls >= 2:
                    self.stop = {'ok':False,'code':self.channel.c('SCHEDULE_REPEATED_REJECTED_CALL'),
                                 'owner':'recognition','terminal':True,'retry_safe':not self.pending}
                    self.event(name, arguments=args, **self.stop, rejected_before_dispatch=True)
                    return self.stop
            self.event(name, arguments=args, ok=False, code=code, rejected_before_dispatch=True)
            return {'ok':False,'code':code,'stage':self.stage}
        if (self.stage == 'entry') != (name == 'open_rcs_campaign'):
            return rejected(self.channel.c('TOOL_OUTSIDE_STAGE'))
        if self.stage == 'preview' and name != 'observe_rcs':
            return {'ok': False, 'code': self.channel.c('PREVIEW_IS_READ_ONLY'), 'stage': self.stage}
        field = args.get('field')
        focus = args.get('focus')
        if focus and (self.channel.fields[focus].stage != self.stage or
                      self.stage != 'schedule' and args.get('approach') != 'visual'):
            return rejected(self.channel.c('VISUAL_FOCUS_OUTSIDE_SCOPE'))
        if focus == 'ttl' and args.get('approach') == 'visual':
            return rejected(self.channel.c('TTL_VISUAL_UNSUPPORTED'))
        if field and self.channel.fields[field].stage != self.stage:
            return rejected(self.channel.c('FIELD_OUTSIDE_STAGE'))
        if name == 'rcs_pointer' and ((args['gesture'] == 'click') != bool(field)
                                      or (args['gesture'] == 'wheel') != bool(args['delta_y'])
                                      or (args['gesture'] != 'wheel' and not args['screenshot_id'])):
            return rejected(self.channel.c('UNSUPPORTED_POINTER_ARGUMENTS'))
        signature = (self.stage, self.control_revision, name, tuple(sorted(args.items())))
        if (signature in self.failures and str(self.failures[signature]).startswith(self.channel.c('TTL_'))
                and name == 'set_rcs_field' and field == 'schedule' and not self.pending):
            current = await self.read()
            if current.get('fields', {}).get('ttl') is True and self.observer.original_ttl is not None:
                # A newly verified prerequisite resolves this pre-dispatch miss.
                # Retain every other failure and all uncertain-write boundaries.
                del self.failures[signature]
        if signature in self.failures:
            return rejected(self.channel.c('REPEAT_REQUIRES_DISTINCT_APPROACH'))
        try:
            if field in ('include', 'exclude'):
                readback = await self.read()
                self.require(readback['fields'].get('audience_type') and
                             (field != 'exclude' or readback['fields'].get('exclude_enabled')),
                             self.channel.c('AUDIENCE_PREREQUISITE_UNVERIFIED'))
            result = await handler(**args)
        except Exception as error:
            terminal = False
            if isinstance(error, V2Stop):
                code, owner, unsafe = error.code, error.owner, error.unsafe
                terminal = getattr(error, 'terminal', False) is True
            elif isinstance(error, BaselineStop):
                code, owner, unsafe = error.code, 'authentication', True
            elif isinstance(error, BrowserBudgetExceeded):
                code, owner, unsafe = error.code, 'browser', True
            elif isinstance(error, SetupStop) and error.code in (
                    'CONTROL_IDENTITY_NOT_UNIQUE', 'STALE_CONTROL_REFERENCE', 'ACTION_LOCATOR_NOT_UNIQUE'):
                code, owner, unsafe = self.channel.c('TARGET_STALE'), 'recognition', False
            elif isinstance(error, (TypeError, AttributeError, KeyError, NameError, NotImplementedError)):
                code, owner, unsafe = 'CODE_FIX_REQUIRED', 'executor', True
            else:
                code, owner, unsafe = self.channel.c('BROWSER_ACTION_INTERRUPTED'), 'browser', True
            if self.pending and code != self.channel.c('DUPLICATE_CAMPAIGN_NAME'):
                self.event('failed_predicate', code=code, field=field)
                code, owner, unsafe = self.channel.c('DISPATCH_OUTCOME_UNVERIFIED'), 'uncertain_write', True
            safe_schedule_binding = (self.stage == 'schedule' and name == 'set_rcs_field' and not self.pending
                                     and code in (self.channel.c('TARGET_STALE'),self.channel.c('SCHEDULE_CONTROLS_NOT_STABLE'),
                                                  self.channel.c('TARGET_OBSTRUCTED')))
            if not unsafe and owner == 'recognition' and name != 'advance_rcs' and not safe_schedule_binding:
                self.failures[signature] = code
            # A terminal safe stop ends this Doer without claiming uncertainty.
            result = {'ok': False, 'code': code, 'owner': owner, 'terminal': unsafe or terminal, 'retry_safe': not unsafe}
            if unsafe or terminal:
                self.stop = result
        if isinstance(result, list):
            return result
        causal = {}
        if field and result.get('ok') is False:
            causal = {'approved_field': field,
                      'failed_sub_operation': 'preserve_default_ttl' if str(result.get('code', '')).startswith(self.channel.c('TTL_')) else name,
                      'dispatch_status': 'OUTCOME_UNVERIFIED' if self.pending else 'NOT_DISPATCHED'}
        self.event(name, arguments=args, **{key: result[key] for key in ('ok', 'code', 'field') if key in result}, **causal)
        return {'stage': self.stage, **result}

    async def read(self):
        facts = await self.observer_client.read('read_rcs_application', {})
        if facts.get('terminal_code') == self.channel.c('DUPLICATE_CAMPAIGN_NAME'):
            raise V2Stop(facts['terminal_code'], owner='application', unsafe=True)
        if 'stage' not in facts:
            raise V2Stop(self.channel.c('INDEPENDENT_OBSERVER_UNAVAILABLE'), owner='browser', unsafe=True)
        self.event('readback', facts=facts)
        verified = {key: value for key, value in self.values.items() if facts.get('fields', {}).get(key) is True}
        self.browser.trace.agent_event(self.channel.kind('observer_result'), role='observer', stage=self.stage,
            verified_fields=verified, unresolved=[key for key, ok in facts.get('fields', {}).items() if not ok],
            summary_status=facts.get('summary_status', {}), preview_verified=facts.get('preview_verified'),
            status='VISIBLE' if facts.get('visible') else 'WAITING')
        # Shared learning evidence: the independent per-field outcome of this stage.
        self.browser.trace.agent_event(self.channel.kind('stage_readback'), role='observer', stage=facts.get('stage'),
                                       visible=bool(facts.get('visible')), fields=facts.get('fields', {}),
                                       **({'display': facts['display']} if facts.get('display') else {}))
        return facts

    def observer_read_retryable(self, error):
        """A read-only Observer read that failed while the owned tab is still current (the independent Observer
        handler raised during a document swap): the same rule the post-transition wait always applied. Live
        8c800f3a: at campaign entry a blocked document request swapped the frame; the Observer stabilized the
        document and its next read raised, and the Setup readiness loop (unlike the transition loop) stopped."""
        return (error.code in (self.channel.c('INDEPENDENT_OBSERVER_UNAVAILABLE'), 'MCP_BROWSER_DISPATCH_FAILED',
                               'MCP_BROWSER_HANDLER_FAILED')
                and self.observer.owned_tab_current())

    def require(self, predicate, code):
        if not predicate:
            raise V2Stop(code, owner='recognition')

    async def guard_writes(self, document):
        if self.guarded_document == document[:-1]:
            return
        await V2BrowserTools.install_guard(self)
        installed = await self.browser.page.evaluate(r"""(() => {
          if(!window.__netcoreV2Guard)return false;
          if(window.__netcoreRcsGuard)return true;
          document.addEventListener('click',event=>{
            const e=event.target.closest('button,a,[role=button],input[type=submit]');
            const name=e&&(e.innerText||e.value||e.getAttribute('aria-label')||'').trim();
            if(name&&/^(?:send|launch|save\s*(?:&|and)\s*publish)$/i.test(name)){
              event.preventDefault();event.stopImmediatePropagation();
            }
          },true);
          window.__netcoreRcsGuard=true;
          return true;
        })()""")
        # The guard lives in the window of the bound document: compare that identity (target, session, generations,
        # frame, loader). protect() still re-validates the approved route, so a same-document URL settle (WhatsApp's
        # create route gains its #setup fragment after load) neither removes the guard nor fails it.
        if installed is not True or (await self.protect())[:-1] != document[:-1]:
            raise V2Stop(self.channel.c('COMMIT_GUARD_UNAVAILABLE'), owner='authorization', unsafe=True)
        self.guarded_document = document[:-1]

    def count_action(self):
        self.browser.budget()
        self.browser.trace.actions += 1

    async def open(self):
        schedule_time(self.payload)
        source = await self.protect()
        self.event('browser_navigation', destination=f'approved {self.channel.name} Setup')
        await self.browser.navigate(self.channel.route)
        self.observer.stage = 'setup'
        for attempt in range(3):
            document = await self.observer.protect(settling=True)
            self.require(document[:3] == source[:3], self.channel.c('SETUP_SESSION_CHANGED'))
            try:
                await self.guard_writes(document)
                break
            except (V2Stop, RPCError) as error:
                # Before any campaign write: the application swapped the newly opened Setup document while the
                # commit guard was installed (live f0b60549 swapped its frame about 1.4 s after binding). Bind
                # the settled document and install the guard there; any other failure, or a document that kept
                # changing, still stops before a write.
                code = getattr(error, 'code', None)
                if attempt == 2 or (await self.observer.protect(settling=True))[:-1] == document[:-1] or not (
                        code == self.channel.c('COMMIT_GUARD_UNAVAILABLE')
                        or (isinstance(error, RPCError) and context_lost(error))):
                    raise
                self.event('setup_document_rebound', code=code if isinstance(code, str) else 'CONTEXT_LOST')
        if not await self.dismiss_update_banner():
            await self.dismiss_setup_popup()
        self.event('browser_wait', operation='Setup readiness')
        deadline = monotonic() + 12
        while True:
            try:
                result = await self.read()
            except V2Stop as error:
                # Read-only and before any campaign write: retried within the same Setup deadline only.
                if not self.observer_read_retryable(error) or monotonic() >= deadline:
                    raise
                self.event('observer_read_retry', operation='Setup readiness', code=error.code)
                await asyncio.sleep(.3)
                continue
            if result['visible']:
                if await self.dismiss_update_banner():
                    result = await self.read()
                self.stage_progress = 'SETUP_VISIBLE'
                return {'ok': True, **result}
            if monotonic() >= deadline:
                return {'ok': False, 'code': self.channel.c('SETUP_SURFACE_UNRESOLVED'), **result}
            await asyncio.sleep(.25)

    async def dismiss_update_banner(self):
        if self.banner_attempted:
            return False
        facts, document = await self.observer.sample()
        banner = facts['rcs_update_banner']
        if not banner['count']:
            return False
        if not banner['close']:
            self.event('rcs_update_banner', ok=False, code=self.channel.c('UPDATE_BANNER_CLOSE_UNBOUND'))
            return False

        async def refresh():
            latest, _ = await self.observer.sample()
            current = latest['rcs_update_banner']
            return current['close'] if current == banner else None

        locator = await self.target(banner['close'], document, refresh)
        monitor, writes = self.passive_click_monitor()
        try:
            try:
                await monitor.start(self.browser.browser.cdp_url, (document[0],))
            except (OSError, RuntimeError, TimeoutError):
                self.event('rcs_update_banner', ok=False, code=self.channel.c('UPDATE_BANNER_MONITOR_UNAVAILABLE'))
                return False
            self.banner_attempted = True
            self.claim()
            self.count_action()
            writes.clear()
            self.pending = True
            self.image = None
            self.event('browser_click', field='Important Update banner close')
            await locator.click(timeout=self.timeout_ms)
            for _ in range(5):
                after, current = await self.observer.sample()
                if current != document or not after['rcs_update_banner']['count']:
                    break
                await asyncio.sleep(.2)
            if current == document and not after['rcs_update_banner']['count']:
                await asyncio.sleep(.3)
                if not writes and not monitor.failure and monitor.active_sessions:
                    self.pending = False
                    self.event('rcs_update_banner', ok=True, disposition='DISMISSED')
                    return True
            self.event('rcs_update_banner', ok=False, code=self.channel.c('UPDATE_BANNER_DISMISSAL_UNVERIFIED'))
            raise V2Stop(self.channel.c('UPDATE_BANNER_DISMISSAL_UNVERIFIED'), owner='browser', unsafe=True)
        finally:
            await monitor.close()

    async def dismiss_setup_popup(self):
        if self.stage != 'setup' or self.setup_popup_dismissed:
            return
        facts, document = await self.observer.sample()
        popup = facts['popup']
        if not (popup['dismiss'] or popup['escape_owned'] or popup['backdrop']):
            if popup['count']:
                self.event('setup_popup_observed', count=popup['count'], dismiss_bound=False)
            return

        part = 'dismiss' if popup['dismiss'] else 'backdrop' if not popup['escape_owned'] else None

        async def refresh():
            current, _ = await self.observer.sample()
            return current['popup'][part] if current['popup'] == popup else None

        locator = await self.target(popup[part], document, refresh) if part else None
        self.claim()
        self.count_action()
        self.setup_popup_dismissed = True
        if locator:
            await locator.click(timeout=self.timeout_ms)
        else:
            current, bound = await self.observer.sample()
            self.require(bound == document and current['popup'] == popup, self.channel.c('SETUP_POPUP_FOCUS_CHANGED'))
            for event in ('keyDown', 'keyUp'):
                await self.browser.guard.send('Input.dispatchKeyEvent', {'type': event, 'key': 'Escape',
                    'code': 'Escape', 'windowsVirtualKeyCode': 27}, document[1])
        for _ in range(4):
            after, current = await self.observer.sample()
            if current != document or not after['popup']['count']:
                break
            await asyncio.sleep(.2)
        closed = current == document and not after['popup']['count']
        self.event('setup_popup_dismiss', ok=closed, method=part or 'escape',
                   transition_dispatched=False)
        self.require(closed, self.channel.c('SETUP_POPUP_CLOSURE_UNVERIFIED'))

    async def observe(self, approach='dom', focus=None):
        if approach == 'visual':
            for attempt in range(2):
                try:
                    return await self.screenshot(focus)
                except V2Stop as error:
                    retry = error.code in (self.channel.c('VISUAL_CAPTURE_STALE'), self.channel.c('VISUAL_INVENTORY_CHANGED'))
                    if attempt or not retry:
                        raise
                    await asyncio.sleep(.3)
        self.event('browser_dom', operation='stage observation')
        facts = await self.recover_ttl() if focus == 'ttl' else await self.read()
        if focus in ('send_later', 'schedule'):
            sample, _ = await self.observer.sample()
            row = sample['fields'].get('send_later', {})
            facts['focus_diagnostics'] = {'field':focus,'send_later_bound':bool(row.get('target')),
                                          'send_later_selected':row.get('selected') is True}
            if focus == 'schedule':
                try:
                    view = await self.calendar.view()
                    widget = view.get('widget') or {}
                    facts['focus_diagnostics'].update(date_bound=bool(view.get('date')),
                        popup_count=view.get('popup_count'),year=widget.get('year'),month=widget.get('month'),
                        day_selected=widget.get('day_selected'),hour=widget.get('hour_value'),minute=widget.get('minute_value'))
                except V2Stop as error:
                    if error.unsafe:
                        raise
                    facts['focus_diagnostics']['code'] = error.code
        if focus == 'ttl':
            facts['diagnostic_source'] = 'owned_ttl_dom'
        if approach == 'accessibility':
            sample, document = await self.observer.sample()
            ax = await self.browser.guard.send('Accessibility.getFullAXTree', {'depth': 12}, document[1])
            if await self.protect() != document:
                raise V2Stop(self.channel.c('ACCESSIBILITY_DOCUMENT_CHANGED'), owner='browser', unsafe=True)
            approved = {label.casefold() for spec in self.channel.fields.values() for label in spec.labels}
            approved |= {'next step', 'save and preview', 'apply', 'discard', 'summary', 'preview',
                         'specific date and time', 'expiry date and time', 'expiry date', 'expiry time',
                         'specify date and time'}
            known = []
            for node in ax.get('nodes', []):
                name = node.get('name', {}).get('value', '')
                if not node.get('ignored') and isinstance(name, str) and name.casefold().rstrip(' :*') in approved:
                    known.append({'role': node.get('role', {}).get('value'), 'name': name})
            facts['accessibility'] = known[:32]
            if focus == 'ttl':
                facts['diagnostic_source'] = 'owned_ttl_dom_with_accessibility'
                # AX confirms semantic presence only. DOM ownership and full
                # actual expiry readback remain the independent write gate.
            facts['action_display'] = {key: value['rect'] for key, value in sample['fields'].items() if value['target']}
            self.event('accessibility', facts=facts)
        signature = (self.stage, approach, json.dumps(facts, sort_keys=True))
        self.observations[signature] = self.observations.get(signature, 0) + 1
        if self.observations[signature] > 2:
            return {'ok': False, 'code': self.channel.c('OBSERVATION_UNCHANGED'), **facts}
        return {'ok': True, **facts}

    async def target(self, selector, initial_document, getter):
        self.event('browser_bind', operation=self.current_tool)
        self.require(selector, self.channel.c('TARGET_NOT_UNIQUE_OR_ENABLED'))
        identity = await observed_node(self.browser, selector)
        locator = await stagehand_locator(self.browser, selector, identity)
        if await getter() != selector:
            self.event('target_predicate', failed_predicates=['fresh_target_matches_binding'], dispatch_status='NOT_DISPATCHED')
            raise V2Stop(self.channel.c('TARGET_STALE'), owner='recognition')
        if await self.protect() != initial_document:
            self.event('target_predicate', failed_predicates=['protected_document_matches_binding'], dispatch_status='NOT_DISPATCHED')
            raise V2Stop(self.channel.c('TARGET_STALE'), owner='recognition')
        if await observed_node(self.browser, selector) != identity:
            self.event('target_predicate', failed_predicates=['native_node_matches_binding'], dispatch_status='NOT_DISPATCHED')
            raise V2Stop(self.channel.c('TARGET_STALE'), owner='recognition')
        return locator

    async def pointer_precheck(self, selector):
        """The generic capability's pre-dispatch check of what the pointer would actually hit (PRECHECK)."""
        capabilities = getattr(self, 'capabilities', None)
        if capabilities is None or not selector:
            return {'ok': True}
        from browser.capabilities import PRECHECK

        return await capabilities.evaluate(PRECHECK, capabilities.policy('click', selector))

    async def await_pointer_target(self, field, selector, document):
        """Live 969993ee: the generic browser_click on Send later was refused before dispatch (a fixed, textless,
        non-interactive layer covered 98% of the viewport); the composed set_rcs_field then clicked the same target
        with a locator click that has no hit test, the click reached the layer and the radio never selected
        (RCS_SEND_LATER_READBACK_UNVERIFIED, an uncertain write). Composed pointer clicks now use the same check.
        A passive page layer (no text, not interactive, not modal) is waited out read-only within the existing
        obstruction bound; anything else, or a layer that persists, is refused before any claim or dispatch."""
        check = await self.pointer_precheck(selector)
        if check.get('code') != 'TARGET_OBSTRUCTED':
            return
        facts = check.get('obstruction') or {}
        passive = (facts.get('scope') == 'page' and not facts.get('modal') and not facts.get('has_text')
                   and not facts.get('interactive'))
        started = monotonic()
        self.event('target_obstruction_wait', field=field, dispatch_status='NOT_DISPATCHED', obstruction=facts,
                   passive=passive)
        while passive and monotonic() - started < OBSTRUCTION_WAIT_SECONDS and not self.stop:
            await asyncio.sleep(.5)
            if await self.protect() != document:
                raise V2Stop(self.channel.c('TARGET_STALE'), owner='recognition')
            if (await self.pointer_precheck(selector)).get('code') != 'TARGET_OBSTRUCTED':
                self.event('target_obstruction_cleared', field=field, ok=True, dispatch_status='NOT_DISPATCHED',
                           waited_seconds=round(monotonic() - started, 2))
                return
        self.event('target_predicate', field=field, failed_predicates=['pointer_reaches_target'],
                   dispatch_status='NOT_DISPATCHED', waited_seconds=round(monotonic() - started, 2))
        raise V2Stop(self.channel.c('TARGET_OBSTRUCTED'), owner='recognition')

    async def act(self, field, part, operation, *, pending=False, verify_on_error=True, operation_name=None,
                  pointer=False):
        self.event('browser_dom', field=field, part=part)
        facts, document = await self.observer.sample(picker=field)
        self.require(facts['visible_stage'], self.channel.c('STAGE_SURFACE_UNRESOLVED'))

        def select(facts):
            row = facts['fields'].get(field, {})
            return row.get('picker', {}).get(part) if part in ('option', 'search') else row.get(part)

        async def refresh():
            latest, current = await self.observer.sample(picker=field)
            if field == 'send_later':
                readiness = self.observer.schedule_readiness(latest, current)
                selected = self.observer.selected(latest, field)
                self.event('schedule_target_refresh', ready=readiness['ready'], selected=selected,
                           target_bound=bool(select(latest)), visible=latest['visible_stage'],
                           document_matches=current == document)
                if not readiness['ready'] or selected:
                    return None
            return select(latest) if latest['visible_stage'] else None

        if field == 'send_later':
            self.require(self.observer.schedule_readiness(facts, document)['ready'], self.channel.c('SCHEDULE_CONTROLS_NOT_STABLE'))
            if self.observer.selected(facts, field):
                return
        await self.guard_writes(document)
        if pointer:
            await self.await_pointer_target(field, select(facts), document)
        locator = await self.target(select(facts), document, refresh)
        if pointer and (await self.pointer_precheck(select(facts))).get('code') == 'TARGET_OBSTRUCTED':
            self.event('target_predicate', field=field, failed_predicates=['pointer_reaches_target'],
                       dispatch_status='NOT_DISPATCHED')
            raise V2Stop(self.channel.c('TARGET_OBSTRUCTED'), owner='recognition')
        self.claim()
        self.count_action()
        self.pending = pending
        self.image = None
        try:
            await operation(locator)
        except Exception:
            if not pending or not verify_on_error:
                raise
            self.event('dispatch_transport_unconfirmed', field=field, part=part)
            await self.selected(field)
        operation_name = operation_name or {'search': 'search', 'option': 'select'}.get(
            part, 'type' if self.channel.fields[field].kind == 'text' else 'click')
        approved_value = self.values.get(field) if operation_name in ('search', 'select', 'type') else None
        self.event('dispatch', field=field, part=part, operation=operation_name, approved_value=approved_value)

    async def selected(self, field):
        delayed_schedule = field == 'send_later'
        started = monotonic()
        if delayed_schedule:
            self.event('browser_wait', operation='send_later_readback')
        for index in range(24 if delayed_schedule else 6):
            facts = await self.read()
            stable = not delayed_schedule or facts.get('schedule_readiness', {}).get('ready')
            if facts.get('fields', {}).get(field) and stable:
                if delayed_schedule and self.pending:
                    self.event('schedule_send_later_verified', field=field, ok=True,
                               samples=index + 1, elapsed_seconds=round(monotonic() - started, 3))
                    self.record_strategy_application('stage:schedule', 'verified_schedule_stabilization')
                if self.pending:
                    self.control_revision += 1
                self.pending = False
                if any(event['action'] == 'picker_open_verified' and event.get('approach') == 'keyboard_open'
                       and event.get('field') == field for event in self.events):
                    if field == 'bot_name' and self.learned_bot_strategy:
                        self.record_strategy_application(field, 'keyboard_open', version=self.learned_bot_strategy)
                    self.record_strategy_application(field, 'verified_keyboard_picker')
                return {'ok': True, 'field': field, 'independently_verified': True}
            if delayed_schedule and monotonic() - started >= 8:
                break
            await asyncio.sleep(.35 if delayed_schedule else .2)
        if delayed_schedule:
            self.event('schedule_send_later_readback_timeout', field=field, ok=False,
                       code=self.channel.c('SEND_LATER_READBACK_UNVERIFIED'), elapsed_seconds=round(monotonic() - started, 3))
            raise V2Stop(self.channel.c('SEND_LATER_READBACK_UNVERIFIED'), owner='recognition')
        raise V2Stop(self.channel.c('FIELD_READBACK_UNVERIFIED'), owner='recognition')

    async def set_field(self, field):
        first = await self.read()
        if field in ('send_later', 'schedule') and not first.get('schedule_readiness', {}).get('ready'):
            self.event('browser_wait', operation='schedule readiness')
            deadline = monotonic() + 8
            while monotonic() < deadline and not first.get('schedule_readiness', {}).get('ready'):
                await asyncio.sleep(.35)
                first = await self.read()
            self.require(first.get('schedule_readiness', {}).get('ready'), self.channel.c('SCHEDULE_CONTROLS_NOT_STABLE'))
        if field == 'google_analytics_tracking' and field not in first['bound_controls']:
            facts, document = await self.observer.sample()
            if facts['ga_expand']:
                async def refresh_ga():
                    current, _ = await self.observer.sample()
                    return current['ga_expand']
                locator = await self.target(facts['ga_expand'], document, refresh_ga)
                self.claim()
                self.count_action()
                await locator.click(timeout=self.timeout_ms)
                for _ in range(5):
                    first = await self.read()
                    if field in first['bound_controls']:
                        break
                    await asyncio.sleep(.2)
                self.event('ga_advanced_recovery', field=field, ok=field in first['bound_controls'])
            elif facts['ga_section']:
                await self.browser.page.evaluate(
                    '(q=>document.querySelector(q)?.scrollIntoView({block:"center",behavior:"instant"}))('
                    + json.dumps(facts['ga_section']) + ')')
                self.require(await self.protect() == document, self.channel.c('GA_SCROLL_DOCUMENT_CHANGED'))
                first = await self.read()
                self.event('ga_section_scroll', field=field, ok=field in first['bound_controls'])
        if first['fields'].get(field):
            return {'ok': True, 'field': field, 'already_matching': True}
        if field == 'send_later':
            return await self.schedule_recovery.send_later()
        kind = self.channel.fields[field].kind
        if kind == 'calendar':
            self.require(first['fields'].get('send_later'), self.channel.c('SEND_LATER_REQUIRED'))
            if self.channel.ttl and not first['fields'].get('ttl'):
                first = await self.recover_ttl()
            self.require(not self.channel.ttl or first['fields'].get('ttl') and self.observer.original_ttl is not None,
                         self.channel.c('TTL_') + first.get('ttl_diagnostics', {}).get('status', 'UNVERIFIED'))
            try:
                await self.calendar.apply()
            except V2Stop as error:
                if self.pending or error.unsafe:
                    raise
                return await self.schedule_recovery.calendar_failure(error)
            self.control_revision += 1
            return await self.selected(field)
        if kind in ('picker', 'tag'):
            wanted = self.values[field]
            # One pass per approved value (the script's choose / choose_tags): open the field's own panel, search the
            # value the Observer names next, click its exact option, and verify the addition before the next one.
            for _ in range(len(wanted) if isinstance(wanted, list) else 1):
                facts, _ = await self.observer.sample(picker=field)
                row = facts['fields'].get(field, {})
                picker = row.get('picker', {})
                if row.get('selected'):
                    break
                if kind == 'tag' and not picker.get('popup'):
                    await self.type_tag_filter(field, picker)
                elif not picker.get('popup') and picker.get('native_value') is None:
                    try:
                        await self.picker(field, 'open')
                    except V2Stop as error:
                        if field != 'bot_name' or error.code != self.channel.c('PICKER_POPUP_OWNERSHIP_UNVERIFIED'):
                            raise
                        current, _ = await self.observer.sample(picker=field)
                        row = current['fields'].get(field, {})
                        state = row.get('picker', {})
                        if not row.get('target') or state.get('expanded') is not False or state.get('known_selection') is None:
                            raise
                        await self.picker(field, 'keyboard_open')
                facts, _ = await self.observer.sample(picker=field)
                picker = facts['fields'].get(field, {}).get('picker', {})
                if picker.get('search') and not picker['searched']:
                    await self.picker(field, 'search')
                try:
                    result = await self.picker(field, 'select')
                except (V2Stop, SetupStop) as error:
                    # Live 878a6990 (WhatsApp template): the option list re-rendered after the search and the bound
                    # option went stale before any click. Nothing was dispatched, so the Observer samples the settled
                    # list once more and the option is bound again, once; anything else, or a second miss, goes up.
                    stale = (error.code == self.channel.c('TARGET_STALE') if isinstance(error, V2Stop)
                             else error.code in ('CONTROL_IDENTITY_NOT_UNIQUE', 'STALE_CONTROL_REFERENCE',
                                                 'ACTION_LOCATOR_NOT_UNIQUE'))
                    if self.pending or getattr(error, 'unsafe', False) or not stale:
                        raise
                    self.event('picker_option_rebind', field=field, code=error.code, dispatch_status='NOT_DISPATCHED')
                    await asyncio.sleep(.5)
                    await self.observer.sample(picker=field)
                    result = await self.picker(field, 'select')
                if not result.get('value_added'):
                    break
            result = await self.selected(field)
            await self.close_field_panel(field)
            return result
        if kind == 'gallery':
            # The template gallery is a sequence of distinct controls (search, card, menu, Use) that the generic tools
            # drive from target_conditions; nothing was dispatched here.
            self.require(False, self.channel.c('FIELD_PROCEDURE_USES_GENERIC_TOOLS'))
        if kind == 'text':
            await self.act(field, 'target', lambda loc: loc.fill(self.values[field], timeout=self.timeout_ms),
                           pending=True)
        elif kind == 'retained':
            # Netcore fills it; only a blank, editable one is filled once (RCS Medium), as the field targets allow.
            from modules.rcs.job import RCS_MEDIUM

            await self.act(field, 'target', lambda loc: loc.fill(RCS_MEDIUM, timeout=self.timeout_ms), pending=True,
                           operation_name='type')
        else:
            await self.act(field, 'target', lambda loc: loc.click(timeout=self.timeout_ms), pending=True,
                           pointer=True)
        return await self.selected(field)

    async def type_tag_filter(self, field, picker):
        """Type the next approved tag into the tag input, as the script does (click, fill): its autocomplete panel
        opens on typing. Typing only filters; Enter, which would create a tag, is never sent. Nothing is saved."""
        text = self.next_value(field, picker)
        await self.act(field, 'target', lambda loc: loc.fill(text, timeout=self.timeout_ms), operation_name='search')
        for _ in range(10):
            facts, _ = await self.observer.sample(picker=field)
            state = facts['fields'].get(field, {}).get('picker', {})
            if state.get('popup'):
                self.event('picker_open_verified', field=field, approach='type_filter',
                           **self.picker_evidence(facts['fields'][field]))
                return
            await asyncio.sleep(.2)
        raise V2Stop(self.channel.c('TAG_AUTOCOMPLETE_UNVERIFIED'), owner='recognition')

    async def close_field_panel(self, field):
        """After a verified selection, close the field's panel with Escape (the script's close_panels), so no picker
        is left open over later fields or Next Step. The value is already verified; a panel that cannot be closed
        safely here is left to advance(), which closes it before anything is dispatched."""
        try:
            closed = await self.picker(field, 'dismiss')
        except V2Stop as error:
            if error.unsafe or self.pending:
                raise
            self.event('picker_close_deferred', field=field, ok=False, code=error.code, dispatch_status='NOT_DISPATCHED')
            return False
        if self.observer.last.get('stage') == self.stage:
            await self.read()  # the selection, re-read after the panel closed
        return not closed.get('popup_open', False)

    async def recover_ttl(self):
        """One owned-section scroll and at most three passive samples; no clicks."""
        if not self.ttl_recovery_attempted:
            self.ttl_recovery_attempted = True
            facts, document = await self.observer.sample()
            section = (facts.get('ttl_state') or {}).get('section')
            if section:
                self.count_action()
                self.image = None
                await self.browser.page.evaluate('(q=>document.querySelector(q)?.scrollIntoView('
                    '{block:"center",behavior:"instant"}))(' + json.dumps(section) + ')')
                self.require(await self.protect() == document, self.channel.c('TTL_DOCUMENT_CHANGED'))
                self.event('browser_scroll', field='ttl', preparation_only=True)
            for _ in range(3):
                current = await self.read()
                self.event('ttl_diagnostic', facts=current.get('ttl_diagnostics', {}), preparation_only=True)
                if current['fields'].get('ttl'):
                    return current
                await asyncio.sleep(.25)
            return current
        return await self.read()

    @staticmethod
    def picker_evidence(row):
        picker = row.get('picker', {})
        return {'control_bound': bool(row.get('target')), 'expanded': picker.get('expanded'),
                'popup_owned': bool(picker.get('popup')), 'search_bound': bool(picker.get('search')),
                'focus_owned': bool(picker.get('focus_owned')), 'exact_option_bound': bool(picker.get('option')),
                'visible_options': picker.get('option_count', 0), 'ownership_method': picker.get('ownership_method')}

    async def keyboard_open(self, field, row, document):
        picker = row['picker']
        key = (self.stage, field)
        self.require(not row['native'] and picker['expanded'] is False and row['target'] and
                     picker['known_selection'] is not None and key not in self.picker_keyboard_attempts,
                     self.channel.c('PICKER_KEYBOARD_OPEN_REQUIRES_VERIFIED_CLOSED_STATE'))

        async def refresh():
            facts, _ = await self.observer.sample(picker=field)
            current = facts['fields'].get(field, {})
            state = current.get('picker', {})
            return current.get('target') if state.get('expanded') is False and not state.get('popup') else None

        await self.target(row['target'], document, refresh)
        focused = await self.browser.page.evaluate(
            '(q=>{const e=document.querySelector(q);if(!e||!e.matches("[role=combobox],button[aria-haspopup]"))return false;'
            'e.focus();return document.activeElement===e;})(' + json.dumps(row['target']) + ')')
        self.require(focused and await self.protect() == document, self.channel.c('PICKER_KEYBOARD_FOCUS_UNVERIFIED'))
        self.claim()
        self.count_action()
        self.picker_keyboard_attempts.add(key)
        self.picker_open_dispatches.add(key)
        self.pending = True
        for event in ('keyDown', 'keyUp'):
            await self.browser.guard.send('Input.dispatchKeyEvent', {
                'type': event, 'key': 'ArrowDown', 'code': 'ArrowDown', 'modifiers': 1,
                'windowsVirtualKeyCode': 40,
            }, document[1])
        after, bound = await self.observer.sample(picker=field)
        latest = after['fields'].get(field, {}).get('picker', {})
        if bound != document or latest.get('known_selection') != picker['known_selection']:
            raise V2Stop(self.channel.c('PICKER_PREPARATION_CHANGED_SELECTION'), owner='uncertain_write', unsafe=True)
        self.pending = False
        self.event('picker_keyboard_dispatched', field=field, selection_unchanged=True)

    async def picker(self, field, step):
        facts, document = await self.observer.sample(picker=field)
        row = facts['fields'].get(field, {})
        picker = row.get('picker', {})
        if step == 'inspect':
            details = self.picker_evidence(row)
            self.event('picker_state', field=field, **details)
            return {'ok': True, 'field': field, **details}
        self.require(bool(row), self.channel.c('PICKER_CONTROL_UNBOUND'))
        if step in ('open', 'keyboard_open'):
            if row['selected']:
                return {'ok': True, 'field': field, 'already_matching': True}
            if step == 'keyboard_open' and not picker.get('popup'):
                await self.keyboard_open(field, row, document)
            elif not picker.get('popup'):
                self.require(not row['native'] and picker.get('expanded') is not True,
                             self.channel.c('PICKER_OPEN_REQUIRES_CLOSED_CONTROL'))
                async def dispatch(loc):
                    self.require((self.stage, field) not in self.picker_open_dispatches,
                                 self.channel.c('PRIOR_PICKER_OPEN_REQUIRES_READBACK'))
                    self.picker_open_dispatches.add((self.stage, field))
                    await loc.click(timeout=self.timeout_ms)
                await self.act(field, 'target', dispatch)
            self.event('browser_wait', field=field, operation='owned dropdown')
            for _ in range(6):
                facts, current_document = await self.observer.sample(picker=field)
                current_row = facts['fields'].get(field, {})
                current = current_row.get('picker', {})
                if step == 'keyboard_open' and (current_document != document or
                        current.get('known_selection') != picker.get('known_selection')):
                    raise V2Stop(self.channel.c('PICKER_PREPARATION_CHANGED_SELECTION'), owner='uncertain_write', unsafe=True)
                if current.get('popup'):
                    self.event('picker_open_verified', field=field, approach=step, **self.picker_evidence(current_row))
                    return {'ok': True, 'field': field, 'popup_owned': True}
                await asyncio.sleep(.2)
            self.event('picker_open_unresolved', field=field, approach=step, **self.picker_evidence(current_row))
            raise V2Stop(self.channel.c('PICKER_POPUP_OWNERSHIP_UNVERIFIED'), owner='recognition')
        if step == 'search':
            self.require(picker.get('popup') and picker.get('search'), self.channel.c('PICKER_SEARCH_UNBOUND'))
            if not picker['searched']:
                text = self.next_value(field, picker)
                await self.act(field, 'search', lambda loc: loc.fill(text, timeout=self.timeout_ms),
                               pending=True, verify_on_error=False)
            facts, _ = await self.observer.sample(picker=field)
            self.require(facts['fields'].get(field, {}).get('picker', {}).get('searched'), self.channel.c('PICKER_SEARCH_UNVERIFIED'))
            self.pending = False
            return {'ok': True, 'field': field, 'search_verified': True}
        if step == 'dismiss':
            if not picker.get('popup') and picker.get('expanded') is not True:
                return {'ok': True, 'field': field, 'popup_open': False}
            owned_focus = ('(s=>[s.popup,s.control].some(q=>q&&document.querySelector(q)?.contains(document.activeElement)))('
                           + json.dumps({'popup': picker['popup'], 'control': row['control']}) + ')')
            focused = await self.browser.page.evaluate(owned_focus)
            if not focused and row.get('control'):
                # Focus left the picker (for example after a search filled elsewhere): give it back to the field's
                # own control, as a keyboard user would, so that Escape reaches this panel and no other.
                await self.browser.page.evaluate('(q=>document.querySelector(q)?.focus())(' + json.dumps(row['control']) + ')')
                focused = await self.browser.page.evaluate(owned_focus)
            self.require(focused, self.channel.c('PICKER_ESCAPE_FOCUS_UNVERIFIED'))
            document = await self.protect()
            await self.guard_writes(document)
            self.claim()
            self.count_action()
            for event in ('keyDown', 'keyUp'):
                await self.browser.guard.send('Input.dispatchKeyEvent', {'type': event, 'key': 'Escape', 'code': 'Escape',
                    'windowsVirtualKeyCode': 27}, document[1])
            after, _ = await self.observer.sample(picker=field)
            if row['selected'] and not self.observer.selected(after, field):
                raise V2Stop(self.channel.c('PICKER_SELECTION_CHANGED'), owner='uncertain_write', unsafe=True)
            current = after['fields'].get(field, {}).get('picker', {})
            self.require(not current.get('popup') and current.get('expanded') is not True,
                         self.channel.c('PICKER_DISMISSAL_UNVERIFIED'))
            self.picker_open_dispatches.discard((self.stage, field))
            self.control_revision += 1
            return {'ok': True, 'field': field, 'popup_open': False}
        if row['selected']:
            return {'ok': True, 'field': field, 'already_matching': True}
        if row['native']:
            value = picker.get('native_value')
            self.require(value is not None, self.channel.c('NATIVE_EXACT_OPTION_UNAVAILABLE'))
            await self.act(field, 'target', lambda loc: loc.select_option([value], timeout=self.timeout_ms),
                           pending=True, operation_name='select')
        else:
            for _ in range(6):
                if picker.get('option'):
                    break
                await asyncio.sleep(.2)
                facts, _ = await self.observer.sample(picker=field)
                picker = facts['fields'].get(field, {}).get('picker', {})
            self.require(picker.get('option'), self.channel.c('EXACT_OWNED_OPTION_UNAVAILABLE'))
            missing = picker.get('missing') or 0
            await self.act(field, 'option', lambda loc: loc.click(timeout=self.timeout_ms), pending=True)
            if missing > 1:
                return await self.partial_selected(field, missing)
        return await self.selected(field)

    def next_value(self, field, picker):
        """The approved value the Observer names as the next one to choose (one of several, or the only one)."""
        wanted = self.values[field]
        if not isinstance(wanted, list):
            return wanted
        index = picker.get('next_index')
        self.require(isinstance(index, int) and 0 <= index < len(wanted), self.channel.c('PICKER_NEXT_VALUE_UNBOUND'))
        return wanted[index]

    async def partial_selected(self, field, missing):
        """One of several approved values was clicked: verify it was added, and only it, before the next one.

        The independent readback of the whole field cannot verify yet (more values follow), so the Observer's own
        count of approved values still missing is the readback: it must fall by exactly one and the field must hold
        nothing outside the payload. Anything else leaves the click's effect unknown, which stays an uncertain write."""
        for _ in range(10):
            facts, _ = await self.observer.sample(picker=field)
            row = facts['fields'].get(field, {})
            now = (row.get('picker') or {}).get('missing')
            if row.get('selected') or now == missing - 1:
                self.pending = False
                self.control_revision += 1
                # The panel may close after each choice (tag autocomplete): the next value may open it again.
                self.picker_open_dispatches.discard((self.stage, field))
                self.event('picker_value_added', field=field, ok=True, remaining=0 if row.get('selected') else now)
                return {'ok': True, 'field': field, 'value_added': True, 'remaining': 0 if row.get('selected') else now}
            await asyncio.sleep(.2)
        raise V2Stop(self.channel.c('FIELD_READBACK_UNVERIFIED'), owner='recognition')

    @staticmethod
    def passive_click_monitor():
        from browser.readonly_cdp import ReadOnlyCDP

        requests = []

        def observe_request(event):
            # Type and method only: no address, header or body is kept.
            if event.get('method') != 'Network.requestWillBeSent':
                return
            params = event.get('params', {})
            kind = params.get('type') or 'Other'
            method = params.get('request', {}).get('method') or 'UNKNOWN'
            # A possible write: any document, Fetch or XHR request, and any request whose method is not safe.
            # Live 8eb941c2 left open whether background GETs caused its stop; live d3a1fc29 recorded the requests
            # (one Fetch POST, one XHR POST, no GET), so the strict rule stays: nothing here is relaxed.
            requests.append({'type': kind, 'method': method,
                             'write': kind in ('Document', 'Fetch', 'XHR') or method not in ('GET', 'HEAD', 'OPTIONS')})

        return ReadOnlyCDP(observe_request), requests

    @staticmethod
    def popup_settle_failures(after, requests, monitor):
        """Why a popup-only dismissal cannot be confirmed as having written nothing; empty when it can."""
        return [name for name, failed in (
            ('popup_closed', bool(after['popup']['count'])),
            ('update_banner_closed', bool(after['rcs_update_banner']['count'])),
            ('no_possible_write_request', any(row['write'] for row in requests)),
            ('request_monitor_healthy', monitor.failure is not None),
            ('request_monitor_attached', not monitor.active_sessions)) if failed]

    @staticmethod
    def request_summary(requests):
        counts = {}
        for row in requests:
            key = f"{row['type']}:{row['method']}"
            counts[key] = counts.get(key, 0) + 1
        return sorted(f'{key}x{count}' for key, count in counts.items())

    @property
    def transition_dispatch_source(self):
        return 'CONTROLLER_FALLBACK' if self.operation_source == 'progression_fallback' else 'DOER'

    async def dispatch_transition(self, original, *, allow_popup):
        facts, document = await self.observer.sample()
        if document != original:
            raise V2Stop(self.channel.c('TRANSITION_SOURCE_DOCUMENT_CHANGED'), owner='authorization', unsafe=True)

        async def refresh():
            latest, _ = await self.observer.sample()
            return latest['advance'] if latest['visible_stage'] else None

        await self.guard_writes(document)
        try:
            self.require(facts['visible_stage'], self.channel.c('TRANSITION_SOURCE_SURFACE_CHANGED'))
            await self.target(facts['advance'], document, refresh)
        except (SetupStop, V2Stop) as error:
            if error.code not in ('CONTROL_IDENTITY_NOT_UNIQUE', 'STALE_CONTROL_REFERENCE',
                                  'ACTION_LOCATOR_NOT_UNIQUE', self.channel.c('TRANSITION_SOURCE_SURFACE_CHANGED'), self.channel.c('TARGET_STALE'),
                                  self.channel.c('TARGET_NOT_UNIQUE_OR_ENABLED')) and not lost_observed_node(error):
                raise
            self.event('transition_binding_failed', ok=False, code=error.code, dispatch_status='NOT_DISPATCHED')
            return 'binding_failed', document
        popup = facts['popup']
        options = {'url': document[-1], 'stage': self.stage, 'selector': facts['advance'],
                   'dismiss': popup['dismiss'], 'backdrop': popup['backdrop'], 'popup_root': popup['root'],
                   'banner_root': facts['rcs_update_banner']['root'],
                   'banner_close': facts['rcs_update_banner']['close']}
        monitor, writes = (self.passive_click_monitor()
                           if allow_popup and (options['dismiss'] or options['backdrop'] or options['banner_close'])
                           else (None, []))
        options['popup_recovery'] = monitor is not None
        try:
            if monitor is not None:
                try:
                    await monitor.start(self.browser.browser.cdp_url, (document[0],))
                except (OSError, RuntimeError, TimeoutError):
                    options['popup_recovery'] = False
                    self.event('transition_popup_monitor_unavailable', ok=False)
            self.claim()
            self.count_action()
            self.pending = True
            self.image = None
            writes.clear()
            result = await self.browser.page.evaluate(TRANSITION_DISPATCH.replace('SETTINGS', json.dumps(options)))
            if isinstance(result, dict):
                self.transition_obstruction = result['obstruction']
                self.event('transition_obstruction', ok=False, code=self.channel.c('NEXT_STEP_OBSTRUCTED'),
                           dispatch_status='NOT_DISPATCHED', facts=result['obstruction'])
                result = result['result']
            if result == 'document_or_guard_changed':
                self.pending = False
                await self.protect()
                raise V2Stop(self.channel.c('TRANSITION_DOCUMENT_OR_GUARD_CHANGED'), owner='authorization', unsafe=True)
            if result in ('action_not_unique_or_enabled', 'action_binding_changed', 'action_hit_blocked'):
                self.pending = False
                self.event('transition_stale_before_dispatch', ok=False, code=self.channel.c('TRANSITION_TARGET_STALE'),
                           failed_predicates=[result], dispatch_status='NOT_DISPATCHED')
                return result, document
            if result == 'popup_only':
                self.event('transition_popup_dismissed', dispatch_status='POPUP_ONLY')
                # Keep monitoring through closure and a bounded settle.
                for _ in range(5):
                    after, bound = await self.observer.sample()
                    if bound != document:
                        self.event('transition_popup_unconfirmed', ok=False, dispatch_status='POPUP_ONLY',
                                   failed_predicates=['document_unchanged'],
                                   observed_requests=self.request_summary(writes))
                        return 'unconfirmed', document
                    if not after['popup']['count'] and not after['rcs_update_banner']['count']:
                        break
                    await asyncio.sleep(.2)
                await asyncio.sleep(.3)
                failed = self.popup_settle_failures(after, writes, monitor)
                self.event('transition_popup_settled' if not failed else 'transition_popup_unconfirmed',
                           ok=not failed, dispatch_status='POPUP_ONLY', failed_predicates=failed,
                           observed_requests=self.request_summary(writes))
                if failed:
                    return 'unconfirmed', document
            return result, document
        finally:
            if monitor is not None:
                await monitor.close()

    async def await_obstruction_clear(self, original):
        """Read-only bounded wait for a covered, undispatched transition control to become hittable."""
        started = monotonic()
        self.event('transition_obstruction_wait', dispatch_status='NOT_DISPATCHED',
                   bound_seconds=OBSTRUCTION_WAIT_SECONDS, obstruction=self.transition_obstruction)
        while monotonic() - started < OBSTRUCTION_WAIT_SECONDS and not self.stop:
            await asyncio.sleep(.5)
            facts, document = await self.observer.sample()
            if document != original:
                raise V2Stop(self.channel.c('TRANSITION_SOURCE_DOCUMENT_CHANGED'), owner='authorization', unsafe=True)
            if facts['visible_stage'] and await self.browser.page.evaluate(
                    TRANSITION_HIT_CLEAR + '(' + json.dumps(facts['advance']) + ')'):
                self.event('transition_obstruction_cleared', ok=True, dispatch_status='NOT_DISPATCHED',
                           waited_seconds=round(monotonic() - started, 2))
                self.transition_obstruction = None
                return True
        self.event('transition_obstruction_persisted', ok=False, dispatch_status='NOT_DISPATCHED',
                   waited_seconds=round(monotonic() - started, 2))
        return False

    async def handoff_obstruction(self, original, expected_fields):
        if getattr(self, 'autonomous_mode', False):
            self.event('transition_autonomous_stop', dispatch_status='OUTCOME_UNVERIFIED' if self.pending else 'NOT_DISPATCHED',
                       operator_assistance_permitted=False)
            raise autonomous_exhaustion(self.pending, self.channel)
        from browser.operator_console import OperatorConsole

        obstruction = self.transition_obstruction or {}
        frame = obstruction.get('iframe')
        if (not frame or frame.get('security_title') or self.obstruction_handoff_used
                or self.pending):
            return False
        self.obstruction_handoff_used = True
        instruction = ('Identify the application overlay covering NEXT STEP. Dismiss it only if it is an '
                       'ordinary application notification. Leave authentication or security frames untouched. '
                       'Keep the campaign fields, tab and stage unchanged. Do not click NEXT STEP or any save action.')
        console = OperatorConsole(event_sink=lambda event: self.browser.trace.agent_event(
            'operator_decision', role='controller', **event))
        self.event('transition_operator_handoff', dispatch_status='NOT_DISPATCHED')
        answer = await console.confirm_sms_handoff('rcs', instruction, 60)
        if answer not in (True, 'yes'):
            raise V2Stop(self.channel.c('OPERATOR_STOP'), owner='authorization', unsafe=True)
        self.operator_assisted = True
        answer = await console.confirm_sms_handoff('rcs', instruction, 60, done=True)
        if answer not in (True, 'yes'):
            raise V2Stop(self.channel.c('OPERATOR_STOP'), owner='authorization', unsafe=True)
        if await self.protect() != original:
            raise V2Stop(self.channel.c('OPERATOR_HANDOFF_DOCUMENT_CHANGED'), owner='authorization', unsafe=True)
        after = await self.read()
        self.require(after.get('visible') and after.get('stage') == self.stage
                     and after.get('fields') == expected_fields
                     and 'MISMATCH' not in after.get('summary_status', {}).values(),
                     self.channel.c('OPERATOR_HANDOFF_STATE_UNVERIFIED'))
        self.event('transition_operator_verified', ok=True, dispatch_status='NOT_DISPATCHED',
                   operator_assisted=True)
        return True

    async def close_open_pickers(self, stage, document):
        """Close a picker of this stage left open, before Next Step, through its own verified dismissal.

        The script closes every dropdown right after its choice (close_panels: Escape keeps the selection), so the
        panel's own requests belong to the field operation. Live 8eb941c2 and d3a1fc29: the Doer advanced with the
        Audience list picker still open; the transition then closed it by its backdrop, and the two POST requests
        that closing sent (Fetch and XHR) fell inside the transition's write window, which correctly stopped as an
        uncertain write. Closing it here keeps that window to Next Step alone. Nothing is dispatched to Next Step
        until the selection is verified unchanged and the panel closed (picker 'dismiss')."""
        closed = []
        for field in self.channel.stage_fields[stage]:
            if self.channel.fields[field].kind not in ('picker', 'tag'):
                continue
            facts, _ = await self.observer.sample(picker=field)
            picker = facts['fields'].get(field, {}).get('picker', {})
            if picker.get('popup') or picker.get('expanded') is True:
                await self.picker(field, 'dismiss')
                closed.append(field)
        if not closed:
            return document
        self.event('transition_pickers_closed', ok=True, fields=closed, dispatch_status='NOT_DISPATCHED')
        return await self.protect()

    async def advance(self):
        source_stage = self.stage
        next_stage = STAGES[STAGES.index(source_stage) + 1]
        self.event('transition_requested', destination=next_stage, dispatch_source=self.transition_dispatch_source)
        if self.pending:
            raise V2Stop(self.channel.c('TRANSITION_ALREADY_PENDING'), owner='uncertain_write', unsafe=True)
        original = await self.protect()
        original = await self.close_open_pickers(source_stage, original)
        popup_closed = False
        fresh_retry = False
        obstruction_waits = 0
        while True:
            check = await self.read()
            required = self.channel.stage_fields[source_stage]
            fields = check['fields']
            self.require(self.stage == source_stage and check['stage'] == source_stage and check['visible']
                         and all(fields.get(field) is True for field in required)
                         and (source_stage != 'content' or check['message_populated']),
                         self.channel.c('SOURCE_PREDICATES_UNVERIFIED'))
            if await self.protect() != original:
                raise V2Stop(self.channel.c('TRANSITION_SOURCE_DOCUMENT_CHANGED'), owner='authorization', unsafe=True)
            discrepancies = [field for field, status in check['summary_status'].items() if status == 'MISMATCH']
            if discrepancies:
                self.event('summary_discrepancy', ok=False, fields=discrepancies)
            self.require(not discrepancies, self.channel.c('SUMMARY_EXPLICIT_MISMATCH'))
            if source_stage == 'schedule':
                schedule_time(self.payload)
            dispatched, document = await self.dispatch_transition(
                original, allow_popup=source_stage != 'schedule' and not popup_closed)
            if dispatched == 'popup_only':
                self.pending = False
                popup_closed = True
                self.event('transition_popup_closed', ok=True, dispatch_status='POPUP_ONLY',
                           transition_dispatched=False, stage_unchanged=True)
            elif dispatched in ('binding_failed', 'action_not_unique_or_enabled',
                                'action_binding_changed', 'action_hit_blocked'):
                code = self.channel.c('TRANSITION_TARGET_UNBOUND') if dispatched == 'binding_failed' else self.channel.c('TRANSITION_TARGET_STALE')
                if dispatched == 'action_hit_blocked':
                    frame = (self.transition_obstruction or {}).get('iframe') or {}
                    if frame.get('security_title'):
                        # Authentication or challenge frames are never waited out or dismissed.
                        raise V2Stop(self.channel.c('SECURITY_FRAME_OVER_TRANSITION'), owner='security', unsafe=True)
                    if obstruction_waits < OBSTRUCTION_WAITS_PER_ADVANCE:
                        obstruction_waits += 1
                        if await self.await_obstruction_clear(original):
                            continue  # rebind from a fresh sample and retry the undispatched transition
                    # Expose the actual blocker through the existing AX inspection.
                    await self.observe('accessibility', None)
                    if not getattr(self, 'autonomous_mode', False) and await self.handoff_obstruction(original, fields):
                        continue
                    # Retry-safe: nothing was dispatched. The Doer gets the obstruction in its state and may
                    # inspect it, dismiss a legitimate application cover with the generic tools, then advance again.
                    raise V2Stop(self.channel.c('NEXT_STEP_OBSTRUCTED'), owner='recognition')
                if fresh_retry:
                    raise V2Stop(code, owner='recognition')
                fresh_retry = True
                self.event('transition_rebind', code=code, dispatch_status='NOT_DISPATCHED')
            else:
                break
        if dispatched != 'dispatched':
            self.event('transition_uncertain', ok=False, code=self.channel.c('TRANSITION_DISPATCH_NOT_CONFIRMED'),
                       dispatch_status='UNCERTAIN')
            raise V2Stop(self.channel.c('TRANSITION_DISPATCH_NOT_CONFIRMED'), owner='uncertain_write', unsafe=True)
        self.browser.trace.agent_event(self.channel.kind('transition_dispatched'), role='doer', stage=self.stage,
                                       destination=next_stage)
        self.event('transition_dispatch', destination=next_stage, dispatch_status='DISPATCHED_PENDING',
                   operation='save_and_preview_click' if next_stage == 'preview' else 'next_step_click',
                   dispatch_source=self.transition_dispatch_source)
        self.event('browser_wait', operation=f'{next_stage} readiness')
        self.transition_source = document[-1]
        self.observer.stage = next_stage
        reached = None
        route_arrival = None  # the destination route, read from the owned document after this dispatch
        last = {}
        for _ in range(32 if next_stage == 'schedule' else 18):
            try:
                result = await self.read()
            except V2Stop as error:
                if not self.observer_read_retryable(error):
                    raise
                await asyncio.sleep(.3)
                continue
            last = result
            route = result.get('route') or {}
            if route_arrival is None and route.get('route_reached'):
                # Navigation recognition, apart from the rendered page and its values: the Observer's protected
                # URL check admitted this document on the destination stage route, away from the dispatch source.
                route_arrival = route
                self.event('destination_route_reached', destination=next_stage, from_stage=source_stage,
                           dispatch_status='DESTINATION_ROUTE_REACHED',
                           **{key: route.get(key) for key in ('fragment', 'source_fragment', 'preview_path',
                                                               'query_keys')},
                           page_ready=bool(result.get('page_ready') if next_stage == 'preview' else result.get('visible')))
            schedule_ready = next_stage != 'schedule' or result.get('schedule_readiness', {}).get('ready')
            if next_stage == 'preview' and result['visible']:
                reached = result
            if result['visible'] and schedule_ready and (next_stage != 'preview' or result['preview_verified']):
                if next_stage == 'schedule':
                    self.event('schedule_controls_stable', ok=True, **result['schedule_readiness'])
                await self.guard_writes(await self.protect())
                self.pending = False
                self.transition_source = None
                self.stage_progress = next_stage.upper() + '_VISIBLE'
                self.verified_stages[source_stage] = check
                self.preview_verified = next_stage == 'preview'
                if self.preview_verified:
                    # Separate facts: route and page; identity; which values this Preview itself displayed and
                    # matched, and which the Preview does not display as readable text (those rest on their
                    # independent stage readback, verified before Save and Preview was allowed); persistence
                    # (Save and Preview saved a draft; unsettled until reconciled); human acceptance (pending).
                    self.preview_reached = {'route_reached': True, 'page_ready': result.get('page_ready') is True,
                                            'campaign_identity_verified': True, 'fields_verified': True,
                                            'unverified_fields': [],
                                            'confirmed_at_preview': sorted(key for key, ok in result['fields'].items() if ok),
                                            'not_displayed': result.get('not_displayed_at_preview', []),
                                            'display': result.get('display') or {},
                                            'persistence': 'DRAFT_SAVED_UNRECONCILED',
                                            'human_acceptance': 'PENDING_HUMAN_REVIEW'}
                self.event('transition_verified', from_stage=source_stage, destination=next_stage, ok=True,
                           dispatch_status='DESTINATION_VERIFIED', dispatch_source=self.transition_dispatch_source)
                if fresh_retry or popup_closed:
                    self.record_strategy_application('stage:' + source_stage, 'verified_transition_rebind')
                if self.operation_source == 'model':
                    self.record_strategy_application('stage:' + source_stage, 'advance_when_ready')
                return {'ok': True, **result}
            await asyncio.sleep(.3)
        if next_stage == 'preview' and (reached is not None or route_arrival is not None):
            # The Save and Preview outcome is known: the Observer read the protected Preview route from the owned
            # document after this dispatch (and, when ``reached``, also identified the page). It is not an
            # uncertain dispatch and is never replayed. Route arrival, page readiness, campaign identity and field
            # verification are separate recorded facts; none of them settles persistence or is human acceptance.
            # No further campaign action follows: the Doer stops here and the rest is read-only evidence.
            final = reached if reached is not None else last
            identified = reached is not None
            self.pending = False
            self.transition_source = None
            self.verified_stages[source_stage] = check
            self.stage_progress = 'PREVIEW_REACHED' if identified else 'PREVIEW_ROUTE_REACHED'
            self.preview_reached = {'route_reached': route_arrival is not None or identified,
                                    'page_ready': final.get('page_ready') is True,
                                    'campaign_identity_verified': final.get('campaign_identity_verified') is True,
                                    'fields_verified': False,
                                    'unverified_fields': final.get('unverified_fields', []),
                                    'not_displayed': final.get('not_displayed_at_preview', []),
                                    'display': final.get('display') or {}}
            self.event('preview_reached', ok=False, from_stage=source_stage,
                       dispatch_status='DESTINATION_IDENTIFIED' if identified else 'DESTINATION_ROUTE_REACHED',
                       **self.preview_reached)
            from browser.capabilities import capture_unrecognized_destination

            try:
                await capture_unrecognized_destination(
                    self.browser, self.capabilities, stage='preview',
                    event=self.channel.kind('unverified_preview_capture' if identified
                                            else 'unrecognized_destination_capture'))
            except Exception:  # diagnostics only
                pass
            if identified:
                stop = V2Stop(self.channel.c('PREVIEW_FIELDS_UNVERIFIED'), owner='observer', unsafe=False)
            else:
                # Reached, but which campaign it shows is unverified: persistence stays claimed and unsettled, so
                # no automatic retry (unsafe), yet it is a read-only verification failure, not an uncertain write.
                stop = V2Stop(self.channel.c('PREVIEW_IDENTITY_UNVERIFIED'), owner='observer', unsafe=True)
            stop.terminal = True
            raise stop
        if next_stage == 'preview':
            from browser.capabilities import capture_unrecognized_destination

            try:
                await capture_unrecognized_destination(self.browser, self.capabilities, stage='preview',
                                                       event=self.channel.kind('unrecognized_destination_capture'))
            except Exception:  # diagnostics only; the uncertain stop below stands
                pass
        self.event('destination_unverified', destination=next_stage, from_stage=source_stage,
                   route_reached=route_arrival is not None, page_ready=bool(last.get('visible')))
        raise V2Stop(self.channel.c('DESTINATION_READBACK_UNVERIFIED'), owner='observer', unsafe=True)

    async def visual_host_proof(self, document, backend_id, crop, scoped):
        if not scoped:
            return await nonpainting_host(self.browser, document[1], backend_id)
        guard = self.browser.guard
        session = document[1]
        group = 'rcs-visual-crop-host'
        try:
            node = await guard.send('DOM.resolveNode', {'backendNodeId': backend_id, 'objectGroup': group}, session)
            obj = node.get('object', {}).get('objectId')
            if not obj:
                return {}
            res = await guard.send('Runtime.callFunctionOn', {
                'objectId': obj, 'returnByValue': True, 'silent': True,
                'arguments': [{'value': crop}],
                'functionDeclaration': r'''function(crop){
                  let contained=false;
                  for(let e=this;e;e=e.parentElement||e.getRootNode().host||null){
                    const s=getComputedStyle(e);
                    if(s.display==='none')return {no_paint:true};
                    if(s.filter!=='none'||s.backdropFilter!=='none'||s.transform!=='none'||
                       e.getAnimations().some(a=>a.playState==='running'))return {no_paint:false};
                    if(e===this||!/(?:^|\s)(?:paint|content|strict)(?:\s|$)/.test(s.contain))continue;
                    const r=e.getBoundingClientRect();
                    if(r.width>0&&r.height>0&&s.overflowClipMargin==='0px'&&
                       (r.right+8<crop[0]||r.bottom+8<crop[1]||r.left-8>crop[2]||r.top-8>crop[3]))contained=true;
                  }
                  return {no_paint:contained};
                }''',
            }, session)
            return res.get('result', {}).get('value', {})
        finally:
            await guard.send('Runtime.releaseObjectGroup', {'objectGroup': group}, session)

    async def screenshot(self, focus=None):
        facts, document = await self.observer.sample(picker=focus)
        viewport = facts['viewport']
        if focus:
            row = facts['fields'].get(focus, {})
            selector = row.get('picker', {}).get('popup') or row.get('target')
            self.require(bool(selector), self.channel.c('VISUAL_FOCUS_TARGET_UNAVAILABLE'))
            box = await self.browser.page.evaluate(r'''(s=>{
                const e=document.querySelector(s);if(!e)return null;
                const r=e.getBoundingClientRect();
                return [Math.max(0,Math.floor(r.x)-75),Math.max(0,Math.floor(r.y)-60),
                        Math.min(innerWidth,Math.ceil(r.right)+75),Math.min(innerHeight,Math.ceil(r.bottom)+60)];
            })(SETTINGS)'''.replace('SETTINGS', json.dumps(selector)))
            self.require(box and box[0] < box[2] and box[1] < box[3], self.channel.c('VISUAL_FOCUS_OUTSIDE_VIEWPORT'))
        else:
            box = [0, 0, viewport['width'], viewport['height']]
        self.require(0 < viewport['width'] <= 2400 and 0 < viewport['height'] <= 1800, self.channel.c('VIEWPORT_OUT_OF_RANGE'))
        async def inventory(observe=None):
            async with metadata_channel(self.browser, document[1]) as reader:
                return await shadow_inventory(reader, document[1], self.browser.policy.origins, primary_frame=document[4],
                    host_observer=lambda backend_id: self.visual_host_proof(document, backend_id, box, bool(focus)),
                    observe=observe)

        coverage = await inventory()
        failures = [name for name in ('inventory_limit_reached', 'inventory_unavailable', 'unknown_shadow_roots',
                                     'inventory_changed') if coverage.get(name)]
        if not coverage.get('inventory_complete'):
            failures.append('inventory_incomplete')
        if coverage.get('inaccessible_shadow_roots') and not closed_hosts_cannot_paint(coverage):
            failures.append('closed_hosts_not_proven_nonpainting')
        if failures:
            self.event('visual_privacy_check', ok=False, failed_predicates=failures,
                       inaccessible_shadow_roots=coverage.get('inaccessible_shadow_roots'))
        self.require(not failures, self.channel.c('VISUAL_INVENTORY_CHANGED') if 'inventory_changed' in failures
                     else self.channel.c('VISUAL_PRIVACY_COVERAGE_UNAVAILABLE'))
        selectors = [row['target'] for row in facts['fields'].values() if row['target']]
        labels = [label.lower() for spec in self.channel.fields.values() for label in spec.labels]
        selectors.extend(filter(None, (facts['advance'], facts['popup']['root'], facts['ga_expand'],
                                       facts['fields'].get(focus, {}).get('picker', {}).get('popup'))))
        labels.extend(['next step', 'save and preview', 'apply', 'discard', 'summary', 'preview',
                       'close', 'dismiss', 'got it', 'skip tour', 'google analytics tracking', 'ga tracking'])
        labels.extend(value.lower() for value in self.values.values() if isinstance(value, str))
        expression = _MASK_PROBE.replace('SETTINGS', json.dumps({'origins': sorted(self.browser.policy.origins),
            'approved_visual_controls': selectors, 'approved_visual_text': labels, 'bounded_effect_masks': True}))
        mask = await self.browser.page.evaluate(expression)
        failures = [key for key in ('animations', 'credential', 'unsupported') if mask[key]]
        if not mask['complete']:
            failures.append('mask_incomplete')
        if failures:
            self.event('visual_mask_check', ok=False, failed_predicates=failures,
                       unsupported_paint=mask.get('unsupported_paint'))
        self.require(not failures, self.channel.c('VISUAL_PRIVACY_PREDICATE_FAILED'))
        source = None

        async def capture():
            nonlocal source
            source = await self.browser.guard.send('Page.captureScreenshot',
                {'format': 'png', 'captureBeyondViewport': False}, document[1])

        after = await inventory(capture)
        identity_keys = ('inventory_complete', 'inventory_unavailable', 'inventory_limit_reached',
                         'inventory_changed', 'unknown_shadow_roots', 'inaccessible_shadow_roots',
                         'closed_root_ownership')
        verified = (source is not None and all(after.get(key) == coverage.get(key) for key in identity_keys)
                    and await self.protect() == document and await self.browser.page.evaluate(expression) == mask)
        if not verified:
            self.event('visual_capture_check', ok=False, failed_predicates=['capture_identity_or_masks_changed'])
        self.require(verified, self.channel.c('VISUAL_CAPTURE_STALE'))
        with Image.open(io.BytesIO(base64.b64decode(source['data']))) as raw:
            im = raw.convert('RGB')
        self.require(im.size == (mask['width'], mask['height']), self.channel.c('VISUAL_GEOMETRY_UNVERIFIED'))
        draw = ImageDraw.Draw(im)
        for region in mask['masks']:
            x, y, width, height = region
            left, top = max(0, x - 2), max(0, y - 2)
            right, bottom = min(im.width, x + width + 2), min(im.height, y + height + 2)
            if right >= left and bottom >= top:
                draw.rectangle((left, top, right, bottom), fill=(31, 32, 35))
        buffer = io.BytesIO()
        im.crop(box).save(buffer, format='PNG')
        image_id = uuid4().hex
        self.image = (image_id, document, viewport, mask['scrollX'], mask['scrollY'], monotonic())
        self.last_image_bytes = buffer.getvalue()
        self.event('screenshot', ok=True)
        png = base64.b64encode(self.last_image_bytes).decode('ascii')
        return [{'type': 'text', 'text': json.dumps({'ok': True, 'screenshot_id': image_id, 'crop_viewport_bounds': box, **viewport})},
                {'type': 'image_url', 'image_url': {'url': f'data:image/png;base64,{png}', 'detail': 'low'}}]

    async def pointer(self, screenshot_id, gesture, x, y, delta_y, field):
        facts, current = await self.observer.sample(picker=field)
        if gesture == 'wheel' and screenshot_id is None:
            viewport = facts['viewport']
            self.require(x < viewport['width'] and y < viewport['height'] and facts['visible_stage'],
                         self.channel.c('SCROLL_VIEWPORT_UNVERIFIED'))
            self.image = None
            self.count_action()
            await self.browser.guard.send('Input.dispatchMouseEvent', {
                'type': 'mouseWheel', 'x': x, 'y': y, 'deltaX': 0, 'deltaY': delta_y,
            }, current[1])
            self.event('browser_scroll', delta_y=delta_y)
            self.control_revision += 1
            return {'ok': True}
        self.require(self.image and self.image[0] == screenshot_id and monotonic() - self.image[-1] <= 12,
                     self.channel.c('SCREENSHOT_REFERENCE_STALE'))
        _, document, viewport, scroll_x, scroll_y, _ = self.image
        self.require(document == current and facts['viewport'] == viewport and
                     x < viewport['width'] and y < viewport['height'], self.channel.c('SCREENSHOT_GEOMETRY_CHANGED'))
        target = facts['fields'].get(field, {}).get('target') if field else None
        if field:
            self.require(target and not facts['fields'][field]['selected'], self.channel.c('VISUAL_TARGET_UNAVAILABLE'))
        hit = await self.browser.page.evaluate(
            '(s=>{const e=document.elementFromPoint(s.x,s.y);const t=s.q&&document.querySelector(s.q);'
            'return scrollX===s.sx&&scrollY===s.sy&&!!e&&(!s.q||t?.contains(e));})('
            + json.dumps({'x': x, 'y': y, 'sx': scroll_x, 'sy': scroll_y, 'q': target}) + ')')
        self.require(hit and await self.protect() == document, self.channel.c('VISUAL_HIT_UNVERIFIED'))
        self.image = None
        self.count_action()
        data = {'x': x, 'y': y}
        if gesture == 'click':
            await self.guard_writes(document)
            self.require((self.stage, field) not in self.picker_open_dispatches,
                         self.channel.c('PRIOR_PICKER_OPEN_REQUIRES_READBACK'))
            self.claim()
            switch = field == 'google_analytics_tracking'
            if switch:
                self.pending = True
            else:
                self.picker_open_dispatches.add((self.stage, field))
            for event in ('mousePressed', 'mouseReleased'):
                await self.browser.guard.send('Input.dispatchMouseEvent',
                    {**data, 'type': event, 'button': 'left', 'clickCount': 1}, document[1])
            if switch:
                return await self.selected(field)
            after, _ = await self.observer.sample(picker=field)
            self.require(after['fields'].get(field, {}).get('picker', {}).get('popup'), self.channel.c('VISUAL_PICKER_POPUP_UNVERIFIED'))
        else:
            event = {'type': 'mouseWheel', 'deltaX': 0, 'deltaY': delta_y} if gesture == 'wheel' else {'type': 'mouseMoved'}
            await self.browser.guard.send('Input.dispatchMouseEvent', {**data, **event}, document[1])
            self.event('browser_scroll' if gesture == 'wheel' else 'browser_pointer', operation=gesture)
        return {'ok': True}

    def field_arguments(self):
        """The field procedure's arguments: this channel's own writable fields (the job's, with its UTM fields)."""
        from pydantic import create_model

        writable = tuple(name for name, spec in self.channel.fields.items()
                         if spec.kind != 'read' and name not in self.channel.read_only_fields)
        return create_model(f'{self.channel.code.title()}FieldArgs', __base__=EmptyArguments,
                            field=(Literal.__getitem__(writable), ...))

    def registered_tools(self):
        FieldArgs = self.field_arguments()
        entries = (
            ('open_rcs_campaign', EmptyArguments, self.open, 'At entry only, open the exact granted RCS Setup URL.'),
            ('observe_rcs', ObserveArgs, self.observe, 'Inspect RCS DOM or sanitized accessibility. Schedule supports focus=send_later, schedule or ttl independently of screenshot availability. TTL focus returns owned DOM diagnostics; TTL visual focus is unsupported. Visual privacy restrictions remain required. TTL is never writable.'),
            ('set_rcs_field', FieldArgs, self.set_field, SET_FIELD_DESCRIPTION + ' Send later uses bounded pre-dispatch DOM rebinding then an independent accessibility binding. When operator assistance is authorized, only after safe autonomous exhaustion may one scoped Schedule operator handoff select Send later and apply the approved date/time, retaining verified default TTL. The Doer owns Save and Preview afterward. Never retry an uncertain dispatch.'),
            ('rcs_picker', PickerArgs, self.picker, 'Inspect, open, keyboard_open, search, select or dismiss a current-stage owned picker. Keyboard open needs an independently closed combobox.'),
            ('advance_rcs', EmptyArguments, self.advance, 'Verify the current stage, then advance once and verify the destination.'),
            ('rcs_pointer', PointerArgs, self.pointer, 'Wheel in the current viewport. A fresh screenshot is required to move, hover, or click an approved picker opener or GA switch.'),
        )
        if not self.channel.shortcuts:
            # Channels without the RCS visual shortcuts (picker steps, screenshot pointer): observation is
            # DOM/accessibility. Every channel gets the composed field procedure.
            entries = ((entries[0][0], EmptyArguments, self.open,
                        f'At entry only, open the exact granted {self.channel.name} Setup URL.'),
                       (entries[1][0], ObserveDomArgs, self.observe,
                        f'Current {self.channel.name} stage readback (DOM or sanitized accessibility): which approved '
                        'values the independent Observer verifies, Summary status and Preview predicates.'),
                       (entries[2][0], FieldArgs, self.set_field, SET_FIELD_DESCRIPTION),
                       entries[4])
        registered = [tool(name, schema, handler, desc, self.call, visual=name == 'observe_rcs',
                           public=self.channel.tool(name))
                      for name, schema, handler, desc in entries]
        return registered + (self.capability_tools() if self.capabilities is not None else [])

    def observer_scope(self):
        owner = ObserverMCP(self)
        return open_step(owner, StepTools('observer', owner.mcp_scope_stage, frozenset({'read_rcs_application'})),
                         independent_observer=True)
