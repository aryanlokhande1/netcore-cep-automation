"""Private stdio adapter for controller-owned Netcore browser handlers."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from browser.protected_tabs import TabProtectionError
from modules.whatsapp.browser_baseline import BaselineStop
from modules.whatsapp.contract import SetupStop, V2Stop, v2_action_arguments
from modules.whatsapp.observer import deterministic_readback


Role = Literal['doer', 'observer', 'teacher']


class EmptyArguments(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class TraceArguments(EmptyArguments):
    limit: int = Field(default=20, ge=1, le=50)


@dataclass(frozen=True)
class ActiveStep:
    run_id: str
    browser: object
    session: object
    stage: str


@dataclass(frozen=True)
class ToolScope:
    """Supplied by the trusted host. None from current() revokes the scope."""

    step: ActiveStep
    role: Role
    operations: frozenset[str]
    current: Callable[[], ActiveStep | None]
    require_current: Callable[[], Awaitable[None]]
    campaign_name_reference: str | None = None
    ga_tracking_reference: str | None = None


@dataclass(frozen=True)
class BrowserTool:
    name: str
    operation: str
    roles: frozenset[Role]
    schema: dict
    invoke: Callable[[dict], Awaitable[object]]
    description: str
    validate: Callable[[dict], object] | None = None


class ToolDenied(Exception):
    pass


OBSERVER_FAILURE_CATEGORIES = frozenset({
    'SMS_SETUP_PROTECTED_ROUTE_UNVERIFIED', 'SMS_SETUP_DOCUMENT_CHANGED',
    'SMS_STAGE_ROUTE_UNVERIFIED', 'SMS_STAGE_DOCUMENT_CHANGED',
    'MCP_LOGIN_OWNED_TARGET_UNAVAILABLE', 'MCP_OWNED_SESSION_CHANGED',
    'OPERATOR_CONFIRMED_TAB_OR_SESSION_CHANGED', 'OPERATOR_CONFIRMED_SESSION_REDIRECTED_TO_SIGN_IN',
    'OPERATOR_TENANT_ROUTE_CHANGED', 'AUTHENTICATION_OR_SECURITY_STOP', 'SECURITY_OBSERVATION_INVALID',
    'OBSERVER_TIMEOUT', 'OBSERVER_PERMISSION_DENIED', 'OBSERVER_HANDLER_ERROR',
})


class BrowserRouter:
    def __init__(self, scope: ToolScope, *, login=None, whatsapp=None, held_ga=None, observer=None, task_doer=None, teacher=None):
        if scope.role not in {'doer', 'observer', 'teacher'}:
            raise ValueError('Invalid trusted role')
        bindings = [(field, ref) for field, ref in
                    (('campaign_name', scope.campaign_name_reference), ('ga_tracking', scope.ga_tracking_reference))
                    if ref is not None]
        if len(bindings) > 1:
            raise ValueError('Only one field can be authorized')
        self.write_binding = bindings[0] if bindings else None
        if self.write_binding and (
                scope.role != 'doer' or scope.step.stage != 'setup'
                or scope.operations != frozenset({'type'}) or whatsapp is None):
            raise ValueError('Invalid single-field write scope')
        self.scope = scope
        self.field_write_dispatched = False
        self.login = login
        self.whatsapp = whatsapp
        self.held_ga = held_ga
        self.observer = observer
        self.task_doer = task_doer
        self.teacher = teacher
        if observer is not None and (scope.role != 'observer' or any((login, whatsapp, held_ga, task_doer, teacher))):
            raise ValueError('Invalid independent observer scope')
        if task_doer is not None and (scope.role != 'doer' or any((login, whatsapp, held_ga, observer, teacher))):
            raise ValueError('Invalid independent task Doer scope')
        if teacher is not None and (scope.role != 'teacher' or any((login, whatsapp, held_ga, observer, task_doer))):
            raise ValueError('Invalid independent Teacher scope')
        self.lock = asyncio.Lock()
        self.trace = scope.step.browser.trace
        if self.trace.run_id != scope.step.run_id or scope.step.session is None:
            raise ValueError('Invalid trusted run or session')
        owners = [login, whatsapp, held_ga.setup if held_ga else None, observer, task_doer, teacher]
        if any(owner.browser is not scope.step.browser for owner in owners if owner is not None):
            raise ValueError('Handler browser differs from the owned browser')

    def _current(self):
        step = self.scope.current()
        intended = self.scope.step
        return (step is not None and step.run_id == intended.run_id and step.browser is intended.browser
                and step.session == intended.session and step.stage == intended.stage
                and not getattr(step.browser, 'close_started', False)
                and all(handler is None or getattr(handler, 'mcp_scope_stage', handler.stage) == intended.stage
                        for handler in (self.whatsapp, self.observer, self.task_doer, self.teacher)))

    def _catalog(self):
        for owner, role in ((self.observer, 'observer'), (self.task_doer, 'doer'), (self.teacher, 'teacher')):
            if owner is not None:
                for handler in owner.registered_tools():
                    yield from self._existing_tool(handler, frozenset({role}))
        if self.login is not None and self.scope.step.stage == 'login':
            for handler in self.login.registered_tools():
                roles = frozenset({'observer', 'doer'} if handler.name == 'verify_dashboard' else {'doer'})
                yield from self._existing_tool(handler, roles)
        # A Doer with the generic capability layer advertises those tools through its
        # own catalog; its internal V2 field helper stays private to its shortcuts.
        channel_browser = (None if getattr(self.task_doer, 'capabilities', None) is not None
                           else getattr(self.task_doer, 'shared_browser', None))
        browser_owner = self.whatsapp or channel_browser
        if browser_owner is not None:
            schema = browser_owner.action_schema()
            full_schema = schema.model_json_schema()
            for action, (required, allowed) in v2_action_arguments(schema).items():
                arguments = {'type': 'object', 'additionalProperties': False,
                             'properties': {key: full_schema['properties'][key] for key in allowed},
                             'required': list(required)}
                if '$defs' in full_schema:
                    arguments['$defs'] = full_schema['$defs']
                if channel_browser and action == 'scroll':
                    from modules.whatsapp.contract import sms_scroll_targets

                    arguments.update(sms_scroll_targets())
                if channel_browser and action == 'pointer':
                    from modules.whatsapp.contract import sms_pointer_arguments

                    arguments.update(sms_pointer_arguments())
                roles = frozenset({'doer', 'observer'} if not channel_browser and action in {'observe', 'verify', 'readback'} else {'doer'})
                if action == 'type' and self.write_binding:
                    field, reference = self.write_binding
                    arguments['properties']['field'] = {'type': 'string', 'const': field}
                    arguments['properties']['reference'] = {'type': 'string', 'const': reference}

                def validate(values, action=action, schema=schema):
                    return schema.model_validate({'action': action, **values})

                async def dispatch(values, action=action, validate=validate):
                    try:
                        validate(values)
                    except ValidationError:
                        raise ToolDenied('MCP_INVALID_BROWSER_ARGUMENTS') from None
                    if self.write_binding:
                        field, reference = self.write_binding
                        if values != {'field': field, 'reference': reference}:
                            raise ToolDenied('MCP_FIELD_WRITE_OUTSIDE_SCOPE')
                        self.field_write_dispatched = True
                    result, image = await browser_owner.action({'action': action, **values})
                    if channel_browser and not result.get('ok'):
                        code = result.get('error', 'CODE_FIX_REQUIRED')
                        owner = 'executor' if code == 'CODE_FIX_REQUIRED' else result.get('owner', 'recognition')
                        if result.get('terminal') or self.task_doer.terminal:
                            raise V2Stop(code, owner=owner, unsafe=True)
                        result = {**result, 'code': code, 'owner': owner}
                        self.task_doer.last_blocker = code
                    return self._content(result, image)

                name = f'browser_{action}'
                descriptions = {
                    'observe': 'Discover scoped accessibility roles and DOM candidates. Some references permit inspection only.',
                    'dom': 'Discover current stage DOM structure, offscreen controls and scrollers. Candidates support inspection and scrolling. A reference with permitted_preparation additionally supports the named operation.',
                    'inspect': 'Read a current reference and check its state and viewport position.',
                    'scroll': 'Bring a current reference into view, or use signed delta_y to scroll the protected stage or a referenced container.',
                    'screenshot': 'Capture a privacy-checked PNG. With no reference, capture the protected Content or Schedule viewport for browser_pointer and browser_key. Focused reference crops are diagnostic.',
                    'pointer': 'Use a fresh stage screenshot ID and crop-pixel x and y. Move to hover, wheel over the actual scroller, or click a verified gallery search opener or browse control. Use browser_click for already bound field controls.',
                    'key': 'Use a fresh stage screenshot ID. PageUp and PageDown require neutral focus. Escape requires an owned open picker.',
                    'click': 'Click a current owned reference. A candidate marked permitted_preparation=browser_click can open its picker structurally. Visual clicks require an action-authorized reference, screenshot_id and crop-pixel x and y.',
                    'search': 'Enter the approved value in an owned search input, including a candidate marked permitted_preparation=browser_search. Search text is not a selected value.',
                    'options': 'Inspect existing options for the current owned control before selection.',
                    'select': 'Select a unique exact approved option and verify the selection independently.',
                    'verify': 'Read the actual current approved field value independently.',
                } if channel_browser else {}
                yield BrowserTool(name, name if channel_browser else action, roles, arguments, dispatch,
                                  descriptions.get(action, f'Run the protected browser action {action}. Use fresh observed references and fixed approved fields.'),
                                  validate)
            if (self.whatsapp is not None and self.scope.step.stage == 'setup' and getattr(self.whatsapp, 'mcp_ga_scope', False)
                    and not self.whatsapp.read_only):
                async def reveal(values):
                    EmptyArguments.model_validate(values)
                    await self.whatsapp.reveal_ga_advanced()
                    return {'result': 'OBSERVE_TO_VERIFY_ADVANCED_DISCLOSURE'}

                yield BrowserTool('reveal_ga_advanced', 'reveal_ga_advanced', frozenset({'doer'}),
                                  EmptyArguments.model_json_schema(), reveal, 'Open the bound GA disclosure without editing fields.')
            if self.whatsapp is not None and not getattr(self.whatsapp, 'diagnostic_mode', False):
                async def readback(values):
                    EmptyArguments.model_validate(values)
                    return await deterministic_readback(self.whatsapp)

                yield BrowserTool('independent_readback', 'readback', frozenset({'observer'}),
                                  EmptyArguments.model_json_schema(), readback, 'Independently read current approved fields.')
                if self.scope.step.stage in {'schedule', 'preview'}:
                    async def records(values):
                        EmptyArguments.model_validate(values)
                        return await self.whatsapp.records()

                    yield BrowserTool('persisted_record_readback', 'reconcile', frozenset({'observer'}),
                                      EmptyArguments.model_json_schema(), records, 'Read the independently reviewed saved record.')
        if self.held_ga is not None and self.scope.step.stage == 'setup':
            for handler in self.held_ga.registered():
                yield from self._existing_tool(handler, frozenset({'teacher'}))
        yield BrowserTool('redacted_trace', 'trace', frozenset({'teacher'}), TraceArguments.model_json_schema(),
                          self._read_trace, 'Read bounded redacted event metadata from the active run.')

    def _existing_tool(self, handler, roles):
        schema = handler.args_schema
        shape = {**schema.model_json_schema(), 'additionalProperties': False}

        async def dispatch(values):
            checked = schema.model_validate(values, strict=True)
            arguments = checked.model_dump(exclude_unset=True)
            if handler.response_format == 'content_and_artifact':
                content, _ = await handler.coroutine(**arguments)
                blocks = []
                for item in content:
                    if item['type'] == 'text':
                        blocks.extend(self._content(json.loads(item['text'])))
                    elif item['type'] == 'image_url':
                        prefix, _, data = item['image_url']['url'].partition(',')
                        if prefix == 'data:image/png;base64':
                            blocks.append(types.ImageContent(type='image', data=data, mimeType='image/png'))
                return blocks
            return await handler.coroutine(**arguments)

        yield BrowserTool(handler.name, handler.name, roles, shape, dispatch, handler.description,
                          lambda values: schema.model_validate(values, strict=True))

    async def _read_trace(self, arguments):
        limit = TraceArguments.model_validate(arguments).limit
        allowed = ('id', 'kind', 'role', 'stage', 'status', 'code', 'failing_stage', 'action', 'field',
                   'evidence_ref', 'verified_fields', 'click_result')
        events = [entry['agent_execution'] for entry in self.trace.events if 'agent_execution' in entry]
        return {'run_id': self.scope.step.run_id, 'events': [
            {key: event[key] for key in allowed if key in event} for event in events[-limit:]]}

    def _content(self, result, image=None):
        content = [types.TextContent(type='text', text=json.dumps(self.trace.redact_agent(result)))]
        if image:
            content.append(types.ImageContent(type='image', data=image, mimeType='image/png'))
        return content

    def catalog(self):
        if self.field_write_dispatched or not self._current():
            return {}
        return {tool.name: tool for tool in self._catalog()
                if self.scope.role in tool.roles and tool.operation in self.scope.operations}

    async def dispatch(self, name, arguments):
        async with self.lock:
            selected = self.catalog().get(name)
            if selected is None:
                raise ToolDenied('MCP_TOOL_OUTSIDE_ACTIVE_STEP_SCOPE')
            if 'action' in arguments or set(arguments) - set(selected.schema.get('properties', {})):
                raise ToolDenied('MCP_INVALID_BROWSER_ARGUMENTS')
            phase = 'protect'
            try:
                if getattr(self.task_doer, 'continuous', False):
                    selected.validate(arguments)
                    try:
                        self.task_doer.validate_mcp_operation(name, arguments)
                    except V2Stop as stop:
                        if stop.unsafe or self.task_doer.stop:
                            raise
                        return self._content({'ok': False, 'code': stop.code, 'stage': self.task_doer.stage,
                                              'supported_operations': self.task_doer.stage_operations()})
                await self.scope.require_current()
                if not self._current():
                    raise ToolDenied('MCP_OWNED_SESSION_CHANGED')
                phase = 'invoke'
                output = await selected.invoke(arguments)
            except ValidationError:
                raise ToolDenied('MCP_INVALID_BROWSER_ARGUMENTS') from None
            except Exception as error:
                if getattr(self.task_doer, 'continuous', False):
                    from browser.stagehand_client import BrowserBudgetExceeded

                    if isinstance(error, BrowserBudgetExceeded):
                        self.task_doer.stop = V2Stop(error.code, owner='browser', unsafe=self.task_doer.terminal)
                    elif isinstance(error, (V2Stop, BaselineStop, TabProtectionError, SetupStop)):
                        self.task_doer.stop = V2Stop(error.code, owner=getattr(error, 'owner', 'browser'),
                                                    unsafe=self.task_doer.terminal or getattr(error, 'unsafe', True))
                    elif isinstance(error, (AttributeError, KeyError, NameError, TypeError)):
                        self.task_doer.stop = V2Stop('CODE_FIX_REQUIRED', owner='executor', unsafe=True)
                    elif isinstance(error, (PermissionError, TimeoutError)):
                        self.task_doer.stop = V2Stop('SMS_BROWSER_PROTECTION_OR_TIMEOUT', owner='browser', unsafe=True)
                    else:
                        self.task_doer.stop = V2Stop('SMS_MCP_HANDLER_FAILED', owner='unknown', unsafe=True)
                    if self.task_doer.terminal:
                        self.task_doer.stop.unsafe = True
                    stop = self.task_doer.stop
                    return self._content({'ok': False, 'code': stop.code, 'owner': stop.owner, 'terminal': True,
                                          'unsafe': stop.unsafe})
                if self.observer is None:
                    raise
                code = str(error) if isinstance(error, ToolDenied) else getattr(error, 'code', None)
                category = ('OBSERVER_TIMEOUT' if isinstance(error, TimeoutError) else
                            'OBSERVER_PERMISSION_DENIED' if isinstance(error, PermissionError) else
                            'OBSERVER_HANDLER_ERROR')
                if isinstance(code, str) and code in OBSERVER_FAILURE_CATEGORIES:
                    category = code
                detail = {'operation': selected.name, 'phase': phase, 'category': category}
                # The exception class (never its message) and any result code: live 8c800f3a recorded only
                # OBSERVER_HANDLER_ERROR, so whether the read was transient could not be established afterwards.
                self.trace.agent_event('mcp_observer_failure', role='observer', stage=self.scope.step.stage,
                                       error_type=type(error).__name__,
                                       **({'error_code': code} if isinstance(code, str) and code.isupper() else {}),
                                       **detail)
                return types.CallToolResult(isError=True, structuredContent=detail, content=[
                    types.TextContent(type='text', text='MCP_BROWSER_HANDLER_FAILED')])
            return output if isinstance(output, list) else self._content(output)


def create_server(router: BrowserRouter | None = None):
    server = Server('netcore-private-browser')

    @server.list_tools()
    async def list_tools():
        return [types.Tool(name=entry.name, description=entry.description, inputSchema=entry.schema)
                for entry in router.catalog().values()] if router else []

    @server.call_tool(validate_input=False)
    async def call_tool(name, arguments):
        try:
            if router is None:
                raise ToolDenied('MCP_NO_ACTIVE_RUN')
            return await router.dispatch(name, arguments or {})
        except ToolDenied as error:
            code = str(error)
            return types.CallToolResult(isError=True, content=[types.TextContent(type='text', text=code)],
                                        structuredContent={'category': code})
        except Exception:
            return types.CallToolResult(isError=True, content=[
                types.TextContent(type='text', text='MCP_BROWSER_HANDLER_FAILED')])

    return server


async def serve(router=None):
    server = create_server(router)
    async with stdio_server() as (incoming, outgoing):
        await server.run(incoming, outgoing, server.create_initialization_options())


if __name__ == '__main__':
    asyncio.run(serve())
