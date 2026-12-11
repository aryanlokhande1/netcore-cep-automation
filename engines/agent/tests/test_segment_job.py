"""The job journal: routes, single claims, crashes, damage and decisions. Standard library only."""
import json
import multiprocessing
import tempfile
import unittest
from pathlib import Path

from modules.segment import job as jobs

FACTS = {'tenant': 't', 'list_name': 'My List', 'payload_sha256': 'a' * 64, 'csv_sha256': 'b' * 64, 'approval': 'c' * 64}


def try_lock(root, job_id, queue):
    try:
        with jobs.Job(root, job_id).lock():
            queue.put('held')
    except jobs.JobError as error:
        queue.put(error.code)


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.job, created = jobs.open_job(self.root, **FACTS)
        self.assertTrue(created)
        self.held = self.job.lock()
        self.held.__enter__()
        self.addCleanup(self.held.__exit__, None, None, None)

    def refused(self, code, call, *args, **kwargs):
        with self.assertRaises(jobs.JobError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)

    def do(self, action, outcome='verified'):
        self.job.claim(action)
        self.job.dispatched(action)
        if outcome:
            self.job.resolve(action, outcome)
        if action == jobs.CREATE and outcome == 'verified':
            self.job.list_verified('500', 'test')

    def up_to(self, last, outcome='verified'):
        for action in jobs.ACTIONS:
            self.do(action, outcome if action == last else 'verified')
            if action == last:
                return

    def route(self):
        return jobs.route(jobs.Job(self.root, self.job.job_id).state())[0]


class Routes(Case):
    def test_every_stopping_point(self):
        expected = [('CREATE', None, None), ('RECONCILE', jobs.CREATE, None), ('RECONCILE', jobs.CREATE, 'uncertain'),
                    ('RECONCILE', jobs.CREATE, 'rejected'), ('CONTINUE', jobs.CREATE, 'verified'),
                    ('NEEDS_DECISION', jobs.UPLOAD, None), ('NEEDS_DECISION', jobs.UPLOAD, 'uncertain'),
                    ('NEEDS_DECISION', jobs.UPLOAD, 'verified'), ('NEEDS_DECISION', jobs.OPTIONS, 'verified'),
                    ('NEEDS_DECISION', jobs.OPTIONS, None), ('RECONCILE', jobs.SUBMIT, None),
                    ('RECONCILE', jobs.SUBMIT, 'uncertain'), ('VERIFY', jobs.SUBMIT, 'verified')]
        for index, (route, action, outcome) in enumerate(expected):
            with self.subTest(route=route, action=action, outcome=outcome):
                self.held.__exit__(None, None, None)
                self.job, _ = jobs.open_job(self.root, **{**FACTS, 'list_name': f'L{index}', 'csv_sha256': f'{index:064x}'})
                self.held = self.job.lock()
                self.held.__enter__()
                if action:
                    self.up_to(action, outcome)
                self.assertEqual(self.route(), route)

    def test_a_claim_that_was_never_dispatched_can_be_released(self):
        self.job.claim(jobs.CREATE)
        self.job.release(jobs.CREATE)
        self.assertEqual(self.route(), 'CREATE')
        self.job.claim(jobs.CREATE)
        self.job.dispatched(jobs.CREATE)
        self.refused('SEGMENT_ACTION_NOT_OPEN', self.job.release, jobs.CREATE)

    def test_finishing(self):
        self.refused('SEGMENT_JOB_NOT_SUBMITTED', self.job.complete)
        self.up_to(jobs.SUBMIT)
        self.job.complete()
        self.assertEqual(self.route(), 'NONE')
        self.refused('SEGMENT_JOB_FINISHED', self.job.claim, jobs.UPLOAD)


class Claims(Case):
    def test_no_action_is_claimed_twice_or_out_of_order(self):
        self.refused('SEGMENT_LIST_NOT_RECORDED', self.job.claim, jobs.UPLOAD)
        self.do(jobs.CREATE)
        self.refused('SEGMENT_ACTION_ALREADY_CLAIMED', self.job.claim, jobs.CREATE)
        self.refused('SEGMENT_PREVIOUS_ACTION_UNVERIFIED', self.job.claim, jobs.SUBMIT)
        self.do(jobs.UPLOAD, 'uncertain')
        self.refused('SEGMENT_PREVIOUS_ACTION_UNVERIFIED', self.job.claim, jobs.OPTIONS)
        self.refused('SEGMENT_ACTION_ALREADY_CLAIMED', self.job.claim, jobs.UPLOAD)

    def test_a_verified_action_is_never_weakened(self):
        self.do(jobs.CREATE)
        self.refused('SEGMENT_ACTION_NOT_OPEN', self.job.resolve, jobs.CREATE, 'uncertain')

    def test_one_job_keeps_one_list(self):
        self.do(jobs.CREATE)
        self.job.list_verified('500', 'again')
        self.refused('SEGMENT_LIST_ID_CHANGED', self.job.list_verified, '501', 'test')
        self.refused('SEGMENT_LIST_ID_INVALID', self.job.list_verified, 'abc', 'test')

    def test_writing_needs_the_lock_and_only_one_process_gets_it(self):
        other = jobs.Job(self.root, self.job.job_id)
        self.refused('SEGMENT_JOB_NOT_LOCKED', other.claim, jobs.CREATE)
        context = multiprocessing.get_context('spawn')
        queue = context.Queue()
        process = context.Process(target=try_lock, args=(self.root, self.job.job_id, queue))
        process.start()
        self.assertEqual(queue.get(timeout=30), 'SEGMENT_JOB_BUSY')
        process.join()


class Decisions(Case):
    def decide(self, decision, **changes):
        return self.job.decide(decision, **{'by': 'operator', 'reason': 'because', **changes})

    def test_only_where_they_apply(self):
        for decision in (jobs.ADOPT_LIST, jobs.NOT_CREATED, jobs.ALLOW_REUPLOAD, jobs.NOT_ACCEPTED):
            self.refused('SEGMENT_DECISION_NOT_APPLICABLE', self.decide, decision, list_id='1')
        self.refused('SEGMENT_DECISION_NEEDS_NAME_AND_REASON', self.decide, jobs.CLOSE, by=' ')
        self.refused('SEGMENT_JOB_CHANGED_SINCE_STATUS', self.decide, jobs.CLOSE, expect_seq=99)

    def test_a_reupload_keeps_the_list_and_is_allowed_once(self):
        self.up_to(jobs.UPLOAD)
        self.decide(jobs.ALLOW_REUPLOAD)
        self.assertEqual((self.route(), self.job.state().list_id), ('CONTINUE', '500'))
        self.do(jobs.UPLOAD, 'uncertain')
        self.assertEqual(self.route(), 'NEEDS_DECISION')

    def test_not_accepted_allows_a_new_upload_but_never_a_new_list(self):
        self.up_to(jobs.SUBMIT, 'uncertain')
        self.refused('SEGMENT_DECISION_NOT_APPLICABLE', self.decide, jobs.ALLOW_REUPLOAD)
        self.decide(jobs.NOT_ACCEPTED)
        self.assertEqual(self.route(), 'CONTINUE')
        self.refused('SEGMENT_ACTION_ALREADY_CLAIMED', self.job.claim, jobs.CREATE)

    def test_uncertain_create(self):
        self.do(jobs.CREATE, 'uncertain')
        self.decide(jobs.NOT_CREATED)
        self.assertEqual(self.route(), 'CREATE')


class Jobs(Case):
    def test_a_name_has_one_job(self):
        again, created = jobs.open_job(self.root, **{**FACTS, 'list_name': ' my  LIST'})
        self.assertEqual((again.job_id, created), (self.job.job_id, False))
        with self.assertRaises(jobs.JobError) as caught:
            jobs.open_job(self.root, **{**FACTS, 'csv_sha256': 'd' * 64})
        self.assertEqual(caught.exception.code, 'SEGMENT_JOB_INPUT_CHANGED')

    def test_the_same_file_needs_its_own_approval(self):
        other = {**FACTS, 'list_name': 'Other'}
        self.refused('SEGMENT_SAME_FILE_IN_ANOTHER_JOB', jobs.open_job, self.root, **other)
        self.refused('SEGMENT_SAME_FILE_IN_ANOTHER_JOB', jobs.open_job, self.root, allow_same_file='e' * 64, **other)
        self.assertTrue(jobs.open_job(self.root, allow_same_file='b' * 64, **other)[1])

    def test_a_damaged_journal_is_refused(self):
        self.do(jobs.CREATE)
        good = self.job.path.read_bytes()
        lines = good.splitlines(keepends=True)
        row = json.loads(lines[1])
        for bad in (b'', good[:-1], good[:-20], b''.join(lines[1:]), b''.join(lines[:1] + lines[2:]), good + b'{}\n',
                    good + json.dumps({**row, 'seq': len(lines) + 1}).encode() + b'\n', good + b'\xff\n'):
            with self.subTest(size=len(bad)):
                self.job.path.write_bytes(bad)
                with self.assertRaises(jobs.JournalDamaged):
                    self.job.state()


if __name__ == '__main__':
    unittest.main()
