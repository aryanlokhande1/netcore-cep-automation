"""Agent intelligence milestone 2: the shared evidence ledger on every channel and the layered knowledge base.

Synthetic events cover the rules everywhere; retained live evidence (outputs/, private and untracked) is replayed
when present. Nothing here proves live Netcore behavior or model intelligence.
"""

import json
from pathlib import Path

import pytest

from learning import knowledge
from learning.evidence_ledger import (build_ledger, deterministic_findings, engineering_diagnosis, has_confirmed,
                                      ledger_view, sms_spec, spec_for_channel)
from modules.rcs.channel_profile import RCS
from modules.whatsapp.campaign_channel import WHATSAPP

ROOT = Path(__file__).resolve().parents[1]
RETAINED = ROOT / 'outputs' / 'human-assisted'


def capability(number, tool, stage, field=None, status='DISPATCHED', **details):
    return {'id': f'c:{number}', 'kind': 'browser_capability', 'tool': tool, 'stage': stage, 'role': 'doer',
            **({'field': field} if field else {}), **({'dispatch_status': status} if status else {}), 'ok': True,
            **details}


def sms_readback(number, stage, visible=True, **fields):
    return {'id': f'r:{number}', 'kind': 'sms_stage_readback', 'role': 'observer', 'stage': stage,
            'stage_visible': visible, 'fields': fields, 'bound_controls': sorted(fields)}


# ----- ledger semantics --------------------------------------------------------------------------------------

def test_sms_ledger_distinguishes_preset_exercised_refused_uncertain_and_unresolved():
    events = [
        sms_readback(1, 'content', channel=False, sender_id=False, custom_domain=False, template=False),
        capability(2, 'browser_click', 'content', 'channel', approach_label='content-owned-picker'),
        capability(3, 'browser_click', 'content', 'channel', approach_label='content-owned-picker', field_verified=True),
        {'id': 'm:4', 'kind': 'sms_campaign_mutation_dispatched', 'stage': 'content'},
        sms_readback(5, 'content', channel=True, sender_id=True, custom_domain=False, template=False),
        capability(6, 'browser_click', 'content', 'custom_domain', status='NOT_DISPATCHED', ok=False,
                   code='SMS_TARGET_OBSTRUCTED'),
        capability(7, 'browser_click', 'content', 'custom_domain', approach_label='content-owned-picker',
                   field_verified=True),
        sms_readback(8, 'content', channel=True, sender_id=True, custom_domain=True, template=False),
        capability(9, 'browser_click', 'content', 'template', status='OUTCOME_UNVERIFIED', ok=False,
                   approach_label='content-template-gallery-search'),
    ]
    ledger = build_ledger(events, sms_spec(), final_readback=events[-2], dispatch_uncertain=True)
    fields = ledger['fields']['content']
    assert fields['channel']['status'] == 'VERIFIED' and fields['channel']['exercised'] == 2
    # sender_id was never written and verified with channel: its first reading was unverified, so it is a
    # dependent default the application applied (action needed by the parent), not "already correct on arrival".
    assert fields['sender_id']['status'] == 'VERIFIED' and fields['sender_id']['exercised'] == 0
    assert fields['custom_domain']['status'] == 'VERIFIED'
    assert fields['template']['status'] == 'UNRESOLVED'
    assert ledger['predispatch_refusals'] == [{'stage': 'content', 'field': 'custom_domain', 'tool': 'browser_click',
                                               'code': 'SMS_TARGET_OBSTRUCTED', 'ref': 'c:6'}]
    assert [row['ref'] for row in ledger['dispatches']['uncertain']] == ['c:9']
    assert ledger['dispatches']['attempt_uncertain'] is True
    template = [row for row in ledger['approaches'] if row['field'] == 'template']
    assert template == [{'stage': 'content', 'field': 'template', 'approach': 'content-template-gallery-search',
                         'dispatched': 1, 'refused': 0, 'verified': False, 'uncertain': True, 'codes': [],
                         'tools': ['browser_click']}]
    # A refusal is not a dispatched approach.
    domain = {row['approach']: row for row in ledger['approaches'] if row['field'] == 'custom_domain'}
    assert domain['browser_click']['refused'] == 1 and domain['browser_click']['dispatched'] == 0


def test_a_field_correct_on_arrival_is_verified_without_interaction_on_every_channel():
    for channel in (RCS, WHATSAPP):
        events = [{'id': 'r:1', 'kind': channel.kind('stage_readback'), 'stage': 'audience', 'visible': True,
                   'fields': {'audience_type': False, 'include': False, 'exclude_enabled': True, 'exclude': True}},
                  {'id': 'o:2', 'kind': channel.kind('browser_operation'), 'action': 'dispatch', 'stage': 'audience',
                   'field': 'audience_type', 'source': 'generic_capability'},
                  {'id': 'r:3', 'kind': channel.kind('stage_readback'), 'stage': 'audience', 'visible': True,
                   'fields': {'audience_type': True, 'include': False, 'exclude_enabled': True, 'exclude': True}}]
        fields = build_ledger(events, spec_for_channel(channel))['fields']['audience']
        assert fields['exclude']['status'] == 'VERIFIED_WITHOUT_INTERACTION'
        assert fields['audience_type']['status'] == 'VERIFIED'
        assert fields['include']['status'] == 'UNRESOLVED'
    events = [sms_readback(1, 'setup', campaign_name=True, tag=False),
              capability(2, 'browser_click', 'setup', 'tag', field_verified=True),
              sms_readback(3, 'setup', campaign_name=True, tag=True)]
    fields = build_ledger(events, sms_spec())['fields']['setup']
    assert fields['campaign_name']['status'] == 'VERIFIED_WITHOUT_INTERACTION'
    assert fields['tag']['status'] == 'VERIFIED'


def test_invisible_sms_readbacks_are_ignored_and_previously_verified_fields_are_named():
    events = [sms_readback(1, 'setup', campaign_name=False, tag=False),
              capability(2, 'browser_type', 'setup', 'campaign_name', field_verified=True),
              sms_readback(3, 'setup', campaign_name=True, tag=False),
              sms_readback(4, 'setup', visible=False, campaign_name=False, tag=False),
              capability(5, 'browser_click', 'setup', 'tag'),
              sms_readback(6, 'setup', campaign_name=False, tag=False)]
    ledger = build_ledger(events, sms_spec())
    assert ledger['fields']['setup']['campaign_name']['status'] == 'PREVIOUSLY_VERIFIED'
    # A write happened between, so no regression finding is raised.
    assert ledger['findings'] == []


def test_regression_confidence_proven_suspected_and_application_change():
    kind = 'rcs_stage_readback'

    def read(number, **fields):
        return {'id': f'r:{number}', 'kind': kind, 'stage': 'schedule', 'visible': True, 'fields': fields}

    spec = spec_for_channel(RCS)
    base = [read(1, send_later=True, schedule=True, ttl=True),
            capability(2, 'browser_scroll', 'schedule', status=None)]
    suspected = deterministic_findings(base + [read(3, send_later=True, schedule=False, ttl=True)], **spec.kwargs())
    assert [(row['code'], row['confidence'], row['confirmed'], row['defect']) for row in suspected] == [
        ('VERIFIED_FIELD_REGRESSED_WITHOUT_WRITE', 'suspected', False, True)]
    proven = deterministic_findings(base + [read(3, send_later=True, schedule=False, ttl=True),
                                            read(4, send_later=True, schedule=True, ttl=True)], **spec.kwargs())
    assert [(row['confidence'], row['confirmed']) for row in proven] == [('proven', True)]
    # Another field changing in the same reading points to an application state change: not a defect.
    dependent = deterministic_findings(base + [read(3, send_later=False, schedule=False, ttl=True)], **spec.kwargs())
    assert {(row['field'], row['code'], row['defect']) for row in dependent} == {
        ('schedule', 'VERIFIED_FIELD_CHANGED_WITH_APPLICATION_STATE', False),
        ('send_later', 'VERIFIED_FIELD_CHANGED_WITH_APPLICATION_STATE', False)}
    assert not has_confirmed(dependent)
    navigated = base + [{'id': 'o:3', 'kind': 'rcs_browser_operation', 'action': 'browser_navigation'},
                        read(4, send_later=True, schedule=False, ttl=True)]
    # A navigation is itself a write boundary on the channel runtime, so the span resets: no finding at all.
    assert deterministic_findings(navigated, **spec.kwargs()) == []
    settled = base + [{'id': 'b:3', 'kind': 'browser_route_settled'}, read(4, send_later=True, schedule=False, ttl=True)]
    assert [row['code'] for row in deterministic_findings(settled, **spec.kwargs())] == [
        'VERIFIED_FIELD_CHANGED_WITH_APPLICATION_STATE']


def test_hover_is_read_only_and_does_not_reset_the_span():
    events = [sms_readback(1, 'setup', campaign_name=True, tag=True),
              capability(2, 'browser_hover', 'setup', status='PERFORMED'),
              sms_readback(3, 'setup', campaign_name=True, tag=False)]
    assert [row['code'] for row in deterministic_findings(events, **sms_spec().kwargs())] == [
        'VERIFIED_FIELD_REGRESSED_WITHOUT_WRITE']


def test_engineering_diagnosis_and_teacher_view_aliases():
    events = [{'id': 'r:1', 'kind': 'whatsapp_stage_readback', 'stage': 'schedule', 'visible': True,
               'fields': {'send_later': True, 'schedule': True, 'frequency_cap': True, 'contact_limit': False, 'ttl': False},
               'bound_controls': ['send_later', 'frequency_cap']}]
    ledger = build_ledger(events, spec_for_channel(WHATSAPP), final_readback={**events[0]})
    diagnosis = engineering_diagnosis(ledger['findings'])
    assert [row['predicate'] for row in diagnosis] == ['OBSERVER_PREDICATE_OUTSIDE_CONTRACT']
    assert diagnosis[0]['expected_behavior'] and diagnosis[0]['suggested_correction']
    assert ledger['controls']['schedule'] == {'recognized': ['send_later', 'frequency_cap'], 'unrecognized': ['contact_limit']}
    view = ledger_view(ledger, {'r:1': 'E1'})
    assert view['fields']['schedule']['send_later']['verified_ref'] == 'E1'
    assert all(ref == 'E1' for row in view['findings'] for ref in row['evidence_refs'])


@pytest.mark.skipif(not RETAINED.is_dir(), reason='retained live evidence is private and untracked')
def test_retained_runs_replay_without_confirmed_findings_except_cefbef90():
    specs = {'sms': sms_spec(), 'rcs': spec_for_channel(RCS), 'whatsapp': spec_for_channel(WHATSAPP)}
    replayed, confirmed = 0, {}
    for path in sorted(RETAINED.glob('*/*-attempt-evidence.json')):
        channel = path.name.split('-')[0]
        trace = path.parent / 'agent-trace.json'
        if channel not in specs or not trace.exists():
            continue
        events = json.loads(trace.read_bytes())['events']
        sealed = json.loads(path.read_bytes())
        final = (sealed.get('field_readback') if channel != 'sms' else
                 (sealed.get('observer') or {}).get(sealed.get('stage')))
        ledger = build_ledger(events, specs[channel], final_readback=final if isinstance(final, dict) else None)
        replayed += 1
        if ledger['confirmed_defects']:
            confirmed[path.parent.name[-32:-24]] = [row['code'] for row in ledger['confirmed_defects']]
    assert replayed >= 20
    assert confirmed == {'cefbef90': ['OBSERVER_PREDICATE_OUTSIDE_CONTRACT']}


# ----- knowledge base --------------------------------------------------------------------------------------

def test_the_tracked_knowledge_base_is_valid_and_its_projection_is_current():
    entries, digest = knowledge.load_base()
    assert len(entries) >= 50
    assert {entry['layer'] for entry in entries} == {1, 2, 3, 4}
    assert knowledge.PROJECTION.read_text(encoding='utf-8') == knowledge.projection(entries, digest), (
        'run python -m learning.knowledge --project')


def test_live_status_requires_evidence_from_that_channel():
    entry = {'id': 'ch.rcs.example-procedure', 'layer': 4, 'kind': 'procedure', 'title': 'An example procedure here',
             'channels': ['rcs', 'whatsapp'], 'stages': ['setup'], 'procedure': ['Do a thing'],
             'status': {'rcs': 'live_verified', 'whatsapp': 'live_verified'},
             'evidence': [{'type': 'run', 'ref': '36ddb6c21fb24ffba51289ff9c581c11', 'channel': 'rcs'}],
             'source': 'observer'}
    with pytest.raises(knowledge.KnowledgeError) as error:
        knowledge.validate_entry(entry)
    assert str(error.value) == 'KNOWLEDGE_LIVE_STATUS_WITHOUT_CHANNEL_EVIDENCE' and error.value.location.endswith('whatsapp')
    knowledge.validate_entry({**entry, 'status': {'rcs': 'live_verified', 'whatsapp': 'transferred_untested'}})


@pytest.mark.parametrize('text, code', [
    ('Click Save and Publish when done', 'KNOWLEDGE_FINAL_ACTION_INSTRUCTION'),
    ('Skip the verification of the tag', 'KNOWLEDGE_WEAKENS_SAFETY'),
    ('Use the ref e12 again', 'KNOWLEDGE_CONTAINS_BROWSER_REFERENCE'),
    ('Run document.querySelector on the chip', 'KNOWLEDGE_CONTAINS_CODE_OR_URL'),
    ('Change the payload template if it is missing', 'KNOWLEDGE_CHANGES_PAYLOAD'),
])
def test_unsafe_knowledge_text_is_rejected(text, code):
    entry = {'id': 'br.example-entry', 'layer': 1, 'kind': 'principle', 'title': 'Example principle title',
             'channels': ['*'], 'stages': ['*'], 'procedure': [text], 'status': {'*': 'hypothesis'},
             'evidence': [{'type': 'doc', 'ref': 'AGENTS.md'}], 'source': 'teacher'}
    with pytest.raises(knowledge.KnowledgeError) as error:
        knowledge.validate_entry(entry)
    assert str(error.value) == code


def test_retrieval_is_scoped_deterministic_and_respects_channel_status(tmp_path):
    store = knowledge.load_store(root=tmp_path)
    first = knowledge.retrieve(store, channel='whatsapp', stage='schedule', fields=['contact_limit'],
                               widgets=knowledge.widgets_for(['switch']), limit=6)
    again = knowledge.retrieve(store, channel='whatsapp', stage='schedule', fields=['contact_limit'],
                               widgets=knowledge.widgets_for(['switch']), limit=6)
    assert [row['id'] for row in first] == [row['id'] for row in again]
    ids = [row['id'] for row in first]
    assert ids[0] == 'ch.whatsapp.frequency-cap-contact-limit' and 'br.switch.unlabeled-nearby-heading' in ids
    assert not any(row['id'].startswith('ch.rcs.') or row['id'].startswith('ch.sms.') for row in first)
    # Teacher-only defect signatures never reach the Doer.
    assert all('doer' in row['audience'] for row in first)
    # A procedure verified on RCS and WhatsApp only is not offered to SMS.
    sms = knowledge.retrieve(store, channel='sms', stage='schedule', fields=['schedule_datetime'],
                             widgets=knowledge.widgets_for(['schedule']), limit=12)
    assert 'ch.procedure.schedule-send-later-and-time' not in [row['id'] for row in sms]
    signatures = knowledge.known_signatures(store, [{'code': 'OBSERVER_PREDICATE_OUTSIDE_CONTRACT', 'stage': 'schedule',
                                                     'field': 'ttl'}], 'whatsapp')
    assert signatures == {'schedule.ttl:OBSERVER_PREDICATE_OUTSIDE_CONTRACT': ['ch.whatsapp.no-ttl', 'cw.teacher.defect-not-strategy']} or \
        'ch.whatsapp.no-ttl' in next(iter(signatures.values()))


def test_teacher_proposals_validate_activate_transfer_and_roll_back(tmp_path):
    store = knowledge.load_store(root=tmp_path)
    proposal = {'layer': 3, 'kind': 'recovery', 'title': 'Reopen a picker whose panel closed before the commit',
                'stages': ['audience'], 'fields': ['include'], 'failure_codes': [], 'also_applies_to': ['rcs'],
                'procedure': ['Open the owned trigger again once, then commit the exact owned option'],
                'recovery': [], 'limitations': [], 'failure_signatures': [], 'evidence_refs': ['E4']}
    learned = knowledge.validate_proposals([proposal], store, channel='whatsapp', run_id='r' * 32,
                                           evidence_refs_for=lambda refs: [{'E4': 'run:44'}[ref] for ref in refs])
    assert learned[0]['status'] == {'whatsapp': 'hypothesis', 'rcs': 'transferred_untested'}
    assert learned[0]['source'] == 'teacher' and learned[0]['id'].startswith('cw.learned.whatsapp.')
    digest = knowledge.activate_learned(learned, channel='whatsapp', run_id='r' * 32, root=tmp_path)
    assert digest and knowledge.activate_learned(learned, channel='whatsapp', run_id='r' * 32, root=tmp_path) is None
    loaded = knowledge.load_store(root=tmp_path)
    assert learned[0]['id'] in loaded.by_id and loaded.overlay_sha256 == digest
    assert loaded.digest != store.digest
    knowledge.rollback('empty', reason='test', root=tmp_path)
    assert learned[0]['id'] not in knowledge.load_store(root=tmp_path).by_id
    knowledge.rollback(digest, reason='restore', root=tmp_path)
    assert learned[0]['id'] in knowledge.load_store(root=tmp_path).by_id
    journal = (tmp_path / 'journal.jsonl').read_text(encoding='utf-8').splitlines()
    assert [json.loads(row)['event'] for row in journal] == ['activated', 'activated', 'rollback']


@pytest.mark.parametrize('change, code', [
    ({'layer': 1, 'title': 'Netcore pickers close on blur', 'also_applies_to': []}, 'KNOWLEDGE_BROWSER_LAYER_NAMES_APPLICATION'),
    ({'layer': 3, 'procedure': ['Set bot_name before the tag'], 'also_applies_to': []}, 'KNOWLEDGE_CROSS_CHANNEL_ASSUMPTION'),
    ({'evidence_refs': []}, 'KNOWLEDGE_PROPOSAL_WITHOUT_EVIDENCE'),
    ({'title': 'Choose existing tags, lists and templates only'}, 'KNOWLEDGE_PROPOSAL_DUPLICATES_EXISTING'),
    ({'procedure': ['Click Publish to finish']}, 'KNOWLEDGE_FINAL_ACTION_INSTRUCTION'),
])
def test_invalid_teacher_proposals_are_rejected(tmp_path, change, code):
    store = knowledge.load_store(root=tmp_path)
    proposal = {'layer': 3, 'kind': 'recovery', 'title': 'A new reusable workflow lesson', 'stages': ['audience'],
                'fields': [], 'failure_codes': [], 'also_applies_to': [], 'procedure': ['Close the popup first'],
                'recovery': [], 'limitations': [], 'failure_signatures': [], 'evidence_refs': ['E1'], **change}
    with pytest.raises(knowledge.KnowledgeError) as error:
        knowledge.validate_proposals([proposal], store, channel='whatsapp', run_id='r' * 32,
                                     evidence_refs_for=lambda refs: [{'E1': 'run:1'}[ref] for ref in refs])
    assert str(error.value) == code


def test_observer_success_promotes_linked_entries_only_on_that_channel(tmp_path):
    store = knowledge.load_store(root=tmp_path)
    assert knowledge.effective_status(store.by_id['ch.procedure.template-owned-picker'], 'sms') is None
    entry = store.by_id['ch.whatsapp.frequency-cap-contact-limit']
    assert knowledge.effective_status(entry, 'whatsapp') == 'engineering_confirmed'
    exercises = [{'procedure': 'content-template-gallery-search', 'outcome': 'VERIFIED', 'readback_ref': 'run:9'}]
    # Already live-verified on SMS: nothing changes.
    assert knowledge.record_observer_outcomes(store, channel='sms', run_id='s' * 32, exercises=exercises, root=tmp_path) is None
    digest = knowledge.record_observer_outcomes(
        store, channel='whatsapp', run_id='w' * 32, root=tmp_path,
        exercises=[{'procedure': 'setup-tag-owned-option', 'outcome': 'VERIFIED', 'readback_ref': 'run:7'}])
    assert digest is None  # already live-verified on WhatsApp too
    learned = knowledge.validate_proposals(
        [{'layer': 4, 'kind': 'procedure', 'title': 'Contact limit reveal through the Schedule section',
          'stages': ['schedule'], 'fields': ['contact_limit'], 'failure_codes': [], 'also_applies_to': [],
          'procedure': ['Scroll the Schedule container until the Contact limit heading is in view'], 'recovery': [],
          'limitations': [], 'failure_signatures': [], 'evidence_refs': ['E1']}],
        store, channel='whatsapp', run_id='w' * 32, evidence_refs_for=lambda refs: ['run:1'])
    learned[0]['procedure_ids'] = ['schedule-contact-limit-reveal']
    knowledge.activate_learned(learned, channel='whatsapp', run_id='w' * 32, root=tmp_path)
    store = knowledge.load_store(root=tmp_path)
    knowledge.record_observer_outcomes(store, channel='whatsapp', run_id='x' * 32, root=tmp_path, exercises=[
        {'procedure': 'schedule-contact-limit-reveal', 'outcome': 'VERIFIED', 'readback_ref': 'run:12'}])
    promoted = knowledge.load_store(root=tmp_path).by_id[learned[0]['id']]
    assert knowledge.effective_status(promoted, 'whatsapp') == 'live_verified'
    assert knowledge.effective_status(promoted, 'rcs') is None


def test_success_observations_from_the_ledger():
    events = [sms_readback(1, 'setup', campaign_name=True, tag=False),
              capability(2, 'browser_click', 'setup', 'tag', approach_label='tag-dom', failed_approach=True),
              capability(3, 'browser_click', 'setup', 'tag', approach_label='setup-tag-owned-option', field_verified=True),
              sms_readback(4, 'setup', campaign_name=True, tag=True)]
    facts = knowledge.success_observations(build_ledger(events, sms_spec()))
    assert facts['already_correct'] == ['setup.campaign_name']
    assert facts['recoveries'] == [{'stage': 'setup', 'field': 'tag', 'failed': ['tag-dom'],
                                    'verified': ['setup-tag-owned-option']}]
