"""The segment agent's lifecycle: one attempt in one browser, its Teacher review, and the commands.

A job owns one list over any number of attempts. What an attempt may do is always worked out from the job's
journal (``job.route``); nothing the model says can widen it.
"""
import asyncio
import hashlib
import json
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

from deepagents import create_deep_agent
from deepagents.backends import StateBackend
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context
from typing_extensions import TypedDict

from app.browser_mcp_client import StepTools, open_step
from app.config import PRIVATE_STATE, ConfigurationError
from browser.protected_tabs import TabProtectionError, create_protected_tab
from browser.stagehand_client import BrowserBudgetExceeded
from deep_agents.models import openai_model
from deep_agents.permissions import InferenceBudget, PermissionMiddleware, restrict_harness
from learning.evidence_ledger import LedgerSpec, build_ledger, field_outcomes
from modules.login.autonomous import SEGMENT_READ_ONLY_SCOPE, SEGMENT_UPLOAD_SCOPE, CampaignLaunchGrant
from modules.segment import contract, doer, job as jobs, learning, reconcile, result as results, session_recovery
from modules.segment.contract import PayloadError
from modules.segment.input_file import InputRefused, prepared_input, upload_name
from modules.segment.job import JobError
from modules.segment.tools import GOAL_COMPLETE, GOAL_LIST, GOAL_READ_ONLY, SegmentTools
from modules.sms.workflow import phase2_provider_usage as request_usage, teacher_guidance
from modules.whatsapp.contract import SetupStop, V2Stop

STATE = PRIVATE_STATE / 'segment'           # redirected by tests
EVIDENCE_FILE = 'segment-attempt-evidence.json'
DOER_REQUESTS, DOER_INPUT_TOKENS, DOER_OUTPUT_TOKENS = 120, 1_200_000, 185_000
MAX_AGENT_CSV_BYTES = 10 * 1024 * 1024      # the script's limit too; evals.segment_upload_probe uploads this size
BUDGET_STOPS = ('TOTAL_TOKEN_BUDGET_EXHAUSTED', 'MODEL_BUDGET_EXHAUSTED', 'OUTPUT_LIMIT_INCOMPLETE')
# Stops no strategy can help with: the Teacher is not asked.
NOT_TAUGHT = frozenset({'authentication', 'authorization', 'browser', 'application', 'uncertain_write'})
CLEAN = 'CLOSED_AND_PROFILE_REMOVED'
PROFILE = SimpleNamespace(handoff_command='segment')


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def ledger_spec(stage_fields):
    return LedgerSpec(readback_kind='segment_stage_readback', stage_fields=stage_fields,
                      operation_kind='segment_browser_operation', observe_tools=('observe_segment',),
                      transition_kinds=frozenset({'segment_transition_dispatched'}))


class SegmentAttempt:
    """One attempt in one owned browser, called by the shared Login once the tenant is verified."""

    def __init__(self, *, payload, digest, task_digest, job, route, goal, attempt_id, prepared=None):
        self.payload, self.digest, self.task_digest = payload, digest, task_digest
        self.job, self.route, self.goal = job, route, goal
        self.attempt_id, self.prepared = str(attempt_id), prepared
        self.tools = self.trace = self.strategy = self.sealed = None
        self.required_strategy = None            # the revision the previous attempt's Teacher validated
        self.round = 0
        description = bool(payload.get('list_description'))
        self.description = description
        self.stage_fields = contract.stage_fields(route if route in jobs.WRITING_ROUTES else 'CONTINUE',
                                                  description=description)
        self.catalog = {}
        self.usage_start = None

    @property
    def scope(self):
        return SEGMENT_READ_ONLY_SCOPE if self.goal == GOAL_READ_ONLY else SEGMENT_UPLOAD_SCOPE

    @property
    def objective(self):
        route = self.route if self.route in jobs.WRITING_ROUTES else 'CONTINUE'
        return contract.segment_contract(route, description=self.description).render(
            contract.doer_values(self.payload, route=route, list_id=self.job.state().list_id))

    async def __call__(self, browser, binding, directory, *, settings, **_):
        self.browser, self.settings, self.directory = browser, settings, Path(directory)
        self.trace = trace = browser.trace
        self.evidence = evidence = {
            'attempt_id': self.attempt_id, 'job_id': self.job.job_id, 'route': self.route, 'goal': self.goal,
            'task_doer_invoked': False, 'last_verified_step': 'AUTHENTICATED_AND_VERIFIED', 'warnings': []}
        grant = getattr(self, 'launch_grant', None)
        if grant is None or grant.scope != self.scope:
            raise V2Stop('SEGMENT_LAUNCH_GRANT_REQUIRED', owner='authorization', unsafe=True)
        await grant.require(browser, binding, self.digest, self.attempt_id)
        from modules.rcs.contract import tenant_route

        if (not tenant_route(await browser.page.url()) or browser.login_submissions != 1 or browser.config.headless
                or not browser.config.incognito):
            raise V2Stop('SEGMENT_LOGIN_SESSION_SCOPE_UNVERIFIED', owner='authorization', unsafe=True)
        # The journal is read again here: it alone decides what this browser may do.
        if jobs.route(self.job.state())[0] != self.route:
            raise V2Stop('SEGMENT_JOB_ROUTE_CHANGED', owner='authorization', unsafe=True)
        self.load_guidance()
        self.job.attempt(self.attempt_id, executor='agent', route=self.route, goal=self.goal, run_id=trace.run_id)
        await binding.require_current(browser)
        try:
            page, own_binding = await create_protected_tab(browser, explicit_context=True)
        except TabProtectionError as error:
            raise V2Stop(error.code, owner='browser', unsafe=True) from error
        if not binding.same_owning_session(browser.guard):
            raise V2Stop('SEGMENT_CONFIRMED_DASHBOARD_UNAVAILABLE', owner='browser', unsafe=True)
        browser.page = page
        self.tools = tools = SegmentTools(
            browser, own_binding, self.payload, dashboard=binding, job=self.job, route=self.route,
            stage_fields=self.stage_fields, goal=self.goal, grant=grant, prepared=self.prepared,
            list_id=self.job.state().list_id)
        trace.agent_phase = 'segment_campaign'
        self.usage_start = len(trace.model_diagnostics)
        started = monotonic()
        try:
            async with tools.observer_scope() as observer:
                tools.observer_client = observer
                if self.route in jobs.WRITING_ROUTES:
                    await self.work()
                else:
                    evidence['reconciliation'] = await reconcile.reconcile(tools)
        except (V2Stop, SetupStop, BrowserBudgetExceeded, JobError) as error:
            self.interrupted(error.code, getattr(error, 'owner', 'browser'), getattr(error, 'unsafe', True))
        except Exception as error:
            defect = isinstance(error, (AttributeError, KeyError, TypeError, NameError))
            self.interrupted('CODE_FIX_REQUIRED' if defect else 'SEGMENT_INTERRUPTED_' + type(error).__name__.upper(),
                             'executor' if defect else 'unknown', True)
        finally:
            if tools.pending:                    # also on cancellation: never leave it looking unresolved-but-idle
                tools.settle_pending()
        self.conclude(started)
        return {key: value for key, value in evidence.items() if key != 'catalog'}

    # ----- the Doer ---------------------------------------------------------------------------

    def load_guidance(self):
        self.skill = learning.load_skill()
        self.strategy = learning.load_generic_strategy()
        if self.required_strategy is not None and self.strategy.digest != self.required_strategy:
            raise V2Stop('SEGMENT_RECOVERY_STRATEGY_CHANGED', owner='authorization')
        self.use_strategy(self.strategy)

    def use_strategy(self, strategy):
        self.strategy = strategy
        self.evidence.update(skill_sha256=self.skill.digest, strategy_sha256=strategy.digest,
                             strategy_version=strategy.metadata['version'])
        suffix = f'-{self.round + 1}' if self.round else ''
        for name, snapshot in (('SKILL', self.skill), ('strategy', strategy)):
            self.directory.joinpath(f'loaded-{name}{suffix}.md').write_bytes(snapshot.content.encode('utf-8'))
        self.trace.strategy_version = strategy.digest
        learning.record_loaded(strategy, self.trace)

    async def work(self):
        """Doer, then at most one Teacher round in the same session, then a second Doer."""
        from browser.capabilities import BrowserCapabilities

        tools, trace = self.tools, self.trace
        tools.capabilities = BrowserCapabilities(self.browser, tools)
        budget = InferenceBudget(max_requests=DOER_REQUESTS, max_input_tokens=DOER_INPUT_TOKENS,
                                 max_output_tokens=DOER_OUTPUT_TOKENS, reconcile_reported_usage=True)
        model = openai_model('doer', self.settings, trace, budget, max_output_tokens=1536)
        restrict_harness(model)
        while True:
            self.mark = len(trace.events)
            try:
                await self.run_doer(model, budget)
            except Exception as error:
                self.doer_failed(error)
            refusal = session_recovery.refusal(tools, used=bool(self.round))
            if session_recovery.stuck(tools.stop):
                trace.agent_event('segment_session_recovery', role='controller', refusal=refusal)
            if refusal:
                return
            self.round = 1
            self.evidence['session_recovery'] = {'stop': tools.stop['code'], 'resumed': False}
            self.describe(tools.stop)
            self.seal()
            try:
                review = await asyncio.wait_for(self.review(), session_recovery.TEACHER_SECONDS)
            except Exception as error:
                review = {'status': 'SEGMENT_TEACHER_INTERRUPTED', 'error': type(error).__name__}
            trace.agent_phase = 'segment_campaign'
            self.evidence['session_recovery']['teacher'] = review.get('status')
            self.evidence['session_review'] = summary(review)
            self.keep_review()
            strategy = session_recovery.new_strategy(review, self.strategy, learning.load_generic_strategy)
            if strategy is None or not await session_recovery.reopen(tools):
                return
            self.use_strategy(strategy)
            self.evidence['session_recovery'].update(resumed=True, strategy_sha256=strategy.digest)
            print('[SEGMENT] Teacher guidance accepted; a fresh Doer continues in the same session', flush=True)

    def keep_review(self):
        path = self.directory / 'segment-teacher-review.json'
        if path.exists():
            path.replace(path.with_name('segment-teacher-review-in-session.json'))

    async def run_doer(self, model, budget):
        from learning.doer_context import StageGuidance

        tools, trace = self.tools, self.trace
        operations = frozenset(tool.name for tool in tools.registered_tools())
        trace.agent_event('segment_campaign_doer_invoked', role='controller', route=self.route, goal=self.goal,
                          round=self.round + 1, strategy_sha256=self.strategy.digest,
                          strategy_version=self.strategy.metadata['version'])
        prompt = doer.prompt(self.payload, route=self.route, list_id=self.job.state().list_id,
                             description=self.description, skill=self.skill, strategy=self.strategy, goal=self.goal)
        config = {'configurable': {'thread_id': f'{trace.run_id}-segment-{self.round + 1}'}, 'recursion_limit': 600}
        async with open_step(tools, StepTools('doer', tools.mcp_scope_stage, operations), task_doer=True) as client:
            available = client.agent_tools(operations, image_content=False)
            self.catalog = {name: {'description': tool.description, 'schema': tool.inputSchema}
                            for name, tool in client.tools.items()}
            guidance = StageGuidance(strategy=self.strategy, learning=learning, slug='segment',
                                     stage_of=lambda: tools.stage, trace=trace, directory=self.directory,
                                     knowledge_store=learning.no_shared_knowledge(), stage_fields=self.stage_fields)
            permission = PermissionMiddleware({tool.name for tool in available}, trace, budget, False,
                                              max_tool_calls=240)
            agent = create_deep_agent(model=model, tools=available, backend=StateBackend(), subagents=[],
                                      middleware=[guidance, doer.SegmentCompletion(tools), permission],
                                      checkpointer=InMemorySaver(), name='segment_doer', system_prompt=prompt)
            self.evidence['task_doer_invoked'] = True
            print(f'[SEGMENT DOER] Started | route {self.route} | goal {self.goal}', flush=True)
            with tracing_context(enabled=False):
                await agent.ainvoke({'messages': [HumanMessage(content='Start the approved segment work.')]}, config)
                if not tools.goal_reached and not tools.stop and not tools.pending:
                    await agent.ainvoke({'messages': [HumanMessage(content=(
                        'The work is not finished. Continue from the current state while a distinct supported approach '
                        'remains; otherwise report what is unresolved.'))]}, config)

    def doer_failed(self, error):
        """The Doer's own loop raised. A stop the tools recorded is the cause; otherwise name one."""
        tools = self.tools
        if tools.stop or tools.goal_reached:
            return
        if isinstance(error, V2Stop):
            tools.halt(error.code, error.owner, error.unsafe)
        elif str(error) in BUDGET_STOPS:
            tools.halt(str(error), 'doer', False)
        elif isinstance(error, (AttributeError, KeyError, TypeError, NameError)):
            tools.halt('CODE_FIX_REQUIRED', 'executor', True)
        else:
            tools.halt('SEGMENT_DOER_INTERRUPTED', 'unknown', True)

    def interrupted(self, code, owner, unsafe):
        if not self.tools.stop:
            self.tools.halt(code, owner, unsafe)

    # ----- what happened ----------------------------------------------------------------------

    def describe(self, failure):
        tools = self.tools
        state = self.job.state()
        self.evidence.update(
            status=failure['code'] if failure else self.success(), failure=failure,
            last_verified_step=tools.stage_progress or self.evidence['last_verified_step'],
            field_readback=tools.observer.last, dispatch_uncertain=bool(tools.pending),
            name_check=tools.observer.verdict, list_found=tools.observer.established.get('final_list'),
            job_state=jobs.settle(state), list_id=state.list_id, warnings=list(tools.warnings),
            task_doer_usage=request_usage(self.trace, self.usage_start, role='doer'))

    def success(self):
        if self.route not in jobs.WRITING_ROUTES:
            return results.RECONCILED
        return {GOAL_COMPLETE: results.UPLOAD_ACCEPTED, GOAL_LIST: results.LIST_READY}.get(
            self.goal, results.READ_ONLY_VERIFIED)

    def conclude(self, started):
        tools, evidence = self.tools, self.evidence
        failure = tools.stop
        accepted = self.job.state().name in (jobs.SUBMITTED, jobs.COMPLETE)
        if tools.goal_reached or 'reconciliation' in evidence:
            failure = None
        elif accepted and self.route in jobs.WRITING_ROUTES:
            # Netcore took the upload; whatever happened after that does not undo it.
            tools.warnings.append('the final check was not finished: ' + str((failure or {}).get('code')))
            failure = None
        elif failure is None:
            failure = tools.halt('SEGMENT_GOAL_NOT_REACHED', 'doer', False)
        self.describe(failure)
        evidence['campaign_doer_seconds'] = round(monotonic() - started, 3)
        self.seal()
        print('[SEGMENT] ' + evidence['status'], flush=True)

    def seal(self):
        """Application of the loaded strategy, then the evidence the Teacher reviews. Never contact data."""
        from learning.run_metrics import campaign_metrics

        evidence = self.evidence
        evidence['campaign_metrics'] = campaign_metrics(self.trace.events)
        if evidence['task_doer_invoked']:
            view = SimpleNamespace(events=self.trace.events[self.mark:], run_id=self.trace.run_id,
                                   agent_event=self.trace.agent_event)
            try:
                evidence['guidance_application'] = learning.record_application(self.strategy, view)
            except (OSError, ValueError) as error:
                evidence['guidance_application'] = {'error': type(error).__name__}
        try:
            self.sealed = json.dumps({**evidence, 'events': self.tools.events, 'catalog': self.catalog,
                                      'document_coherence': self.tools.observer.coherence}, indent=2).encode('utf-8')
            self.directory.joinpath(EVIDENCE_FILE).write_bytes(self.sealed)
            evidence['attempt_evidence_sha256'] = sha(self.sealed)
        except (OSError, TypeError, ValueError) as error:
            self.sealed = None
            evidence['capture_error'] = type(error).__name__

    # ----- the Teacher ------------------------------------------------------------------------

    def full_catalog(self):
        """The tools of this run, plus the saving tools it withheld: the strategy describes every route, so a
        revision must be checked against all of them."""
        withheld = {name: {'description': text + ' Not available in this run.', 'schema': {}}
                    for name, text in learning.SAVING_TOOLS.items() if name not in self.catalog}
        return {**self.catalog, **withheld}

    async def review(self):
        """Verified work and stops no strategy can fix only update procedure statuses; the rest goes to the Teacher."""
        from modules.sms.review import review_generic_campaign

        if not self.sealed:
            return {'status': 'SEALED_EVIDENCE_UNAVAILABLE'}
        if (self.directory / EVIDENCE_FILE).read_bytes() != self.sealed:
            return {'status': 'SEALED_EVIDENCE_CHANGED'}
        sealed = json.loads(self.sealed)
        if not sealed['task_doer_invoked']:
            return {'status': 'NOT_RUN_NO_DOER'}
        failure = sealed.get('failure') or {}
        exercises = (sealed.get('guidance_application') or {}).get('exercises', [])
        start = len(self.trace.model_diagnostics)
        if not failure or failure.get('owner') in NOT_TAUGHT:
            update = None
            if exercises:
                document, statuses = learning.strategy_document(self.strategy)
                statuses = learning.merge_statuses(document, statuses, exercises, document)
                update = learning.save_revision(
                    self.trace, self.task_digest, document, parent=self.strategy, statuses=statuses,
                    review_sha256=None, retired=[], source='OBSERVER_STATUS_UPDATE',
                    evidence_refs=[ref for row in exercises for ref in (*row['action_refs'], row['readback_ref']) if ref])
            result = {'status': 'NOT_RUN_VERIFIED' if not failure else 'NOT_RUN_' + failure['owner'].upper(),
                      'procedure_exercises': exercises}
        else:
            settings = replace(self.settings, teacher_input=self.settings.sms_teacher_input)
            requests = settings.teacher_requests
            budget = InferenceBudget(
                max_requests=requests, role_limits={'doer': 0, 'teacher': requests, 'observer': 0},
                max_input_tokens=requests * settings.teacher_input,
                max_output_tokens=requests * max(settings.teacher_output, settings.sms_teacher_output),
                reconcile_reported_usage=True)
            readback = sealed.get('field_readback') or {}
            stage = readback.get('stage') or self.tools.stage
            stage = stage if stage in contract.STAGES else 'setup'
            events = [row['agent_execution'] for row in self.trace.events[self.mark:] if 'agent_execution' in row]
            spec = ledger_spec(self.stage_fields)
            gap = 'SEGMENT_SCREENSHOTS_ARE_NOT_TAKEN'
            ledger = build_ledger(events, spec, final_readback=readback, capture_gaps=[gap],
                                  dispatch_uncertain=bool(sealed.get('dispatch_uncertain')))
            catalog = self.full_catalog()
            result = await review_generic_campaign(
                self.trace, settings, budget, self.directory, task_digest=self.task_digest, strategy=self.strategy,
                failure=failure, learning=learning, objective=self.objective, captured={
                    'events': events, 'ledger': ledger, 'field_outcomes': field_outcomes(events, **spec.kwargs()),
                    'deterministic_findings': ledger['findings'],
                    'observations': {'terminal': None, 'capture_gaps': [gap], stage: readback},
                    'catalogs': {name: catalog for name in contract.STAGES},
                    'payload': contract.teacher_payload(self.payload, route=self.route),
                    'exercises': exercises, 'crops': {}, 'stage': stage, 'attempt_sha256': sha(self.sealed)})
            update = result.get('working_strategy')
        if update:
            result['strategy'] = {'version': update['version'], 'sha256': update['content_sha256']}
        result['usage'] = request_usage(self.trace, start, role='teacher')
        return result


def summary(review):
    """The part of a Teacher review that is kept in reports."""
    return {key: review.get(key) for key in ('status', 'classification', 'strategy', 'error', 'working_strategy_status',
                                             'usage') if review.get(key) is not None}


# ----- one attempt, and whether another may follow ---------------------------------------------

def retry_blockers(report, state):
    """Why a fresh attempt may not follow by itself (empty: it may). The journal has the last word."""
    failure, review = report.get('failure') or {}, report.get('review') or {}
    update = review.get('working_strategy') or {}
    conditions = {
        'FINISHED': report.get('status') in results.SUCCESS,
        'BROWSER_CLEANUP_UNCONFIRMED': report.get('cleanup') != CLEAN,
        'JOB_ROUTE_NOT_AUTOMATIC': jobs.route(state)[0] not in jobs.WRITING_ROUTES,
        'STOP_NOT_RETRY_SAFE': failure.get('retry_safe') is not True or bool(report.get('dispatch_uncertain')),
        'STOP_NOT_TAUGHT': failure.get('owner') in NOT_TAUGHT,
        'CODE_FIX_REQUIRED': 'CODE_FIX_REQUIRED' in (failure.get('code'), review.get('classification')),
        'NO_VALIDATED_NEW_STRATEGY': not teacher_guidance(review) or not report.get('strategy_sha256')
            or update.get('parent_sha256') != report.get('strategy_sha256'),
    }
    return [name for name, blocked in conditions.items() if blocked]


async def perform(args, attempt, number):
    """Login, the attempt, cleanup, and the Teacher review after the browser is closed."""
    from modules.rcs.workflow import startup_handoff
    from modules.whatsapp.workflow import run_human_assisted

    handoff = startup_handoff(args, PROFILE)
    handoff.autonomous_campaign = True
    handoff.launch_grant = CampaignLaunchGrant.from_args(
        args, channel='segment', digest=attempt.digest, attempt_id=attempt.attempt_id)
    print(f'[ATTEMPT] {number} | job {attempt.job.job_id} | route {attempt.route} | goal {attempt.goal}', flush=True)
    try:
        outcome = await run_human_assisted(handoff, after_dashboard_handoff=attempt)
    except ConfigurationError:
        raise
    except Exception as error:                   # the job's journal already says what may have been saved
        outcome = {'status': 'SEGMENT_RUN_FAILED', 'cleanup': None, 'failure': {
            'code': getattr(error, 'code', None) or 'SEGMENT_RUN_FAILED_' + type(error).__name__.upper(),
            'owner': getattr(error, 'owner', 'unknown'), 'retry_safe': False}}
    evidence = outcome.get('dashboard_handoff_evidence') or {}
    report = {key: outcome.get(key) for key in ('run_id', 'status', 'cleanup', 'elapsed_seconds', 'login_doer_usage',
                                                'artifact_directory', 'login_verification')}
    # Identities come from this process, not from the redacted run summary.
    report.update(getattr(attempt, 'evidence', None) or evidence)
    report.setdefault('attempt_id', attempt.attempt_id)
    report.update(route=attempt.route, goal=attempt.goal, cleanup=outcome.get('cleanup'),
                  failure=report.get('failure') or (None if report.get('status') in results.SUCCESS
                                                    else outcome.get('failure')))
    if attempt.usage_start is not None:
        report['login_doer_usage'] = request_usage(attempt.trace, stop=attempt.usage_start, role='doer')
    review = {'status': 'NOT_RUN'}
    if attempt.tools is not None and outcome.get('cleanup') == CLEAN:
        try:
            review = await asyncio.wait_for(attempt.review(), session_recovery.TEACHER_SECONDS)
        except Exception as error:
            review = {'status': 'SEGMENT_TEACHER_INTERRUPTED', 'error': type(error).__name__}
    elif attempt.tools is not None:
        report.setdefault('warnings', []).append('the browser cleanup was not confirmed')
    report['review'] = review
    report['teacher_review'] = summary(review)
    return report


class Attempts(TypedDict):
    attempts: list[dict]


async def run_attempts(one_attempt, limit, state_of):
    """Up to ``limit`` fresh attempts, each only after a validated new strategy. ``one_attempt(number, previous)``."""
    async def attempt(state):
        previous = state['attempts'][-1] if state['attempts'] else None
        return {'attempts': [*state['attempts'], await one_attempt(len(state['attempts']) + 1, previous)]}

    def following(state):
        last = state['attempts'][-1]
        # A reconciliation that proved what happened lets the same command go on with the work it was started for.
        reconciled = last.get('status') == results.RECONCILED and jobs.route(state_of())[0] in jobs.WRITING_ROUTES and (
            last.get('cleanup') == CLEAN)
        blockers = [] if reconciled else retry_blockers(last, state_of())
        last['retry'] = {'eligible': not blockers, 'blockers': blockers}
        return 'attempt' if not blockers and len(state['attempts']) < limit else END

    graph = StateGraph(Attempts)
    graph.add_node('attempt', attempt)
    graph.add_edge(START, 'attempt')
    graph.add_conditional_edges('attempt', following, {'attempt': 'attempt', END: END})
    return (await graph.compile().ainvoke({'attempts': []}))['attempts']


# ----- commands --------------------------------------------------------------------------------

def refuse(message):
    raise ConfigurationError(message)


def require_live(args, *, upload):
    if not (args.authorized_live and args.authorized_inference and args.autonomous_campaign):
        refuse('This needs --autonomous-campaign --authorized-live --authorized-inference')
    if upload and not args.accept_segment_upload:
        refuse('This run saves in Netcore: it also needs --accept-segment-upload')
    args.segment_scope = SEGMENT_UPLOAD_SCOPE if upload else SEGMENT_READ_ONLY_SCOPE


def input_options(args, payload):
    return {'s3_uri': args.s3_uri or payload.get('s3_uri'), 'allow_blank_sha256': args.allow_blank_sha256}


def check_size(prepared):
    if prepared.size > MAX_AGENT_CSV_BYTES:
        raise InputRefused('SEGMENT_CSV_TOO_LARGE_FOR_AGENT',
                           f'the agent can send at most {MAX_AGENT_CSV_BYTES} bytes')


async def prepare(args):
    """Download and check the CSV, and print what the operator approves. No browser, no model."""
    payload, payload_sha256 = contract.load_payload(args.payload)
    async with prepared_input(**input_options(args, payload)) as found:
        print(json.dumps({
            'list_name': payload['list_name'], 'rows': found.rows, 'size_bytes': found.size,
            'payload_sha256': payload_sha256, 'csv_sha256': found.sha256,
            'approve_payload_sha256': contract.approval_digest(payload_sha256, found.sha256),
            'columns_with_blank_cells': list(found.blank_cells), 'warnings': list(found.warnings),
            'small_enough_for_the_agent': found.size <= MAX_AGENT_CSV_BYTES}, indent=2), flush=True)


def job_view(job):
    rows = job.rows()
    state = jobs.derive(rows)
    route, reason = jobs.route(state)
    return {'job': job.job_id, 'list_name': state.facts.get('list_name'), 'state': jobs.settle(state),
            'next_route': route, 'reason': reason, 'list_id': state.list_id, 'upload': state.upload,
            'upload_request_id': state.request_id, 'upload_file': state.upload_file,
            'attempts': len(state.attempts), 'journal_lines': len(rows),
            'writes': [{'action': action, 'upload': upload, 'outcome': write.outcome}
                       for (action, upload), write in state.writes.items()],
            'decisions_possible': sorted(name for name, allowed in jobs.DECISIONS.items()
                                         if state.name not in (jobs.CLOSED, jobs.COMPLETE)
                                         and (allowed is None or jobs.settle(state) in allowed))}


def status(args):
    found = [jobs.Job(STATE, args.job)] if args.job else jobs.jobs(STATE)
    views = []
    for job in found:
        try:
            views.append(job_view(job))
        except JobError as error:
            if args.job:
                raise
            views.append({'job': job.job_id, 'error': error.code})
    print(json.dumps(views, indent=2), flush=True)


def decide(args):
    if not args.job or not args.decision or args.journal_lines is None:
        refuse('decide needs --job, --decision, --journal-lines (from status), --by and --reason')
    job = jobs.Job(STATE, args.job)
    if not job.path.exists():
        raise JobError('SEGMENT_JOB_UNKNOWN')
    with job.lock():
        job.decide(args.decision, by=args.by, reason=args.reason, list_id=args.list_id, expect_seq=args.journal_lines)
    print(json.dumps(job_view(job), indent=2), flush=True)


def import_result(args):
    """Open a job from a result of the verified script, so the agent can continue its list."""
    payload, payload_sha256 = contract.load_payload(args.payload)
    if not args.result:
        refuse('import-result needs --result')
    try:
        found = json.loads(Path(args.result).read_bytes())
        if found['schema'] != results.SCHEMA or found['payload_sha256'] != payload_sha256:
            raise ValueError
        made, sent = found['list'], found['upload']
        csv_sha256 = found['input']['csv']['sha256']
        list_state, upload_state = made['state'], sent['state']
        list_id = made['id']
    except (OSError, ValueError, KeyError, TypeError):
        refuse('The result file cannot be read, or it belongs to a different payload')
    if list_state not in ('created', 'possible') or upload_state not in ('none', 'file_sent', 'submitted', 'possible'):
        refuse('The script saved nothing; start a normal run instead')
    if upload_state != 'none' and (list_state != 'created' or not list_id):
        refuse('The script uploaded a file but its result names no list ID; check Netcore by hand')
    digest = contract.approval_digest(payload_sha256, csv_sha256)
    if args.approve_payload_sha256 != digest:
        refuse('Approve exactly this payload and CSV: --approve-payload-sha256 ' + digest)
    job, created = jobs.open_job(STATE, tenant=contract.TENANT, list_name=payload['list_name'],
                                 payload_sha256=payload_sha256, csv_sha256=csv_sha256, approval=digest,
                                 imported_from='script')
    with job.lock():
        if job.state().writes:
            raise JobError('SEGMENT_JOB_ALREADY_STARTED')

        def record(action, outcome):
            job.claim(action)
            job.dispatched(action)
            job.resolve(action, outcome, source='script_result')

        job.attempt(uuid4(), executor='script', route=jobs.ROUTE_CREATE)
        record(jobs.CREATE, 'verified' if list_state == 'created' and list_id else 'uncertain')
        if list_id and list_state == 'created':
            job.list_verified(str(list_id), 'script_result')
        if upload_state != 'none':
            # The script's file keeps its own name, so Contact logs cannot identify it by name: none is recorded.
            record(jobs.UPLOAD, 'uncertain' if upload_state == 'file_sent' else 'verified')
        if upload_state in ('submitted', 'possible'):
            record(jobs.OPTIONS, 'verified')
            record(jobs.SUBMIT, 'verified' if upload_state == 'submitted' else 'uncertain')
        if sent.get('request_id'):
            job.set_request_id(str(sent['request_id']))
    print(json.dumps(job_view(job), indent=2), flush=True)


def finish(args, *, mode, started_at, job=None, reports=(), code=None, **facts):
    """Write the result document, print the outcome, and end with its exit code."""
    state = job.state() if job is not None else None
    report = reports[-1] if reports else facts.pop('report', None) or {}
    code = results.exit_code(report, state) if code is None else code
    document = results.build(code=code, mode=mode, started_at=started_at, job=job, state=state, report=report, **facts)
    path = Path(args.result_file) if args.result_file else STATE / 'results' / (
        f'{started_at[:19].replace(":", "")}-{job.job_id if job else "none"}.json')
    results.write(path, document)
    failure = document['failure'] or {}
    print(f'[RESULT] {document["status"]} | {report.get("status")} | exit {code}', flush=True)
    if failure:
        print(f'[RESULT] Failure {failure.get("code")} | owner {failure.get("owner")}', flush=True)
    if state is not None:
        route, reason = jobs.route(state)
        print(f'[JOB] {job.job_id} | {jobs.settle(state)} | next {route}: {reason}', flush=True)
    for warning in document['warnings']:
        print(f'[WARNING] {warning}', flush=True)
    for note in reports:
        print(f'[EVIDENCE] {note.get("artifact_directory")}', flush=True)
    print(f'[RESULT FILE] {path}', flush=True)
    usage(reports)
    if code:
        raise SystemExit(code)


def usage(reports):
    from app.console import print_token_table
    from modules.rcs.workflow import sum_usage, usage_rows

    rows = []
    for report in reports:
        in_session = (report.get('session_review') or {}).get('usage')
        view = {**report, 'teacher_review': {'status': (report.get('review') or {}).get('status', 'NOT_RUN')},
                'teacher_usage': (report.get('review') or {}).get('usage')}
        rows += usage_rows(view)
        if in_session:
            rows += usage_rows({**view, 'login_doer_usage': {'requests': 0}, 'task_doer_invoked': False,
                                'teacher_review': {'status': 'ANALYZED'}, 'teacher_usage': in_session})
    if rows:
        totals = [sum_usage([row for row in rows if row['role'] == role], role)
                  for role in ('Login Doer', 'Campaign Doer', 'Observer', 'Teacher')]
        print_token_table([*totals, sum_usage(totals)], title='Segment provider usage')


@asynccontextmanager
async def input_for(args, payload, job, csv_sha256, *, needed):
    if not needed:
        yield None
        return
    async with prepared_input(**input_options(args, payload), name=upload_name(job.job_id, job.state().upload),
                              expect_sha256=csv_sha256) as prepared:
        check_size(prepared)
        yield prepared


async def run_job(args):
    """CREATE or CONTINUE, or the reading the job needs first."""
    started_at = results.now()
    payload, payload_sha256 = contract.load_payload(args.payload)
    goal = {'complete': GOAL_COMPLETE, 'list': GOAL_LIST}[args.stop_after]
    digest = contract.approval_digest(payload_sha256, args.csv_sha256)
    if args.approve_payload_sha256 != digest:
        refuse('--approve-payload-sha256 is not the approval of this payload and CSV (see: segment prepare)')
    known = jobs.job_for_name(STATE, contract.TENANT, payload['list_name'])
    route, reason = jobs.route(known.state()) if known else (jobs.ROUTE_CREATE, 'no job exists for this list yet')
    print(json.dumps({'command': 'segment run', 'list_name': payload['list_name'], 'stop_after': args.stop_after,
                      'job': known.job_id if known else None, 'route': route, 'reason': reason,
                      'attempts': args.attempts}, indent=2), flush=True)
    if not args.check_only:
        require_live(args, upload=True)
    from modules.rcs.workflow import startup_handoff, validate_startup_configuration

    validate_startup_configuration(startup_handoff(args, PROFILE))
    learning.load_generic_strategy()
    learning.load_skill()
    if args.check_only:
        return
    # Also refuses an expired or malformed grant before anything is recorded.
    CampaignLaunchGrant.from_args(args, channel='segment', digest=digest, attempt_id=uuid4())
    if route == jobs.ROUTE_NONE:
        refuse('Nothing to do: ' + reason)
    if route == jobs.ROUTE_APPROVAL:
        refuse('A decision is needed first: ' + reason)
    facts = dict(payload=payload, payload_sha256=payload_sha256, csv_sha256=args.csv_sha256)
    job, _ = jobs.open_job(STATE, tenant=contract.TENANT, list_name=payload['list_name'], payload_sha256=payload_sha256,
                           csv_sha256=args.csv_sha256, approval=digest, allow_same_file=args.allow_same_file)
    reports, last_input = [], [None]
    with job.lock():
        if goal == GOAL_LIST and job.state().list_id:
            refuse('The list already exists; --stop-after list applies only to a new list')

        async def one_attempt(number, previous):
            try:
                report = await fresh_attempt(number, previous)
            except (V2Stop, InputRefused, ConfigurationError) as error:
                if previous is None:
                    raise
                report = {'status': 'SEGMENT_ATTEMPT_NOT_STARTED', 'cleanup': None, 'failure': {
                    'code': getattr(error, 'code', None) or str(error), 'owner': 'authorization', 'retry_safe': False}}
            reports.append(report)
            return report

        async def fresh_attempt(number, previous):
            current = jobs.route(job.state())[0]
            writing = current in jobs.WRITING_ROUTES
            async with input_for(args, payload, job, args.csv_sha256,
                                 needed=writing and goal == GOAL_COMPLETE) as prepared:
                last_input[0] = prepared or last_input[0]
                attempt = SegmentAttempt(
                    payload=payload, digest=digest, task_digest=payload_sha256, job=job, route=current,
                    goal=goal if writing else GOAL_READ_ONLY, attempt_id=uuid4(), prepared=prepared)
                args.segment_scope = attempt.scope
                update = ((previous or {}).get('review') or {}).get('working_strategy') or {}
                attempt.required_strategy = update.get('content_sha256') if previous and not (
                    previous.get('status') in results.SUCCESS) else None
                return await perform(args, attempt, number)

        try:
            await run_attempts(one_attempt, args.attempts, job.state)
        except (KeyboardInterrupt, asyncio.CancelledError):
            finish(args, mode=args.stop_after, started_at=started_at, job=job, code=130, csv=last_input[0],
                   reports=reports, **facts)
        finish(args, mode=args.stop_after, started_at=started_at, job=job, reports=reports, csv=last_input[0], **facts)


async def run_reconcile(args):
    """Read Netcore for one job, or verify its accepted upload. Saves nothing."""
    started_at = results.now()
    if not args.job:
        refuse('reconcile needs --job')
    require_live(args, upload=False)
    job = jobs.Job(STATE, args.job)
    state = job.state()
    payload, payload_sha256 = contract.load_payload(args.payload)
    if payload_sha256 != state.facts.get('payload_sha256') or args.approve_payload_sha256 != state.facts.get('approval'):
        refuse('The payload or its approval is not the one this job was opened with')
    with job.lock():
        route, reason = jobs.route(job.state())
        if route not in (jobs.ROUTE_RECONCILE, jobs.ROUTE_VERIFY):
            refuse('Nothing to reconcile: ' + reason)
        attempt = SegmentAttempt(payload=payload, digest=args.approve_payload_sha256, task_digest=payload_sha256,
                                 job=job, route=route, goal=GOAL_READ_ONLY, attempt_id=uuid4())
        report = await perform(args, attempt, 1)
        finish(args, mode='reconcile', started_at=started_at, job=job, reports=[report], payload=payload,
               payload_sha256=payload_sha256, csv_sha256=state.facts.get('csv_sha256'))


async def run_read_only(args):
    """Let the Doer work on the real pages with every saving tool withheld. Uses a throw-away journal, so it
    reserves no list name; what it learns is kept."""
    started_at = results.now()
    payload, payload_sha256 = contract.load_payload(args.payload)
    if args.approve_payload_sha256 != payload_sha256:
        refuse('--approve-payload-sha256 must be the SHA-256 of the payload file: ' + payload_sha256)
    require_live(args, upload=False)
    with TemporaryDirectory(prefix='segment-read-only-') as folder:
        job, _ = jobs.open_job(folder, tenant=contract.TENANT, list_name=payload['list_name'],
                               payload_sha256=payload_sha256, csv_sha256='0' * 64, approval=payload_sha256)
        with job.lock():
            route = jobs.ROUTE_CREATE
            if args.list_id:                     # look at an existing empty list instead of a new one
                for step in (job.claim, job.dispatched):
                    step(jobs.CREATE)
                job.resolve(jobs.CREATE, 'verified', source='read_only_run')
                job.list_verified(args.list_id, 'operator')
                route = jobs.ROUTE_CONTINUE
            attempt = SegmentAttempt(payload=payload, digest=payload_sha256, task_digest=payload_sha256, job=job,
                                     route=route, goal=GOAL_READ_ONLY, attempt_id=uuid4())
            report = await perform(args, attempt, 1)
            finish(args, mode='read-only', started_at=started_at, reports=[report], payload=payload,
                   payload_sha256=payload_sha256)


async def run(args):
    command = {'prepare': prepare, 'run': run_job, 'read-only': run_read_only, 'reconcile': run_reconcile,
               'status': status, 'decide': decide, 'import-result': import_result}[args.action]
    try:
        if args.action in ('prepare', 'run', 'read-only', 'reconcile', 'import-result') and not args.payload:
            refuse('--payload is required')
        if args.action == 'run' and not (args.csv_sha256 and args.approve_payload_sha256):
            refuse('run needs --csv-sha256 and --approve-payload-sha256 (see: segment prepare)')
        if asyncio.iscoroutinefunction(command):
            await command(args)
        else:
            command(args)
    except (JobError, InputRefused, PayloadError, ConfigurationError, V2Stop) as error:
        code, text = getattr(error, 'code', None), str(error)
        print('[REFUSED] ' + (f'{code}: {text}' if code and code != text else text), flush=True)
        raise SystemExit(2) from None
