"""The segment tools against a pretend Netcore: routes, single saves, refusals and reconciliation."""
import tempfile
import unittest

from modules.segment import job as jobs, reconcile
from segment_site import LIST_ID, PAYLOAD, Site, call, fast, make_tools, open_job, to_drawer, to_end, to_list


class Case(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.job = open_job(folder.name)
        held = self.job.lock()
        held.__enter__()
        self.addCleanup(held.__exit__, None, None, None)

    def route(self):
        return jobs.route(self.job.state())[0]

    async def created(self, site):
        """A first run that stops after the list exists, as in the planned acceptance."""
        async with fast(site):
            tools = make_tools(site, self.job, route='CREATE', goal='list')
            await to_list(site, tools)
        return tools


class HappyPath(Case):
    async def test_one_run_creates_and_uploads_once(self):
        site = Site()
        async with fast(site):
            tools = make_tools(site, self.job, route='CREATE')
            for result in [*await to_list(site, tools), *await to_end(site, tools)]:
                self.assertTrue(result['ok'], result)
        self.assertEqual(site.saves, ['create', 'upload', 'options', 'submit'])
        self.assertTrue(tools.goal_reached)
        state = self.job.state()
        self.assertEqual((state.name, state.list_id, state.request_id), (jobs.COMPLETE, LIST_ID, '700001'))

    async def test_two_runs_share_one_list_and_one_submission(self):
        site = Site()
        first = await self.created(site)
        self.assertTrue(first.goal_reached)
        self.assertIsNone(first.stop)
        self.assertEqual((site.saves, self.job.state().name, self.route()), (['create'], jobs.LIST_READY, 'CONTINUE'))
        async with fast(site):
            second = make_tools(site, self.job, route='CONTINUE')
            for result in [*await to_drawer(site, second), *await to_end(site, second)]:
                self.assertTrue(result['ok'], result)
        self.assertEqual(site.saves, ['create', 'upload', 'options', 'submit'])
        self.assertEqual((self.job.state().name, self.job.state().list_id), (jobs.COMPLETE, LIST_ID))

    async def test_a_lost_final_check_is_only_a_warning(self):
        site = Site()
        async with fast(site):
            tools = make_tools(site, self.job, route='CREATE')
            await to_list(site, tools)
            for name in ('upload_segment_csv', 'save_upload_options', 'submit_segment_upload'):
                await call(tools, name)
            site.lists = {}
            await call(tools, 'advance_segment')
        self.assertTrue(tools.goal_reached and tools.warnings)
        self.assertEqual((self.job.state().name, self.route()), (jobs.SUBMITTED, 'VERIFY'))


class Uncertain(Case):
    async def test_a_lost_create_answer_is_never_repeated(self):
        site = Site(lose={'create'})
        async with fast(site):
            tools = make_tools(site, self.job, route='CREATE')
            result = (await to_list(site, tools))[3]
        self.assertEqual((result['code'], result['terminal'], result['retry_safe']),
                         ('SEGMENT_CREATE_UNCERTAIN', True, False))
        self.assertEqual(site.saves, ['create'])
        self.assertEqual(self.route(), 'RECONCILE')
        self.assertEqual(self.job.claimable(jobs.CREATE), 'SEGMENT_ACTION_ALREADY_CLAIMED')

    async def test_every_tool_is_closed_after_a_stop(self):
        site = Site(lose={'create'})
        async with fast(site):
            tools = make_tools(site, self.job, route='CREATE')
            await to_list(site, tools)
            for name in ('create_segment_list', 'advance_segment', 'upload_segment_csv', 'submit_segment_upload'):
                self.assertTrue((await call(tools, name))['terminal'])
        self.assertEqual(site.saves, ['create'])

    async def test_a_file_that_was_sent_needs_a_decision(self):
        site = Site(lose={'upload'})
        async with fast(site):
            tools = make_tools(site, self.job, route='CREATE')
            await to_list(site, tools)
            result = await call(tools, 'upload_segment_csv')
        self.assertEqual(result['code'], 'SEGMENT_UPLOAD_UNCERTAIN')
        self.assertEqual(self.route(), 'NEEDS_DECISION')
        self.job.decide(jobs.ALLOW_REUPLOAD, by='operator', reason='approved')
        self.assertEqual((self.route(), self.job.state().upload), ('CONTINUE', 2))
        self.assertEqual(self.job.state().list_id, LIST_ID)

    async def test_a_lost_submit_answer_leads_to_reading_only(self):
        site = Site(lose={'submit'})
        async with fast(site):
            tools = make_tools(site, self.job, route='CREATE')
            await to_list(site, tools)
            result = (await to_end(site, tools))[2]
        self.assertEqual(result['code'], 'SEGMENT_SUBMIT_UNCERTAIN')
        self.assertEqual((site.saves.count('submit'), self.route()), (1, 'RECONCILE'))

    async def test_a_save_nobody_claimed_stops_the_run(self):
        site = Site()
        async with fast(site):
            tools = make_tools(site, self.job, route='CREATE')
            await call(tools, 'open_segment_lists')
            site.search(PAYLOAD['list_name'])
            for _ in range(2):
                await call(tools, 'observe_segment')
            press = site.press
            site.press = lambda control: (press(control), site.requests.append({'kind': 'create', 'status': 200}))
            result = await call(tools, 'advance_segment')
        self.assertEqual((result['code'], result['owner']), ('SEGMENT_CREATE_UNCERTAIN', 'uncertain_write'))
        self.assertEqual(self.route(), 'RECONCILE')


class Refusals(Case):
    async def test_an_existing_name_is_never_created(self):
        site = Site(existing={'777': 3})
        async with fast(site):
            tools = make_tools(site, self.job, route='CREATE')
            await call(tools, 'open_segment_lists')
            site.search(PAYLOAD['list_name'])
            await call(tools, 'observe_segment')
            result = await call(tools, 'observe_segment')
        self.assertEqual(result['code'], 'SEGMENT_LIST_NAME_IN_USE')
        self.assertEqual((site.saves, self.route()), ([], 'CREATE'))

    async def test_create_needs_the_name_check(self):
        site = Site()
        async with fast(site):
            tools = make_tools(site, self.job, route='CREATE')
            await call(tools, 'open_segment_lists')
            site.page, site.name = 'create', PAYLOAD['list_name']
            result = await call(tools, 'create_segment_list')
        self.assertEqual((result['code'], result['dispatched']), ('SEGMENT_STAGE_NOT_VERIFIED', False))
        self.assertEqual(site.saves, [])

    async def test_netcore_refusing_a_save_ends_the_run(self):
        site = Site(fail={'create': 500})
        async with fast(site):
            tools = make_tools(site, self.job, route='CREATE')
            result = (await to_list(site, tools))[3]
        self.assertEqual(result['code'], 'SEGMENT_CREATE_REJECTED_BY_NETCORE')
        self.assertFalse(result['retry_safe'])
        self.assertEqual(self.route(), 'RECONCILE')

    async def test_a_list_with_users_is_not_filled_again(self):
        site = Site()
        await self.created(site)
        site.lists[LIST_ID] = 5
        async with fast(site):
            tools = make_tools(site, self.job, route='CONTINUE')
            await call(tools, 'open_segment_lists')
            site.search(LIST_ID)
            await call(tools, 'observe_segment')
            result = await call(tools, 'observe_segment')
        self.assertEqual(result['code'], 'SEGMENT_LIST_NOT_EMPTY')

    async def test_another_list_on_the_upload_page_stops_the_run(self):
        site = Site()
        await self.created(site)
        site.shown_list = '99999'
        async with fast(site):
            tools = make_tools(site, self.job, route='CONTINUE')
            result = (await to_drawer(site, tools))[-1]
        self.assertTrue(result['terminal'])
        self.assertEqual(site.saves, ['create'])
        self.assertEqual(self.job.state().list_id, LIST_ID)

    async def test_a_different_mapping_is_never_submitted(self):
        site = Site(mapping_problems=[['EMAIL', 'different']])
        async with fast(site):
            tools = make_tools(site, self.job, route='CREATE')
            await to_list(site, tools)
            await to_end(site, tools)
        self.assertEqual(tools.stop['code'], 'SEGMENT_MAPPING_DIFFERS_FROM_APPROVAL')
        self.assertNotIn('submit', site.saves)

    async def test_continue_never_creates(self):
        site = Site()
        await self.created(site)
        async with fast(site):
            tools = make_tools(site, self.job, route='CONTINUE')
            await call(tools, 'open_segment_lists')
            site.page, site.name = 'create', PAYLOAD['list_name']
            result = await call(tools, 'create_segment_list')
        self.assertFalse(result['ok'])
        self.assertEqual(site.saves, ['create'])

    async def test_limited_goals_withhold_saving_tools(self):
        site = Site()
        for goal, allowed in (('read-only', set()), ('list', {'create_segment_list'})):
            tools = make_tools(site, self.job, route='CREATE', goal=goal)
            names = {tool.name for tool in tools.registered_tools()}
            self.assertEqual(names & {'create_segment_list', 'upload_segment_csv', 'save_upload_options',
                                      'submit_segment_upload'}, allowed)
        async with fast(site):
            tools = make_tools(site, self.job, route='CREATE', goal='read-only')
            await call(tools, 'open_segment_lists')
            self.assertEqual((await call(tools, 'create_segment_list'))['code'],
                             'SEGMENT_SAVING_NOT_PERMITTED_IN_THIS_RUN')


class Reconcile(Case):
    def uncertain_submit(self, file_name='atto.csv'):
        for action in (jobs.CREATE, jobs.UPLOAD, jobs.OPTIONS):
            self.job.claim(action)
            if action == jobs.UPLOAD:
                self.job.set_upload_file(file_name)
            self.job.dispatched(action)
            self.job.resolve(action, 'verified')
            if action == jobs.CREATE:
                self.job.list_verified(LIST_ID, 'test')
        self.job.claim(jobs.SUBMIT)
        self.job.dispatched(jobs.SUBMIT)
        self.job.resolve(jobs.SUBMIT, 'uncertain')

    async def reconcile(self, site):
        async with fast(site):
            tools = make_tools(site, self.job, route='RECONCILE', goal='read-only')
            found = await reconcile.reconcile(tools)
        self.assertEqual(site.saves, [])
        return found['finding']

    async def test_a_processed_entry_for_our_file_proves_the_upload(self):
        self.uncertain_submit()
        site = Site(existing={LIST_ID: 0})
        site.log = [{'request_id': '700001', 'file': True, 'request': False, 'status': 'Completed', 'lists': 1}]
        self.assertEqual(await self.reconcile(site), 'upload_accepted')
        self.assertEqual(self.job.state().request_id, '700001')

    async def test_users_in_the_list_prove_the_upload(self):
        self.uncertain_submit()
        self.assertEqual(await self.reconcile(Site(existing={LIST_ID: 4})), 'upload_accepted')

    async def test_absence_and_weak_evidence_prove_nothing(self):
        self.uncertain_submit()
        for row in (None, {'request_id': '1', 'file': True, 'request': False, 'status': 'Failed', 'lists': 1},
                    {'request_id': '1', 'file': True, 'request': False, 'status': 'Completed', 'lists': 0}):
            site = Site(existing={LIST_ID: 0})
            site.log = [row] if row else []
            self.assertEqual(await self.reconcile(site), 'upload_not_proved')
            self.assertEqual(self.route(), 'RECONCILE')

    async def test_an_uncertain_create_needs_a_person(self):
        self.job.claim(jobs.CREATE)
        self.job.dispatched(jobs.CREATE)
        self.assertEqual(await self.reconcile(Site(existing={LIST_ID: 0})), 'list_found_needs_decision')
        self.assertEqual(self.route(), 'RECONCILE')
        self.job.decide(jobs.ADOPT_LIST, by='operator', reason='checked', list_id=LIST_ID)
        self.assertEqual(self.route(), 'CONTINUE')


if __name__ == '__main__':
    unittest.main()
