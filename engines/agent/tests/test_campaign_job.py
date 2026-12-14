"""The fallback entry: what a run's report becomes, and the channel built for one payload. No browser, no model."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from modules import campaign_job as entry


class Channel:
    def c(self, suffix):
        return 'RCS_' + suffix


class Stop(Exception):
    def __init__(self, code, owner):
        super().__init__(code)
        self.code, self.owner = code, owner


VERIFIED = {'status': 'RCS_PREVIEW_VERIFIED', 'cleanup': entry.CLEAN, 'dispatch_uncertain': False,
            'preview_reached': True, 'campaign_id': '123', 'run_id': 'a' * 32, 'transitions_dispatched': 4,
            'verified_stages': {'setup': {}, 'audience': {}, 'content': {}, 'schedule': {}},
            'field_readback': {'stage': 'preview', 'campaign_identity_verified': True,
                               'fields': {'campaign_name': True}, 'not_displayed_at_preview': ['utm_term']}}


class Results(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.claim = Path(folder.name) / 'claim.json'

    def result(self, report, error=None, claimed=True):
        if claimed:
            self.claim.write_text('{}')
        return entry.document(Channel(), 'f' * 64, 'campaign_rcs', entry.now(), report, self.claim, error)

    def test_verified(self):
        result = self.result(VERIFIED)
        self.assertEqual((result['status'], result['exit_code'], result['category']),
                         ('verified', 0, 'verified_completion'))
        self.assertEqual((result['published'], result['campaign']['id'], result['draft']['state']),
                         (False, '123', 'saved'))
        self.assertEqual(result['progress']['last_verified_stage'], 'schedule')
        self.assertTrue(result['campaign']['name_matched_at_preview'])
        self.assertIsNone(result['failure'])

    def test_unconfirmed_cleanup_is_not_verified(self):
        result = self.result({**VERIFIED, 'cleanup': None})
        self.assertEqual((result['exit_code'], result['category']), (1, 'reconciliation_required'))

    def test_a_stop_in_setup_saved_nothing(self):
        result = self.result({'status': 'X', 'failure': {'code': 'X', 'owner': 'doer'}, 'verified_stages': {},
                              'transitions_dispatched': 0, 'dispatch_uncertain': False})
        self.assertEqual((result['draft']['state'], result['category']), ('none', 'failed'))

    def test_a_stop_after_a_verified_stage_may_have_a_draft(self):
        result = self.result({'status': 'X', 'failure': {'code': 'X', 'owner': 'doer'}, 'verified_stages': {'setup': {}},
                              'transitions_dispatched': 1, 'dispatch_uncertain': False})
        self.assertEqual((result['draft']['state'], result['category']), ('saved', 'reconciliation_required'))

    def test_a_dispatched_transition_that_was_not_verified(self):
        result = self.result({'status': 'X', 'failure': {'code': 'X', 'owner': 'browser'}, 'verified_stages': {},
                              'transitions_dispatched': 1, 'dispatch_uncertain': False})
        self.assertEqual((result['draft']['state'], result['category']), ('possible', 'reconciliation_required'))

    def test_an_uncertain_write(self):
        result = self.result({'status': 'X', 'failure': {'code': 'X', 'owner': 'uncertain_write'},
                              'transitions_dispatched': 0, 'dispatch_uncertain': True})
        self.assertEqual((result['exit_code'], result['category']), (3, 'uncertain_mutation'))

    def test_an_uncounted_run_is_never_called_empty(self):
        self.assertEqual(self.result(None, Stop('X', 'browser'))['draft']['state'], 'possible')
        self.assertEqual(self.result({'status': 'X'})['draft']['state'], 'possible')

    def test_sign_in_needs_a_person(self):
        result = self.result({'status': 'X', 'failure': {'code': 'X', 'owner': 'authentication'}}, claimed=False)
        self.assertEqual(result['category'], 'human_intervention_required')

    def test_a_refusal_before_any_browser(self):
        result = self.result(None, Stop('EXPIRED', 'authorization'), claimed=False)
        self.assertEqual((result['exit_code'], result['category'], result['failure']['reason']),
                         (2, 'authorization_refused', 'EXPIRED'))

    def test_interrupted(self):
        self.assertEqual(self.result(None, entry.Interrupted('x'), claimed=False)['category'], 'failed')
        self.assertEqual(self.result(None, entry.Interrupted('x'))['category'], 'reconciliation_required')


class Teacher(unittest.TestCase):
    def test_evidence_says_whether_the_model_was_called(self):
        with tempfile.TemporaryDirectory() as folder:
            result, run = Path(folder) / 'agent-result.json', Path(folder) / 'run'
            run.mkdir()
            for review, ran in ((None, False), ({'status': 'NOT_RUN_PREVIEW_VERIFIED', 'usage': {'requests': 0}}, False),
                                ({'status': 'DONE', 'usage': {'requests': 2}}, True)):
                entry.write_teacher(result, 'f' * 64, 'campaign_rcs', review, run)
                document = json.loads((Path(folder) / 'agent-teacher.json').read_text())
                self.assertIs(document['ran'], ran)
            (run / 'sms-teacher-review.json').write_text('{"classification": "X"}')
            entry.write_teacher(result, 'f' * 64, 'campaign_rcs', review, run)
            document = json.loads((Path(folder) / 'agent-teacher.json').read_text())
            self.assertEqual(document['assessment'], {'classification': 'X'})


class Segment(unittest.TestCase):
    def test_explain_uses_the_list_of_writes(self):
        for writes, expected in (([], 'before_dispatch'), ([{'op': 'create.submit'}], 'after_dispatch')):
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / 'r.json'
                path.write_text(json.dumps({'failure': {'code': 'X'}, 'server_writes': writes}))
                entry.explain(path)
                self.assertEqual(json.loads(path.read_text())['failure'],
                                 {'code': 'X', 'reason': 'X', 'classification': expected})


class Entry(unittest.TestCase):
    def test_needs_the_flag_and_the_exact_payload(self):
        with tempfile.TemporaryDirectory() as folder:
            payload = Path(folder) / 'p.json'
            payload.write_text('{}')
            common = ['--operation', 'campaign_rcs', '--payload', str(payload), '--approve-payload-sha256', '0' * 64,
                      '--launch-expires-at', entry.now(), '--result-file', str(Path(folder) / 'r.json')]
            self.assertEqual(entry.main(common), 2)
            self.assertEqual(entry.main([*common, '--authorized-fallback']), 2)

    def test_only_named_script_facts_reach_the_doer(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'c.json'
            path.write_text(json.dumps({'schema': 'netcore.fallback.context', 'payload_sha256': 'a',
                                        'script': {'failure': {'op': 'setup.tags'}, 'evidence': {'trace': '/x'}}}))
            self.assertEqual(entry.script_failure(path, 'a')['failure'], {'op': 'setup.tags'})
            self.assertNotIn('evidence', entry.script_failure(path, 'a'))
            self.assertIsNone(entry.script_failure(path, 'b'))


BASE = {'campaign_name': 'Fallback test', 'tags': ['One', 'Two'], 'google_analytics_tracking': True,
        'utm_source': 'INT_CAMP', 'use_case_name': 'UseCase01',
        'audience': {'type': 'Lists/Segments', 'include': ['A', 'B'], 'exclude_enabled': True, 'exclude': ['C', 'D']},
        'content': {'template_name': 'T'},
        'schedule': {'type': 'send_later', 'date': '2027-12-31', 'time': '16:00', 'timezone': 'Asia/Kolkata'}}
RCS = {**BASE, 'channel': 'rcs', 'bot_name': 'Bot'}
WHATSAPP = {**BASE, 'channel': 'whatsapp', 'waba': 'W', 'business_number': 'N'}


class JobChannel(unittest.TestCase):
    """Needs the agent's own Python environment (the container)."""

    def setUp(self):
        try:
            import pydantic  # noqa: F401
            import stagehand  # noqa: F401
        except ImportError:
            self.skipTest('needs the agent environment')
        from modules.rcs.job import job_channel
        self.make = lambda payload: job_channel(payload, 'f' * 64)

    def test_every_value_of_the_payload_is_approved(self):
        for payload in (RCS, WHATSAPP):
            channel = self.make(payload)
            values = channel.approved_values(payload)
            self.assertEqual((values['tags'], values['include'], values['exclude']),
                             (['One', 'Two'], ['A', 'B'], ['C', 'D']))
            self.assertEqual([values[k] for k in ('utm_source', 'utm_campaign', 'utm_content', 'utm_term')],
                             ['INT_CAMP', 'Fallback test', '', 'UseCase01'])
            self.assertEqual(set(values) - set(channel.fields), set())
            self.assertEqual('utm_medium' in channel.read_only_fields, payload is WHATSAPP)   # only RCS may fill it
            self.assertNotIn('utm_medium', values)
            # Several values per field no longer turn the composed procedure off (tests/test_field_procedure.py):
            # each channel keeps its own base setting (RCS visual shortcuts on, WhatsApp off).
            self.assertEqual(channel.shortcuts, payload is RCS)
            self.assertEqual(channel.tool('set_rcs_field'), 'set_rcs_field' if payload is RCS else 'set_whatsapp_field')
            rendered = channel.contract.render(channel.contract_values(payload))
            for text in ('"One", "Two"', '"C", "D"', 'INT_CAMP', 'utm_medium'):
                self.assertIn(text, rendered)

    def test_a_field_the_agent_does_not_read_stops_the_job(self):
        from app.config import ConfigurationError
        for payload in ({**RCS, 'surprise': 1}, {**RCS, 'schedule': {**RCS['schedule'], 'repeat': 'daily'}}):
            with self.assertRaises(ConfigurationError):
                self.make(payload)

    def test_rcs_medium(self):
        """Netcore's value is kept; blank is filled with RCS; blank and locked stops the run."""
        import asyncio
        from unittest import mock

        from modules.rcs.capability_adapter import RCSCapabilityAdapter
        from modules.whatsapp.contract import V2Stop

        def targets(row, verified=('google_analytics_tracking', 'bot_name'), payload=RCS):
            channel = self.make(payload)
            facts = {'visible_stage': True, 'fields': {**{n: {'selected': True} for n in verified}, 'utm_medium': row}}

            async def sample(picker=None):
                return facts, (1, 2)

            async def protect():
                return 1, 2
            adapter = RCSCapabilityAdapter()
            adapter.channel, adapter.stage, adapter.payload = channel, 'setup', payload
            adapter.values, adapter.stop = channel.approved_values(payload), None
            adapter.protect = protect
            adapter.observer = SimpleNamespace(sample=sample, selected=lambda f, n: f['fields'].get(n, {}).get('selected') is True)
            self.assertEqual(('utm_medium', 'RCS') in adapter.capability_approved_texts(), payload is RCS)
            with mock.patch('modules.rcs.capability_adapter.asyncio.sleep', new=mock.AsyncMock()):
                return asyncio.run(adapter.capability_field_targets('utm_medium', (1, 2)))

        kept = targets({'selected': True, 'control': '#m', 'target': '#m'})
        self.assertEqual((kept['targets'], kept['pending']), ({}, ['POPULATED_BY_NETCORE_KEEP_THE_VALUE']))
        filled = targets({'selected': False, 'control': '#m', 'target': '#m'})['targets']['#m']
        self.assertEqual((filled['part'], filled['values']), ('commit', ['rcs']))
        with self.assertRaises(V2Stop) as stopped:
            targets({'selected': False, 'control': '#m', 'target': None})
        self.assertEqual((stopped.exception.code, stopped.exception.unsafe), ('RCS_MEDIUM_BLANK_AND_NOT_EDITABLE', False))
        for verified, payload in ((('google_analytics_tracking',), RCS), (('google_analytics_tracking',), WHATSAPP)):
            with self.assertRaises(Exception):            # before the bot is selected; and never on WhatsApp
                targets({'selected': False, 'control': '#m', 'target': '#m'}, verified, payload)

    def test_fields_the_payload_does_not_name_are_absent(self):
        payload = {k: v for k, v in RCS.items() if k not in ('google_analytics_tracking', 'utm_source', 'use_case_name')}
        payload['tags'] = ['One']
        payload['audience'] = {'type': 'Lists/Segments', 'include': ['A'], 'exclude_enabled': False}
        channel = self.make(payload)
        self.assertEqual(set(channel.fields), {'campaign_name', 'bot_name', 'tags', 'audience_type', 'include',
                                               'exclude_enabled', 'template_name', 'send_later', 'schedule', 'ttl'})
        self.assertIs(channel.approved_values(payload)['exclude_enabled'], False)
        self.assertEqual(channel.approved_values(payload)['include'], 'A')
        self.assertTrue(channel.shortcuts)

    def test_the_base_channel_is_unchanged(self):
        from modules.rcs.channel_profile import RCS as base
        from modules.rcs.contract import APPROVED_DIGEST
        before = dict(base.fields)
        self.make(RCS)
        self.assertEqual(dict(base.fields), before)
        self.assertEqual(base.approved_digest, APPROVED_DIGEST)

    def test_only_the_exact_payload_loads(self):
        import hashlib

        from app.config import ConfigurationError
        from modules.rcs.job import job_channel
        raw = json.dumps(RCS).encode()
        digest = hashlib.sha256(raw).hexdigest()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'p.json'
            path.write_bytes(raw)
            channel = job_channel(RCS, digest)
            self.assertEqual(channel.load_payload(path, digest), (RCS, digest))
            path.write_bytes(raw + b' ')
            with self.assertRaises(ConfigurationError):
                channel.load_payload(path, digest)

    def test_whatsapp_prompt_shows_this_payload(self):
        from modules.whatsapp.campaign_channel import doer_prompt
        attempt = SimpleNamespace(payload=WHATSAPP, channel=self.make(WHATSAPP), skill=SimpleNamespace(content='S'),
                                  strategy=SimpleNamespace(content='S'))
        self.assertIn('utm_source = "INT_CAMP"', doer_prompt(attempt))


if __name__ == '__main__':
    unittest.main()
