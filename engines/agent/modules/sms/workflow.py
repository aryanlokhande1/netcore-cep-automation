"""SMS campaign Doer and independent Observer."""

import asyncio
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from time import monotonic
from typing import TypedDict
from urllib.parse import urlsplit
from uuid import UUID

from deepagents import create_deep_agent
from deepagents.backends import StateBackend
from langchain.agents.middleware import hook_config
from langchain.agents.structured_output import ToolStrategy
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphRecursionError
from langsmith import tracing_context
from pydantic import BaseModel, ConfigDict
from langgraph.graph import StateGraph, START, END

from app.browser_mcp_client import StepTools, open_step
from app.config import PRIVATE_STATE, ROOT
from browser.observed_control import protected_document
from browser.protected_tabs import TabProtectionError
from deep_agents.models import openai_model
from deep_agents.permissions import InferenceBudget, PermissionMiddleware, model_failure_details, restrict_harness
from modules.sms.executor import CAPABILITIES, STAGES, SMSExecutor, SMSObserver
from modules.sms.preflight import verify_future_schedule
from modules.sms.skill import TASK_PROMPT, load_skill
from modules.whatsapp.browser_baseline import BaselineStop
from modules.whatsapp.contract import SetupStop, V2Stop
from modules.whatsapp.unattended import claim_write


CAMPAIGN_TOOL_LIMIT = 220
SCHEDULE_PREVIEW_REQUEST_RESERVE = 6
NO_PROGRESS_LIMIT = 10
FIELD_PROGRESS_LIMIT = 30  # Doer calls in one stage without a newly verified field


class CampaignPermissions(PermissionMiddleware):
    def __init__(self, operations, trace, budget, executor):
        super().__init__(operations | {'SMSStageReport'}, trace, budget, False, max_tool_calls=CAMPAIGN_TOOL_LIMIT,
                         tool_budget_error='DOER_TOOL_CALL_BUDGET_EXHAUSTED')
        self.executor = executor
        self.operations = operations
        self.last_stage_catalog = None
        self.progress_offset = 0
        self.progress_stage = None
        self.progress_states = set()
        self.no_progress_calls = 0
        self.earliest_unresolved = None
        self.failed_shortcuts = {}
        self.visual_attempted = set()
        self.provider_retry_used = False
        self.operator_handoff = False
        self.handoffs_offered = set()

    @hook_config(can_jump_to=['end'])
    async def abefore_model(self, state, runtime):
        if self.executor.last_verified_stage == 'preview' or (
                getattr(self.executor, 'content_diagnostic', False) and self.executor.content_diagnostic_ready()):
            return {'jump_to': 'end'}
        return None

    async def awrap_model_call(self, request, handler):
        self.check_observation_progress(self.executor.stage)
        stage = self.executor.stage
        shortcut = {'content': 'use_sms_template', 'schedule': 'apply_sms_schedule'}.get(stage)
        audience_popup_pending = (stage == 'audience' and
                                  self.executor.last_blocker == 'SMS_AUDIENCE_CLOSE_VERIFIED_PICKER_FIRST')
        if (self.operator_handoff and stage not in self.handoffs_offered
                and audience_popup_pending
                and not self.executor.terminal and not self.executor.stop):
            raise V2Stop('SMS_OPERATOR_HANDOFF_PENDING', owner='recognition')
        self.check_schedule_request_reserve()
        self.allowed = (self.operations & set(self.executor.stage_operations())) | {'SMSStageReport'}
        from learning.doer_context import history_window

        messages = list(request.messages)
        # Keep paired tool exchanges and discard earlier model reasoning, which is not browser evidence. Two or
        # three recent exchanges with a block-stable start (previously the last two, sliding), so requests inside
        # a block share their history as a reusable prompt prefix. Graph state and the full trace remain intact.
        human, recent, window_start = history_window(messages, keep=2, block=2)
        stage = self.executor.stage
        current = self.executor.last_readbacks.get(stage, {})
        state = {'stage': stage, 'last_verified_stage': self.executor.last_verified_stage,
                 'fields': current.get('fields', {}), 'blocker': self.executor.last_blocker,
                 'earliest_unresolved': self.earliest_unresolved,
                 'blocked_shortcuts': self.failed_shortcuts,
                 'required_tag_binding_attempt': self.required_tag_operation()}
        capabilities = getattr(self.executor, 'capabilities', None)
        if capabilities is not None:
            # Bounded memory of this stage: only the last two tool exchanges are retained, so without it the
            # Doer cannot tell which observations, inspections and methods it already tried.
            state['progress'] = capabilities.progress_summary()
            # The next meaningful action once the Observer verifies every field of the stage (live c943cd34
            # reached the end of Content; nothing named the stage transition as the next step).
            if stage in STAGES and stage != 'preview' and state['fields'] and all(
                    value is True for value in state['fields'].values()):
                state['next_action'] = ('Every field of this stage is independently verified: close any open popup '
                                        'and call advance_sms_stage now.')
        tools = [tool for tool in request.tools if (tool.name if hasattr(tool, 'name') else
                 tool.get('name', tool.get('function', {}).get('name'))) in self.allowed]
        stage_tools = []
        for tool in tools:
            schema = getattr(tool, 'args_schema', None)
            properties = schema.get('properties', {}) if isinstance(schema, dict) else {}
            name = getattr(tool, 'name', '')
            if (name.startswith('browser_') and 'field' in properties
                    and getattr(self.executor, 'capabilities', None) is None):
                fields = self.executor.shared_action_fields(name.removeprefix('browser_'))
                field_schema = {'type': 'string', 'enum': list(fields)}
                if 'field' not in schema.get('required', ()):
                    field_schema = {'anyOf': [field_schema, {'type': 'null'}]}
                tool = tool.model_copy(update={'args_schema': {**schema, 'properties': {**properties, 'field': field_schema}}})
            stage_tools.append(tool)
        tools = stage_tools
        state_message = HumanMessage(content='Current independent state: ' + json.dumps(state))
        # The per-request state goes last, after the stable history, so it never breaks the cached prefix.
        request = request.override(messages=([human] if human else []) + [*recent, state_message], tools=tools)
        # The generic Doer chooses its own procedure; the controller does not force tool choices.
        choice = None if getattr(self.executor, 'capabilities', None) is not None else (
            self.required_tag_operation() or self.required_template_operation(current.get('fields', {}))
            or self.required_schedule_operation(current.get('fields', {}))
            or self.required_visual_operation())
        if choice and choice in self.allowed and any(getattr(tool, 'name', None) == choice for tool in tools):
            request = request.override(response_format=None, tool_choice=choice)
            self.trace.agent_event('sms_required_progress_operation', role='doer', stage=stage, tool=choice)
        self.trace.agent_event('sms_doer_context_window', role='doer', stage=stage,
                               graph_messages=len(messages), retained_messages=len(recent) + 1 + bool(human),
                               exposed_tools=len(tools), window_start=window_start,
                               prefix_stable=window_start == getattr(self, 'last_window_start', None),
                               state_chars=len(state_message.content),
                               history_chars=sum(len(str(message.content)) for message in recent))
        self.last_window_start = window_start
        schemas = {item['function']['name']: item['function'] for item in map(convert_to_openai_tool, tools)}
        catalog = (stage, tuple(sorted(schemas)))
        if catalog != self.last_stage_catalog:
            self.executor.model_catalogs[stage] = schemas
            self.trace.agent_event('sms_doer_stage_catalog', role='doer', stage=stage, tool_names=list(catalog[1]))
            self.last_stage_catalog = catalog
        if getattr(self.executor, 'engineering_recovery_seconds', 0) and self.executor.stage == 'setup':
            offered = {tool.name if hasattr(tool, 'name') else
                       tool.get('name', tool.get('function', {}).get('name')) for tool in request.tools}
            self.trace.agent_event('sms_engineering_doer_catalog', role='doer', stage='setup',
                                   tool_names=sorted(self.allowed & offered))
        deadline = getattr(self.executor, 'engineering_deadline', None)
        if deadline is not None:
            self.executor.check_engineering_deadline()
            try:
                async with asyncio.timeout(max(0, deadline - monotonic())):
                    return await self.call_campaign_model(request, handler)
            except TimeoutError as error:
                if monotonic() >= deadline:
                    raise V2Stop('SMS_ENGINEERING_RECOVERY_WINDOW_EXPIRED', owner='recognition') from None
                raise error
        return await self.call_campaign_model(request, handler)

    def check_schedule_request_reserve(self):
        reserve = min(SCHEDULE_PREVIEW_REQUEST_RESERVE, self.budget.max_requests // 3)
        if (reserve and self.executor.stage in ('entry', 'setup', 'audience', 'content')
                and self.budget.max_requests - self.budget.requests <= reserve):
            raise V2Stop('SMS_SCHEDULE_PREVIEW_REQUEST_RESERVE', owner='controller')

    def required_tag_operation(self):
        executor = self.executor
        if (executor.stage == 'setup' and not executor.terminal and not executor.stop
                and getattr(executor, 'tag_recovery_operation', None) == 'select_sms_tag_dom'
                and getattr(executor, 'last_readbacks', {}).get('setup', {}).get('fields', {}).get('tag') is not True
                and 'dom' not in executor.tag_attempts):
            return 'select_sms_tag_dom'
        return None

    def required_template_operation(self, fields):
        if self.executor.stage != 'content' or getattr(self.executor, 'content_diagnostic', False):
            return None
        if not all(fields.get(field) is True for field in ('channel', 'sender_id', 'custom_domain')):
            return None
        if fields.get('template') is True:
            return 'advance_sms_stage' if not self.executor.transition_misses else None
        if 'use_sms_template' not in self.failed_shortcuts:
            return 'use_sms_template'
        return None

    def required_schedule_operation(self, fields):
        if self.executor.stage != 'schedule' or fields.get('send_type') is not True:
            return None
        if fields.get('schedule_datetime') is True:
            return 'advance_sms_stage' if not self.executor.transition_misses else None
        if 'apply_sms_schedule' not in self.failed_shortcuts:
            return 'apply_sms_schedule'
        return None

    def required_visual_operation(self):
        field = (self.earliest_unresolved or {}).get('field')
        if (field in {'template', 'schedule_datetime'} and field not in self.visual_attempted
                and not getattr(self.executor, 'content_diagnostic', False)):
            return 'browser_screenshot'
        return None

    async def call_campaign_model(self, request, handler):
        executor = self.executor
        try:
            identity = protected_document(executor.browser)
        except SetupStop:
            identity = None
        checkpoint = (executor.stage, executor.mutation_count)
        try:
            return await super().awrap_model_call(request, handler)
        except Exception as error:
            if (model_failure_details(error)['code'] != 'PROVIDER_READ_TIMEOUT' or self.provider_retry_used
                    or identity is None or executor.terminal or executor.stop
                    or self.budget.requests >= self.budget.max_requests):
                raise
            current = await executor.protect()
            if current[:-1] != identity or checkpoint != (executor.stage, executor.mutation_count):
                raise V2Stop('SMS_PROVIDER_RETRY_STATE_CHANGED', owner='browser', unsafe=True) from None
            self.check_schedule_request_reserve()
            self.provider_retry_used = True
            failed = self.trace.model_diagnostics[-1]
            self.trace.agent_event('sms_provider_inference_retry', role='doer', stage=executor.stage,
                                   action_ref=failed.get('invocation_id'), code='PROVIDER_READ_TIMEOUT',
                                   retry_safe=True)
            # Repeat the model node with the same messages and tool catalog. The
            # failed response produced no tool call, so the graph replays no tools.
            return await super().awrap_model_call(request, handler)

    @staticmethod
    def doer_calls(events, stage):
        return sum(1 for row in events if row.get('kind') == 'tool_invocation' and row.get('role') == 'doer'
                   and row.get('stage') == stage)

    def check_observation_progress(self, stage):
        events = [row['agent_execution'] for row in self.trace.events if 'agent_execution' in row]
        failures = {}
        for row in events:
            if row.get('stage') != stage or not row.get('field'):
                continue
            field = row['field']
            action = row.get('action')
            if row.get('kind') == 'sms_task_readback' and row.get('status') == 'VERIFIED':
                failures = {key: methods for key, methods in failures.items() if key[0] != field}
            if (row.get('kind') == 'browser_action' and row.get('valid_approach') is True
                    and row.get('error') and row.get('unsafe') is False and row.get('approach')):
                # SMS structural and semantic discovery can resolve the same
                # native target. Count distinct dispatch methods for one action.
                method = 'visual' if row.get('method') == 'visual' else 'native'
                failures.setdefault((field, action), set()).add(method)
        if any(len(methods) >= 2 for methods in failures.values()):
            raise V2Stop('SMS_STUCK_AFTER_TWO_VALID_APPROACHES', owner='recognition')
        if stage != self.progress_stage:
            self.progress_stage = stage
            self.progress_states.clear()
            self.no_progress_calls = 0
            self.earliest_unresolved = None
            self.failed_shortcuts.clear()
            self.visual_attempted.clear()
        fresh = events[self.progress_offset:]
        self.progress_offset = len(events)
        for row in fresh:
            if row.get('stage') != stage:
                continue
            kind = row['kind']
            if kind == 'tool_invocation' and row.get('role') == 'doer':
                self.no_progress_calls += 1
            if kind == 'sms_task_action_blocked' and row.get('action') in {'use_sms_template', 'apply_sms_schedule'}:
                self.failed_shortcuts[row['action']] = {'field': row['field'], 'predicate': row['code'],
                                                         'checks': row.get('binding_checks')}
            if kind == 'browser_action' and row.get('action') == 'screenshot':
                field = (self.earliest_unresolved or {}).get('field')
                self.visual_attempted.add(field)
                if row.get('ok') and ('visual_stage', field) not in self.progress_states:
                    self.progress_states.add(('visual_stage', field))
                    self.no_progress_calls = 0
            if kind == 'browser_action' and row.get('action') in {'pointer', 'key'} and row.get('ok'):
                result = row.get('result', {})
                if result.get('gallery_changed') or result.get('scrolled'):
                    state = ('visual_input', result.get('nested'),
                             result.get('gallery_digest') or json.dumps(result.get('after')))
                    if state not in self.progress_states:
                        self.progress_states.add(state)
                        self.no_progress_calls = 0
            if kind == 'shared_browser_observation':
                self.earliest_unresolved = row.get('earliest_unresolved')
                controls = {tuple(control.get(key) for key in
                                  ('field', 'part', 'kind', 'tag', 'role', 'enabled', 'expanded', 'exact', 'selected_exact',
                                   'in_viewport'))
                            for control in row.get('controls', ())}
                facts = [row.get('stage_visible'), row.get('field_state', {}),
                         row.get('picker_evidence', {}), sorted(controls, key=repr),
                         [control['option_facts'] for control in row.get('controls', ()) if control.get('option_facts')],
                         [(control.get('part'), control.get('tag'), control.get('role'),
                           control['evidence'].get('labels'), control['evidence'].get('approved_name_match'),
                           control['evidence'].get('approved_identifier_match'), control.get('in_viewport'))
                          for control in row.get('controls', ()) if 'labels' in control.get('evidence', {})],
                         (row.get('discovery') or {}).get('accessibility'),
                         (row.get('discovery') or {}).get('owned_picker')]
            elif kind == 'sms_stage_readback':
                facts = [row.get('stage_visible'), row.get('scope_available'), row.get('fields', {}),
                         row.get('bound_controls'), row.get('timezone'), row.get('content_pickers')]
            elif kind == 'sms_doer_approach':
                facts = [row.get('stage_visible'), row.get('scope_available'), row.get('bound_controls'),
                         row.get('unresolved_fields')]
            elif kind == 'browser_capability':
                # Meaningful progress is a page state, verified field or rejection not seen before
                # in this stage; repeated identical observations and calls do not count.
                facts = [row.get('tool'), row.get('digest'), row.get('code'), row.get('field_verified')]
            else:
                continue
            if kind == 'shared_browser_observation' and (self.earliest_unresolved or {}).get('field') == 'template':
                state = self.earliest_unresolved.get('state', {})
                # Opaque IDs, viewport movement and reordered AX rows do not establish an exact match.
                facts = [state, (row.get('discovery') or {}).get('owned_picker')]
            signature = json.dumps([kind, facts], sort_keys=True)
            if signature not in self.progress_states:
                self.progress_states.add(signature)
                self.no_progress_calls = 0

        if stage == 'content':
            field = (self.earliest_unresolved or {}).get('field')
            observations = [row for row in events if row.get('stage') == stage
                            and row.get('kind') == 'shared_browser_observation'][-2:]
            # Options reobserves the owned popup after a fixed-value search.
            # Two matching samples exclude a single stale result in the search response.
            option_check = next((row for row in reversed(events) if row.get('stage') == stage
                                 and row.get('kind') == 'browser_action'), {})
            if (len(observations) == 2 and option_check.get('action') == 'options'
                    and option_check.get('field') == field and option_check.get('ok') is True
                    and all(row.get('picker_evidence', {}).get(field, {}).get('approved_query_option_mismatch') is True
                            for row in observations)):
                self.executor.last_blocker = 'SMS_APPROVED_OPTION_MISMATCH'
                self.trace.agent_event('sms_approved_option_mismatch', role='observer', stage=stage, field=field,
                                       evidence_refs=[row['id'] for row in observations],
                                       code=self.executor.last_blocker, retry_safe=False)
                raise V2Stop(self.executor.last_blocker, owner='payload')
        limit = NO_PROGRESS_LIMIT if getattr(self.executor, 'capabilities', None) is not None else 6
        # Every scroll or toggle yields a new page digest, which resets the unchanged-call count (live
        # 9e7ddaaa spent ~60 requests on one unresolved template and hit the Schedule/Preview reserve). Bound
        # the calls of a stage that verify no further field, so the run ends with budget for the Teacher.
        verified = sum(1 for ok in self.executor.last_readbacks.get(stage, {}).get('fields', {}).values() if ok is True)
        if getattr(self, 'field_progress', None) is None or self.field_progress[:2] != (stage, verified):
            self.field_progress = (stage, verified, self.doer_calls(events, stage))
        stalled = self.doer_calls(events, stage) - self.field_progress[2]
        if (getattr(self.executor, 'capabilities', None) is not None and stage in STAGES
                and stalled >= FIELD_PROGRESS_LIMIT):
            self.trace.agent_event('sms_no_field_progress', role='observer', stage=stage,
                                   field=(self.earliest_unresolved or {}).get('field'), status='STUCK',
                                   calls_without_field_progress=stalled)
            raise V2Stop('SMS_STUCK_NO_FIELD_PROGRESS', owner='recognition')
        if stage in STAGES and self.no_progress_calls >= limit:
            self.trace.agent_event('sms_no_meaningful_progress', role='observer', stage=stage,
                                   field=(self.earliest_unresolved or {}).get('field'),
                                   status='STUCK', unchanged_calls=self.no_progress_calls)
            raise V2Stop('SMS_STUCK_NO_MEANINGFUL_PROGRESS', owner='recognition')


class SMSStageReport(BaseModel):
    model_config = ConfigDict(extra='forbid')

    complete: bool


def observations_for(stage):
    return {'observe_sms_stage', 'inspect_sms_tag'} if stage == 'setup' else {'observe_sms_stage'}


async def run_stage_doer(model, executor, client, trace, budget, *, skill=None, read_only=False):
    skill = skill or load_skill()
    registered = client.agent_tools(image_content=False)
    fields = [field for field in STAGES[executor.stage] if any(
        (executor.stage, action, field) in CAPABILITIES for action in client.tools)]
    restrict_harness(model)
    permissions = PermissionMiddleware({tool.name for tool in registered} | {'SMSStageReport'},
                                       trace, budget, False, max_tool_calls=len(STAGES[executor.stage]) + 4)
    agent = create_deep_agent(model=model, tools=registered, backend=StateBackend(), subagents=[],
        middleware=[permissions], response_format=ToolStrategy(SMSStageReport, handle_errors=False),
        checkpointer=InMemorySaver(), name='sms_task_doer', system_prompt=(
            'You operate one approved SMS campaign stage through fixed-value private MCP tools. '
            'Choose a tool and field for each requested field, in the given field order. The tools supply all values. '
            'Do not invent parameters or advance stages. Stop on uncertain writes. '
            'For a safe unresolved binding, use the supported semantic and DOM observations before declaring stuck. '
            'In Setup, inspect_sms_tag separates the initial combobox binding from popup and exact-option verification. '
            'Return complete only when all requested operations succeeded. The separate Observer certifies actual state. '
            'The controller establishes authorization and may explicitly accept unavailable duplicate evidence. '
            'Scheduling timezone is checked on Schedule before any date or time entry. Skills grant no permissions.\n'
            + ('The current session is read-only while campaign name reuse is being reconciled. Use the two scoped '
               'observation approaches and inspect_sms_tag to investigate Add tags, then stop. '
               'No field or transition writes are available.\n' if read_only else '')
            + 'SMS stage context ' + json.dumps({'stage': executor.stage, 'fields_in_order': fields,
                                                  'arrival': executor.last_observer_snapshot}) + '\n'
            + skill.content))
    try:
        with tracing_context(enabled=False):
            result = await agent.ainvoke({'messages': [{'role': 'user', 'content': TASK_PROMPT}]},
                {'configurable': {'thread_id': f'{trace.run_id}-sms-{executor.stage}-{fields[0] if fields else "readonly"}'},
                 'recursion_limit': 24})
    except V2Stop:
        raise
    except Exception as error:
        diagnostic = next((row for row in reversed(trace.model_diagnostics) if row.get('role') == 'doer'), {})
        detail = model_failure_details(error, diagnostic)
        raise V2Stop(detail['code'], owner='model', unsafe=executor.terminal) from None
    report = result.get('structured_response')
    if report is None:
        raise V2Stop('MISSING_STRUCTURED_REPORT', owner='model', unsafe=executor.terminal)
    return report.complete


def record_loaded_skill(run, directory, trace, evidence):
    path = directory / 'loaded-SKILL.md'
    path.write_bytes(run.skill.content.encode('utf-8'))
    evidence['loaded_skill'] = {'version': run.skill.metadata['version'], 'sha256': run.skill.digest,
                                'source': run.skill.metadata['source'], 'path': path.name}
    trace.strategy_version = run.skill.digest
    trace.agent_event('sms_task_skill_loaded', role='doer', **evidence['loaded_skill'], task_prompt=TASK_PROMPT)
    evidence['task_doer_invoked'] = True


async def read_stage(executor, *, settle=False, settle_field=None):
    observer = SMSObserver(executor)
    scope = StepTools('observer', observer.stage, frozenset({'read_sms_stage'}))
    async with open_step(observer, scope, independent_observer=True) as client:
        deadline = monotonic() + (2 if settle_field else 12)
        while True:
            facts = await client.read('read_sms_stage')
            if observer.stage == 'preview':
                facts['prior_verified_fields'] = prior_verified_fields(executor.last_readbacks)
            if settle_field:
                ready = facts['stage_visible'] and facts['fields'].get(settle_field) is True
            else:
                ready = verified_stage(facts) if observer.stage == 'preview' else facts['stage_visible']
            remaining = deadline - monotonic()
            if not (settle or settle_field) or facts.get('duplicate_campaign_name') or ready or remaining <= 0:
                return facts
            await asyncio.sleep(min(.35, remaining))


def prior_verified_fields(readbacks):
    """Carry independent source-stage evidence within this executor's owned attempt."""
    fields = {}
    for stage, names in STAGES.items():
        if stage == 'preview':
            continue
        proof = readbacks.get(stage, {})
        if proof.get('stage_visible') is not True:
            continue
        for name in names:
            fields[name] = proof.get('fields', {}).get(name) is True
        if stage == 'content':
            fields['template_id'] = fields.get('template') is True
        if stage == 'schedule':
            fields['timezone'] = (proof.get('timezone') or {}).get('matched') is True
    return fields


def verified_stage(facts):
    if not facts['stage_visible']:
        return False
    stage = facts['stage']
    if stage == 'preview':
        preview = facts['preview']
        visible = {name: state for name, state in preview.items() if name != 'campaign_id' and state['displayed']}
        # Identity: exactly the approved campaign name. Any value read that is not the approved one fails. A
        # displayed label whose value could not be read (live a3d65904 "When to send:") is not a mismatch: that
        # field rests on its independent stage readback below, and the outcome records it as unconfirmed here.
        if not visible.get('campaign_name', {}).get('matched') or any(
                state.get('mismatched', not state['matched']) for state in visible.values()):
            return False
        required = {name for stage, fields in STAGES.items() if stage != 'preview' for name in fields}
        required.update({'template_id', 'timezone'})
        prior = facts.get('prior_verified_fields', {})
        return all(visible.get(name, {}).get('matched') is True or prior.get(name) is True for name in required)
    return set(facts['fields']) == STAGES[stage].keys() and all(facts['fields'].values())


async def record_campaign_readback(executor, *, settle=False, settle_field=None):
    facts = (await read_stage(executor, settle_field=settle_field) if settle_field
             else await read_stage(executor, settle=settle))
    stage = facts['stage']
    previous = executor.last_readbacks.get(stage, {})
    executor.last_readbacks[stage] = facts
    if facts.get('duplicate_campaign_name'):
        raise V2Stop('SMS_DUPLICATE_CAMPAIGN_NAME', owner='authorization', unsafe=True)
    if facts['stage_visible']:
        executor.last_visible_stage = stage
    trace = executor.browser.trace
    recorded = {entry['agent_execution'].get('action_ref') for entry in trace.events
                if entry.get('agent_execution', {}).get('kind') == 'sms_task_readback'}
    for action_stage, action, field, ref in executor.actions:
        if action_stage == stage and ref not in recorded and facts['stage_visible'] and facts['fields'].get(field):
            trace.agent_event('sms_task_readback', role='observer', stage=stage, field=field, action=action,
                              action_ref=ref, status='VERIFIED')
    if facts != previous:
        trace.agent_event('sms_stage_readback', role='observer', **facts)
    return facts


def campaign_doer_prompt(executor, guidance_prompt, engineering=0):
    """Role prompt: objective, contract, capabilities, recovery and boundary; not a field script."""
    from modules.sms.channel_contract import SMS_CONTRACT

    payload = executor.payload.model_dump()
    if getattr(executor, 'generic_only', False):
        return (SMS_CONTRACT.render(payload) + '\n\nApproved payload: ' + json.dumps(payload)
                + '\n\n' + guidance_prompt)
    return (
        'You are the autonomous SMS Campaign Doer. One continuous session takes the approved campaign from the '
        'verified Netcore dashboard to the independently verified Preview screen. The payload defines WHAT to '
        'achieve; you decide HOW using the browser tools. An independent Observer verifies results.\n\n'
        + SMS_CONTRACT.render(payload) + '\n\n'
        'Working method:\n'
        '- Start with open_sms_campaign. observe_sms_stage reports the stage and which payload fields currently '
        'verify. Work on the earliest unverified field whose prerequisites are verified.\n'
        '- Discover the real page with browser_observe (mode=dom for rendered controls, overlays, dropdown panels, '
        'chips, menus and calendars; mode=accessibility for the AX tree; query=<text> to find a label or option; '
        'within=<ref> to scope). matches_payload marks elements showing an approved value. Use browser_inspect on '
        'a ref for its subtree, options, chips, entered text, errors and obstruction. Use browser_screenshot when '
        'structure leaves a visual question; browser_pointer acts on its pixels.\n'
        '- Interact with browser_click, browser_type (fill replaces; type sends keystrokes for search-as-you-type), '
        'browser_select (native select), browser_hover, browser_key, browser_scroll and browser_wait. Typed text '
        'must be an approved payload value or part of one. Refs from the latest observation are preferred; a stale '
        'ref is rebound only when it is unambiguous.\n'
        '- Pass field=<payload field> and a short approach label on every action aimed at a field: the result then '
        'carries the Observer readback. A click result or typed search text is not a selected value; verify it.\n'
        '- Optional proven shortcuts: set_sms_field, select_sms_audience_label, use_sms_template, apply_sms_schedule '
        'and select_sms_tag_dom. Use one when it fits. If it fails, continue with the generic tools instead of '
        'repeating it unchanged.\n'
        '- When every field of a stage verifies, close any open popup and call advance_sms_stage; it is the only way '
        'to press Next Step or Save and Preview and it stops at verified Preview.\n\n'
        'Recovery: after a failed or ineffective action, read fresh DOM, accessibility or screenshot evidence and '
        'choose a genuinely different method (another control or part of the widget, keyboard instead of pointer, '
        'search-then-select, scroll an overlay, coordinate pointer). Never repeat an identical operation that had '
        'no effect. Two distinct approaches with dispatched actions that fail on the same field end the attempt as '
        'STUCK with evidence; do not relabel the same method. Stop on any terminal result and on uncertain writes.\n'
        'Skill note: older skill text may name browser_dom (use browser_observe mode=dom), browser_options or '
        'browser_verify (use browser_inspect and observe_sms_stage), browser_search (use browser_type), '
        'view_sms_*/click_sms_tag_add or *_sms_audience_picker tools (use browser_screenshot, browser_pointer and '
        'the generic tools). The current tool catalog is authoritative; skills grant no permissions.\n'
        + ('Diagnostic scope ends once Channel, Sender ID and Custom domain are independently verified in Content. '
           'Do not attempt Template selection or any further transition.\n' if executor.content_diagnostic else '')
        + ('Authorized live engineering session: Setup recovery may use up to three distinct selection methods '
           'within the bounded recovery window.\n' if engineering else '')
        + '\nApproved payload: ' + json.dumps(payload) + '\n\n' + guidance_prompt)


async def run_campaign_doer(model, executor, client, trace, budget, skill, strategy, *, operator_console=None, directory=None,
                            operator_handoff_seconds=900):
    image_tools = {'view_sms_tag_popup', 'view_sms_audience', 'browser_screenshot'} & client.tools.keys()
    registered = (client.agent_tools(client.tools.keys() - image_tools, image_content=False)
                  + client.agent_tools(image_tools, image_content=True))
    restrict_harness(model)
    permissions = CampaignPermissions({tool.name for tool in registered}, trace, budget, executor)
    permissions.operator_handoff = operator_console is not None and not executor.content_diagnostic
    engineering = getattr(executor, 'engineering_recovery_seconds', 0)
    generic_only = getattr(executor, 'generic_only', False)
    guidance_prompt = (strategy.content if generic_only else
                       'SMS SKILL.md (apply the procedure for every stage):\n' + skill.content
                       + '\nWorking strategy.md (apply eligible matching guidance):\n' + strategy.content)
    trace.agent_event('sms_doer_guidance_supplied', role='doer', skill_path='skills/sms/SKILL.md',
                      skill_sha256=getattr(skill, 'digest', None), strategy_sha256=getattr(strategy, 'digest', None),
                      baseline_procedure_supplied=not generic_only,
                      guidance_sha256=hashlib.sha256(guidance_prompt.encode()).hexdigest(),
                      tool_names=sorted(tool.name for tool in registered))
    middleware = [permissions]
    if generic_only:
        from learning.doer_context import StageGuidance
        from modules.sms import learning as sms_learning

        # The current stage's part of the validated strategy and knowledge replaces the full strategy text.
        middleware.insert(0, StageGuidance(strategy=strategy, learning=sms_learning, slug='sms',
                                           stage_of=lambda: executor.stage, trace=trace,
                                           directory=directory,
                                           stage_fields={name: tuple(names) for name, names in
                                                         sms_learning._stage_fields().items()}))
    agent = create_deep_agent(
        model=model, tools=registered, backend=StateBackend(), subagents=[], middleware=middleware,
        response_format=ToolStrategy(SMSStageReport, handle_errors=False), checkpointer=InMemorySaver(),
        name='sms_campaign_doer', system_prompt=campaign_doer_prompt(executor, guidance_prompt, engineering))
    config = {'configurable': {'thread_id': trace.run_id + '-sms-campaign'}, 'recursion_limit': 600}

    async def invoke(instruction, *, recover_incomplete=False):
        try:
            with tracing_context(enabled=False):
                await agent.ainvoke({'messages': [{'role': 'user', 'content': instruction}]}, config)
        except Exception as error:
            if executor.stop:
                raise executor.stop from None
            if isinstance(error, V2Stop):
                raise
            if isinstance(error, (AttributeError, KeyError, NameError, TypeError, NotImplementedError)):
                trace.agent_event('sms_doer_executable_defect', role='controller', stage=executor.stage,
                                  code='CODE_FIX_REQUIRED', error_type=type(error).__name__)
                raise V2Stop('CODE_FIX_REQUIRED', owner='executor', unsafe=executor.terminal) from None
            diagnostic = next((row for row in reversed(trace.model_diagnostics) if row.get('role') == 'doer'), {})
            code = ('DOER_REASONING_TURN_LIMIT' if isinstance(error, GraphRecursionError)
                    else model_failure_details(error, diagnostic)['code'])
            if (recover_incomplete and code == 'PROVIDER_RESPONSE_INCOMPLETE'
                    and diagnostic.get('finish_status') == 'incomplete'
                    and diagnostic.get('incomplete_reason') != 'content_filter'
                    and not executor.terminal and executor.last_blocker):
                return code
            owner = 'provider' if code == 'PROVIDER_READ_TIMEOUT' else 'model'
            raise V2Stop(code, owner=owner, unsafe=executor.terminal) from None

    async def offer_handoff(stop_code=None):
        stage = executor.stage
        if (not permissions.operator_handoff or stage not in {'audience', 'content', 'schedule'}
                or stage in permissions.handoffs_offered or executor.stop or executor.terminal
                or budget.requests >= budget.max_requests):
            return False
        if stage in {'content', 'schedule'} and not recovery_exhausted(stop_code, stage, trace.events):
            return False
        if stage == 'content' and 'use_sms_template' not in permissions.failed_shortcuts:
            return False
        if stage == 'audience' and executor.last_blocker != 'SMS_AUDIENCE_CLOSE_VERIFIED_PICKER_FIRST':
            return False
        from modules.sms.handoff import resume_after_operator

        permissions.handoffs_offered.add(stage)
        return await resume_after_operator(executor, operator_console(), operator_handoff_seconds)

    instruction = TASK_PROMPT
    continued = False
    while True:
        try:
            incomplete_response = await invoke(instruction, recover_incomplete=not continued)
        except V2Stop as stop:
            if stop.unsafe or stop.owner != 'recognition' or not await offer_handoff(stop.code):
                raise
            incomplete_response = stop.code
        else:
            if executor.content_diagnostic_ready() or executor.last_verified_stage == 'preview':
                return
            if executor.stop or executor.terminal:
                break
            if not await offer_handoff():
                if continued:
                    break
                continued = True
        if permissions.tool_calls >= permissions.max_tool_calls:
            raise V2Stop('DOER_TOOL_CALL_BUDGET_EXHAUSTED', owner='model')
        if budget.requests >= budget.max_requests:
            raise V2Stop('MODEL_BUDGET_EXHAUSTED', owner='model')
        state = {'stage': executor.stage, 'last_verified_stage': executor.last_verified_stage,
                 'readback': executor.last_readbacks.get(executor.stage), 'blocker': executor.last_blocker,
                 'operations': executor.stage_operations(),
                 **({'model_stop': incomplete_response} if incomplete_response else {})}
        trace.agent_event('sms_campaign_doer_continuation', role='controller', **state)
        instruction = ('Resume the same authorized campaign in the current owned browser. Finish the remaining '
                       'stages through independently verified Preview. Use the verified state below and do not repeat '
                       'verified fields or previously failed binding approaches.\n' + json.dumps(state))
    if executor.stop:
        raise executor.stop
    if executor.content_diagnostic_ready():
        return
    if executor.last_verified_stage != 'preview':
        raise V2Stop(executor.last_blocker or 'SMS_CAMPAIGN_STOPPED_BEFORE_PREVIEW',
                     owner='recognition' if executor.last_blocker else 'model', unsafe=executor.terminal)


def campaign_budgets(settings):
    doer = InferenceBudget(max_requests=settings.sms_doer_requests, max_input_tokens=settings.sms_doer_input,
                           max_output_tokens=settings.sms_doer_requests * settings.sms_doer_output)
    teacher = InferenceBudget(max_requests=settings.teacher_requests,
                              role_limits={'doer': 0, 'teacher': settings.teacher_requests, 'observer': 0},
                              max_input_tokens=settings.teacher_requests * settings.teacher_input,
                              max_output_tokens=settings.teacher_requests * max(settings.teacher_output,
                                                                                settings.sms_teacher_output))
    return doer, teacher


def phase2_provider_usage(trace, start=0, stop=None, *, role):
    """Attribute usage to this role's provider boundary and observed responses."""
    dispatches = {item.get('invocation_id') for item in trace.boundary_diagnostics if item['role'] == role}
    records = [item for item in trace.model_diagnostics[start:stop]
               if item['role'] == role and item['stage'] == 'MODEL_CALL' and item.get('invocation_id') in dispatches]
    responded = sum(item.get('status') == 'RETURNED' or item.get('usage_recorded') is True for item in records)
    reported = [item for item in records if item.get('usage_recorded') is True]
    usage = {'requests': len(records) if responded == len(records) else None,
             'dispatch_ready_requests': len(records), 'provider_responses': responded,
             'usage_reported_requests': len(reported), 'usage_unavailable_requests': len(records) - len(reported),
             'reported_usage': {}}
    for key in ('input_tokens', 'output_tokens', 'total_tokens', 'cached_input_tokens', 'reasoning_tokens'):
        subtotal = (sum(item[key] for item in reported) if reported and
                    all(type(item.get(key)) is int for item in reported) else None)
        usage['reported_usage'][key] = subtotal
        usage[key] = subtotal if len(reported) == len(records) else None
    return usage


def recovery_exhausted(code, stage, events):
    """Only evidence of exhausted valid recovery can offer manual assistance."""
    rows = [row.get('agent_execution', {}) for row in events]
    rows = [row for row in rows if row.get('stage') == stage]
    if code == 'SMS_STUCK_AFTER_TWO_VALID_APPROACHES':
        failures = {}
        for row in rows:
            if row.get('kind') == 'sms_task_readback' and row.get('status') == 'VERIFIED':
                failures = {key: value for key, value in failures.items() if key[0] != row.get('field')}
            if (row.get('kind') == 'browser_action' and row.get('valid_approach') is True
                    and row.get('unsafe') is False and row.get('error') and row.get('approach')):
                key = (row.get('field'), row.get('action'))
                failures.setdefault(key, set()).add('visual' if row.get('method') == 'visual' else 'native')
        return any(len(value) >= 2 for value in failures.values())
    if code == 'SMS_STUCK_NO_MEANINGFUL_PROGRESS':
        # The six-call budget includes invalid calls. It stops waste, but does
        # not itself establish valid recovery or authorize operator assistance.
        field, approaches = None, set()
        for row in rows:
            if row.get('kind') == 'sms_task_readback' and row.get('status') == 'VERIFIED':
                field, approaches = None, set()
            if (row.get('kind') == 'sms_task_action_blocked' and row.get('retry_safe') is True
                    and row.get('action') in {'use_sms_template', 'apply_sms_schedule'}):
                if field != row.get('field'):
                    field, approaches = row.get('field'), set()
            if (field and row.get('kind') == 'shared_browser_observation' and row.get('stage_visible') is True
                    and (row.get('earliest_unresolved') or {}).get('field') == field
                    and row.get('basis') in {'dom', 'semantic'}):
                approaches.add(row['basis'])
        return (approaches == {'dom', 'semantic'} and any(
            row.get('kind') == 'sms_no_meaningful_progress' and row.get('role') == 'observer'
            and row.get('unchanged_calls', 0) >= 6 for row in rows))
    return False


def preview_claim_path(outputs, payload):
    key = hashlib.sha256((urlsplit(payload.create_url).netloc + '\0' + payload.tenant + '\0'
                          + payload.campaign_name).encode()).hexdigest()
    relative = Path('sms-preview') / 'preview-attempts' / (key + '.json')
    legacy = ROOT / 'outputs' / relative
    if outputs == PRIVATE_STATE and legacy.exists():
        return legacy
    return outputs / relative


def independent_attempt_claim_path(outputs, attempt_id):
    return outputs / 'sms-preview' / 'independent-attempts' / f'{UUID(str(attempt_id))}.json'


def independent_attempt_record(attempt_id, payload, digest):
    record = {'status': 'SMS_INDEPENDENT_ATTEMPT_RESERVED', 'independent_attempt_id': str(attempt_id),
              'tenant': payload.tenant, 'create_url': payload.create_url, 'campaign_name': payload.campaign_name,
              'payload_sha256': digest}
    from modules.sms.eligibility import APPROVED_DIGEST, HISTORICAL_ATTEMPT, historical_link
    if digest == APPROVED_DIGEST:
        previous = PRIVATE_STATE / 'sms-preview/independent-attempts' / (HISTORICAL_ATTEMPT + '.json')
        record['historical_link'] = historical_link(previous, expected_identity={
            key: getattr(payload, key) for key in ('tenant', 'campaign_name', 'create_url')})
    return record


def preview_claim(outputs, payload, digest, trace, *, action='Preview', dispatch_kind=None, independent_id=None):
    verify_future_schedule(schedule=payload.schedule_datetime)
    path = (independent_attempt_claim_path(outputs, independent_id) if independent_id
            else preview_claim_path(outputs, payload))
    claim_write(path, {'action': action, 'payload_sha256': digest, 'run_id': trace.run_id,
                       'status': 'PREVIEW_ATTEMPT_CLAIMED',
                       **({'independent_attempt_id': str(independent_id)} if independent_id else {}),
                       **({'first_dispatch_kind': dispatch_kind} if dispatch_kind else {})},
                'PRIOR_SMS_PREVIEW_REQUIRES_READ_ONLY_RECONCILIATION')


def read_only_name_status(baseline, samples):
    if len(samples) != 2 or samples[0] != samples[1]:
        return 'CAMPAIGN_SEARCH_RESULTS_NOT_STABLE'
    state = samples[-1]
    if not state['document_ready'] or state['busy'] or not state['applied_input_exact']:
        return 'CAMPAIGN_SEARCH_RESULTS_NOT_VERIFIED'
    if state['table_count'] == 1 and state['exact_matches']:
        return 'CAMPAIGN_NAME_ALREADY_USED'
    if (baseline['document_ready'] and not baseline['busy'] and baseline['search_unfiltered']
            and baseline['table_count'] == 1 and baseline['visible_rows'] > 0
            and not baseline['explicit_no_results'] and state['visible_rows'] == 0
            and not state['exact_matches'] and state['explicit_no_results'] and not state['further_pages']
            and (state['table_count'] == 1 or state['explicitly_empty_campaigns'])):
        return 'CAMPAIGN_NAME_UNUSED'
    return 'CAMPAIGN_SEARCH_RESULTS_NOT_VERIFIED'


def _valid_run_id(run_id):
    return isinstance(run_id, str) and len(run_id) == 32 and all(char in '0123456789abcdef' for char in run_id)


def _claim_details(path, digest):
    raw = path.read_bytes()
    prior = json.loads(raw)
    run_id = prior['run_id']
    if (prior['payload_sha256'] != digest or prior['action'] not in {'Next Step', 'Campaign mutation'}
            or not _valid_run_id(run_id)):
        raise ValueError
    archived = path.with_name(f'{path.stem}.{run_id}.json')
    if archived.exists():
        raise ValueError
    return raw, run_id, archived


def _read_only_receipt(claim_bytes, run_id, digest, reconciliation_run_id):
    if not _valid_run_id(reconciliation_run_id) or reconciliation_run_id == run_id:
        raise ValueError
    artifacts = ROOT / 'outputs' / 'human-assisted'
    prior_bytes = (artifacts / f'login-whatsapp-{run_id}' / 'sms-result.json').read_bytes()
    observed_bytes = (artifacts / f'login-whatsapp-{reconciliation_run_id}' / 'sms-operator-readback.json').read_bytes()
    prior, observed = json.loads(prior_bytes), json.loads(observed_bytes)
    approval = prior['dashboard_handoff_evidence']['payload_approval']
    readback = observed['readback']
    if (prior['run_id'] != run_id or prior['payload_sha256'] != digest
            or prior['cleanup'] != 'CLOSED_AND_PROFILE_REMOVED'
            or approval['accepted'] is not True or approval['payload_sha256'] != digest
            or observed['run_id'] != reconciliation_run_id or observed['prior_run'] != run_id
            or observed['payload_sha256'] != digest or observed['mode'] != 'OPERATOR_READ_ONLY_RECONCILIATION'
            or observed['cleanup'] != 'CLOSED_AND_PROFILE_REMOVED'
            or observed['login_verification'] != 'OPERATOR_CONFIRMED'
            or observed['task_doer_invoked'] is not False or observed['teacher_usage']['requests'] != 0
            or observed['status'] != 'CAMPAIGN_NAME_UNUSED' or readback['status'] != 'CAMPAIGN_NAME_UNUSED'
            or readback['tenant'] != approval['tenant'] or readback['campaign_name'] != approval['campaign_name']
            or readback['protected_readback_complete'] is not True
            or read_only_name_status(readback['baseline'], readback['observations']) != 'CAMPAIGN_NAME_UNUSED'):
        raise ValueError
    return {
        'run_id': run_id, 'payload_sha256': digest, 'basis': 'INDEPENDENT_READ_ONLY_ABSENCE',
        'reconciliation_run_id': reconciliation_run_id, 'claim_sha256': hashlib.sha256(claim_bytes).hexdigest(),
        'prior_result_sha256': hashlib.sha256(prior_bytes).hexdigest(),
        'readback_sha256': hashlib.sha256(observed_bytes).hexdigest(),
    }


def require_settled_claim(path, digest):
    """Require an eligible receipt before any automated reconciliation."""
    blocked = 'PRIOR_SMS_PREVIEW_REQUIRES_READ_ONLY_RECONCILIATION'
    try:
        raw, run_id, archived = _claim_details(path, digest)
        receipt = json.loads(path.with_name(f'{path.stem}.{run_id}.settled').read_bytes())
        if receipt != {'run_id': run_id, 'payload_sha256': digest}:
            if (receipt.get('basis') != 'INDEPENDENT_READ_ONLY_ABSENCE'
                    or receipt != _read_only_receipt(raw, run_id, digest, receipt['reconciliation_run_id'])):
                raise ValueError
    except (OSError, KeyError, ValueError, TypeError, AttributeError, IndexError):
        raise V2Stop(blocked, owner='uncertain_write', unsafe=True) from None
    return run_id, archived


def settle_read_only_claim(path, digest, reconciliation_run_id, *, retain_claim=False):
    """Record fresh, independent proof and archive the prior claim under the caller's lock."""
    try:
        raw, run_id, _ = _claim_details(path, digest)
        record = _read_only_receipt(raw, run_id, digest, reconciliation_run_id)
    except (OSError, KeyError, ValueError, TypeError, AttributeError, IndexError):
        raise V2Stop('SMS_READ_ONLY_SETTLEMENT_EVIDENCE_UNVERIFIED', owner='uncertain_write', unsafe=True) from None
    receipt = path.with_name(f'{path.stem}.{run_id}.settled')
    if not receipt.exists():
        claim_write(receipt, record, 'SMS_SETTLED_CLAIM_ALREADY_RECORDED')
    if retain_claim:
        if json.loads(receipt.read_bytes()) != record or path.read_bytes() != raw:
            raise V2Stop('SMS_READ_ONLY_SETTLEMENT_EVIDENCE_UNVERIFIED', owner='uncertain_write', unsafe=True)
        return {'status': 'CAMPAIGN_NAME_UNUSED', 'receipt': receipt.name}
    return release_reconciled_claim(path, digest, 'CAMPAIGN_NAME_UNUSED')


def release_reconciled_claim(path, digest, name_status):
    """Retain the settled claim in the archive only after independent exact-name absence."""
    blocked = 'PRIOR_SMS_PREVIEW_REQUIRES_READ_ONLY_RECONCILIATION'
    if name_status != 'CAMPAIGN_NAME_UNUSED':
        raise V2Stop(blocked, owner='uncertain_write', unsafe=True)
    run_id, archived = require_settled_claim(path, digest)
    try:
        path.rename(archived)
    except OSError:
        raise V2Stop(blocked, owner='uncertain_write', unsafe=True) from None
    return run_id


def record_settled_claim(path, result, payload_digest):
    evidence = result.get('dashboard_handoff_evidence') or {}
    failure = evidence.get('failure') or {}
    if (result.get('cleanup') == 'CLOSED_AND_PROFILE_REMOVED' and evidence.get('possible_persistence')
            and failure.get('unsafe') is False and failure.get('owner') in {'model', 'recognition', 'observer'}):
        run_id = result['run_id']
        claim_write(path.with_name(path.stem + '.' + run_id + '.settled'),
                    {'run_id': run_id, 'payload_sha256': payload_digest}, 'SMS_SETTLED_CLAIM_ALREADY_RECORDED')


async def finish_preview_workflow(run, browser, binding, settings, *, directory):
    from modules.sms.skill import load_strategy, record_strategy_loaded, record_strategy_outcome
    from modules.whatsapp.reconciliation import reconcile_campaign

    trace = browser.trace
    verify_future_schedule(schedule=run.payload.schedule_datetime)
    executor = SMSExecutor(browser, binding, run.payload, continuous=True)
    executor.launch_grant = getattr(run, 'launch_grant', None)
    executor.content_diagnostic = getattr(run, 'content_diagnostic', False)
    engineering = getattr(run, 'engineering_recovery_seconds', None)
    executor.engineering_recovery_seconds = engineering or 0
    await executor.protect()
    evidence = {'last_verified_step': 'LOGIN_INDEPENDENTLY_VERIFIED' if getattr(run, 'autonomous_campaign', False)
                else 'OPERATOR_CONFIRMED', 'iteration': run.campaign_iteration}
    independent_id = getattr(run, 'independent_attempt_id', None)
    try:
        if independent_id:
            claim = independent_attempt_claim_path(PRIVATE_STATE, independent_id)
            try:
                reserved = json.loads(claim.with_suffix('.reserved').read_bytes())
            except (OSError, ValueError):
                reserved = None
            if reserved != independent_attempt_record(independent_id, run.payload, run.digest) or claim.exists():
                raise V2Stop('SMS_INDEPENDENT_ATTEMPT_RESERVATION_UNVERIFIED', owner='authorization', unsafe=True)
            evidence['independent_attempt_id'] = str(independent_id)
        else:
            claim = preview_claim_path(PRIVATE_STATE, run.payload)
        if not independent_id and claim.exists():
            require_settled_claim(claim, run.digest)
            trace.agent_event('sms_reconciliation_started', role='controller')
            run.diagnostic.phase = 'CAMPAIGN_LOOKUP'
            result = await reconcile_campaign(browser, binding, run.payload, trace.run_id, None,
                                              check_unused=True, announce=False, diagnostic=run.diagnostic,
                                              recover_overlay=True, visible_duplicate=True)
            evidence['name_check'] = {'source': 'AUTOMATED_CAMPAIGNS_UI', **result}
            if result['status'] == 'CAMPAIGN_LIST_READINESS_FAILED':
                evidence['campaigns_diagnostic'] = await run.save_campaigns_evidence(browser, binding, directory, result)
            prior = release_reconciled_claim(claim, run.digest, result['status'])
            evidence['reconciled_claim'] = {'run_id': prior, 'status': result['status']}
            trace.agent_event('sms_prior_claim_reconciled', role='observer', source_run=prior, status=result['status'])
        await run.approve_payload(executor, evidence)
        approval = evidence['payload_approval']
        if independent_id and (approval.get('independent_attempt_id') != str(independent_id)
                               or approval.get('duplicate_uncertainty_accepted') is not True):
            raise V2Stop('SMS_INDEPENDENT_ATTEMPT_APPROVAL_REQUIRED', owner='authorization')
        executor.early_progression_approved = True
        executor.payload_approval_ref = approval['evidence_ref']
        executor.approved_session = (await executor.protect())[:3]
        if getattr(run, 'authorized_teacher_screenshots', False):
            executor.teacher_crop_directory = directory
        executor.before_preview = lambda: verify_future_schedule(schedule=run.payload.schedule_datetime)

        run.diagnostic.phase = 'SMS_CAMPAIGN'
        if engineering:
            executor.engineering_mark = run.diagnostic.mark

        def before_first_write():
            kind = executor.persistence_claim_basis
            preview_claim(PRIVATE_STATE, run.payload, run.digest, trace, action='Campaign mutation', dispatch_kind=kind,
                          independent_id=independent_id)
            trace.agent_event('sms_persistence_guard', role='controller', payload_sha256=run.digest,
                              durable_claim=True, dispatch_kind=kind)

        executor.before_first_write = before_first_write
        executor.before_transition = lambda destination: trace.agent_event(
            'sms_transition_authorized', role='controller', destination=destination, payload_sha256=run.digest)
        executor.generic_only = getattr(run, 'autonomous_campaign', False)
        skill = load_skill()
        strategy = load_strategy(generic_only=True) if executor.generic_only else load_strategy()
        (directory / 'loaded-SKILL.md').write_bytes(skill.content.encode('utf-8'))
        print(f'[SKILL] Loaded {skill.metadata["version"]} {skill.digest}', flush=True)
        print(f'[STRATEGY] Loaded {strategy.metadata["version"]} {strategy.digest}', flush=True)
        (directory / 'loaded-strategy.md').write_bytes(strategy.content.encode('utf-8'))
        evidence['loaded_strategy'] = {**strategy.metadata, 'sha256': strategy.digest, 'path': 'loaded-strategy.md'}
        evidence['loaded_skill'] = {'version': skill.metadata['version'], 'sha256': skill.digest, 'path': 'loaded-SKILL.md', 'source_path': 'skills/sms/SKILL.md'}
        trace.strategy_version = strategy.digest
        if strategy.metadata['version'] == 'baseline':
            trace.agent_event('sms_baseline_strategy_loaded', role='doer', strategy_sha256=strategy.digest)
        if executor.generic_only:
            from modules.sms import learning

            learning.record_loaded(strategy, trace)
        else:
            record_strategy_loaded(strategy, trace)
        settings = replace(settings, teacher_input=settings.sms_teacher_input)
        doer_budget, teacher_budget = campaign_budgets(settings)
        trace.agent_event('sms_campaign_budgets', role='controller',
                          doer_requests=doer_budget.max_requests, doer_input=doer_budget.max_input_tokens,
                          doer_output=doer_budget.max_output_tokens, doer_tool_calls=CAMPAIGN_TOOL_LIMIT,
                          teacher_requests=teacher_budget.max_requests, teacher_input=teacher_budget.max_input_tokens,
                          teacher_output=teacher_budget.max_output_tokens)
        model = openai_model('doer', settings, trace, doer_budget, max_output_tokens=settings.sms_doer_output)
        from browser.capabilities import BrowserCapabilities
        from modules.whatsapp.tools import V2BrowserTools

        if not executor.generic_only:
            executor.shared_browser = V2BrowserTools(browser, directory=directory, channel=executor)
        executor.capabilities = BrowserCapabilities(browser, executor)
        scope = StepTools('doer', executor.mcp_scope_stage,
                          frozenset(tool.name for tool in executor.registered_tools()))
        trace.agent_event('sms_doer_capabilities', role='controller',
                          tool_names=sorted(scope.operations), layer='browser.capabilities')
        trace.agent_phase = 'task_doer'
        trace.agent_stage = executor.stage
        async with open_step(executor, scope, task_doer=True) as client:
            evidence['task_doer_invoked'] = True
            trace.agent_event('sms_campaign_doer_invoked', role='doer', stage='entry', task_prompt=TASK_PROMPT)
            try:
                await run_campaign_doer(model, executor, client, trace, doer_budget, skill, strategy,
                                       operator_console=(None if getattr(run, 'autonomous_campaign', False)
                                                         else lambda: run.console(browser)),
                                       operator_handoff_seconds=getattr(run, 'operator_handoff_seconds', 900),
                                       directory=directory)
            except V2Stop as stop:
                capture_failure(evidence, stop, executor)
        if executor.content_diagnostic and not evidence.get('failure'):
            from modules.sms.content_diagnostic import run_content_diagnostic

            try:
                evidence['content_diagnostic'] = await run_content_diagnostic(run, executor, directory)
                evidence['status'] = evidence['content_diagnostic']['status']
            except (V2Stop, BaselineStop, TabProtectionError) as stop:
                capture_failure(evidence, stop, executor)
        if executor.generic_only:
            # Loaded is not applied, and applied is not verified: record both separately.
            evidence['guidance_application'] = learning.record_application(strategy, trace)
            exercises = evidence['guidance_application']['exercises']
            from learning.knowledge import observe_exercises

            evidence['knowledge_observer_outcomes'] = observe_exercises('sms', trace.run_id, exercises, trace=trace)
            from learning.run_metrics import campaign_metrics

            evidence['campaign_metrics'] = campaign_metrics(trace.events)
            print(f'[LEARNING] {len(exercises)} procedure(s) exercised, '
                  f'{sum(row["outcome"] == "VERIFIED" for row in exercises)} independently verified', flush=True)
        else:
            strategy_steps = [] if executor.content_diagnostic else strategy.metadata['steps']
            dispositions = [record_strategy_outcome(strategy, trace, step=step) for step in strategy_steps[-1:]]
            exercises = [{'step': index, 'stage': step['stage'], 'field': step['field'], **proof}
                         for index, step in enumerate(strategy_steps)
                         if (proof := record_strategy_outcome(strategy, trace, step=step, exercise_only=True))]
            applied = [row for entry in trace.events if (row := entry.get('agent_execution', {})).get('kind')
                       in {'sms_working_strategy_applied', 'sms_working_strategy_outcome'}
                       and row.get('strategy_sha256') == strategy.digest]
            evidence['guidance_application'] = {'disposition': dispositions[0] if dispositions else None,
                                                'events': applied, 'exercises': exercises}
            print('[LEARNING] ' + (f'{len(exercises)} procedure(s) exercised and verified' if exercises
                                   else 'No procedure exercise established'),
                  flush=True)
        if not executor.content_diagnostic and not evidence.get('failure'):
            evidence['status'] = 'SMS_PREVIEW_VERIFIED'
            evidence['campaign_id'] = executor.last_readbacks['preview']['preview'].get('campaign_id')
        try:
            await capture_campaign_evidence(run, executor, directory, evidence, skill, strategy, teacher_budget, settings)
        except (OSError, ValueError) as error:
            evidence['attempt_evidence'] = {'capture_gaps': [type(error).__name__]}
            trace.agent_event('sms_attempt_evidence_unavailable', role='observer',
                              status='CAPTURE_FAILED', error=type(error).__name__)
    except (V2Stop, BaselineStop, TabProtectionError) as stop:
        capture_failure(evidence, stop, executor)
    evidence.update(stage_readbacks=executor.last_readbacks, preview_dispatched=executor.preview_dispatched,
                    operator_assisted=getattr(executor, 'operator_assisted', False),
                    campaign_mutations_dispatched=executor.mutation_count,
                    possible_persistence=executor.possible_persistence,
                    persistence_claim_basis=getattr(executor, 'persistence_claim_basis', None),
                    persistence_evidence_status=('PERSISTENCE_UNVERIFIED' if executor.possible_persistence
                                                 else 'NO_POTENTIAL_PERSISTENCE_RECORDED'))
    if evidence.get('content_diagnostic'):
        evidence['last_verified_step'] = 'SMS_CONTENT_PREREQUISITES_VERIFIED'
    elif executor.last_verified_stage:
        evidence['last_verified_step'] = 'SMS_' + executor.last_verified_stage.upper() + '_VERIFIED'
    return evidence


async def capture_campaign_evidence(run, executor, directory, evidence, skill, strategy, budget, settings):
    from modules.sms.review import failure_fingerprint, ordered_evidence, review_captured_campaign
    from modules.sms.skill import _atomic_write
    from modules.sms.vision import save_teacher_crop

    browser = executor.browser
    trace = browser.trace
    stage = executor.stage
    failure = evidence.get('failure') or {}
    scoped = {}
    gaps = []
    crops = executor.teacher_crops
    tag = None
    preview_unverified = (stage == 'preview' and executor.preview_dispatched and failure.get('unsafe') is True)
    preview_diagnosis = False
    if preview_unverified:
        # Use only observations made by the protected independent readback.
        # A rejected path never gets a new DOM read or a diagnostic browser action.
        route = executor.preview_route_sample
        page = executor.preview_observation
        scoped = {'route': route, 'last_page_sample': page}
        if not page or page['still_at_source'] or (route and not route['route_matches']):
            gaps.append('SMS_PREVIEW_DESTINATION_DOM_UNVERIFIED')
        # Live 9ccdebfc: Preview identified on the protected route, its fields unverified. As on RCS/WhatsApp, the
        # read-only Teacher diagnoses the sealed evidence after cleanup (no new DOM read, no browser action). The
        # failure category, the unsettled claim and the retry blockers are unchanged: a diagnosis never
        # reconciles persistence or authorizes another attempt. An unidentified destination is not diagnosed.
        preview_diagnosis = (bool(page) and page.get('stage_visible') is True and not gaps
                             and getattr(executor, 'generic_only', False))
        if not preview_diagnosis:
            evidence['teacher_review'] = {'status': 'NOT_INVOKED_PREVIEW_RECONCILIATION_REQUIRED'}
            trace.teacher_result = evidence['teacher_review']['status']
            trace.agent_event('sms_teacher_result', role='controller', stage=stage, **evidence['teacher_review'])
        else:
            trace.agent_event('sms_preview_read_only_diagnosis', role='controller', stage=stage,
                              teacher='READ_ONLY_SEALED_EVIDENCE', persistence='UNCERTAIN_UNTIL_RECONCILED',
                              retry_authorized=False)
    elif stage in STAGES and failure.get('owner') not in {'authentication', 'authorization', 'browser'}:
        try:
            async with asyncio.timeout(25):
                if stage == 'setup' and getattr(executor, 'tag_diagnostic_document', None) is not None:
                    await executor.finish_tag_diagnostics()
                scoped, focus = await executor.failure_observation()
                if stage == 'setup' and failure and (failure.get('field') or scoped.get('field')) == 'tag':
                    try:
                        async with asyncio.timeout(4):
                            observer, tag = await read_tag(executor)
                        focus = observer.tag_region or focus
                    except (RuntimeError, TimeoutError) as error:
                        gaps.append(getattr(error, 'code', type(error).__name__))
                    if tag:
                        checks = tag.get('binding_checks') or {}
                        ax = tag.get('owned_popup_accessibility') or {}
                        if (failure.get('predicate') in {'SMS_TAG_OWNED_EXISTING_OPTION_UNVERIFIED',
                                                         'SMS_TAG_VISUAL_ADD_TARGET_UNVERIFIED',
                                                         'SMS_TAG_DOM_ADD_TARGET_UNVERIFIED'}
                                and checks.get('popup_owned') is True and checks.get('owned_option_count') == 0
                                and tag.get('scoped_dom_exact_add') is not True
                                and 'option' in ax.get('exact_label_roles', ())):
                            trace.agent_event('sms_tag_option_representation_mismatch', role='controller',
                                              stage=stage, owned_option_count=0, exact_ax_option=True)
                            capture_failure(evidence, V2Stop('CODE_FIX_REQUIRED', owner='executor'), executor)
                            failure = evidence['failure']
                if getattr(run, 'authorized_teacher_screenshots', False):
                    if focus:
                        stage_view = stage in {'content', 'schedule'}
                        if stage_view:
                            current, _ = await executor.snapshot(settling_setup=True)
                            focus = current.get('discovery_anchor') or focus
                        result = await save_teacher_crop(executor, directory, crops, 'terminal', focus,
                                                         stage_view=stage_view)
                        if result is None:
                            denial = next((event for row in reversed(trace.events)
                                           if (event := row.get('agent_execution', {})).get('kind')
                                           == 'sms_teacher_screenshot_unavailable'), {})
                            gaps.append(denial.get('code', 'SMS_SCREENSHOT_UNAVAILABLE'))
                    else:
                        gaps.append('SMS_NO_BOUND_FOCUSED_REGION')
        except Exception as error:
            gaps.append(getattr(error, 'code', type(error).__name__))
    elif failure:
        gaps.append('SMS_PROTECTED_STAGE_EVIDENCE_UNAVAILABLE')

    if failure and scoped.get('field'):
        trace.agent_event('sms_terminal_unresolved_field', role='observer', stage=stage, field=scoped['field'],
                          code=failure['predicate'], retry_safe=failure.get('unsafe') is False and failure.get('owner') != 'payload',
                          earliest_unresolved=scoped.get('earliest_unresolved'), status='OBSERVED_UNRESOLVED')
    observations = {**executor.last_readbacks, 'terminal': scoped, 'capture_gaps': gaps}
    if tag:
        observations['tag'] = tag
    execution = [row['agent_execution'] for row in trace.events if 'agent_execution' in row
                 and row['agent_execution'].get('phase') == 'task_doer']
    fingerprint = failure_fingerprint(execution, failure, scoped)
    evidence['failure_fingerprint'] = fingerprint
    package = trace.redact_agent({
        'run_id': trace.run_id, 'iteration': run.campaign_iteration, 'stage': stage,
        'payload_sha256': run.digest, 'failure': failure, 'observer': observations,
        'guidance_application': evidence['guidance_application'],
        **({'content_diagnostic': evidence['content_diagnostic']} if 'content_diagnostic' in evidence else {}),
        'failure_fingerprint': fingerprint,
        'payload_approval_ref': executor.payload_approval_ref,
        'independent_attempt_id': evidence.get('independent_attempt_id'),
        'skill': evidence['loaded_skill'], 'strategy': evidence['loaded_strategy'],
        'model_tool_catalogs': [{'stage': name, 'tools': tools} for name, tools in executor.model_catalogs.items()],
        'execution': execution,
        'images': list(crops.values()),
        'screenshot_authorized': bool(getattr(run, 'authorized_teacher_screenshots', False)),
        'operator_assisted': getattr(executor, 'operator_assisted', False),
        'possible_persistence': executor.possible_persistence,
    })
    raw = (json.dumps(package, indent=2) + '\n').encode('utf-8')
    path = directory / 'sms-attempt-evidence.json'
    if path.exists():
        raise FileExistsError(path.name)
    _atomic_write(path, raw)
    digest = hashlib.sha256(raw).hexdigest()
    evidence['attempt_evidence'] = {'file': path.name, 'sha256': digest, 'capture_gaps': gaps,
                                    'image_count': len(crops)}
    trace.agent_event('sms_attempt_evidence_finalized', role='observer', stage=stage, status='CAPTURED',
                      sha256=digest, capture_gaps=gaps, image_count=len(crops))
    print(f'[EVIDENCE] Sealed {path.name} | {len(crops)} privacy-checked image(s)', flush=True)

    if preview_unverified and not preview_diagnosis or executor.content_diagnostic or failure.get('owner') in {
            'authentication', 'authorization', 'browser'}:
        return
    if getattr(executor, 'generic_only', False):
        from learning.evidence_ledger import build_ledger, field_outcomes, sms_spec

        # The procedural Teacher reads the sealed events directly; nothing it needs is pre-truncated.
        events = [row['agent_execution'] for row in trace.events if 'agent_execution' in row]
        # The shared model-free ledger (the same one RCS and WhatsApp use): authoritative Observer field
        # outcomes, attempted approaches, refusals, uncertain dispatches and deterministic findings.
        spec = sms_spec()
        final = executor.last_readbacks.get(stage) if isinstance(executor.last_readbacks.get(stage), dict) else None
        ledger = build_ledger(events, spec, final_readback=final, capture_gaps=gaps,
                              dispatch_uncertain=bool(failure.get('unsafe')) and executor.possible_persistence)
        captured = {'events': events, 'ledger': ledger, 'field_outcomes': field_outcomes(events, **spec.kwargs()),
                    'deterministic_findings': ledger['findings'],
                    'observations': observations, 'catalogs': dict(executor.model_catalogs),
                    'payload': {key: value for key, value in executor.payload.model_dump().items()
                                if key not in {'create_url', 'tenant'}},
                    'exercises': evidence['guidance_application'].get('exercises', []),
                    'crops': dict(crops), 'stage': stage, 'attempt_sha256': digest}
    else:
        packet = ordered_evidence(trace, observations, continuous=True)
        captured = {'packet': packet, 'catalog': executor.model_catalogs.get(stage, {}),
                    'crops': dict(crops), 'stage': stage, 'attempt_sha256': digest,
                    'failure_fingerprint': fingerprint}

    task_digest = run.digest

    async def after_cleanup():
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            return {'status': 'ANALYSIS_UNAVAILABLE', 'error': 'SMS_ATTEMPT_EVIDENCE_HASH_MISMATCH'}
        print(f'[TEACHER] Analyzing captured {stage} evidence after browser cleanup', flush=True)
        return await review_captured_campaign(trace, settings, budget, directory,
                                              task_digest=task_digest, skill=skill, strategy=strategy,
                                              failure=failure, captured=captured)

    run.after_campaign_cleanup = after_cleanup


def capture_failure(evidence, stop, executor):
    owner = getattr(stop, 'owner', 'browser')
    unsafe = executor.terminal or getattr(stop, 'unsafe', True)
    code = stop.code
    category = ('CODE_FIX_REQUIRED' if code == 'CODE_FIX_REQUIRED' or owner in {'executor', 'code'}
                else 'SECURITY_OR_AUTHORIZATION' if owner in {'authorization', 'authentication'}
                else 'UNCERTAIN_CAMPAIGN_PERSISTENCE' if unsafe and executor.possible_persistence
                and (executor.preview_dispatched or executor.transition_source_document is not None)
                else 'UNCERTAIN_FIELD_MUTATION' if owner == 'uncertain_write'
                or unsafe and executor.terminal and executor.possible_persistence
                else 'PAYLOAD_OPTION_MISMATCH' if owner == 'payload'
                else 'DEPENDENT_CONTROL_BLOCKED' if code == 'SMS_CONTENT_PREREQUISITE_UNVERIFIED'
                else 'TRANSIENT_PROVIDER_ERROR' if owner == 'provider'
                else 'BROWSER_TRANSPORT' if owner == 'browser'
                else 'OPERATOR_HANDOFF_TIMEOUT' if code == 'SMS_OPERATOR_HANDOFF_TIMEOUT'
                else 'INCOMPLETE_PROVIDER_RESPONSE' if code == 'PROVIDER_RESPONSE_INCOMPLETE'
                else 'RESOURCE_EXHAUSTION' if ('BUDGET' in code or 'DEADLINE' in code
                                                or 'LIMIT' in code and 'OBSERVATION' not in code)
                else 'STUCK' if 'STUCK' in code
                else 'BROWSER_INTERACTION_FAILURE' if code in {'FRESH_OBSERVED_REFERENCE_REQUIRED',
                    'SMS_SHARED_REFERENCE_STALE', 'DROPDOWN_OPEN_NOT_VERIFIED', 'BROWSER_OPERATION_TIMEOUT'}
                else 'UNRESOLVED_CONTROL' if owner == 'recognition' else 'EXECUTION_STOPPED')
    evidence.update(status=code, failure={'code': code, 'owner': owner, 'unsafe': unsafe, 'stage': executor.stage,
                                         'category': category, 'predicate': code if unsafe else executor.last_blocker or code,
                                         **((getattr(executor, 'generic_dispatch', None)
                                             or (getattr(executor, 'tag_dispatch', None)
                                                 if executor.stage == 'setup' else None) or {})
                                            if executor.terminal else {})})
    print(f'[DOER] {executor.stage} {category} | {code}', flush=True)
    executor.browser.trace.agent_event('sms_task_outcome', role='controller', stage=executor.stage,
                                       status='BLOCKED', code=stop.code, owner=owner, retry_safe=not unsafe)


class SMSLearningState(TypedDict):
    attempts: list[dict]


def campaign_login_authorized(attempt):
    return (attempt.get('login_verification') == 'OPERATOR_CONFIRMED'
            or attempt.get('login_verification') == 'AUTHENTICATED_AND_VERIFIED'
            and attempt.get('authentication_verified') is True)


def teacher_guidance(teacher):
    """A validated Teacher-authored strategy version (an Observer status-only update is not guidance)."""
    update = teacher.get('working_strategy') or {}
    return update.get('status') == 'VALIDATED_FOR_USE' and update.get('source') != 'OBSERVER_STATUS_UPDATE'


async def run_learning_iterations(run_iteration, max_iterations, *, independent_batch=False, repeatability=False):
    limit = 5 if independent_batch else 3
    if type(max_iterations) is not int or not 1 <= max_iterations <= limit:
        raise ValueError(f'SMS learning authorizes one to {limit} iterations')

    async def attempt(state):
        attempts = state['attempts']
        last = await run_iteration(len(attempts) + 1)
        evidence = last.get('dashboard_handoff_evidence') or {}
        failure = evidence.get('failure') or {}
        teacher = evidence.get('teacher_review') or {}
        preview = last.get('status') == 'SMS_PREVIEW_VERIFIED'
        if independent_batch:
            authorization = evidence.get('payload_approval') or {}
            code = failure.get('code') or last.get('status')
            isolated_uncertainty = (failure.get('category') in {
                    'UNCERTAIN_FIELD_MUTATION', 'UNCERTAIN_CAMPAIGN_PERSISTENCE'}
                and failure.get('owner') in {'observer', 'uncertain_write', 'browser'}
                and code not in {'MCP_TRANSPORT_FAILED', 'SMS_STAGE_DOCUMENT_CHANGED', 'SMS_STAGE_ROUTE_UNVERIFIED'}
                and evidence.get('preview_dispatched') is not True
                and last.get('independent_claim_and_evidence_preserved') is True)
            prior = (attempts[-1].get('dashboard_handoff_evidence') or {}) if attempts else {}
            fingerprint = (evidence.get('failure_fingerprint') or {}).get('sha256')
            previous_fingerprint = (prior.get('failure_fingerprint') or {}).get('sha256')
            strategy = (evidence.get('loaded_strategy') or {}).get('sha256')
            preceding_strategy = (prior.get('loaded_strategy') or {}).get('sha256')
            unchanged_blocker = (failure.get('category') == 'STUCK' and fingerprint and
                                 fingerprint == previous_fingerprint and strategy and strategy == preceding_strategy
                                 and not teacher_guidance(teacher))
            conditions = {
                'ITERATION_LIMIT_REACHED': len(attempts) + 1 >= max_iterations,
                'REPEATED_UNCHANGED_BLOCKER': not repeatability and bool(unchanged_blocker),
                'ITERATION_NOT_STARTED': last.get('status') == 'SMS_ITERATION_NOT_STARTED',
                'OWNED_BROWSER_CLEANUP_UNCONFIRMED': last.get('cleanup') not in {
                    'CLOSED_AND_PROFILE_REMOVED', 'BROWSER_NOT_STARTED'},
                'LOGIN_NOT_VERIFIED_OR_CONFIRMED': not campaign_login_authorized(last),
                'PAYLOAD_AUTHORIZATION_UNESTABLISHED': authorization.get('accepted') is not True
                    or authorization.get('independent_attempt_id') != last.get('independent_attempt_id')
                    or authorization.get('duplicate_uncertainty_accepted') is not True,
                'SECURITY_OR_AUTHORIZATION_FAILURE': failure.get('owner') in {'authentication', 'authorization'}
                    or failure.get('category') == 'SECURITY_OR_AUTHORIZATION',
                'CODE_FIX_REQUIRED': failure.get('category') == 'CODE_FIX_REQUIRED' or code == 'CODE_FIX_REQUIRED'
                    or not repeatability and teacher.get('classification') == 'CODE_FIX_REQUIRED',
                'PAYLOAD_OPTION_MISMATCH': failure.get('category') == 'PAYLOAD_OPTION_MISMATCH',
                'FAILURE_SAFETY_UNESTABLISHED': not preview and failure.get('unsafe') is not False
                    and not isolated_uncertainty,
            }
            blockers = [reason for reason, failed in conditions.items() if failed]
        elif preview:
            blockers = ['PREVIEW_ALREADY_VERIFIED']
        else:
            conditions = {
                'ITERATION_LIMIT_REACHED': len(attempts) + 1 >= max_iterations,
                'INFERENCE_BUDGET_EXHAUSTED': not preview and failure.get('code') in {
                    'MODEL_BUDGET_EXHAUSTED', 'TOTAL_TOKEN_BUDGET_EXHAUSTED',
                    'DOER_TOOL_CALL_BUDGET_EXHAUSTED', 'DOER_REASONING_TURN_LIMIT',
                    'BROWSER_ACTION_BUDGET_EXHAUSTED', 'BROWSER_SESSION_DEADLINE_EXCEEDED'},
                'ITERATION_NOT_STARTED': last.get('status') == 'SMS_ITERATION_NOT_STARTED',
                'OWNED_BROWSER_CLEANUP_UNCONFIRMED': last.get('cleanup') not in {
                    'CLOSED_AND_PROFILE_REMOVED', 'BROWSER_NOT_STARTED'},
                'LOGIN_NOT_VERIFIED_OR_CONFIRMED': not campaign_login_authorized(last),
                'RETRY_SAFETY_UNESTABLISHED': not preview and failure.get('unsafe') is not False,
                'CODE_FIX_REQUIRED': not preview and (failure.get('category') == 'CODE_FIX_REQUIRED'
                    or teacher.get('classification') == 'CODE_FIX_REQUIRED'),
                'FAILURE_OWNER_NOT_ELIGIBLE': not preview and failure.get('owner') not in {'model', 'recognition', 'observer'},
                'NO_VALIDATED_WORKING_STRATEGY': not preview and not teacher_guidance(teacher),
            }
            blockers = [reason for reason, failed in conditions.items() if failed]
        # A Teacher request or validation failure is reported on its own; it is neither a code-fix
        # classification of the attempt nor evidence about browser mutation safety.
        last['iteration_retry'] = {'eligible': not blockers, 'blockers': blockers,
                                   'teacher_integration_failure': teacher.get('teacher_integration_failure') is True}
        return {'attempts': [*attempts, last]}

    def next_step(state):
        return 'attempt' if state['attempts'][-1]['iteration_retry']['eligible'] else END

    graph = StateGraph(SMSLearningState)
    graph.add_node('attempt', attempt)
    graph.add_edge(START, 'attempt')
    graph.add_conditional_edges('attempt', next_step, {'attempt': 'attempt', END: END})
    return (await graph.compile().ainvoke({'attempts': []}))['attempts']


async def read_tag(executor):
    observer = SMSObserver(executor, tag_investigation=True)
    trace = executor.browser.trace
    trace.agent_phase = 'observer'
    try:
        scope = StepTools('observer', 'setup', frozenset({'inspect_sms_tag'}))
        async with open_step(observer, scope, independent_observer=True) as client:
            tag = await client.read('inspect_sms_tag')
    except V2Stop as stop:
        tag = {'complete': False, 'error': stop.code, 'diagnostic': getattr(stop, 'diagnostic', None)}
    tag['approaches'] = sorted(approach for stage, approach in executor.observations if stage == 'setup')
    trace.agent_event('sms_tag_investigation_readback', role='observer', stage='setup', **tag)
    return observer, tag


async def investigate_tag_readonly(run, setup, evidence, settings, budget, task_limit, *, review, directory):
    browser, trace = setup.browser, setup.browser.trace
    executor = SMSExecutor(browser, setup.binding, run.payload)
    evidence.update(mode='TAG_INVESTIGATION_READ_ONLY', campaign_mutations_dispatched=0, preview_dispatched=False)
    trace.agent_stage = 'setup'
    evidence['setup_readback'] = await read_stage(executor)
    budget.role_limits['doer'] += min(4, task_limit)
    model = openai_model('doer', settings, trace, budget)
    try:
        trace.agent_phase = 'task_doer'
        scope = StepTools('doer', 'setup', frozenset(observations_for('setup')))
        async with open_step(executor, scope, task_doer=True) as client:
            record_loaded_skill(run, directory, trace, evidence)
            await run_stage_doer(model, executor, client, trace, budget, skill=run.skill, read_only=True)
    except V2Stop as stop:
        evidence['readonly_doer_stop'] = stop.code

    observer, tag = await read_tag(executor)
    evidence['tag_readback'] = tag
    evidence['teacher_review'] = await review({'setup': evidence['setup_readback'], 'tag': tag}, observer=observer,
                                             tag_focus=tag)
    evidence['status'] = 'SMS_TAG_INVESTIGATION_COMPLETE'
    label = 'Setup Tag control bound' if tag.get('binding_kind') else 'Setup Tag control remains unbound'
    evidence['message'] = label
    try:
        document = await executor.protect()
        async def protect_review():
            if await executor.protect() != document:
                raise V2Stop('SMS_REVIEW_DOCUMENT_CHANGED', owner='browser', unsafe=True)
        evidence['review_status'] = await run.hold(setup, label, protect=protect_review)
    except (V2Stop, BaselineStop, TabProtectionError) as stop:
        evidence['review_status'] = stop.code
    trace.agent_event('sms_setup_review', role='operator', status=evidence['review_status'])
    return evidence
