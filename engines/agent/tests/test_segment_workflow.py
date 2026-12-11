"""One attempt's outcome, when another may follow, the in-session Teacher round, and the commands."""
import argparse
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import monotonic
from types import SimpleNamespace as NS
from unittest.mock import patch

from modules.segment import contract, job as jobs, result as results, session_recovery, workflow
from modules.segment.cli import add_parser
from segment_site import LIST_ID, PAYLOAD, Site, call, fast, make_tools, open_job, to_list

CLEAN = 'CLOSED_AND_PROFILE_REMOVED'
GUIDANCE = {'status': 'ANALYZED', 'working_strategy': {'status': 'VALIDATED_FOR_USE', 'source': 'TEACHER_GENERIC_REVISION',
                                                       'parent_sha256': 'p' * 64, 'content_sha256': 'n' * 64}}
STUCK = {'code': 'SEGMENT_STUCK_AFTER_TWO_VALID_APPROACHES', 'owner': 'recognition', 'retry_safe': True}


def report(**changes):
    return {'status': STUCK['code'], 'failure': STUCK, 'cleanup': CLEAN, 'review': GUIDANCE,
            'strategy_sha256': 'p' * 64, 'dispatch_uncertain': False, **changes}


class Retry(unittest.TestCase):
    ready = jobs.State(name=jobs.LIST_READY, list_id=LIST_ID)

    def test_only_after_validated_guidance_on_a_safe_stop(self):
        self.assertEqual(workflow.retry_blockers(report(), self.ready), [])
        cases = {
            'FINISHED': (report(status=results.UPLOAD_ACCEPTED), self.ready),
            'BROWSER_CLEANUP_UNCONFIRMED': (report(cleanup='UNCONFIRMED'), self.ready),
            'STOP_NOT_RETRY_SAFE': (report(failure={**STUCK, 'retry_safe': False}), self.ready),
            'STOP_NOT_TAUGHT': (report(failure={**STUCK, 'owner': 'application'}), self.ready),
            'CODE_FIX_REQUIRED': (report(failure={**STUCK, 'code': 'CODE_FIX_REQUIRED'}), self.ready),
            'NO_VALIDATED_NEW_STRATEGY': (report(review={'status': 'ANALYSIS_REJECTED'}), self.ready),
            'JOB_ROUTE_NOT_AUTOMATIC': (report(), jobs.State(name=jobs.UPLOADING)),
        }
        for blocker, (found, state) in cases.items():
            self.assertIn(blocker, workflow.retry_blockers(found, state))
        self.assertIn('NO_VALIDATED_NEW_STRATEGY', workflow.retry_blockers(report(strategy_sha256='other'), self.ready))
        for name in (jobs.SUBMIT_UNCERTAIN, jobs.CREATE_UNCERTAIN, jobs.SUBMITTED, jobs.COMPLETE, jobs.CLOSED):
            self.assertIn('JOB_ROUTE_NOT_AUTOMATIC', workflow.retry_blockers(report(), jobs.State(name=name)))


class Loop(unittest.IsolatedAsyncioTestCase):
    async def run_loop(self, reports, limit, state=jobs.State(name=jobs.LIST_READY, list_id=LIST_ID)):
        seen = []

        async def one(number, previous):
            seen.append((number, previous))
            return dict(reports[number - 1])
        await workflow.run_attempts(one, limit, lambda: state)
        return seen

    async def test_it_stops_at_the_limit_and_on_success(self):
        stuck = report()
        self.assertEqual(len(await self.run_loop([stuck] * 3, 3)), 3)
        self.assertEqual(len(await self.run_loop([stuck] * 3, 1)), 1)
        seen = await self.run_loop([stuck, report(status=results.UPLOAD_ACCEPTED, failure=None)], 3)
        self.assertEqual([number for number, _ in seen], [1, 2])
        self.assertEqual(seen[1][1]['status'], STUCK['code'])

    async def test_it_never_goes_on_by_itself_after_an_uncertain_save(self):
        self.assertEqual(len(await self.run_loop([report()], 3, jobs.State(name=jobs.SUBMIT_UNCERTAIN))), 1)


class Recovery(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.job = open_job(folder.name)
        held = self.job.lock()
        held.__enter__()
        self.addCleanup(held.__exit__, None, None, None)

    def tools(self, **changes):
        values = dict(stop=STUCK, goal_reached=False, pending=None, interacting=False, job=self.job,
                      observer=NS(owned_tab_current=lambda: True),
                      browser=NS(config=NS(timeout_seconds=900), started=monotonic()),
                      launch_grant=NS(expires_at=datetime.now(timezone.utc) + timedelta(minutes=20)))
        return NS(**{**values, **changes})

    def refusal(self, *, used=False, **changes):
        return session_recovery.refusal(self.tools(**changes), used=used)

    def test_when_it_is_allowed(self):
        self.assertIsNone(self.refusal())
        self.assertEqual(self.refusal(used=True), 'ALREADY_USED_IN_THIS_ATTEMPT')
        for stop in (None, {**STUCK, 'owner': 'application'}, {**STUCK, 'retry_safe': False}, {**STUCK, 'code': 'OTHER'}):
            self.assertEqual(self.refusal(stop=stop), 'STOP_NOT_RECOVERABLE_IN_SESSION')
        self.assertEqual(self.refusal(pending='upload'), 'SAVING_ACTION_UNRESOLVED')
        self.assertEqual(self.refusal(observer=NS(owned_tab_current=lambda: False)), 'PAGE_NO_LONGER_OWNED')
        self.assertEqual(self.refusal(browser=NS(config=NS(timeout_seconds=900), started=monotonic() - 600)),
                         'NOT_ENOUGH_TIME_LEFT')
        self.assertEqual(self.refusal(launch_grant=NS(expires_at=datetime.now(timezone.utc) + timedelta(minutes=5))),
                         'NOT_ENOUGH_TIME_LEFT')

    def test_not_with_a_save_unresolved(self):
        self.job.claim(jobs.CREATE)
        self.assertEqual(self.refusal(), 'SAVING_ACTION_UNRESOLVED')
        self.job.dispatched(jobs.CREATE)
        self.assertEqual(self.refusal(), 'SAVING_ACTION_UNRESOLVED')
        self.job.resolve(jobs.CREATE, 'verified')
        self.assertIsNone(self.refusal())

    def test_only_a_validated_child_of_the_loaded_strategy_continues(self):
        loaded, child = NS(digest='p' * 64), NS(digest='n' * 64)
        pick = lambda review, parent=loaded, active=child: session_recovery.new_strategy(review, parent, lambda: active)
        self.assertIs(pick(GUIDANCE), child)
        self.assertIsNone(pick(GUIDANCE, parent=NS(digest='x')))
        self.assertIsNone(pick(GUIDANCE, active=NS(digest='x')))
        self.assertIsNone(pick({**GUIDANCE, 'classification': 'CODE_FIX_REQUIRED'}))
        self.assertIsNone(pick({'status': 'ANALYSIS_UNAVAILABLE'}))
        self.assertIsNone(pick({'working_strategy': {**GUIDANCE['working_strategy'], 'source': 'OBSERVER_STATUS_UPDATE'}}))

    async def test_reopening_clears_the_stop_and_keeps_the_job(self):
        site = Site()
        async with fast(site):
            tools = make_tools(site, self.job, route='CREATE')
            await call(tools, 'open_segment_lists')
            tools.stop = STUCK
            tools.browser.config, tools.browser.started = NS(timeout_seconds=900), monotonic()
            tools.launch_grant.expires_at = datetime.now(timezone.utc) + timedelta(minutes=20)
            self.assertTrue(await session_recovery.reopen(tools))
            self.assertIsNone(tools.stop)
            self.assertEqual(tools.stage, 'setup')
            site.requests.append({'kind': 'create', 'status': 200})
            self.assertFalse(await session_recovery.reopen(tools))      # something saved while nobody was working


class Outcome(Recovery):
    """What an attempt reports, from tools that really ran against the pretend site."""

    def attempt(self, tools, goal='complete', route='CREATE'):
        attempt = workflow.SegmentAttempt(payload=PAYLOAD, digest='c' * 64, task_digest='a' * 64, job=self.job,
                                          route=route, goal=goal, attempt_id='1')
        attempt.tools, attempt.trace, attempt.usage_start, attempt.mark = tools, tools.browser.trace, 0, 0
        attempt.evidence = {'last_verified_step': 'x', 'task_doer_invoked': False}
        attempt.seal = lambda: None
        with patch.object(workflow, 'request_usage', lambda *a, **k: None):
            attempt.conclude(monotonic())
        return attempt.evidence

    async def rounds(self, review, *, second):
        """The real Doer-Teacher-Doer loop; only the two models are replaced."""
        tools = make_tools(Site(), self.job, route='CREATE')
        tools.browser.config, tools.browser.started = NS(timeout_seconds=900), monotonic()
        tools.launch_grant.expires_at = datetime.now(timezone.utc) + timedelta(minutes=20)
        tools.observer.owned_tab_current = lambda: True
        tools.observer.stage = 'setup'
        attempt = workflow.SegmentAttempt(payload=PAYLOAD, digest='c' * 64, task_digest='a' * 64, job=self.job,
                                          route='CREATE', goal='complete', attempt_id='1')
        attempt.tools, attempt.trace, attempt.usage_start, attempt.browser = tools, tools.browser.trace, 0, tools.browser
        attempt.settings, attempt.strategy = None, NS(digest='p' * 64)
        attempt.evidence = {'last_verified_step': 'x', 'task_doer_invoked': False}
        child, seen = NS(digest='n' * 64), []

        async def run_doer(model, budget):
            seen.append(('doer', attempt.strategy.digest[0], tools.browser))
            if len(seen) == 1 or not second:
                tools.stop = STUCK
            else:
                tools.reach_goal()

        async def teacher():
            seen.append(('teacher',))
            return review

        attempt.run_doer, attempt.review = run_doer, teacher
        attempt.seal = attempt.keep_review = lambda: None
        attempt.use_strategy = lambda strategy: setattr(attempt, 'strategy', strategy)
        with patch.object(workflow, 'request_usage', lambda *a, **k: None), \
                patch.object(workflow, 'InferenceBudget', lambda **k: None), \
                patch.object(workflow, 'openai_model', lambda *a, **k: None), \
                patch.object(workflow, 'restrict_harness', lambda model: None), \
                patch.object(workflow, 'summary', lambda review: review), \
                patch.object(workflow.learning, 'load_generic_strategy', lambda: child, create=True), \
                patch('builtins.print'):
            await attempt.work()
        return seen, attempt

    async def test_teacher_guidance_reaches_a_second_doer_in_the_same_session(self):
        seen, attempt = await self.rounds(GUIDANCE, second=True)
        browser = attempt.tools.browser
        self.assertEqual(seen, [('doer', 'p', browser), ('teacher',), ('doer', 'n', browser)])
        self.assertTrue(attempt.tools.goal_reached)
        self.assertIsNone(attempt.tools.stop)
        self.assertTrue(attempt.evidence['session_recovery']['resumed'])

    async def test_there_is_only_one_teacher_round(self):
        seen, attempt = await self.rounds(GUIDANCE, second=False)
        self.assertEqual([row[0] for row in seen], ['doer', 'teacher', 'doer'])
        self.assertEqual(attempt.tools.stop, STUCK)

    async def test_without_validated_guidance_the_session_ends(self):
        seen, attempt = await self.rounds({'status': 'ANALYSIS_UNAVAILABLE'}, second=True)
        self.assertEqual([row[0] for row in seen], ['doer', 'teacher'])
        self.assertFalse(attempt.evidence['session_recovery']['resumed'])

    async def test_outcomes(self):
        site = Site(lose={'create'})
        async with fast(site):
            tools = make_tools(site, self.job, route='CREATE')
            await to_list(site, tools)
        found = self.attempt(tools)
        self.assertEqual((found['status'], found['dispatch_uncertain']), ('SEGMENT_CREATE_UNCERTAIN', True))
        self.assertEqual(results.exit_code(found, self.job.state()), 3)

    async def test_an_accepted_upload_is_a_success_even_if_the_run_then_fails(self):
        site = Site()
        async with fast(site):
            tools = make_tools(site, self.job, route='CREATE')
            await to_list(site, tools)
            for name in ('upload_segment_csv', 'save_upload_options', 'submit_segment_upload'):
                await call(tools, name)
        tools.halt('SEGMENT_SOMETHING', 'browser', True)
        found = self.attempt(tools)
        self.assertEqual(found['status'], results.UPLOAD_ACCEPTED)
        self.assertTrue(found['warnings'])
        self.assertEqual(results.exit_code(found, self.job.state()), 0)

    async def test_stopping_early_is_named(self):
        site = Site()
        async with fast(site):
            tools = make_tools(site, self.job, route='CREATE')
            await call(tools, 'open_segment_lists')
        self.assertEqual(self.attempt(tools)['status'], 'SEGMENT_GOAL_NOT_REACHED')


class Commands(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        state = patch.object(workflow, 'STATE', self.root / 'state')
        state.start()
        self.addCleanup(state.stop)
        self.payload = self.root / 'payload.json'
        self.payload.write_text(json.dumps({key: value for key, value in PAYLOAD.items() if key != 'default_values'}))
        self.payload_sha256 = contract.load_payload(self.payload)[1]
        self.digest = contract.approval_digest(self.payload_sha256, 'b' * 64)

    def args(self, *arguments):
        parser = argparse.ArgumentParser()
        segment = add_parser(parser.add_subparsers(), add_console_verbosity=lambda parser: None)
        segment.add_argument('--autonomous-campaign', action='store_true')
        return parser.parse_args(['segment', *arguments])

    def script_result(self, *, list_state='created', list_id=LIST_ID, upload='none', request_id=None):
        path = self.root / 'result.json'
        path.write_text(json.dumps({'schema': results.SCHEMA, 'payload_sha256': self.payload_sha256,
                                    'input': {'csv': {'sha256': 'b' * 64}},
                                    'list': {'state': list_state, 'id': list_id, 'id_status': 'verified'},
                                    'upload': {'state': upload, 'request_id': request_id}}))
        return self.args('import-result', '--payload', str(self.payload), '--result', str(path),
                         '--approve-payload-sha256', self.digest)

    def route(self):
        return jobs.route(jobs.job_for_name(workflow.STATE, contract.TENANT, PAYLOAD['list_name']).state())[0]

    def test_a_script_result_is_never_read_more_favourably(self):
        for options, route in ((dict(), 'CONTINUE'), (dict(list_id=None), 'RECONCILE'),
                               (dict(list_state='possible', list_id=None), 'RECONCILE'),
                               (dict(upload='file_sent'), 'NEEDS_DECISION'), (dict(upload='possible'), 'RECONCILE'),
                               (dict(upload='submitted', request_id='700001'), 'VERIFY')):
            with self.subTest(**options), tempfile.TemporaryDirectory() as folder, \
                    patch.object(workflow, 'STATE', Path(folder)), patch('builtins.print'):
                workflow.import_result(self.script_result(**options))
                self.assertEqual(self.route(), route)
                with self.assertRaises(jobs.JobError):
                    workflow.import_result(self.script_result(**options))

    def test_import_refusals(self):
        for options in (dict(list_state='none', list_id=None), dict(list_id=None, upload='submitted')):
            with self.assertRaises(workflow.ConfigurationError):
                workflow.import_result(self.script_result(**options))
        self.assertEqual(jobs.jobs(workflow.STATE), [])

    def test_live_commands_need_every_permission(self):
        flags = ['--autonomous-campaign', '--authorized-live', '--authorized-inference']
        for missing in flags:
            with self.assertRaises(workflow.ConfigurationError):
                workflow.require_live(self.args('run', *[flag for flag in flags if flag != missing]), upload=False)
        with self.assertRaises(workflow.ConfigurationError):
            workflow.require_live(self.args('run', *flags), upload=True)
        workflow.require_live(self.args('run', *flags, '--accept-segment-upload'), upload=True)

    def test_decide_is_tied_to_what_the_operator_saw(self):
        job = open_job(workflow.STATE)
        with patch('builtins.print'):
            with self.assertRaises(jobs.JobError):
                workflow.decide(self.args('decide', '--job', job.job_id, '--decision', 'close', '--journal-lines', '9',
                                          '--by', 'me', '--reason', 'x'))
            workflow.decide(self.args('decide', '--job', job.job_id, '--decision', 'close', '--journal-lines', '1',
                                      '--by', 'me', '--reason', 'x'))
        self.assertEqual(jobs.route(job.state())[0], 'NONE')


if __name__ == '__main__':
    unittest.main()
