"""The segment Doer's tools, and the only code that can save anything in Netcore."""
import asyncio
from time import monotonic

from langchain_core.tools import StructuredTool

from app.browser_mcp import EmptyArguments
from app.browser_mcp_client import StepTools, open_step
from browser.observed_control import observed_node
from browser.stagehand_client import BrowserBudgetExceeded
from modules.segment import pages, reconcile
from modules.segment.capability_adapter import SegmentCapabilityAdapter
from modules.segment.contract import LISTS_PATH, ROOT_URL
from modules.segment.input_file import InputRefused
from modules.segment.job import CREATE, OPTIONS, SUBMIT, UPLOAD, JobError
from modules.segment.observer import ObserverMCP, SegmentObserver, until
from modules.segment.upload import select_file
from modules.whatsapp.contract import SetupStop, V2Stop

WRITE_SECONDS = 40          # server answer plus page, inside the 60 s limit of one tool call
PAGE_SECONDS = 12
GOAL_COMPLETE, GOAL_LIST, GOAL_READ_ONLY = 'complete', 'list', 'read-only'
WRITE_TOOLS = {'create_segment_list': CREATE, 'upload_segment_csv': UPLOAD, 'save_upload_options': OPTIONS,
               'submit_segment_upload': SUBMIT}


class SegmentTools(SegmentCapabilityAdapter):
    mcp_scope_stage = 'segment_upload'

    def __init__(self, browser, binding, payload, *, dashboard, job, route, stage_fields, goal, grant, prepared=None,
                 list_id=None):
        self.browser, self.payload, self.job = browser, payload, job
        self.route, self.stage_fields, self.goal = route, stage_fields, goal
        self.launch_grant, self.prepared = grant, prepared
        self.observer = SegmentObserver(browser, binding, payload, dashboard=dashboard, route=route,
                                        fields=stage_fields, list_id=list_id, file_name=prepared.name if prepared else None)
        self.observer_client = None
        self.events = []
        self.stop = None
        self.pending = None                      # the saving action whose outcome is not known
        self.goal_reached = False
        self.interacting = False
        self.revision = 0
        self.stage_progress = None
        self.claimed_here = set()
        self.warnings = []

    @property
    def stage(self):
        return self.observer.stage

    @property
    def saving(self):
        """The saving tools this run may use. A read-only run has none."""
        return {GOAL_READ_ONLY: frozenset(), GOAL_LIST: frozenset({CREATE})}.get(
            self.goal, frozenset(WRITE_TOOLS.values()))

    async def protect(self):
        self.launch_grant.require_unexpired()
        return await self.observer.protect()

    def count_action(self):
        self.browser.budget()
        self.browser.trace.actions += 1

    def event(self, action, **details):
        row = {'id': f's{len(self.events) + 1}', 'action': action, 'stage': self.stage, **details}
        self.events.append(row)
        self.browser.trace.agent_event('segment_browser_operation', role='doer', **row)
        return row

    def halt(self, code, owner, unsafe, **details):
        """End this Doer. An unresolved saving action outranks every other cause."""
        if self.pending:
            details['cause'] = code
            code, owner, unsafe = f'SEGMENT_{self.pending.upper()}_UNCERTAIN', 'uncertain_write', True
        self.stop = {'ok': False, 'code': code, 'owner': owner, 'terminal': True, 'retry_safe': not unsafe,
                     'stage': self.stage}
        self.event('stopped', **{**{key: value for key, value in details.items() if value is not None}, **self.stop})
        return self.stop

    # ----- reading ----------------------------------------------------------------------------

    async def read(self):
        """The independent Observer's readback, through its own read-only scope."""
        facts = await self.observer_client.read('read_segment_page', {})
        if 'fields' not in facts:
            raise V2Stop('SEGMENT_INDEPENDENT_OBSERVER_UNAVAILABLE', owner='browser', unsafe=True)
        self.browser.trace.agent_event('segment_stage_readback', role='observer', stage=facts['stage'],
                                       visible=facts['visible'], fields=facts['fields'], page=facts['page'])
        self.job_findings()
        if facts['fields'] and facts['visible'] and all(facts['fields'].values()):
            self.stage_progress = f'{self.stage} verified'
        self.check_goal(facts)
        return facts

    def job_findings(self):
        """Findings that end the run wherever they are seen."""
        observer = self.observer
        if self.route == 'CREATE' and not observer.list_id and self.stage == 'setup' and not self.claimed_here:
            if observer.verdict in ('exists', 'possible'):
                raise V2Stop('SEGMENT_LIST_NAME_IN_USE', owner='application')
            if observer.verdict == 'inconclusive':
                raise V2Stop('SEGMENT_LIST_NAME_INCONCLUSIVE', owner='application')
        if self.route == 'CONTINUE' and self.stage == 'setup' and observer.users:
            raise V2Stop('SEGMENT_LIST_NOT_EMPTY', owner='application', unsafe=True)
        mapping = observer.facts.get('mapping')
        if self.stage == 'content' and mapping and mapping['complete'] and mapping['problems']:
            raise V2Stop('SEGMENT_MAPPING_DIFFERS_FROM_APPROVAL', owner='application')

    def check_goal(self, facts):
        fields = facts['fields']
        if self.goal == GOAL_READ_ONLY and (
                self.route == 'CREATE' and self.stage == 'setup' and fields.get('list_name')
                or self.stage == 'audience' and self.observer.facts.get('upload')):
            self.reach_goal()
        elif self.goal == GOAL_LIST and self.stage == 'audience' and self.observer.facts.get('upload') and (
                self.job.state().list_id):
            self.reach_goal()

    def reach_goal(self):
        if not self.goal_reached:
            self.goal_reached = True
            self.event('goal_reached', goal=self.goal)

    async def refuse_unclaimed_writes(self):
        """No saving request may ever leave the browser without this job's claim."""
        for kind in self.observer.network.writes():
            if kind in self.claimed_here:
                continue
            try:
                self.job.claim(kind)
                self.job.dispatched(kind)
            except JobError:
                pass                             # already claimed earlier: its own record stands
            self.pending = kind
            raise V2Stop('SEGMENT_UNCLAIMED_SAVE', owner='uncertain_write', unsafe=True)

    # ----- Doer tools -------------------------------------------------------------------------

    async def open_segment_lists(self):
        if self.stage != 'entry':
            return {'ok': False, 'code': 'SEGMENT_ALREADY_OPEN', 'state': self.execution_state()}
        await self.open_lists()
        return {'ok': True, **await self.read()}

    async def open_lists(self):
        """Load the lists page afresh. Nothing unsaved is worth keeping when this is called."""
        await self.protect()
        self.count_action()
        self.observer.previous_lists = None
        await self.browser.navigate(ROOT_URL + LISTS_PATH)
        if self.stage == 'entry':
            self.observer.stage = 'setup'
        await self.observer.protect(settling=True)
        found = await until(self.observer, lambda facts: facts['lists_settled'], 20)
        if found is None:
            raise V2Stop('SEGMENT_LISTS_PAGE_NOT_READY', owner='browser')

    async def observe_segment(self):
        return {'ok': True, **await self.read(), 'state': self.execution_state()}

    async def advance_segment(self):
        """The moves that save nothing: open the create form, confirm the drawer, NEXT, and DONE."""
        facts = await self.read()
        remaining = [name for name, ok in facts['fields'].items() if not ok]
        page = self.observer.facts
        controls = page['controls']

        def refuse(code, **details):
            self.event('advance_segment', ok=False, code=code, dispatch_status='NOT_DISPATCHED')
            return {'ok': False, 'code': code, 'remaining': remaining, 'state': self.execution_state(), **details}

        if self.stage == 'setup' and self.route == 'CREATE':
            if page.get('create'):
                return refuse('SEGMENT_USE_CREATE_SEGMENT_LIST')
            if not facts['fields'].get('list_search'):
                return refuse('SEGMENT_LIST_NAME_NOT_CHECKED')
            await self.open_lists()              # as the verified script does: a clean page, search closed
            if not await self.press('create_new'):
                return refuse('SEGMENT_CONTROL_COVERED_OR_MISSING')
            if not await until(self.observer, lambda now: bool(now.get('create')), PAGE_SECONDS):
                return refuse('SEGMENT_CREATE_FORM_DID_NOT_OPEN')
        elif self.stage == 'setup':
            if remaining:
                return refuse('SEGMENT_STAGE_NOT_VERIFIED')
            self.move_to('audience')
        elif self.stage == 'audience':
            if page.get('upload'):
                return refuse('SEGMENT_USE_UPLOAD_SEGMENT_CSV')
            if [name for name in remaining if name != 'csv_file']:
                return refuse('SEGMENT_STAGE_NOT_VERIFIED')
            if 'drawer_next' not in controls or not await self.press('drawer_next'):
                return refuse('SEGMENT_CONTROL_COVERED_OR_MISSING')
            shown = await until(self.observer, lambda now: bool(now.get('upload')) and now['route'] == 'upload',
                                PAGE_SECONDS + 8)
            if not shown:
                return refuse('SEGMENT_UPLOAD_PAGE_DID_NOT_OPEN')
            await self.record_list(shown.get('upload_list_id'))
        elif self.stage == 'schedule':
            if remaining:
                return refuse('SEGMENT_STAGE_NOT_VERIFIED')
            if 'done' in controls and await self.press('done'):
                await until(self.observer, lambda now: now['route'] == 'lists', PAGE_SECONDS)
            self.move_to('preview')
            await self.final_check()
        else:
            return refuse('SEGMENT_NOTHING_TO_ADVANCE')
        self.event('advance_segment', ok=True, dispatch_status='DISPATCHED')
        return {'ok': True, **await self.read(), 'state': self.execution_state()}

    def move_to(self, stage):
        self.browser.trace.agent_event('segment_transition_dispatched', role='doer', stage=self.stage, destination=stage)
        self.event('stage', destination=stage)
        self.observer.stage = stage

    async def press(self, key):
        """Click a control that saves nothing. False if it is missing or covered."""
        document = await self.protect()
        selector = self.observer.facts['controls'].get(key)
        point = await self.browser.page.evaluate(pages.click_point(selector)) if selector else None
        if not point:
            return False
        self.count_action()
        self.event('press', control=key, dispatch_status='DISPATCHED')
        await self.browser.page.click(point[0], point[1])
        await asyncio.sleep(.4)
        if (await self.protect())[:3] != document[:3]:
            raise V2Stop('SEGMENT_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
        await self.refuse_unclaimed_writes()
        return True

    async def record_list(self, list_id):
        """The upload page names the list it is for. It must be the job's list."""
        if not list_id:
            raise V2Stop('SEGMENT_LIST_ID_NOT_SHOWN', owner='browser')
        if self.route == 'CREATE' and CREATE not in self.claimed_here and self.job.state().list_id is None:
            raise V2Stop('SEGMENT_LIST_NOT_CREATED_BY_THIS_JOB', owner='uncertain_write', unsafe=True)
        try:
            self.job.list_verified(list_id, 'upload_page_url')
        except JobError as error:
            raise V2Stop(error.code, owner='uncertain_write', unsafe=True) from None
        self.observer.list_id = list_id
        self.job.checkpoint('upload_page_open')
        self.event('list_verified', list_id=list_id)

    async def final_check(self):
        """Look the list up again. The upload is already accepted, so a failure here is only a warning."""
        try:
            found = await reconcile.find_list(self)
        except (V2Stop, SetupStop, BrowserBudgetExceeded) as error:
            self.warnings.append('the final list check failed: ' + error.code)
        else:
            if found['found']:
                self.observer.established['final_list'] = True
                self.job.reconciled('list_found', {'list_id': found['list_id'], 'users': found['users']})
                self.job.complete()
            else:
                self.warnings.append('the list was not found again after the upload was accepted')
        self.reach_goal()

    # ----- the four saving tools --------------------------------------------------------------

    async def create_segment_list(self):
        return await self.persist(CREATE, stage='setup', control='create_submit',
                                  ready=lambda facts: facts.get('create', {}).get('submit'),
                                  done=lambda facts: bool(facts.get('drawer')), moves_to='audience',
                                  exempt=('add_contacts',))

    async def upload_segment_csv(self):
        return await self.persist(
            UPLOAD, stage='audience', control='file_input',
            ready=lambda facts: (facts.get('upload') or {}).get('inputs') == 1 and not facts['upload']['any_file'],
            done=lambda facts: bool((facts.get('upload') or {}).get('file') and facts['upload']['next']),
            moves_to='content', exempt=('csv_file',))

    async def save_upload_options(self):
        result = await self.persist(
            OPTIONS, stage='content', control='next_step',
            ready=lambda facts: bool((facts.get('upload') or {}).get('file') and facts['upload']['next']
                                     and not facts.get('mapping')),
            done=lambda facts: bool(facts.get('mapping')), exempt=('attribute_mapping',))
        if result.get('ok'):                     # Netcore fills the mapping in shortly after the tab opens
            await until(self.observer, lambda facts: (facts.get('mapping') or {}).get('complete'), 10)
            result.update(await self.read())
        return result

    async def submit_segment_upload(self):
        result = await self.persist(
            SUBMIT, stage='content', control='next_step',
            ready=lambda facts: bool(facts.get('mapping')) and facts['mapping']['next'],
            done=lambda facts: bool((facts.get('status') or {}).get('accepted')), moves_to='schedule')
        if result.get('ok') and self.observer.request_id:
            self.job.set_request_id(self.observer.request_id)
            result['request_id'] = self.observer.request_id
        return result

    async def persist(self, action, *, stage, control, ready, done, moves_to=None, exempt=()):
        """One saving action: check, claim on disk, dispatch once, then prove it by the server and the page.

        Everything before the claim can be refused and tried again. From the claim on, whatever is not proved is
        uncertain: the run ends and nothing repeats the action."""
        def refuse(code, **details):
            self.event(action, ok=False, code=code, dispatch_status='NOT_DISPATCHED')
            return {'ok': False, 'dispatched': False, 'code': code, 'state': self.execution_state(), **details}

        if action not in self.saving:
            return refuse('SEGMENT_SAVING_NOT_PERMITTED_IN_THIS_RUN')
        if self.stage != stage:
            return refuse('SEGMENT_TOOL_OUTSIDE_STAGE')
        facts = await self.read()
        unmet = [name for name, ok in facts['fields'].items() if not ok and name not in exempt]
        if unmet:
            return refuse('SEGMENT_STAGE_NOT_VERIFIED', remaining=unmet)
        page, document = await self.observer.sample()
        selector = page['controls'].get(control)
        if not ready(page) or not selector:
            return refuse('SEGMENT_CONTROL_NOT_READY')
        if action != CREATE and (not self.observer.list_id or page.get('upload_list_id') != self.observer.list_id):
            return refuse('SEGMENT_LIST_IDENTITY_UNVERIFIED')
        if not self.observer.network.attached():
            raise V2Stop('SEGMENT_NETWORK_EVIDENCE_UNAVAILABLE', owner='browser', unsafe=True)
        self.launch_grant.require_unexpired()
        if action == UPLOAD:
            self.prepared.recheck()
            identity = await observed_node(self.browser, selector)
        else:
            point = await self.browser.page.evaluate(pages.click_point(selector))
            if not point:
                return refuse('SEGMENT_CONTROL_COVERED')
        if await self.protect() != document:
            return refuse('SEGMENT_PAGE_CHANGED_REOBSERVE')
        self.count_action()
        mark = self.observer.network.mark()
        self.job.claim(action)                   # JobError here: nothing was dispatched
        self.claimed_here.add(action)
        self.pending = action
        if action == UPLOAD:
            self.job.set_upload_file(self.prepared.name)
        self.job.dispatched(action)
        self.event(action, dispatch_status='DISPATCHED_PENDING')
        if action == UPLOAD:
            await select_file(self.browser, selector, identity, self.prepared.path)
        else:
            await self.browser.page.click(point[0], point[1])

        def answer():
            rows = self.observer.network.of(action, mark)
            return rows[0]['status'] if len(rows) == 1 else None

        def settled(now):
            status = answer()
            return status is not None and (status >= 400 or 200 <= status < 300 and done(now))

        now = await until(self.observer, settled, WRITE_SECONDS)
        status, requests = answer(), len(self.observer.network.of(action, mark))
        evidence = {'http_status': status, 'requests': requests, 'page_confirmed': bool(now and done(now))}
        if now is None or requests != 1:
            self.job.resolve(action, 'uncertain', **evidence)
            raise V2Stop('SEGMENT_OUTCOME_NOT_PROVED', owner='uncertain_write', unsafe=True)
        if status >= 400:
            self.job.resolve(action, 'rejected', **evidence)
            self.pending = None
            raise V2Stop(f'SEGMENT_{action.upper()}_REJECTED_BY_NETCORE', owner='application', unsafe=True)
        if action == SUBMIT and self.observer.request_id:
            evidence['request_id'] = self.observer.request_id
        self.job.resolve(action, 'verified', **evidence)
        self.pending = None
        self.event(action, ok=True, dispatch_status='DISPATCHED', http_status=status)
        if moves_to:
            self.move_to(moves_to)
        return {'ok': True, 'dispatched': True, **await self.read(), 'state': self.execution_state()}

    # ----- state for the Doer -----------------------------------------------------------------

    def execution_state(self):
        last = self.observer.last if self.observer.last.get('stage') == self.stage else {}
        fields = last.get('fields', {})
        remaining = [name for name in self.stage_fields.get(self.stage, ()) if fields.get(name) is not True]
        state = {'stage': self.stage, 'route': self.route, 'goal': self.goal, 'page': last.get('page', {}),
                 'verified': [name for name, ok in fields.items() if ok], 'remaining': remaining,
                 'next': self.next_action(remaining)}
        if self.capabilities is not None:
            state['progress'] = self.capabilities.progress_summary()
        return state

    def next_action(self, remaining):
        """The smallest next step the page allows: a tool, or a field the Doer must work on itself."""
        page, stage = self.observer.facts, self.stage
        if self.stop or self.goal_reached:
            return None
        if stage == 'entry':
            return {'tool': 'open_segment_lists'}
        if stage == 'setup':
            if 'list_search' in remaining:
                return {'field': 'list_search'}
            if self.route == 'CREATE' and not page.get('create'):
                return {'tool': 'advance_segment'}
            if remaining:
                return {'field': remaining[0]}
            return {'tool': 'create_segment_list' if self.route == 'CREATE' else 'advance_segment'}
        if stage == 'audience':
            choices = [name for name in remaining if name != 'csv_file']
            return ({'field': choices[0]} if choices else
                    {'tool': 'upload_segment_csv' if page.get('upload') else 'advance_segment'})
        if stage == 'content':
            if not page.get('mapping'):
                choices = [name for name in remaining if name != 'attribute_mapping']
                return {'field': choices[0]} if choices else {'tool': 'save_upload_options'}
            return {'tool': 'observe_segment' if remaining else 'submit_segment_upload'}
        return {'tool': 'advance_segment'} if stage == 'schedule' else None

    # ----- registration -----------------------------------------------------------------------

    def registered_tools(self):
        entries = [
            (self.open_segment_lists, 'Once, at the start: open the lists page.'),
            (self.observe_segment, 'What the independent Observer verifies now, where the page is, and the next step.'),
            (self.advance_segment, 'The next move that saves nothing: open the create form, confirm the Add contacts drawer, '
                                   'press NEXT to the upload page, or press DONE. It first checks the current stage.'),
            (self.create_segment_list, 'Save the create form once: creates the list.'),
            (self.upload_segment_csv, 'Give the approved CSV file to the upload page once.'),
            (self.save_upload_options, 'Press NEXT STEP on the upload page once: saves the options and opens the mapping.'),
            (self.submit_segment_upload, 'Press NEXT STEP on the mapping page once: submits the upload.'),
        ]
        tools = [StructuredTool.from_function(coroutine=self._call(handler), name=handler.__name__,
                                              args_schema=EmptyArguments, description=text)
                 for handler, text in entries
                 if handler.__name__ not in WRITE_TOOLS or WRITE_TOOLS[handler.__name__] in self.saving]
        return tools + (self.capability_tools() if self.capabilities is not None else [])

    def _call(self, handler):
        name = handler.__name__

        async def invoke():
            started = monotonic()
            result = await self._invoke(name, handler)
            self.browser.trace.agent_event('segment_tool_finished', role='doer', stage=self.stage, tool=name,
                                           ok=result.get('ok'), code=result.get('code'),
                                           duration_seconds=round(monotonic() - started, 2),
                                           dispatch_uncertain=bool(self.pending))
            return result
        return invoke

    async def _invoke(self, name, handler):
        if self.stop:
            return self.stop
        if (self.stage == 'entry') != (name == 'open_segment_lists'):
            return {'ok': False, 'code': 'SEGMENT_TOOL_OUTSIDE_STAGE', 'state': self.execution_state()}
        try:
            return await handler()
        except V2Stop as error:
            code, owner, unsafe = error.code, error.owner, error.unsafe
        except BrowserBudgetExceeded as error:
            code, owner, unsafe = error.code, 'browser', True
        except SetupStop as error:               # a control changed under us, before any dispatch
            if not self.pending:
                return {'ok': False, 'code': 'SEGMENT_TARGET_STALE', 'state': self.execution_state()}
            code, owner, unsafe = error.code, 'browser', True
        except (JobError, InputRefused) as error:
            code, owner, unsafe = error.code, 'authorization', True
        except (TypeError, AttributeError, KeyError, NameError, NotImplementedError):
            code, owner, unsafe = 'CODE_FIX_REQUIRED', 'executor', True
        except Exception as error:
            code, owner, unsafe = 'SEGMENT_BROWSER_ACTION_FAILED_' + type(error).__name__.upper(), 'browser', True
        if self.pending:
            self.settle_pending()
        return self.halt(code, owner, unsafe, operation=name)

    def settle_pending(self):
        """Record an unproved action as uncertain. A journal that cannot be written already reads as uncertain."""
        try:
            write = self.job.state().write(self.pending)
            if write is not None and write.outcome in ('claimed', 'dispatched'):
                self.job.resolve(self.pending, 'uncertain', page_confirmed=False)
        except (JobError, OSError):
            pass

    def observer_scope(self):
        owner = ObserverMCP(self)
        return open_step(owner, StepTools('observer', owner.mcp_scope_stage, frozenset({'read_segment_page'})),
                         independent_observer=True)
