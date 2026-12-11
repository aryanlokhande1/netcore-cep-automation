"""Payload rules, the approval, the CSV helper's hand-off, and the result document. Standard library only."""
import asyncio
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

from modules.segment import contract, input_file, job as jobs, result
from segment_site import PAYLOAD

RAW = {key: value for key, value in PAYLOAD.items() if key != 'default_values'}
HELPER = r'''
import json,pathlib,sys,tempfile
name=sys.argv[sys.argv.index('--name')+1]
folder=tempfile.mkdtemp(dir=%(folder)r)
path=pathlib.Path(folder)/name
path.write_bytes(%(data)r)
line=dict(ok=True,path=str(path),name=name,size=3,sha256=%(sha)r,rows=1,warnings=[],blank_cells={})
line.update(%(changes)r)
print(json.dumps(line),flush=True)
sys.stdin.buffer.read()
path.unlink(missing_ok=True)
'''


class Payload(unittest.TestCase):
    def test_the_rules_are_the_scripts(self):
        root = next((root for root in Path(__file__).resolve().parents if (root / 'segment' / 'payload.py').is_file()), None)
        if root is None:
            self.skipTest('the script module is not here')
        sys.path.insert(0, str(root))
        self.addCleanup(sys.path.remove, str(root))
        from segment import payload as script

        cases = [RAW]
        for key in RAW:
            cases += [{k: v for k, v in RAW.items() if k != key}, {**RAW, key: None}, {**RAW, key: ''}, {**RAW, key: 'x'}]
        cases += [{**RAW, **extra} for extra in (
            {'extra': 1}, {'list_name': ' a'}, {'list_name': 'a/b'}, {'list_name': '<name>'}, {'list_name': 'a' * 101},
            {'s3_uri': 'https://x/y'}, {'s3_uri': 's3://b/k.csv'}, {'default_values': {'EMAIL': 'x'}},
            {'default_values': {'OTHER': 'x'}}, {'list_description': ''}, {'list_description': 'ok text'})] + [[], None]

        def verdict(validate, case):
            try:
                return validate(case)
            except ValueError:
                return 'refused'
        for case in cases:
            self.assertEqual(verdict(contract.validate, case), verdict(script.validate, case), case)

    def test_duplicate_keys_and_messages(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'p.json'
            path.write_text('{"a":1,"a":2}')
            with self.assertRaises(contract.PayloadError):
                contract.load_payload(path)
        with self.assertRaises(contract.PayloadError) as caught:
            contract.validate({**RAW, 'default_values': {'EMAIL': 'person@example.test\x01'}})
        self.assertNotIn('person', str(caught.exception))

    def test_the_approval_covers_payload_and_file(self):
        one = contract.approval_digest('a' * 64, 'b' * 64)
        self.assertNotEqual(one, contract.approval_digest('a' * 64, 'c' * 64))
        self.assertNotEqual(one, contract.approval_digest('b' * 64, 'a' * 64))
        with self.assertRaises(contract.PayloadError):
            contract.approval_digest('a' * 64, None)

    def test_neither_model_sees_default_values(self):
        payload = {**PAYLOAD, 'default_values': {'EMAIL': 'private@example.test'}, 's3_uri': 's3://bucket/key.csv'}
        for shown in (contract.doer_values(payload, route='CREATE'), contract.teacher_payload(payload, route='CREATE'),
                      contract.approved_texts(payload)):
            self.assertNotIn('private', json.dumps(shown))
            self.assertNotIn('bucket', json.dumps(shown))


class Helper(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def command(self, data=b'abc', **changes):
        path = Path(self.folder) / 'helper.py'
        path.write_text(HELPER % {'folder': self.folder, 'data': data, 'sha': hashlib.sha256(b'abc').hexdigest(),
                                  'changes': changes})
        return (sys.executable, '-I', str(path))

    async def refused(self, code, **options):
        with self.assertRaises(input_file.InputRefused) as caught:
            async with input_file.prepared_input(name='atto.csv', **options):
                pass
        self.assertEqual(caught.exception.code, code)

    async def test_the_file_is_there_during_and_gone_after(self):
        async with input_file.prepared_input(name='atto.csv', command=self.command()) as found:
            self.assertTrue(found.path.exists())
            found.recheck()
            found.path.write_bytes(b'changed')
            with self.assertRaises(input_file.InputRefused):
                found.recheck()
        self.assertFalse(found.path.exists())

    async def test_the_file_is_gone_after_a_failure(self):
        with self.assertRaises(asyncio.CancelledError):
            async with input_file.prepared_input(name='atto.csv', command=self.command()) as found:
                raise asyncio.CancelledError
        self.assertFalse(found.path.exists())

    async def test_refusals(self):
        await self.refused('SEGMENT_CSV_BLANK_CELLS', command=self.command(ok=False, code='SEGMENT_CSV_BLANK_CELLS'))
        await self.refused('SEGMENT_CSV_CHANGED', command=self.command(data=b'other'))
        await self.refused('SEGMENT_CSV_DIFFERS_FROM_APPROVAL', command=self.command(), expect_sha256='f' * 64)
        await self.refused('SEGMENT_INPUT_FAILED', command=self.command(name='other.csv'))
        await self.refused('SEGMENT_INPUT_FAILED', command=(sys.executable, '-c', 'pass'))


class Result(unittest.TestCase):
    def test_exit_codes(self):
        state = jobs.State(name=jobs.LIST_READY)
        cases = [({'status': result.UPLOAD_ACCEPTED}, state, 0), ({'status': 'X'}, state, 1),
                 ({'status': 'X'}, jobs.State(name=jobs.SUBMIT_UNCERTAIN), 3),
                 ({'status': 'X'}, jobs.State(name=jobs.UPLOADING), 3),
                 ({'status': 'X', 'failure': {'owner': 'uncertain_write'}}, None, 3),
                 ({'status': 'X', 'failure': {'code': 'SEGMENT_LIST_NAME_IN_USE'}}, state, 4),
                 ({'status': result.RECONCILED, 'reconciliation': {'finding': 'upload_accepted'}}, state, 0),
                 ({'status': result.RECONCILED, 'reconciliation': {'finding': 'upload_not_proved'}}, state, 3), ({}, None, 1)]
        for report, state, code in cases:
            self.assertEqual(result.exit_code(report, state), code, report)

    def test_it_has_the_scripts_shape_and_is_written_whole(self):
        document = result.build(code=1, mode='complete', started_at=result.now(), payload=PAYLOAD,
                                report={'status': 'X', 'failure': {'code': 'X'}})
        for key in ('schema', 'schema_version', 'engine', 'run', 'status', 'exit_code', 'payload_sha256', 'input', 'list',
                    'upload', 'warnings', 'progress', 'failure', 'server_writes', 'action_outcome', 'evidence'):
            self.assertIn(key, document)
        with tempfile.TemporaryDirectory() as folder:
            path = result.write(Path(folder) / 'new' / 'r.json', document)
            self.assertEqual(json.loads(path.read_text()), document)
            self.assertEqual([item.name for item in path.parent.iterdir()], ['r.json'])


if __name__ == '__main__':
    unittest.main()
