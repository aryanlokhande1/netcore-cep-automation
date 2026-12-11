"""Agent intelligence milestone 3: Teacher evidence interpretation, deterministic review quality checks and
knowledge updates through the existing bounded correction loop.

Stand-in Teacher models exercise deterministic integration only. Nothing here measures model intelligence or
live Netcore behavior.
"""

import asyncio
from types import SimpleNamespace

import pytest

from learning import knowledge
from learning.evidence_ledger import build_ledger, sms_spec
from learning.procedural import GenericStrategyReview
from learning.teacher_checks import TeacherCheckError, check_review, teacher_context
from modules.sms import learning
from test_agent_intelligence_m2 import capability, sms_readback
from test_sms_procedural_learning import TASK, fake_teacher, patch, trace


def events():
    return [
        sms_readback(1, 'setup', campaign_name=False, tag=False),
        capability(2, 'browser_type', 'setup', 'campaign_name', approach_label='setup-campaign-name-fill',
                   field_verified=True),
        capability(3, 'browser_click', 'setup', 'tag', approach_label='tag-dropdown-click', ok=False,
                   code='SMS_TARGET_NOT_OWNED_BY_PAYLOAD_FIELD', status='NOT_DISPATCHED'),
        capability(4, 'browser_click', 'setup', 'tag', approach_label='tag-option-click', unchanged=True),
        sms_readback(5, 'setup', campaign_name=True, tag=False),
    ]


def ledger(rows=None, **overrides):
    rows = rows or events()
    built = build_ledger(rows, sms_spec(), final_readback=rows[-1])
    built.update(overrides)
    return built


def review(**changes):
    return {'diagnosis': 'x', 'classification': 'MODEL_STRATEGY', 'root_cause': 'PROCEDURAL_GUIDANCE',
            'evidence_refs': ['r:5'], 'verified_successes': [], 'observed_failures': [], 'capability_defects': [],
            'revision': None, 'retired': [], 'knowledge_proposals': [], **changes}


def finding(summary, field=None, refs=('r:5',)):
    return {'summary': summary, 'field': field, 'evidence_refs': list(refs)}


# ----- deterministic review quality checks -----------------------------------------------------------------

def test_failure_claim_on_a_finally_verified_field_is_rejected():
    with pytest.raises(TeacherCheckError) as error:
        check_review(review(observed_failures=[finding('campaign_name was not verified by the Observer.')]),
                     ledger=ledger(), findings=[], failure={})
    assert str(error.value) == 'TEACHER_FAILURE_CONTRADICTS_OBSERVER' and 'observed_failures[0]' in error.value.location
    # The same claim about the field that stayed unresolved is accurate.
    check_review(review(observed_failures=[finding('tag was not selected.', 'tag')]),
                 ledger=ledger(), findings=[], failure={})


def test_success_claim_for_a_never_verified_field_is_rejected():
    with pytest.raises(TeacherCheckError, match='TEACHER_SUCCESS_CONTRADICTS_OBSERVER'):
        check_review(review(verified_successes=[finding('Tag selected.', 'tag')]), ledger=ledger(), findings=[],
                     failure={})


def test_confirmed_defect_must_be_reported_but_suspected_need_not():
    confirmed = {'code': 'OBSERVER_PREDICATE_OUTSIDE_CONTRACT', 'stage': 'setup', 'field': 'ttl', 'confirmed': True,
                 'defect': True, 'evidence_refs': ['r:5']}
    with pytest.raises(TeacherCheckError, match='TEACHER_OMITTED_CONFIRMED_DEFECT'):
        check_review(review(), ledger=ledger(), findings=[confirmed], failure={})
    check_review(review(classification='CODE_FIX_REQUIRED', root_cause='OBSERVER_VERIFICATION',
                        capability_defects=[finding('The Observer requires ttl outside the contract.', 'ttl')]),
                 ledger=ledger(), findings=[confirmed], failure={})
    suspected = {**confirmed, 'code': 'VERIFIED_FIELD_REGRESSED', 'confirmed': False}
    check_review(review(), ledger=ledger(), findings=[suspected], failure={})


@pytest.mark.parametrize('changes, failure, code', [
    ({'root_cause': 'UNCERTAIN_PERSISTENCE'}, {}, 'TEACHER_ROOT_CAUSE_WITHOUT_UNCERTAIN_DISPATCH'),
    ({'root_cause': 'AUTHORIZATION_SECURITY'}, {'owner': 'recognition'}, 'TEACHER_ROOT_CAUSE_CONTRADICTS_FAILURE_OWNER'),
    ({'root_cause': 'EXECUTOR_IMPLEMENTATION', 'classification': 'MODEL_STRATEGY'}, {},
     'TEACHER_ROOT_CAUSE_CLASSIFICATION_MISMATCH'),
])
def test_root_cause_must_agree_with_the_ledger(changes, failure, code):
    with pytest.raises(TeacherCheckError, match=code):
        check_review(review(**changes), ledger=ledger(), findings=[], failure=failure)


def test_uncertain_persistence_is_accepted_with_an_uncertain_dispatch():
    uncertain = ledger(dispatches={'count': 1, 'uncertain': [{'ref': 'c:4', 'field': 'tag'}], 'attempt_uncertain': True})
    check_review(review(root_cause='UNCERTAIN_PERSISTENCE'), ledger=uncertain, findings=[], failure={})


def procedure(pid, steps, field='tag'):
    return {'id': pid, 'kind': 'primary', 'stage': 'setup', 'field': field, 'when': 'w',
            'steps': [{'tool': tool, 'instruction': 'i'} for tool in steps], 'verify': 'v', 'evidence_refs': ['c:4']}


def test_read_only_advice_cannot_replace_a_verified_procedure():
    data = review(revision=patch(replace_procedures=[procedure('setup-tag-owned-option', ['browser_observe'])]))
    with pytest.raises(TeacherCheckError, match='TEACHER_GENERIC_ADVICE_REPLACES_VERIFIED_PROCEDURE'):
        check_review(data, ledger=ledger(), findings=[], failure={},
                     parent_statuses={'setup-tag-owned-option': {'status': 'verified'}})
    # A replacement with a page-changing step is a real procedural change and is allowed.
    data = review(revision=patch(replace_procedures=[
        procedure('setup-tag-owned-option', ['browser_observe', 'browser_click'])]))
    check_review(data, ledger=ledger(), findings=[], failure={},
                 parent_statuses={'setup-tag-owned-option': {'status': 'verified'}})


def test_an_exhausted_approach_is_not_proposed_again():
    with pytest.raises(TeacherCheckError, match='TEACHER_REPEATS_EXHAUSTED_APPROACH'):
        check_review(review(revision=patch(add_procedures=[procedure('tag-option-click', ['browser_click'])])),
                     ledger=ledger(), findings=[], failure={})
    # A refused (never dispatched) approach is not exhausted.
    check_review(review(revision=patch(add_procedures=[procedure('tag-dropdown-click', ['browser_click'])])),
                 ledger=ledger(), findings=[], failure={})


def test_review_schema_requires_root_cause_and_proposals_on_the_strict_wire():
    schema = GenericStrategyReview.model_json_schema()
    assert {'root_cause', 'knowledge_proposals'} <= set(schema['required'])
    finding_schema = schema['$defs']['Finding']
    assert 'field' in finding_schema['required']


def test_teacher_context_retrieves_scoped_knowledge_and_success_facts():
    store = knowledge.load_store()
    context = teacher_context(ledger(), store, channel='sms', failure={'stage': 'setup',
                              'code': 'SMS_TARGET_NOT_OWNED_BY_PAYLOAD_FIELD'}, findings=[])
    assert context['knowledge'] and len(context['knowledge']) <= 10
    assert context['knowledge_provenance']['base_sha256'] == store.base_sha256
    assert context['success_observations']['verified_by']


# ----- the integrated Teacher path ---------------------------------------------------------------------------

def captured():
    rows = events()
    built = build_ledger(rows, sms_spec(), final_readback=rows[-1])
    return {'events': rows, 'ledger': built, 'field_outcomes': {}, 'deterministic_findings': built['findings'],
            'observations': {'setup': rows[-1], 'terminal': {}, 'capture_gaps': []}, 'catalogs': {},
            'payload': {'tag': 'test'}, 'exercises': [], 'crops': {}, 'stage': 'setup', 'attempt_sha256': 'x' * 64}


def alias(packet, ref):
    """A stand-in Teacher's citation: the final readback ('final') or the event of an approach label. The
    compact correction index lists kind and approach_label only, so the final readback is the last one."""
    rows = [row for row in packet.get('chronological_events') or packet['evidence_index'] if row.get('E')]
    if ref == 'final':
        return [row for row in rows if row.get('kind') == 'sms_stage_readback'][-1]['E']
    return next(row['E'] for row in rows if row.get('approach_label') == ref)


def proposal(packet):
    return {'layer': 4, 'kind': 'recovery', 'title': 'Unowned tag click: choose a target from the refusal owned targets',
            'stages': ['setup'], 'fields': ['tag'], 'failure_codes': ['TARGET_NOT_OWNED_BY_PAYLOAD_FIELD'],
            'also_applies_to': [], 'preconditions': ['A tag click was refused as not owned by the field.'],
            'procedure': ['Click a commit target listed in the refusal owned targets for the tag field.'],
            'recovery': [], 'failure_signatures': [], 'limitations': [],
            'evidence_refs': [alias(packet, 'tag-dropdown-click')]}


def test_teacher_packet_carries_ledger_and_knowledge_and_contradictions_are_corrected(tmp_path, monkeypatch):
    from modules.sms import review as review_module

    monkeypatch.setattr(learning, 'STRATEGY_ROOT', tmp_path)
    strategy = learning.load_generic_strategy(root=tmp_path)

    def contradicts(packet):  # campaign_name has a final verified readback: rejected and corrected
        final = alias(packet, 'final')
        return review(evidence_refs=[final], observed_failures=[finding('campaign_name was not verified.', None, [final])])

    def valid(packet):
        final = alias(packet, 'final')
        return review(evidence_refs=[final], knowledge_proposals=[proposal(packet)],
                      verified_successes=[finding('Campaign name verified.', 'campaign_name', [final])])

    calls = fake_teacher(monkeypatch, [contradicts, valid])
    assessment = asyncio.run(review_module.review_generic_campaign(
        trace(), SimpleNamespace(teacher_input=24000, sms_teacher_output=6000),
        SimpleNamespace(max_requests=3, requests=0), tmp_path, task_digest=TASK, strategy=strategy,
        failure={'owner': 'recognition', 'stage': 'setup'}, captured=captured()))
    first = calls[0]
    assert first['observer_field_outcomes']['setup']['campaign_name']['status'] == 'VERIFIED'
    assert first['observer_field_outcomes']['setup']['campaign_name']['verified_ref'].startswith('E')
    assert first['execution_ledger']['approaches'] and first['knowledge']
    assert assessment['corrections'][0]['error'] == 'TEACHER_FAILURE_CONTRADICTS_OBSERVER'
    assert assessment['status'] == 'ANALYZED' and assessment['root_cause'] == 'PROCEDURAL_GUIDANCE'
    # Suspected findings never force CODE_FIX_REQUIRED; the Teacher's classification stands.
    assert assessment['classification'] == 'MODEL_STRATEGY' and assessment['suspected_implementation_defects'] == []
    update = assessment['knowledge_update']
    assert update['status'] == 'ACTIVATED' and update['entries'][0]['status'] == {'sms': 'hypothesis'}
    store = knowledge.load_store()
    learned = next(entry for entry in store.entries if entry['id'] == update['entries'][0]['id'])
    assert learned['source'] == 'teacher' and learned['layer'] == 4 and learned['channels'] == ['sms']
    assert knowledge.effective_status(learned, 'rcs') is None
    assert assessment['ledger_summary']['fields']['setup'] == {'campaign_name': 'VERIFIED', 'tag': 'UNRESOLVED'}


def test_an_invalid_knowledge_proposal_is_corrected_not_activated(tmp_path, monkeypatch):
    from modules.sms import review as review_module

    monkeypatch.setattr(learning, 'STRATEGY_ROOT', tmp_path)
    strategy = learning.load_generic_strategy(root=tmp_path)

    def browser_layer_names_field(packet):
        bad = {**proposal(packet), 'layer': 1, 'fields': [], 'title': 'Pick the tag from owned targets first'}
        return review(evidence_refs=[alias(packet, 'final')], knowledge_proposals=[bad])

    calls = fake_teacher(monkeypatch, [browser_layer_names_field])
    assessment = asyncio.run(review_module.review_generic_campaign(
        trace(), SimpleNamespace(teacher_input=24000, sms_teacher_output=6000),
        SimpleNamespace(max_requests=3, requests=0), tmp_path, task_digest=TASK, strategy=strategy,
        failure={'owner': 'recognition', 'stage': 'setup'}, captured=captured()))
    assert len(calls) == 3 and assessment['status'] == 'ANALYSIS_REJECTED'
    assert {row['error'] for row in assessment['corrections']} == {'KNOWLEDGE_BROWSER_LAYER_NAMES_APPLICATION'}
    assert knowledge.load_overlay()[1] is None


def test_observer_exercises_promote_linked_knowledge_and_never_raise(tmp_path, monkeypatch):
    base, digest = knowledge.load_base()
    linked = next(entry for entry in base if 'setup-tag-owned-option' in entry.get('procedure_ids', ()))
    # A copy of the base where the linked entry is only engineering-confirmed on SMS.
    demoted = [{**entry, 'status': {**entry['status'], 'sms': 'engineering_confirmed'}} if entry is linked else entry
               for entry in base]
    monkeypatch.setattr(knowledge, 'load_base', lambda directory=None: (demoted, digest))
    exercise = {'procedure': 'setup-tag-owned-option', 'stage': 'setup', 'field': 'tag', 'action_refs': ['c:2'],
                'readback_ref': 'r:5', 'outcome': 'VERIFIED'}
    seen = []
    result = knowledge.observe_exercises('sms', 'run1', [exercise],
                                         trace=SimpleNamespace(agent_event=lambda kind, **data: seen.append(kind)))
    assert result['status'] == 'UPDATED' and seen == ['knowledge_observer_outcomes']
    promoted = next(entry for entry in knowledge.load_store().entries if entry['id'] == linked['id'])
    assert knowledge.effective_status(promoted, 'sms') == 'live_verified'
    assert knowledge.observe_exercises('sms', 'run1', [exercise])['status'] == 'NO_CHANGE'
    broken = tmp_path / 'broken'
    broken.mkdir()
    (broken / 'active.json').write_text('{not json', encoding='utf-8')
    assert knowledge.observe_exercises('sms', 'run1', [exercise], root=broken)['status'] != 'UPDATED'
