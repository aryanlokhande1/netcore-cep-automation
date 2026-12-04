"""Pre-live corrections: channel-contract alignment of strategies and knowledge, and an evidence-backed lifecycle
for Teacher-learned knowledge.

Offline only. Strategy writes go to temporary copies; the live private stores are never written under pytest.
"""

import copy
import json
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from learning import knowledge, operator_revision
from learning.procedural import contract_aligned
from modules.rcs import learning as rcs_learning
from modules.sms import learning as sms_learning
from modules.whatsapp import campaign_learning as whatsapp_learning

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'skills' / 'whatsapp' / 'operator' / 'schedule-ttl-contract-2026-12-03.json'
WHATSAPP_STORE = ROOT / '.runtime-state' / 'whatsapp' / 'strategies' / 'generic'
PARENT = 'c3b662eb44bc3b2328486c6b2f9a95fb0a8e3a8a00da1aa0ccbd8b2de29c14cf'
RUN = 'cefbef90db1f4f0a8ad291379bef385d'


def schedule_procedure():
    return json.loads(PATCH.read_text(encoding='utf-8'))['revision']['replace_procedures'][0]


def with_ttl(procedure):
    before = copy.deepcopy(procedure)
    before['steps'][6]['instruction'] = 'Confirm schedule and ttl verify, then call advance_whatsapp to reach Preview and stop.'
    return before


# ----- contract alignment ------------------------------------------------------------------------------------

def test_deleting_a_field_the_channel_does_not_have_is_the_same_procedure():
    after = schedule_procedure()
    assert contract_aligned(with_ttl(after), after, channel=whatsapp_learning.CHANNEL)
    # On RCS ttl is a contract field: the same deletion is a real change.
    assert not contract_aligned(with_ttl(after), after, channel=rcs_learning.CHANNEL)


@pytest.mark.parametrize('edit', [
    lambda step: step.update(instruction=step['instruction'].replace('and ttl ', 'and frequency_cap ')),  # substitution
    lambda step: step.update(instruction=step['instruction'].replace(', then call', ', then wait and call')),  # addition
    lambda step: step.update(instruction=step['instruction'].replace(' and stop', '')),  # no foreign field removed
    lambda step: step.update(tool='browser_observe'),  # another tool
    lambda step: step.update(instruction='Call advance_whatsapp to reach Preview.'),  # most of the step deleted
])
def test_any_other_change_is_a_real_change(edit):
    before = with_ttl(schedule_procedure())
    after = copy.deepcopy(before)
    edit(after['steps'][6])
    assert not contract_aligned(before, after, channel=whatsapp_learning.CHANNEL)


def test_a_contract_aligned_procedure_keeps_its_status_and_others_start_untested():
    after = schedule_procedure()
    parent = {'procedures': [with_ttl(after)]}
    statuses = {after['id']: {'status': 'verified', 'evidence': [f'{RUN}:4204']}}
    kept = whatsapp_learning.merge_statuses(parent, statuses, [], {'procedures': [after]},
                                            channel=whatsapp_learning.CHANNEL)
    assert kept[after['id']] == statuses[after['id']]
    # Without the channel (legacy callers) the conservative rule applies.
    assert whatsapp_learning.merge_statuses(parent, statuses, [], {'procedures': [after]})[after['id']]['status'] == 'untested'


@pytest.fixture
def parent_store(tmp_path):
    """A temporary copy of the live WhatsApp lineage with its pointer at the pre-correction version."""
    if not (WHATSAPP_STORE / 'versions' / PARENT).exists() or not (
            ROOT / 'outputs' / 'human-assisted' / f'login-whatsapp-{RUN}' / 'agent-trace.json').exists():
        pytest.skip('the retained WhatsApp lineage or the sealed cefbef90 evidence is not in this checkout')
    shutil.copytree(WHATSAPP_STORE, tmp_path / 'generic')
    # The store as it was at PARENT: later live versions (8a52f43d, the result of this patch, then 6e05eb64 of
    # live d7961fc8) are not part of it, so re-applying the patch is not a collision with its own past result.
    keep, version = set(), PARENT
    while version and (WHATSAPP_STORE / 'versions' / version / 'provenance.json').exists():  # the seed lives apart
        keep.add(version)
        version = json.loads((WHATSAPP_STORE / 'versions' / version / 'provenance.json').read_bytes()).get('parent_version')
    for directory in (tmp_path / 'generic' / 'versions').iterdir():
        if directory.name not in keep:
            shutil.rmtree(directory)
    meta = json.loads((tmp_path / 'generic' / 'versions' / PARENT / 'provenance.json').read_bytes())
    pointer = tmp_path / 'generic' / 'active.json'
    pointer.write_text(json.dumps({'version': PARENT, 'sha256': meta['content_sha256'],
                                   'versions': json.loads(pointer.read_bytes())['versions']}), encoding='utf-8')
    return tmp_path


def test_the_whatsapp_ttl_correction_is_a_validated_version_that_keeps_verified_evidence(parent_store):
    patch = json.loads(PATCH.read_text(encoding='utf-8'))
    parent = whatsapp_learning.load_generic_strategy(root=parent_store)
    parent_bytes = (parent_store / 'generic' / 'versions' / PARENT / 'strategy.md').read_bytes()
    update = operator_revision.revise(patch, root=parent_store, runs=ROOT / 'outputs' / 'human-assisted')
    assert update['source'] == 'OPERATOR_EVIDENCE_REVISION' and update['parent_version'] == PARENT
    assert update['evidence_refs'] == [f'{RUN}:4203']
    strategy = whatsapp_learning.load_generic_strategy(root=parent_store)
    _document, statuses = whatsapp_learning.strategy_document(strategy, root=parent_store)
    _parent_document, parent_statuses = whatsapp_learning.strategy_document(parent, root=parent_store)
    assert statuses == parent_statuses  # every procedure keeps its Observer status and evidence
    assert not re.search(r'\bttl\b', strategy.content, re.I)
    assert (parent_store / 'generic' / 'versions' / PARENT / 'strategy.md').read_bytes() == parent_bytes
    view = whatsapp_learning.stage_view(_document, version=strategy.metadata['version'], digest=strategy.digest,
                                        stage='schedule', statuses=statuses)
    assert not re.search(r'\bttl\b', view, re.I)
    # Rollback returns to the historical version.
    assert whatsapp_learning.rollback(update['version'], reason='test', root=parent_store) == PARENT


def test_a_real_change_to_a_verified_procedure_is_still_refused(parent_store):
    patch = json.loads(PATCH.read_text(encoding='utf-8'))
    patch['revision']['replace_procedures'][0]['steps'][6]['instruction'] = 'Call advance_whatsapp to reach Preview.'
    with pytest.raises(whatsapp_learning.StrategyValidationError) as error:
        operator_revision.revise(patch, root=parent_store, runs=ROOT / 'outputs' / 'human-assisted')
    assert 'VERIFIED_PROCEDURE_DROPPED' in str(error.value) or 'EVIDENCE' in str(error.value)


# ----- retrieved knowledge matches each channel contract ---------------------------------------------------------

FOREIGN_PHRASES = {'ttl': r'\bttl\b|time.to.live', 'frequency_cap': r'frequency.cap', 'contact_limit': r'contact.limit',
                   'waba': r'\bwaba\b', 'bot_name': r'\bbot\b', 'sender_id': r'sender.id', 'exclude': r'\bexclu',
                   'custom_domain': r'custom.domain'}


@pytest.mark.parametrize('channel, learning', [('sms', sms_learning), ('rcs', rcs_learning),
                                               ('whatsapp', whatsapp_learning)])
def test_retrieved_knowledge_names_no_field_outside_the_channel_contract(channel, learning):
    store = knowledge.load_store()
    own = knowledge.channel_field_names()[channel]
    for stage, fields in learning.CHANNEL.stage_fields().items():
        rendered = knowledge.render_for_doer(knowledge.retrieve(store, channel=channel, stage=stage, fields=fields,
                                                                audience='doer', limit=6), channel) or ''
        for field, pattern in FOREIGN_PHRASES.items():
            if field not in own:
                assert not re.search(pattern, rendered, re.I), (channel, stage, field)


# ----- learned knowledge lifecycle -------------------------------------------------------------------------------

def learned(fields=('contact_limit',)):
    proposal = {'layer': 4, 'kind': 'procedure', 'title': 'Contact limit switch reads its state from the row label',
                'stages': ['schedule'], 'fields': list(fields), 'failure_codes': [], 'also_applies_to': [],
                'preconditions': [], 'procedure': ['Read the switch state before clicking it'], 'recovery': [],
                'failure_signatures': [], 'limitations': [], 'evidence_refs': ['e1']}
    entry = knowledge.proposal_entry(proposal, channel='whatsapp', run_id='a' * 32, evidence_refs=['a' * 32 + ':7'])
    entry = knowledge.validate_entry(entry, channel_fields=knowledge.channel_field_names())
    knowledge.activate_learned([entry], channel='whatsapp', run_id='a' * 32)
    return entry['id']


def run_trace(delivered, iteration=1):
    events = [{'agent_execution': {'kind': 'whatsapp_doer_stage_guidance', 'stage': 'schedule', 'view_bytes': 900,
                                   'knowledge_ids': list(delivered), 'iteration': iteration}}]
    return SimpleNamespace(events=events, iteration=iteration, agent_event=lambda kind, **data: None)


def exercise(outcome, field='contact_limit'):
    return {'procedure': 'schedule-contact-limit-state', 'stage': 'schedule', 'field': field,
            'action_refs': ['b:4'], 'readback_ref': 'b:5' if outcome == 'VERIFIED' else None, 'outcome': outcome}


def status(entry_id, channel='whatsapp'):
    return knowledge.effective_status(knowledge.load_store().by_id[entry_id], channel)


def test_a_learned_entry_the_doer_received_is_verified_by_the_observer():
    entry_id = learned()
    assert status(entry_id) == 'hypothesis'
    result = knowledge.observe_exercises('whatsapp', 'b' * 32, [exercise('VERIFIED')], trace=run_trace([entry_id]))
    assert result['status'] == 'UPDATED' and result['delivered_knowledge_ids'] == [entry_id]
    assert status(entry_id) == 'live_verified'
    assert any(row['ref'] == 'b:5' for row in knowledge.load_store().by_id[entry_id]['evidence'])


def test_a_field_that_failed_then_verified_in_the_run_verifies_the_entry_and_never_fails_it():
    entry_id = learned()
    knowledge.observe_exercises('whatsapp', 'b' * 32, [exercise('NOT_VERIFIED'), exercise('VERIFIED')],
                                trace=run_trace([entry_id]))
    assert status(entry_id) == 'live_verified'


def test_a_learned_entry_the_doer_received_fails_when_its_field_is_never_verified():
    entry_id = learned()
    knowledge.observe_exercises('whatsapp', 'b' * 32, [exercise('NOT_VERIFIED')], trace=run_trace([entry_id]))
    assert status(entry_id) == 'failed'
    # A failed entry is no longer retrieved for this channel.
    assert entry_id not in {entry['id'] for entry in knowledge.retrieve(
        knowledge.load_store(), channel='whatsapp', stage='schedule', fields=['contact_limit'])}


@pytest.mark.parametrize('delivered, exercises, fields', [
    ((), [exercise('VERIFIED')], ('contact_limit',)),  # never received: not applied
    (None, [exercise('READBACK_UNRESOLVED')], ('contact_limit',)),  # readback unresolved: neither outcome
    (None, [exercise('VERIFIED', field='frequency_cap')], ('contact_limit',)),  # another field
    (None, [exercise('VERIFIED')], ()),  # names no field: stays a hypothesis
])
def test_a_learned_entry_changes_status_only_with_linked_evidence(delivered, exercises, fields):
    entry_id = learned(fields)
    trace = run_trace([entry_id] if delivered is None else delivered)
    knowledge.observe_exercises('whatsapp', 'b' * 32, exercises, trace=trace)
    assert status(entry_id) == 'hypothesis'


def test_delivery_is_read_from_the_current_iteration_only():
    events = [{'agent_execution': {'kind': 'whatsapp_doer_stage_guidance', 'view_bytes': 1, 'knowledge_ids': ['x'],
                                   'iteration': 1}},
              {'agent_execution': {'kind': 'whatsapp_doer_stage_guidance', 'view_bytes': 1, 'knowledge_ids': ['y'],
                                   'iteration': 2}},
              {'agent_execution': {'kind': 'whatsapp_doer_stage_guidance', 'status': 'FULL_STRATEGY_SUPPLIED',
                                   'iteration': 2}}]
    assert knowledge.delivered_ids(events, iteration=2) == {'y'}
    assert knowledge.delivered_ids(events) == {'x', 'y'}
