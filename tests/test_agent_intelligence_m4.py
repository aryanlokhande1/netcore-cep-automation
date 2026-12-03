"""Agent intelligence milestone 4: stage-scoped Doer guidance (strategy view and knowledge per stage).

Deterministic rendering and middleware integration only; token effects are measured offline and are not live
provider measurements.
"""

import asyncio
import hashlib
from types import SimpleNamespace

import pytest
from langchain_core.messages import SystemMessage

from learning.doer_context import StageGuidance
from modules.rcs.channel_profile import RCS
from modules.sms import learning as sms_learning
from modules.whatsapp.campaign_channel import WHATSAPP

CHANNELS = [('sms', sms_learning), ('rcs', RCS.learning), ('whatsapp', WHATSAPP.learning)]
STAGES = ('setup', 'audience', 'content', 'schedule', 'preview')


class Trace:
    def __init__(self):
        self.events = []

    def agent_event(self, kind, **data):
        self.events.append({'kind': kind, **data})


class Request:
    def __init__(self, system_message):
        self.system_message = system_message

    def override(self, **changes):
        return Request(changes.get('system_message', self.system_message))


@pytest.mark.parametrize('slug, learning', CHANNELS)
def test_stage_view_keeps_the_stage_procedures_and_every_safety_rule(slug, learning):
    strategy = learning.load_generic_strategy()
    document, statuses = learning.strategy_document(strategy)
    for stage in STAGES:
        view = learning.stage_view(document, version=strategy.metadata['version'], digest=strategy.digest,
                                   stage=stage, statuses=statuses)
        assert view == learning.stage_view(document, version=strategy.metadata['version'], digest=strategy.digest,
                                           stage=stage, statuses=statuses)  # deterministic
        mine = {row['id'] for row in document['procedures'] if row['stage'] == stage}
        others = {row['id'] for row in document['procedures'] if row['stage'] != stage} - mine
        assert all(f'**{pid}**' in view for pid in mine)
        assert not any(f'**{pid}**' in view for pid in others)
        assert all(item['text'] in view for item in document['donts'])
        assert "Don't: publish, send, activate, finally schedule" in view and 'Stop at Preview' in view
        assert strategy.metadata['version'] in view
        assert len(view) < len(strategy.content)


def guidance(slug, learning, stage, tmp_path):
    strategy = learning.load_generic_strategy()
    trace = Trace()
    middleware = StageGuidance(strategy=strategy, learning=learning, slug=slug, stage_of=lambda: stage['now'],
                               trace=trace, directory=tmp_path)
    return strategy, trace, middleware


@pytest.mark.parametrize('slug, learning', CHANNELS)
def test_middleware_swaps_the_full_strategy_for_the_stage_view_and_records_it(slug, learning, tmp_path):
    stage = {'now': 'entry'}
    strategy, trace, middleware = guidance(slug, learning, stage, tmp_path)
    system = 'You are the Doer.\n\nWorking strategy.md:\n' + strategy.content + '\nTail.'
    seen = []

    async def handler(request):
        seen.append(request.system_message.content)
        return 'ok'

    for now in ('entry', 'setup', 'setup', 'audience'):
        stage['now'] = now
        asyncio.run(middleware.awrap_model_call(Request(SystemMessage(content=system)), handler))
    assert all(strategy.content not in text and text.startswith('You are the Doer.') and text.endswith('Tail.')
               for text in seen)
    # Entry renders the Setup view; every request of a stage is byte-identical (prefix-cache stable).
    assert seen[0] == seen[1] == seen[2] != seen[3] and '— setup stage view' in seen[0]
    records = [row for row in trace.events if row['kind'] == f'{slug}_doer_stage_guidance']
    assert [row['stage'] for row in records] == ['setup', 'audience']
    for row in records:
        text = (tmp_path / row['file']).read_text(encoding='utf-8')
        assert hashlib.sha256(text.encode()).hexdigest() == row['view_sha256'] and text in seen[0] + seen[3]
        assert row['strategy_sha256'] == strategy.digest and row['knowledge']['base_sha256']


def test_content_block_system_messages_are_scoped_too(tmp_path):
    stage = {'now': 'content'}
    strategy, _trace, middleware = guidance('rcs', RCS.learning, stage, tmp_path)
    request = Request(SystemMessage(content=[{'type': 'text', 'text': 'A\n' + strategy.content},
                                             {'type': 'text', 'text': 'B'}]))
    scoped = middleware.scoped(request)
    assert strategy.content not in scoped.system_message.content[0]['text']
    assert scoped.system_message.content[1]['text'] == 'B'


def test_an_unreadable_strategy_source_keeps_the_full_text_and_says_so(tmp_path):
    def broken(_strategy):
        raise ValueError('RCS_GENERIC_STRATEGY_SOURCE_CHANGED')

    learning = SimpleNamespace(strategy_document=broken)
    strategy = RCS.learning.load_generic_strategy()
    trace = Trace()
    middleware = StageGuidance(strategy=strategy, learning=learning, slug='rcs', stage_of=lambda: 'setup',
                               trace=trace)
    request = Request(SystemMessage(content=strategy.content))
    assert middleware.scoped(request) is request and middleware.scoped(request) is request
    assert [row.get('status') for row in trace.events] == ['FULL_STRATEGY_SUPPLIED']
    assert trace.events[0]['reason'] == 'RCS_GENERIC_STRATEGY_SOURCE_CHANGED'


def test_stage_knowledge_is_channel_scoped(tmp_path):
    stage = {'now': 'content'}
    _strategy, trace, middleware = guidance('sms', sms_learning, stage, tmp_path)
    middleware.stage_fields = {'content': ('channel', 'sender_id', 'custom_domain', 'template')}
    record = middleware.view('content')
    from learning import knowledge

    store = knowledge.load_store()
    for entry_id in record['knowledge_ids']:
        entry = next(row for row in store.entries if row['id'] == entry_id)
        assert knowledge.applies(entry, 'sms')
    assert len(record['knowledge_ids']) <= 6


def test_progress_memory_reports_approaches_refusals_and_ref_freshness():
    from collections import OrderedDict

    from browser.capabilities import NO_EVIDENCE_LIMIT, BrowserCapabilities

    caps = BrowserCapabilities.__new__(BrowserCapabilities)
    caps.channel = SimpleNamespace(stage='setup', capability_verified_fields=lambda: {'campaign_name': True, 'tag': False})
    caps.history = [
        {'stage': 'setup', 'tool': 'browser_observe', 'outcome': 'observed'},
        {'stage': 'setup', 'tool': 'browser_click', 'field': 'tag', 'outcome': 'refused:TARGET_NOT_OWNED_BY_PAYLOAD_FIELD'},
        {'stage': 'setup', 'tool': 'browser_click', 'field': 'tag', 'outcome': 'changed'},
        {'stage': 'audience', 'tool': 'browser_click', 'outcome': 'refused:X'},
    ]
    caps.ledger = {('setup', 'tag'): OrderedDict([('tag-option-click', {'dispatches': 1, 'operations': []}),
                                                  ('tag-keyboard', {'dispatches': 0, 'operations': []})]),
                   ('setup', 'campaign_name'): OrderedDict([('fill', {'dispatches': 1, 'operations': []})])}
    caps.no_evidence = {'epoch': None, 'count': 2}
    summary = caps.progress_summary()
    assert summary['approaches'] == {'tag': {'tried': {'tag-option-click': 1, 'tag-keyboard': 0},
                                             'distinct_dispatched_remaining': 1}}
    assert summary['refused_before_dispatch'] == 1
    assert summary['page_changed_since_last_observation'] is True  # refs from that observation may be stale
    assert summary['unchanged_reads_before_stuck'] == NO_EVIDENCE_LIMIT - 2
