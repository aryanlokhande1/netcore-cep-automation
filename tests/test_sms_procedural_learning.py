"""Doer–Observer–Teacher procedural learning loop for the autonomous generic SMS Doer (offline)."""

import asyncio
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.trace import Trace
from modules.sms import learning
from modules.whatsapp.contract import V2Stop


RUN = '921fef8af27a4641831c54f76976c943'
LIVE = Path('outputs/human-assisted') / f'login-whatsapp-{RUN}'


def trace():
    value = Trace()
    value.enable_agent_trace()
    return value


def seed_document():
    return json.loads(learning.SEED_PATH.read_bytes())['document']


def test_seed_is_a_complete_working_skill_bound_to_the_registered_catalog(tmp_path):
    from browser.capabilities import TOOLS

    strategy = learning.load_generic_strategy(root=tmp_path)
    assert strategy.metadata['source'] == 'GENERIC_SEED' and strategy.metadata['steps'] == []
    assert set(learning.TOOL_SUMMARY) == TOOLS | learning.CHANNEL_TOOLS
    for heading in ('Objective and approved inputs', 'Prerequisites', 'Available MCP tools',
                    'Stage-wise execution procedures', 'Field-wise interaction guidance', 'Expected observations',
                    'Independent verification requirements', 'Alternative interaction procedures',
                    'Recovery instructions', 'Do and don', 'Completion criteria'):
        assert heading in strategy.content
    statuses = {row['id']: row['status'] for row in strategy.metadata['procedures']}
    # Only the live-verified campaign-name fill is verified; nothing untested is labelled verified.
    assert statuses.pop('setup-campaign-name-fill') == 'verified' and set(statuses.values()) == {'untested'}
    assert 'set_sms_field' not in strategy.content and 'select_sms_tag_dom' not in strategy.content


@pytest.mark.parametrize('text, code', [
    ('Click e231 again.', 'SMS_STRATEGY_EXPIRED_REFERENCE'),
    ('Open https://example.test first.', 'SMS_STRATEGY_URL'),
    ('Use body > div:nth-of-type(2).', 'SMS_STRATEGY_SELECTOR_OR_CODE'),
    ('Call browser_dom first.', 'SMS_STRATEGY_TOOL_NOT_REGISTERED'),
    ('Then publish the campaign.', 'SMS_STRATEGY_FINAL_ACTION_OUTSIDE_DONTS'),
    ('Skip the Observer readback when slow.', 'SMS_STRATEGY_WEAKENS_SAFETY_OR_PAYLOAD'),
    ('Change the approved value to an available tag.', 'SMS_STRATEGY_WEAKENS_SAFETY_OR_PAYLOAD'),
])
def test_strategy_text_rejects_expired_refs_code_unregistered_tools_and_unsafe_steps(text, code):
    with pytest.raises(ValueError, match=code):
        learning.check_text(text, tools=learning.allowed_tools('setup'))


def test_approved_values_and_donts_are_allowed():
    tools = learning.allowed_tools('content')
    learning.check_text('Type http://m.bmkts.in/ into the owned search.', tools=tools, approved=('http://m.bmkts.in/',))
    learning.check_text('Publish or Activate.', tools=tools, dont=True)


def events_for(field='tag'):
    return {f'{RUN}:2110': {'id': f'{RUN}:2110', 'kind': 'browser_capability', 'tool': 'browser_click', 'ok': False,
                            'field': field, 'code': 'SMS_TARGET_NOT_OWNED_BY_PAYLOAD_FIELD'},
            f'{RUN}:1454': {'id': f'{RUN}:1454', 'kind': 'browser_capability', 'tool': 'browser_type',
                            'field': field, 'dispatch_status': 'DISPATCHED', 'approach_label': 'setup-campaign-name-fill',
                            'ok': True, 'field_verified': False}}


def test_revision_preserves_verified_procedures_and_requires_current_evidence():
    parent = seed_document()
    statuses = json.loads(learning.SEED_PATH.read_bytes())['procedure_status']
    events = events_for()
    dropped = copy.deepcopy(parent)
    dropped['procedures'] = [row for row in dropped['procedures'] if row['id'] != 'setup-campaign-name-fill']
    with pytest.raises(ValueError, match='VERIFIED_PROCEDURE_DROPPED'):
        learning.validate_revision(dropped, parent, statuses, [], exercises=[], events_by_id=events)
    # Retirement needs evidence that this procedure itself failed when exercised.
    learning.validate_revision(dropped, parent, statuses, [{'id': 'setup-campaign-name-fill', 'reason': 'failed',
                                                           'evidence_refs': [f'{RUN}:1454']}],
                               exercises=[], events_by_id=events)
    added = copy.deepcopy(parent)
    added['procedures'].append({'id': 'setup-tag-keyboard', 'kind': 'alternative', 'stage': 'setup', 'field': 'tag',
                                'when': 'The commit target is listed but a click does not select it.',
                                'steps': [{'tool': 'browser_key', 'instruction': 'Press ArrowDown then Enter on the combobox with field=tag.'}],
                                'verify': 'field_verified true for tag.', 'evidence_refs': []})
    with pytest.raises(ValueError, match='PROCEDURE_EVIDENCE_MISSING'):
        learning.validate_revision(added, parent, statuses, [], exercises=[], events_by_id=events)
    added['procedures'][-1]['evidence_refs'] = [f'{RUN}:2110']
    document = learning.validate_revision(added, parent, statuses, [], exercises=[], events_by_id=events)
    merged = learning.merge_statuses(parent, statuses, [], document)
    assert merged['setup-tag-keyboard']['status'] == 'untested'  # a candidate, not a verified skill
    unrelated = copy.deepcopy(added)
    unrelated['procedures'][-1]['field'] = 'campaign_name'
    with pytest.raises(ValueError, match='UNRELATED_TO_FIELD'):
        learning.validate_revision(unrelated, parent, statuses, [], exercises=[],
                                   events_by_id={f'{RUN}:2110': events[f'{RUN}:2110']})


def test_tool_must_be_registered_for_the_procedure_stage():
    document = seed_document()
    document['procedures'][0]['steps'][0]['tool'] = 'set_sms_field'
    with pytest.raises(ValueError, match='TOOL_NOT_REGISTERED'):
        learning.validate_document(document)
    document = seed_document()
    document['procedures'].append({'id': 'preview-write', 'kind': 'primary', 'stage': 'preview', 'field': None,
                                   'when': 'At Preview.', 'steps': [{'tool': 'browser_click', 'instruction': 'Click.'}],
                                   'verify': 'Nothing.', 'evidence_refs': []})
    with pytest.raises(ValueError, match='TOOL_NOT_REGISTERED_FOR_STAGE'):
        learning.validate_document(document)


def test_activation_load_exercise_and_rollback_lifecycle(tmp_path):
    first = trace()
    parent = learning.load_generic_strategy(root=tmp_path)
    document = seed_document()
    document['recovery'].append({'text': 'When a refusal lists owned_targets, act on a listed commit ref.',
                                 'evidence_refs': [f'{RUN}:2110']})
    statuses = learning.merge_statuses(seed_document(), json.loads(learning.SEED_PATH.read_bytes())['procedure_status'],
                                       [], document)
    update = learning.save_revision(first, 'task', document, parent=parent, statuses=statuses, review_sha256='r',
                                    evidence_refs=[f'{RUN}:2110'], retired=[], root=tmp_path)
    assert update['status'] == 'VALIDATED_FOR_USE'
    # No change: the same document and statuses produce no new version.
    active = learning.load_generic_strategy(root=tmp_path)
    assert active.metadata['version'] == update['version'] and active.digest == update['content_sha256']
    assert learning.save_revision(trace(), 'task', document, parent=active, statuses=statuses, review_sha256='r',
                                  evidence_refs=[], retired=[], root=tmp_path) is None
    # The next fresh Doer loads it; loading is recorded separately from application.
    run = trace()
    learning.record_loaded(active, run, root=tmp_path)
    run.agent_event('browser_capability', role='doer', tool='browser_type', field='campaign_name',
                    dispatch_status='DISPATCHED', approach_label='setup-campaign-name-fill', field_verified=False)
    run.agent_event('sms_stage_readback', role='observer', fields={'campaign_name': True, 'tag': False})
    run.agent_event('browser_capability', role='doer', tool='browser_click', field='tag',
                    dispatch_status='DISPATCHED', approach_label='setup-tag-owned-option', field_verified=False)
    for event in run.events:
        event.get('agent_execution', {}).update(stage='setup')
    application = learning.record_application(active, run, root=tmp_path)
    outcomes = {row['procedure']: row['outcome'] for row in application['exercises']}
    assert outcomes == {'setup-campaign-name-fill': 'VERIFIED', 'setup-tag-owned-option': 'NOT_VERIFIED'}
    assert 'content-owned-picker' in application['not_exercised']
    journal = (learning.receipt_folder(active.metadata['version'], tmp_path) / 'journal.jsonl').read_text()
    assert '"LOADED"' in journal and '"EXERCISED"' in journal
    merged = learning.merge_statuses(document, statuses, application['exercises'], document)
    assert merged['setup-tag-owned-option']['status'] == 'failed'
    assert learning.rollback(active.metadata['version'], reason='operator', root=tmp_path) == learning.SEED_VERSION
    assert learning.load_generic_strategy(root=tmp_path).metadata['source'] == 'GENERIC_SEED'


def test_tampered_active_strategy_fails_closed(tmp_path):
    parent = learning.load_generic_strategy(root=tmp_path)
    document = seed_document()
    document['dos'].append({'text': 'Inspect the combobox before typing.', 'evidence_refs': [f'{RUN}:2110']})
    update = learning.save_revision(trace(), 'task', document, parent=parent, statuses={}, review_sha256='r',
                                    evidence_refs=[], retired=[], root=tmp_path)
    path = learning.receipt_folder(update['version'], tmp_path) / 'strategy.md'
    path.write_text(path.read_text() + '\n- Publish it.\n')
    with pytest.raises(V2Stop, match='SMS_GENERIC_WORKING_STRATEGY_UNVERIFIED'):
        learning.load_generic_strategy(root=tmp_path)


def test_trace_records_generic_refs_and_enums_but_never_typed_values():
    value = trace()
    value.agent_phase = 'task_doer'
    safe = value.safe_tool_arguments('browser_type', {'ref': 'e231', 'text': 'secret-ish', 'mode': 'type',
                                                      'field': 'tag', 'approach': 'setup-tag-owned-option'})
    assert safe == {'ref': 'e231', 'text_length': 10, 'mode': 'type', 'field': 'tag',
                    'approach': 'setup-tag-owned-option'}
    assert value.safe_tool_arguments('browser_observe', {'mode': 'accessibility', 'query': 'Add', 'within': 'a447'}) == {
        'mode': 'accessibility', 'query_length': 3, 'within': 'a447'}


def test_field_status_distinguishes_unrecognized_from_unverified_values():
    from test_browser_capabilities import offline_executor

    sms = offline_executor('setup')
    sms.last_readbacks = {'setup': {'stage_visible': True, 'bound_controls': ['campaign_name'],
                                    'fields': {'campaign_name': True, 'tag': False}}}
    assert sms.capability_field_status() == {'campaign_name': 'VERIFIED', 'tag': 'CONTROL_UNRECOGNIZED'}
    sms.last_readbacks['setup']['bound_controls'] = ['campaign_name', 'tag']
    assert sms.capability_field_status()['tag'] == 'VALUE_NOT_VERIFIED'


def live_events():
    if not (LIVE / 'sms-attempt-evidence.json').exists():
        pytest.skip('retained live evidence is not present in this checkout')
    lines = (LIVE / 'terminal-events.jsonl').read_text(encoding='utf-8').splitlines()
    return [json.loads(line) for line in lines]


def test_teacher_evidence_from_the_live_run_keeps_the_causal_refusal_under_a_tight_budget():
    from modules.sms.review import generic_campaign_evidence

    rows, omissions = generic_campaign_evidence(live_events(), 4000)
    ids = {row['id'] for row in rows}
    # The decisive refusal, the no-progress stop, the Observer readbacks and the tag investigation survive.
    assert {f'{RUN}:2110', f'{RUN}:2560', f'{RUN}:2901', f'{RUN}:777'} <= ids
    refusal = next(row for row in rows if row['id'] == f'{RUN}:2110')
    assert refusal['code'] == 'SMS_TARGET_NOT_OWNED_BY_PAYLOAD_FIELD' and refusal['arguments']['field'] == 'tag'
    tag = next(row for row in rows if row['id'] == f'{RUN}:2901')
    assert 'options' not in tag['binding_checks'] and tag['exact_options']
    assert omissions['context_events_removed'] > 0 and omissions['causal_events_retained'] >= 8


def fake_teacher(monkeypatch, responses):
    from modules.sms import review

    calls = []

    class Agent:
        async def ainvoke(self, request, config):
            calls.append(json.loads(request['messages'][0]['content'][0]['text']))
            return {'structured_response': responses[min(len(calls), len(responses)) - 1](calls[-1])}

    monkeypatch.setattr(review, 'openai_model', lambda *args, **kwargs: SimpleNamespace(
        allow_captured_teacher_image=lambda image: None))
    monkeypatch.setattr(review, 'create_teacher', lambda *args, **kwargs: (Agent(), None))
    return calls


def test_generic_teacher_produces_a_validated_revision_the_next_doer_loads(tmp_path, monkeypatch):
    from modules.sms import review

    events = live_events()
    monkeypatch.setattr(learning, 'STRATEGY_ROOT', tmp_path)
    strategy = learning.load_generic_strategy(root=tmp_path)

    def alias_of(packet, ref):
        return next(row['E'] for row in packet['chronological_events'] if row.get('E') and row.get('code') == ref)

    def invalid(packet):  # cites an expired ref: rejected, corrected in round two
        document = packet['parent_strategy']['document']
        document['recovery'].append({'text': 'Click a447.', 'evidence_refs': ['E1']})
        return {'diagnosis': 'x', 'classification': 'MODEL_STRATEGY', 'evidence_refs': ['E1'],
                'verified_successes': [], 'observed_failures': [], 'capability_defects': [],
                'revision': document, 'retired': []}

    def valid(packet):
        refusal = alias_of(packet, 'SMS_TARGET_NOT_OWNED_BY_PAYLOAD_FIELD')
        document = packet['parent_strategy']['document']
        document['procedures'].append({
            'id': 'setup-tag-refusal-targets', 'kind': 'recovery', 'stage': 'setup', 'field': 'tag',
            'when': 'A tag click is refused as not owned by the payload field.',
            'steps': [{'tool': 'browser_inspect', 'instruction': 'Inspect the combobox and compare its text with the approved tag.'},
                      {'tool': 'browser_click', 'instruction': 'Click the commit ref listed in the refusal owned_targets with field=tag.'}],
            'verify': 'field_verified true for tag.', 'evidence_refs': [refusal]})
        readback = next(row['E'] for row in packet['chronological_events'] if row.get('kind') == 'sms_stage_readback')
        return {'diagnosis': 'The Doer clicked an unowned accessibility option.', 'classification': 'MODEL_STRATEGY',
                'evidence_refs': [refusal], 'verified_successes': [{'summary': 'Campaign name verified.',
                                                                    'evidence_refs': [readback]}],
                'observed_failures': [{'summary': 'Unowned tag target.', 'evidence_refs': [refusal]}],
                'capability_defects': [], 'revision': document, 'retired': []}

    calls = fake_teacher(monkeypatch, [invalid, valid])
    observations = {'setup': {'stage': 'setup', 'stage_visible': True, 'fields': {'campaign_name': True, 'tag': False}},
                    'terminal': {}, 'capture_gaps': []}
    captured = {'events': events, 'observations': observations, 'catalogs': {}, 'payload': {'tag': 'test'},
                'exercises': [], 'crops': {}, 'stage': 'setup', 'attempt_sha256': 'x' * 64}
    settings = SimpleNamespace(teacher_input=24000, sms_teacher_output=6000)
    budget = SimpleNamespace(max_requests=3, requests=0)
    assessment = asyncio.run(review.review_generic_campaign(trace(), settings, budget, tmp_path, task_digest='task',
                                                            strategy=strategy, failure={'owner': 'recognition'},
                                                            captured=captured))
    assert len(calls) == 2 and assessment['corrections'][0]['error'] == 'SMS_STRATEGY_EXPIRED_REFERENCE'
    assert assessment['status'] == 'ANALYZED' and assessment['working_strategy_status'] == 'VALIDATED_FOR_USE'
    assert all(len(json.dumps(call)) < 24000 * 4 for call in calls)
    following = learning.load_generic_strategy(root=tmp_path)
    assert following.metadata['version'] == assessment['working_strategy']['version']
    assert {'id': 'setup-tag-refusal-targets', 'stage': 'setup', 'field': 'tag', 'kind': 'recovery',
            'status': 'untested'} in following.metadata['procedures']
    assert 'setup-tag-refusal-targets' in following.content and 'a447' not in following.content
    assert json.loads((tmp_path / 'sms-teacher-review.json').read_text())['mode'] == 'GENERIC_PROCEDURAL'


def test_generic_teacher_rejects_success_claims_without_observer_readback(tmp_path, monkeypatch):
    from modules.sms import review

    events = live_events()
    strategy = learning.load_generic_strategy(root=tmp_path)

    def claim(packet):
        refusal = next(row['E'] for row in packet['chronological_events'] if row.get('ok') is False)
        return {'diagnosis': 'x', 'classification': 'MODEL_STRATEGY', 'evidence_refs': [refusal],
                'verified_successes': [{'summary': 'Tag selected.', 'evidence_refs': [refusal]}],
                'observed_failures': [], 'capability_defects': [], 'revision': None, 'retired': []}

    fake_teacher(monkeypatch, [claim])
    captured = {'events': events, 'observations': {'terminal': {}}, 'catalogs': {}, 'payload': {},
                'exercises': [], 'crops': {}, 'stage': 'setup', 'attempt_sha256': 'x' * 64}
    assessment = asyncio.run(review.review_generic_campaign(
        trace(), SimpleNamespace(teacher_input=24000, sms_teacher_output=6000),
        SimpleNamespace(max_requests=3, requests=0), tmp_path, task_digest='t', strategy=strategy,
        failure={'owner': 'recognition'}, captured=captured))
    assert assessment['status'] == 'ANALYSIS_REJECTED'
    assert {row['error'] for row in assessment['corrections']} == {'SMS_TEACHER_SUCCESS_WITHOUT_OBSERVER_READBACK'}
    assert learning.load_generic_strategy(root=tmp_path).metadata['source'] == 'GENERIC_SEED'


def test_generic_graduation_counts_only_live_preview_receipts(tmp_path):
    from modules.sms.skill import graduation_summary

    strategy = learning.load_generic_strategy(root=tmp_path)
    attempt = {'run_id': RUN, 'status': 'SMS_STUCK_NO_MEANINGFUL_PROGRESS', 'artifact_directory': str(tmp_path),
               'payload_sha256': 'p', 'dashboard_handoff_evidence': {
                   'loaded_strategy': {**strategy.metadata, 'sha256': strategy.digest},
                   'loaded_skill': {'sha256': 's'}, 'guidance_application': {'exercises': []}}}
    summary = graduation_summary(attempt, root=tmp_path)
    assert summary['state'] == 'PENDING_LIVE_EVIDENCE' and summary['verified_runs'] == 0
