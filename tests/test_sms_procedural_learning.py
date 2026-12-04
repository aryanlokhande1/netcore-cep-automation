"""Doer–Observer–Teacher procedural learning loop for the autonomous generic SMS Doer (offline)."""

import asyncio
import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.trace import Trace
from modules.sms import learning
from modules.whatsapp.contract import V2Stop


RUN = '921fef8af27a4641831c54f76976c943'
TASK = '2d7e720e9c458edaf12307e7edbce6c2583037b89cc1acee03c00bc68e2c0c7c'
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
    update = learning.save_revision(first, TASK, document, parent=parent, statuses=statuses, review_sha256='r',
                                    evidence_refs=[f'{RUN}:2110'], retired=[], root=tmp_path)
    assert update['status'] == 'VALIDATED_FOR_USE'
    # No change: the same document and statuses produce no new version.
    active = learning.load_generic_strategy(root=tmp_path)
    assert active.metadata['version'] == update['version'] and active.digest == update['content_sha256']
    assert learning.save_revision(trace(), TASK, document, parent=active, statuses=statuses, review_sha256='r',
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


def test_tampered_active_strategy_is_never_loaded_and_its_verified_parent_is(tmp_path):
    """Changed bytes are never loaded. The channel stays usable on the nearest verifiable ancestor (here the
    hash-pinned seed), and the skipped version is named (live 3610874e: an unloadable active version stopped
    the SMS Doer before it started)."""
    parent = learning.load_generic_strategy(root=tmp_path)
    document = seed_document()
    document['dos'].append({'text': 'Inspect the combobox before typing.', 'evidence_refs': [f'{RUN}:2110']})
    update = learning.save_revision(trace(), TASK, document, parent=parent, statuses={}, review_sha256='r',
                                    evidence_refs=[], retired=[], root=tmp_path)
    path = learning.receipt_folder(update['version'], tmp_path) / 'strategy.md'
    path.write_text(path.read_text() + '\n- Publish it.\n')
    loaded = learning.load_generic_strategy(root=tmp_path)
    assert loaded.metadata['source'] == 'GENERIC_SEED' and loaded.digest == parent.digest
    assert 'Publish it' not in loaded.content
    assert [row['version'] for row in loaded.metadata['skipped_versions']] == [update['version']]
    assert loaded.metadata['skipped_versions'][0]['reason'].startswith('VERSION_UNVERIFIED')
    # The seed itself is pinned by source hash: a changed seed is a source defect and still stops.
    original = learning.SMS.seed_sha256
    try:
        object.__setattr__(learning.SMS, 'seed_sha256', '0' * 64)
        with pytest.raises(V2Stop, match='SMS_GENERIC_WORKING_STRATEGY_UNVERIFIED'):
            learning.load_generic_strategy(root=tmp_path)
    finally:
        object.__setattr__(learning.SMS, 'seed_sha256', original)


def test_a_renderer_change_never_invalidates_a_published_version(tmp_path, monkeypatch):
    """Live 3610874e: 3d7e4bf changed how an empty Preview section renders; the stored, hash-verified bytes of
    the active Teacher version no longer equalled a re-render and the channel stopped. Stored bytes are
    authoritative; the Doer's stage view comes from the validated document with the current code."""
    parent = learning.load_generic_strategy(root=tmp_path)
    document = seed_document()
    document['dos'].append({'text': 'Inspect the combobox before typing.', 'evidence_refs': [f'{RUN}:2110']})
    update = learning.save_revision(trace(), TASK, document, parent=parent, statuses={}, review_sha256='r',
                                    evidence_refs=[], retired=[], root=tmp_path)
    # Publish the same validated version as an earlier renderer would have written it (consistent hashes).
    folder = learning.receipt_folder(update['version'], tmp_path)
    stored = (folder / 'strategy.md').read_bytes().replace(b'## 11. Completion criteria', b'## 11. Completion')
    digest = hashlib.sha256(stored).hexdigest()
    (folder / 'strategy.md').write_bytes(stored)
    meta = json.loads((folder / 'provenance.json').read_bytes())
    (folder / 'provenance.json').write_text(json.dumps({**meta, 'content_sha256': digest}))
    pointer = learning.generic_root(tmp_path) / 'active.json'
    pointer.write_text(json.dumps({**json.loads(pointer.read_bytes()), 'sha256': digest}))
    loaded = learning.load_generic_strategy(root=tmp_path)
    assert loaded.metadata['version'] == update['version'] and loaded.content.encode('utf-8') == stored
    assert loaded.digest == digest and 'skipped_versions' not in loaded.metadata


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


def rows_of(packet):
    # A first request carries the evidence; a correction carries its compact one-line index.
    return packet.get('chronological_events') or packet['evidence_index']


def patch(**changes):
    """A Teacher revision patch; unnamed parent items are inherited unchanged."""
    return {'add_procedures': [], 'replace_procedures': [], 'add_notes': [], 'replace_notes': [], 'remove_notes': [],
            **changes}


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
        return next(row['E'] for row in rows_of(packet) if row.get('E') and row.get('code') == ref)

    def invalid(packet):  # cites an expired ref: rejected, corrected in round two
        return {'diagnosis': 'x', 'classification': 'MODEL_STRATEGY', 'evidence_refs': ['E1'],
                'verified_successes': [], 'observed_failures': [], 'capability_defects': [],
                'revision': patch(add_notes=[{'section': 'recovery', 'field': None, 'text': 'Click a447.',
                                              'evidence_refs': ['E1']}]), 'retired': []}

    def valid(packet):
        refusal = alias_of(packet, 'SMS_TARGET_NOT_OWNED_BY_PAYLOAD_FIELD')
        added = []
        added.append({
            'id': 'setup-tag-refusal-targets', 'kind': 'recovery', 'stage': 'setup', 'field': 'tag',
            'when': 'A tag click is refused as not owned by the payload field.',
            'steps': [{'tool': 'browser_inspect', 'instruction': 'Inspect the combobox and compare its text with the approved tag.'},
                      {'tool': 'browser_click', 'instruction': 'Click the commit ref listed in the refusal owned_targets with field=tag.'}],
            'verify': 'field_verified true for tag.', 'evidence_refs': [refusal]})
        readback = next(row['E'] for row in rows_of(packet) if row.get('kind') == 'sms_stage_readback')
        return {'diagnosis': 'The Doer clicked an unowned accessibility option.', 'classification': 'MODEL_STRATEGY',
                'evidence_refs': [refusal], 'verified_successes': [{'summary': 'Campaign name verified.',
                                                                    'evidence_refs': [readback]}],
                'observed_failures': [{'summary': 'Unowned tag target.', 'evidence_refs': [refusal]}],
                'capability_defects': [], 'revision': patch(add_procedures=added), 'retired': []}

    calls = fake_teacher(monkeypatch, [invalid, valid])
    observations = {'setup': {'stage': 'setup', 'stage_visible': True, 'fields': {'campaign_name': True, 'tag': False}},
                    'terminal': {}, 'capture_gaps': []}
    captured = {'events': events, 'observations': observations, 'catalogs': {}, 'payload': {'tag': 'test'},
                'exercises': [], 'crops': {}, 'stage': 'setup', 'attempt_sha256': 'x' * 64}
    settings = SimpleNamespace(teacher_input=24000, sms_teacher_output=6000)
    budget = SimpleNamespace(max_requests=3, requests=0)
    assessment = asyncio.run(review.review_generic_campaign(trace(), settings, budget, tmp_path, task_digest=TASK,
                                                            strategy=strategy, failure={'owner': 'recognition'},
                                                            captured=captured))
    assert len(calls) == 2 and assessment['corrections'][0]['error'] == 'SMS_STRATEGY_EXPIRED_REFERENCE'
    assert assessment['corrections'][0]['location'] == 'revision.add_notes[0]'
    assert assessment['status'] == 'ANALYZED' and assessment['working_strategy_status'] == 'VALIDATED_FOR_USE'
    # The Teacher edits notes by handle and never receives (or copies) inherited citations.
    assert 'notes' in calls[0]['parent_strategy']['document'] and 'evidence_refs' not in json.dumps(
        calls[0]['parent_strategy']['document'])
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
        refusal = next(row['E'] for row in rows_of(packet) if row.get('ok') is False)
        return {'diagnosis': 'x', 'classification': 'MODEL_STRATEGY', 'evidence_refs': [refusal],
                'verified_successes': [{'summary': 'Tag selected.', 'evidence_refs': [refusal]}],
                'observed_failures': [], 'capability_defects': [], 'revision': None, 'retired': []}

    fake_teacher(monkeypatch, [claim])
    captured = {'events': events, 'observations': {'terminal': {}}, 'catalogs': {}, 'payload': {},
                'exercises': [], 'crops': {}, 'stage': 'setup', 'attempt_sha256': 'x' * 64}
    assessment = asyncio.run(review.review_generic_campaign(
        trace(), SimpleNamespace(teacher_input=24000, sms_teacher_output=6000),
        SimpleNamespace(max_requests=3, requests=0), tmp_path, task_digest=TASK, strategy=strategy,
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


RUN2 = '8f38db7323be4e3fa00ba9672d290ba4'
LIVE2 = Path('outputs/human-assisted') / f'login-whatsapp-{RUN2}'


def live2():
    if not (LIVE2 / 'sms-attempt-evidence.json').exists():
        pytest.skip('retained live evidence is not present in this checkout')
    events = [json.loads(line) for line in (LIVE2 / 'terminal-events.jsonl').read_text(encoding='utf-8').splitlines()]
    result = json.loads((LIVE2 / 'sms-result.json').read_text(encoding='utf-8'))
    sealed = json.loads((LIVE2 / 'sms-attempt-evidence.json').read_text(encoding='utf-8'))
    return events, result, sealed


def test_live_rejected_note_was_inherited_guidance_and_only_a_true_addition_still_needs_evidence():
    from modules.sms import review

    events, result, _ = live2()
    aliases = next(e for e in events if e.get('kind') == 'sms_teacher_evidence_prepared')['evidence_alias_map']
    rows = [row for row in review.generic_campaign_evidence(events, 10 ** 6)[0] if row['id'] in set(aliases.values())]
    proposal = json.loads((LIVE2 / 'sms-teacher-review.json').read_text())['corrections'][0]['rejected_structured_response']
    seed = json.loads(learning.SEED_PATH.read_bytes())
    # Key-based redaction erased this stage's notes in the stored copy (now stored value-redacted).
    proposal['revision']['stage_notes']['content'] = seed['document']['stage_notes']['content']
    arguments = dict(parent_document=learning.validate_document(seed['document']),
                     parent_statuses=seed['procedure_status'], catalog_names=None, approved=('agent_test',),
                     exercises=result['dashboard_handoff_evidence']['guidance_application']['exercises'],
                     failure=result['failure'])
    # That live answer was a complete document (the schema before revision patches): validate it at the
    # complete-document level, with its aliases resolved as the review does.
    document = review._citations(proposal['revision'], lambda ref: aliases.get(ref, ref))
    by_id = {row['id']: row for row in rows}

    def check():
        return learning.validate_revision(
            document, arguments['parent_document'], arguments['parent_statuses'], proposal['retired'],
            exercises=arguments['exercises'], events_by_id=by_id, approved=arguments['approved'])
    with pytest.raises(ValueError, match='NOTE_EVIDENCE_MISSING') as error:
        check()
    # The paraphrased Audience stage note and the restated contract boundary no longer fail; the
    # remaining failure is an appended uncited sentence.
    assert error.value.location == 'expected_observations[0]'
    observation = document['expected_observations'][0]
    observation['text'] = observation['text'].split(' Re-discover')[0]
    assert proposal['classification'] == 'UI_EVIDENCE_GAP'
    assert 'setup-tag-owned-option' in {p['id'] for p in check()['procedures']}


def test_uncited_new_guidance_is_still_rejected():
    parent = seed_document()
    document = copy.deepcopy(parent)
    document['dos'].append({'text': 'Press Enter twice in the audience search to select faster.', 'evidence_refs': []})
    with pytest.raises(ValueError, match='NOTE_EVIDENCE_MISSING'):
        learning.validate_revision(document, parent, {}, [], exercises=[], events_by_id={})


def test_teacher_correction_is_compact_bounded_and_still_activates_a_complete_strategy(tmp_path, monkeypatch):
    from modules.sms import review

    events, result, sealed = live2()
    monkeypatch.setattr(learning, 'STRATEGY_ROOT', tmp_path)
    strategy = learning.load_generic_strategy(root=tmp_path)
    catalogs = {row['stage']: row['tools'] for row in sealed['model_tool_catalogs']}
    exercises = result['dashboard_handoff_evidence']['guidance_application']['exercises']

    def answer(packet, cite):
        refusal = next(row['E'] for row in rows_of(packet) if row.get('field') == 'include_audience'
                       and row.get('ok') is False)
        document = patch(add_notes=[{'section': 'stage_notes.content', 'field': None,
                                     'text': 'After an outcome-unverified audience click, gather fresh evidence.',
                                     'evidence_refs': [refusal] if cite else []}])
        return {'diagnosis': 'Audience readback lost the trigger.', 'classification': 'CODE_FIX_REQUIRED',
                'evidence_refs': [refusal], 'verified_successes': [], 'observed_failures': [
                    {'summary': 'Outcome unverified.', 'evidence_refs': [refusal]}],
                'capability_defects': [{'summary': 'Observer lost the trigger after selection.',
                                        'evidence_refs': [refusal]}], 'revision': document, 'retired': []}

    calls = fake_teacher(monkeypatch, [lambda packet: answer(packet, False), lambda packet: answer(packet, True)])
    value = trace()
    captured = {'events': events, 'observations': sealed['observer'], 'catalogs': catalogs, 'payload': {},
                'exercises': exercises, 'crops': {}, 'stage': 'audience', 'attempt_sha256': 'x' * 64}
    assessment = asyncio.run(review.review_generic_campaign(
        value, SimpleNamespace(teacher_input=24000, sms_teacher_output=6000),
        SimpleNamespace(max_requests=3, requests=0), tmp_path, task_digest=TASK, strategy=strategy,
        failure=result['failure'], captured=captured))
    sizes = [row['agent_execution'] for row in value.events
             if row.get('agent_execution', {}).get('kind') == 'sms_teacher_packet_size']
    assert len(calls) == 2 and 'evidence_index' in calls[1] and 'chronological_events' not in calls[1]
    assert calls[1]['validation']['location'] == 'revision.add_notes[0]'
    assert all(size['estimated_input_bound'] <= 24000 for size in sizes)
    assert sizes[1]['packet_tokens'] < sizes[0]['packet_tokens']
    assert assessment['working_strategy_status'] == 'VALIDATED_FOR_USE'
    following = learning.load_generic_strategy(root=tmp_path)
    statuses = {row['id']: row['status'] for row in following.metadata['procedures']}
    assert statuses['setup-tag-owned-option'] == 'verified' and statuses['audience-mode-and-include'] == 'failed'
    stored = json.loads((tmp_path / 'sms-teacher-review.json').read_text())
    rejected = stored['corrections'][0]['rejected_structured_response']['revision']['add_notes'][0]
    assert rejected['section'] == 'stage_notes.content' and rejected['text']  # value-redacted, not key-erased


def test_teacher_failure_keeps_observer_verified_procedures_and_is_not_a_code_fix(tmp_path, monkeypatch):
    from deep_agents.review_contract import EvidenceError
    from modules.sms import review
    from modules.sms.workflow import run_learning_iterations

    events, result, sealed = live2()
    monkeypatch.setattr(learning, 'STRATEGY_ROOT', tmp_path)
    strategy = learning.load_generic_strategy(root=tmp_path)

    def boundary(_packet):
        raise EvidenceError('TEACHER_INPUT_BOUND_EXCEEDS_CAP')

    fake_teacher(monkeypatch, [boundary])
    captured = {'events': events, 'observations': sealed['observer'], 'catalogs': {}, 'payload': {},
                'exercises': result['dashboard_handoff_evidence']['guidance_application']['exercises'],
                'crops': {}, 'stage': 'audience', 'attempt_sha256': 'x' * 64}
    assessment = asyncio.run(review.review_generic_campaign(
        trace(), SimpleNamespace(teacher_input=24000, sms_teacher_output=6000),
        SimpleNamespace(max_requests=3, requests=0), tmp_path, task_digest=TASK, strategy=strategy,
        failure=result['failure'], captured=captured))
    assert assessment['teacher_integration_failure'] is True and 'classification' not in assessment
    assert assessment['working_strategy']['source'] == 'OBSERVER_STATUS_UPDATE'
    following = learning.load_generic_strategy(root=tmp_path)
    statuses = {row['id']: row['status'] for row in following.metadata['procedures']}
    assert statuses['setup-campaign-name-fill'] == statuses['setup-tag-owned-option'] == 'verified'
    assert following.metadata['source'] == 'OBSERVER_STATUS_UPDATE'

    # Retry decision: the isolated observer stop with a preserved claim stays eligible; the Teacher
    # integration failure is reported separately instead of becoming a CODE_FIX_REQUIRED blocker.
    first = copy.deepcopy(result)
    first['dashboard_handoff_evidence']['teacher_review'] = assessment
    runs = []

    async def iteration(number):
        runs.append(number)
        return first if number == 1 else {'status': 'SMS_PREVIEW_VERIFIED', 'dashboard_handoff_evidence': {}}

    attempts = asyncio.run(run_learning_iterations(iteration, 2, independent_batch=True))
    assert runs == [1, 2] and attempts[0]['iteration_retry'] == {
        'eligible': True, 'blockers': [], 'teacher_integration_failure': True}


def test_tests_can_never_write_the_live_strategy_store():
    from app.config import PRIVATE_STATE

    parent = learning.load_generic_strategy(root=PRIVATE_STATE / 'skill_history' / 'sms' / 'unused-probe')
    with pytest.raises(RuntimeError, match='SMS_TEST_WRITE_TO_LIVE_STRATEGY_STORE'):
        learning.save_revision(trace(), TASK, seed_document(), parent=parent, statuses={}, review_sha256=None,
                               evidence_refs=[], retired=[], root=PRIVATE_STATE / 'skill_history' / 'sms')
    assert str(learning.STRATEGY_ROOT) != str(PRIVATE_STATE / 'skill_history' / 'sms')  # conftest isolation


def test_quarantined_synthetic_parent_is_never_active_and_teacher_learning_is_rederived(tmp_path):
    seed = learning.load_generic_strategy(root=tmp_path)
    synthetic = trace()  # a test run: no sealed live evidence exists for it
    status_only = learning.save_revision(synthetic, TASK, seed_document(), parent=seed, statuses={
        'setup-campaign-name-fill': {'status': 'verified', 'evidence': [f'{RUN}:778']},
        'setup-tag-owned-option': {'status': 'verified', 'evidence': ['synthetic:1']}}, review_sha256=None,
        evidence_refs=[], retired=[], root=tmp_path, source='OBSERVER_STATUS_UPDATE')
    middle = learning.load_generic_strategy(root=tmp_path)
    document = seed_document()
    document['recovery'].append({'text': 'If a field write is refused as obstructed, diagnose before retrying.',
                                 'evidence_refs': [f'{RUN}:2110']})
    taught = learning.save_revision(trace(), TASK, document, parent=middle, statuses={}, review_sha256='r',
                                    evidence_refs=[f'{RUN}:2110'], retired=[], root=tmp_path)
    assert learning.load_generic_strategy(root=tmp_path).metadata['version'] == taught['version']
    learning.quarantine(status_only['version'], reason='TEST_CONTAMINATION', root=tmp_path)
    # The quarantined version and every descendant stop being loadable; nothing is deleted.
    assert learning.load_generic_strategy(root=tmp_path).metadata['source'] == 'GENERIC_SEED'
    assert (learning.receipt_folder(taught['version'], tmp_path) / 'strategy.md').exists()
    recovered = learning.rederive(taught['version'], reason='PARENT_QUARANTINED', root=tmp_path)
    active = learning.load_generic_strategy(root=tmp_path)
    assert active.metadata['version'] == recovered['version'] and active.metadata['parent_version'] == learning.SEED_VERSION
    provenance = json.loads((learning.receipt_folder(recovered['version'], tmp_path) / 'provenance.json').read_text())
    assert provenance['rederived_from']['version'] == taught['version']
    assert provenance['document']['recovery'][-1]['text'].startswith('If a field write is refused as obstructed')
    statuses = {row['id']: row['status'] for row in active.metadata['procedures']}
    assert statuses['setup-tag-owned-option'] == 'untested'  # the synthetic claim did not survive


def test_status_from_journal_needs_sealed_live_evidence(tmp_path):
    seed = learning.load_generic_strategy(root=tmp_path)
    run = trace()
    learning.record_loaded(seed, run, root=tmp_path)
    run.agent_event('browser_capability', role='doer', stage='setup', tool='browser_type', field='campaign_name',
                    dispatch_status='DISPATCHED', approach_label='setup-campaign-name-fill', field_verified=True)
    learning.record_application(seed, run, root=tmp_path)
    assert learning.live_exercises(seed, root=tmp_path) == []  # synthetic run: no sealed artifact


def test_unclaimed_reservation_is_eligible_only_with_sealed_proof_of_no_write(tmp_path):
    import shutil

    from app.config import PRIVATE_STATE
    from modules.sms import eligibility

    attempt = '7735774b-a430-46fb-baef-da93986f93b0'
    run = 'b7bf9faafaa74918a312feb6589d1f29'
    reserved = PRIVATE_STATE / 'sms-preview' / 'independent-attempts' / f'{attempt}.reserved'
    artifact = Path('outputs/human-assisted') / f'login-whatsapp-{run}'
    if not reserved.exists() or not artifact.exists():
        pytest.skip('retained live reservation is not present in this checkout')
    payload, digest = eligibility.load_sms_payload(eligibility.PAYLOAD_FILE, approved_digest=eligibility.APPROVED_DIGEST)
    identity = {key: getattr(payload, key) for key in ('tenant', 'campaign_name', 'create_url')}
    digest = eligibility.RENEWED_FROM_DIGEST  # the grant the historical reservation was made under
    link = eligibility.unclaimed_reservation_link(reserved, expected_digest=digest, expected_identity=identity)
    assert link['claimed'] is False and link['run_id'] == run
    # A copy whose outcome reports a dispatched mutation stays unverified (fail closed).
    copy_root = tmp_path / 'root'
    (copy_root / 'outputs' / 'human-assisted').mkdir(parents=True)
    shutil.copytree(artifact, copy_root / 'outputs' / 'human-assisted' / artifact.name)
    shutil.copy(Path('outputs') / f'{run}-summary.json', copy_root / 'outputs')
    result = copy_root / 'outputs' / 'human-assisted' / artifact.name / 'sms-result.json'
    outcome = json.loads(result.read_text())
    outcome['dashboard_handoff_evidence']['campaign_mutations_dispatched'] = 1
    result.write_text(json.dumps(outcome))
    with pytest.raises(Exception, match='unclaimed reservation'):
        eligibility.unclaimed_reservation_link(reserved, root=copy_root, expected_digest=digest,
                                               expected_identity=identity)


def test_unclaimed_read_only_document_change_is_not_an_uncertain_write():
    from app.config import PRIVATE_STATE
    from modules.sms import eligibility

    run = 'b24c7dc0757d4243a1486776053ad482'
    result = Path('outputs/human-assisted') / f'login-whatsapp-{run}' / 'sms-result.json'
    if not result.exists():
        pytest.skip('retained live evidence is not present in this checkout')
    attempt = json.loads(result.read_text())['independent_attempt_id']
    reserved = PRIVATE_STATE / 'sms-preview' / 'independent-attempts' / f'{attempt}.reserved'
    payload, digest = eligibility.load_sms_payload(eligibility.PAYLOAD_FILE, approved_digest=eligibility.APPROVED_DIGEST)
    identity = {key: getattr(payload, key) for key in ('tenant', 'campaign_name', 'create_url')}
    digest = eligibility.RENEWED_FROM_DIGEST  # the grant the historical reservation was made under
    link = eligibility.unclaimed_reservation_link(reserved, expected_digest=digest, expected_identity=identity)
    assert link['run_id'] == run and link['claimed'] is False



CONTENT_RUN = 'd81978dde3b64f87b1a2bd2462d1e77a'


def content_events():
    return {f'{CONTENT_RUN}:4502': {'id': f'{CONTENT_RUN}:4502', 'kind': 'browser_capability', 'tool': 'browser_inspect',
                                    'ok': True, 'owned_by': [{'field': 'template', 'part': 'widget'}]},
            f'{CONTENT_RUN}:4874': {'id': f'{CONTENT_RUN}:4874', 'kind': 'browser_capability', 'tool': 'browser_observe',
                                    'unchanged': True, 'field_status': {'template': 'CONTROL_UNRECOGNIZED'}}}


def test_teacher_revision_is_a_patch_over_the_parent_with_exact_locations():
    """Live 5b28d3a1: full rewrites failed on a 461-character note and on a copied historical citation;
    live eb1b5fe4: the full rewrite was truncated at the output cap. A patch names only its changes."""
    parent = seed_document()
    statuses = json.loads(learning.SEED_PATH.read_bytes())['procedure_status']
    view = learning.teacher_view(parent, statuses)
    assert 'evidence_refs' not in json.dumps(view)  # inherited citations are never sent, so never copied
    handles = learning.note_handles(parent)
    assert set(view['notes']) == set(handles)
    template_note = 'stage_notes.content#1'
    events = content_events()
    procedure = {'id': 'content-template-icon-search', 'kind': 'alternative', 'stage': 'content', 'field': 'template',
                 'when': 'The approved template card is not among the rendered cards and an icon-only control with '
                         'icon_hint search is inside the template browse region.',
                 'steps': [{'tool': 'browser_click', 'instruction': 'Click the search icon with field=template.'},
                           {'tool': 'browser_type', 'instruction': 'Fill the revealed search input with the approved '
                                                                   'template name, field=template.'},
                           {'tool': 'browser_hover', 'instruction': 'Hover the matching card text to reveal its menu.'}],
                 'verify': 'field_verified true for template after the owned Use action.',
                 'evidence_refs': [f'{CONTENT_RUN}:4502']}
    revision = {'add_procedures': [procedure], 'replace_procedures': [],
                'add_notes': [{'section': 'recovery', 'field': None, 'evidence_refs': [f'{CONTENT_RUN}:4874'],
                               'text': 'When an observation returns unchanged, scroll the page or a scrollable '
                                       'container, hover cards, or take a screenshot before observing again.'}],
                'replace_notes': [], 'remove_notes': [{'handle': template_note, 'reason': 'Restates the unresolved field.'}]}
    document, origins = learning.apply_revision(parent, revision)
    validated = learning.validate_revision(document, parent, statuses, [], exercises=[], events_by_id=events)
    inherited = {row['id']: row for row in parent['procedures']}
    for row in validated['procedures']:  # inherited procedures keep their citations without being resent
        if row['id'] in inherited:
            assert row == inherited[row['id']]
    assert learning.merge_statuses(parent, statuses, [], validated)['content-template-icon-search']['status'] == 'untested'
    assert origins['recovery[%d]' % (len(parent['recovery']))] == 'revision.add_notes[0]'
    # Errors name the offending patch item.
    long = copy.deepcopy(revision)
    long['add_notes'][0]['text'] = 'x' * 461
    with pytest.raises(learning.StrategyValidationError) as error:
        learning.apply_revision(parent, long)
    assert (str(error.value), error.value.location) == ('SMS_STRATEGY_TEXT_LENGTH', 'revision.add_notes[0]')
    unknown = {**revision, 'remove_notes': [{'handle': 'recovery#99', 'reason': 'x'}]}
    with pytest.raises(learning.StrategyValidationError, match='UNKNOWN_OR_REPEATED_NOTE_HANDLE'):
        learning.apply_revision(parent, unknown)
    existing = {**revision, 'add_procedures': [{**procedure, 'id': parent['procedures'][0]['id']}]}
    with pytest.raises(learning.StrategyValidationError, match='PROCEDURE_ID_EXISTS'):
        learning.apply_revision(parent, existing)
    full = {**revision, 'add_notes': [{'section': 'stage_notes.content', 'field': None, 'evidence_refs': [],
                                       'text': f'Note {index}.'} for index in range(9)], 'remove_notes': []}
    with pytest.raises(learning.StrategyValidationError, match='SECTION_FULL'):
        learning.apply_revision(parent, full)
    uncited = {**revision, 'add_procedures': [{**procedure, 'evidence_refs': []}]}
    document, origins = learning.apply_revision(parent, uncited)
    with pytest.raises(learning.StrategyValidationError) as error:
        learning.validate_revision(document, parent, statuses, [], exercises=[], events_by_id=events)
    assert origins[error.value.location] == 'revision.add_procedures[0] content-template-icon-search'


def test_live_tool_usage_shows_the_doer_never_scrolled_hovered_or_screenshotted():
    from modules.sms import review

    directory = Path('outputs/human-assisted') / f'login-whatsapp-{CONTENT_RUN}'
    if not (directory / 'terminal-events.jsonl').exists():
        pytest.skip('retained live evidence is not present in this checkout')
    events = [json.loads(line) for line in (directory / 'terminal-events.jsonl').read_text(encoding='utf-8').splitlines()]
    events = [event.get('agent_execution', event) for event in events]
    stages = {}
    for event in events:
        if event.get('kind') == 'sms_doer_stage_catalog':
            stages[event['stage']] = event['tool_names']
    usage = review.doer_tool_usage(events, stages)
    content = usage['content']
    assert {'browser_scroll', 'browser_hover', 'browser_screenshot', 'browser_pointer'} <= set(content['never_called'])
    assert content['calls']['browser_observe'] > content['calls'].get('browser_click', 0)


OPERATOR_PATCH = Path('skills/sms/operator/gallery-search-2026-12-02.json')
LIVE_STORE = Path('.runtime-state/skill_history/sms')


def test_operator_gallery_procedure_applies_to_the_live_lineage_as_untested_knowledge(tmp_path):
    """Live b685a35b: the browse region listed search icon candidates but the active strategy only taught
    scroll/inspect/stop. The operator's procedure is stored through the strategy mechanism, untested."""
    import shutil

    from modules.sms import operator_strategy

    if not (LIVE_STORE / 'generic' / 'active.json').exists() or not (
            operator_strategy.RUNS / 'login-whatsapp-b685a35b452b4473b73b8b3073bca39a').exists():
        pytest.skip('retained live store or evidence is not present in this checkout')
    shutil.copytree(LIVE_STORE / 'generic', tmp_path / 'generic')  # a copy: the live store is never written
    # Replay onto the version the operator patched (the live store may already carry the patch).
    pointer = tmp_path / 'generic' / 'active.json'
    active = json.loads(pointer.read_bytes())
    base = '780d78c61ee3aa97f50dcffcc3fe1f505637e2b04c1854fac11db2be1a93599b'
    if base not in active['versions']:
        pytest.skip('the patched parent version is not in this store')
    raw = (tmp_path / 'generic' / 'versions' / base / 'strategy.md').read_bytes()
    pointer.write_text(json.dumps({'version': base, 'sha256': hashlib.sha256(raw).hexdigest(),
                                   'versions': active['versions'][:active['versions'].index(base) + 1]}))
    for later in active['versions'][active['versions'].index(base) + 1:]:
        shutil.rmtree(tmp_path / 'generic' / 'versions' / later)
    parent = learning.load_generic_strategy(root=tmp_path)
    patch = json.loads(OPERATOR_PATCH.read_bytes())
    update = operator_strategy.revise(patch, root=tmp_path)
    following = learning.load_generic_strategy(root=tmp_path)
    assert following.metadata['version'] == update['version'] and update['source'] == 'OPERATOR_EVIDENCE_REVISION'
    assert update['parent_version'] == parent.metadata['version']
    statuses = {row['id']: row['status'] for row in following.metadata['procedures']}
    assert statuses['content-template-gallery-search'] == 'untested'
    assert all(statuses[row['id']] == row['status'] for row in parent.metadata['procedures'])  # nothing else changed status
    assert 'content-template-gallery-search' in following.content and 'icon_candidate' in following.content
    assert 'do not repeat ineffective clicks on unrecognized template elements' not in following.content
    provenance = json.loads((learning.generic_root(tmp_path) / 'versions' / update['version'] / 'provenance.json').read_bytes())
    assert provenance['operator_evidence'][0]['sha256'] and provenance['source_run'] == patch['source_run']
    # An uncited or fabricated citation is rejected with the patch location.
    forged = copy.deepcopy(patch)
    forged['revision']['add_procedures'][0]['id'] = 'content-template-gallery-search-2'
    forged['revision']['add_procedures'][0]['steps'] = forged['revision']['add_procedures'][0]['steps'][:3]
    forged['revision']['add_procedures'][0]['evidence_refs'] = ['b685a35b452b4473b73b8b3073bca39a:999999']
    forged['revision']['replace_notes'] = forged['revision']['remove_notes'] = []
    with pytest.raises(learning.StrategyValidationError) as error:
        operator_strategy.revise(forged, root=tmp_path)
    assert error.value.location.startswith('revision.add_procedures[0]')


def test_operator_enter_procedure_replaces_the_gallery_steps_from_live_9e7ddaaa(tmp_path):
    """Live 9e7ddaaa: glyph clicks toggled the search; the replacement types, presses Enter and hovers."""
    import shutil

    from modules.sms import operator_strategy

    base = '822c2be4974206aec11fd1fc2904e90eac508d09d0b551b07b124d82a3ae3b3e'
    if not (LIVE_STORE / 'generic' / 'versions' / base).exists() or not (
            operator_strategy.RUNS / 'login-whatsapp-9e7ddaaa13dd4fab944628bd07124fa8').exists():
        pytest.skip('retained live store or evidence is not present in this checkout')
    shutil.copytree(LIVE_STORE / 'generic', tmp_path / 'generic')
    pointer = tmp_path / 'generic' / 'active.json'
    active = json.loads(pointer.read_bytes())
    raw = (tmp_path / 'generic' / 'versions' / base / 'strategy.md').read_bytes()
    pointer.write_text(json.dumps({'version': base, 'sha256': hashlib.sha256(raw).hexdigest(),
                                   'versions': active['versions'][:active['versions'].index(base) + 1]}))
    for later in active['versions'][active['versions'].index(base) + 1:]:
        shutil.rmtree(tmp_path / 'generic' / 'versions' / later)
    update = operator_strategy.revise(json.loads(Path('skills/sms/operator/gallery-search-enter-2026-12-02.json')
                                                 .read_bytes()), root=tmp_path)
    following = learning.load_generic_strategy(root=tmp_path)
    statuses = {row['id']: row['status'] for row in following.metadata['procedures']}
    assert update['source'] == 'OPERATOR_EVIDENCE_REVISION' and statuses['content-template-gallery-search'] == 'untested'
    assert 'Press Enter on that search input' in following.content and 'never while the search is open' in following.content


def test_teacher_packet_from_live_9e7ddaaa_fits_and_recovers_from_a_boundary_refusal(tmp_path, monkeypatch):
    """Live 9e7ddaaa: the boundary measured more evidence tokens than the local estimate and refused before
    any provider request (TEACHER_INPUT_BOUND_EXCEEDS_CAP), leaving only an Observer status update."""
    from deep_agents.review_contract import EvidenceError
    from modules.sms import review

    directory = Path('outputs/human-assisted') / 'login-whatsapp-9e7ddaaa13dd4fab944628bd07124fa8'
    if not (directory / 'sms-attempt-evidence.json').exists():
        pytest.skip('retained live evidence is not present in this checkout')
    events = [json.loads(line) for line in (directory / 'terminal-events.jsonl').read_text(encoding='utf-8').splitlines()]
    result = json.loads((directory / 'sms-result.json').read_text(encoding='utf-8'))
    sealed = json.loads((directory / 'sms-attempt-evidence.json').read_text(encoding='utf-8'))
    strategy = learning.load_generic_strategy(root=tmp_path)
    packets = []

    def refuse_then_answer(packet):
        packets.append(packet)
        if len(packets) == 1:
            raise EvidenceError('TEACHER_INPUT_BOUND_EXCEEDS_CAP')
        click = next(row['E'] for row in rows_of(packet) if row.get('tool') == 'browser_click'
                     and row.get('field') == 'template')
        return {'diagnosis': 'The search glyph toggled; the input was never typed.', 'classification': 'MODEL_STRATEGY',
                'evidence_refs': [click], 'verified_successes': [], 'observed_failures': [
                    {'summary': 'Repeated glyph clicks closed the search.', 'evidence_refs': [click]}],
                'capability_defects': [], 'retired': [], 'revision': patch(add_notes=[{
                    'section': 'stage_notes.content', 'field': None, 'evidence_refs': [click],
                    'text': 'After opening the gallery search, type the approved name into the owned search input.'}])}

    fake_teacher(monkeypatch, [refuse_then_answer])
    catalogs = {row['stage']: row['tools'] for row in sealed['model_tool_catalogs']}
    captured = {'events': events, 'observations': sealed['observer'], 'catalogs': catalogs, 'payload': {},
                'exercises': result['dashboard_handoff_evidence']['guidance_application']['exercises'],
                'crops': {}, 'stage': 'content', 'attempt_sha256': 'x' * 64}
    value = trace()
    assessment = asyncio.run(review.review_generic_campaign(
        value, SimpleNamespace(teacher_input=24000, sms_teacher_output=6000),
        SimpleNamespace(max_requests=3, requests=0), tmp_path, task_digest=TASK, strategy=strategy,
        failure=result['failure'], captured=captured))
    sizes = [row['agent_execution'] for row in value.events
             if row.get('agent_execution', {}).get('kind') == 'sms_teacher_packet_size']
    assert len(packets) == 2 and sizes[1]['packet_tokens'] < sizes[0]['packet_tokens']
    assert sizes[0]['estimated_input_bound'] < 24000 - 1100  # headroom for the boundary's larger measure
    assert 'duplicate_readbacks_removed' in packets[1]['evidence_omissions']
    assert any(row.get('tool') == 'browser_click' and row.get('field') == 'template' for row in rows_of(packets[1]))
    assert assessment['status'] == 'ANALYZED' and assessment['working_strategy_status'] == 'VALIDATED_FOR_USE'


def test_live_c5e9faee_readback_successes_survive_compaction_and_bad_claims_are_located():
    """Live c5e9faee: three Teacher rounds cited real Observer readbacks for Setup, Audience and Content
    fields, but compaction had dropped the readback role, so every round was rejected."""
    from modules.sms import review

    directory = Path('outputs/human-assisted') / 'login-whatsapp-c5e9faee3fa649a6ba978627e5f3892c'
    if not (directory / 'terminal-events.jsonl').exists():
        pytest.skip('retained live evidence is not present in this checkout')
    events = [json.loads(line) for line in (directory / 'terminal-events.jsonl').read_text(encoding='utf-8').splitlines()]
    rows, omissions = review.generic_campaign_evidence(events, 6000)
    assert omissions['causal_rows_slimmed'] > 0
    readbacks = [row for row in rows if row['kind'] == 'sms_stage_readback']
    assert readbacks and all(row.get('role') == 'observer' for row in readbacks)
    aliases = {f'E{index}': row['id'] for index, row in enumerate(rows, 1)}
    reverse = {ref: name for name, ref in aliases.items()}
    proof = reverse[next(row['id'] for row in readbacks if any((row.get('fields') or {}).values()))]
    click = reverse[next(row['id'] for row in rows if row.get('tool') == 'browser_click')]

    def wire(ref):
        return learning.GenericStrategyReview.model_validate({
            'diagnosis': 'x', 'classification': 'MODEL_STRATEGY', 'evidence_refs': [ref],
            'verified_successes': [{'summary': 'Fields verified by the Observer.', 'evidence_refs': [ref]}],
            'observed_failures': [], 'capability_defects': [], 'revision': None, 'retired': []})
    arguments = dict(parent_document=seed_document(), parent_statuses={}, exercises=[], catalog_names=None,
                     approved=(), failure={'owner': 'recognition'})
    review.validate_generic_review(wire(proof), aliases, rows, **arguments)
    with pytest.raises(learning.StrategyValidationError) as error:
        review.validate_generic_review(wire(click), aliases, rows, **arguments)
    assert str(error.value) == 'SMS_TEACHER_SUCCESS_WITHOUT_OBSERVER_READBACK'
    assert error.value.location.startswith('verified_successes[0]')


def test_live_c943cd34_unverified_commit_keeps_procedure_and_rejects_the_teacher_rewrite():
    """Live c943cd34: search, Enter, the menu click and Use all dispatched; only the Observer's summary
    readback failed. The exercise was recorded as a procedure failure and Teacher e0632ce5 replaced the
    working search procedure with inspect/screenshot exploration. An unverified commit is now unresolved
    (status kept), and a revision rewriting that procedure is rejected at its location."""
    run = Path('outputs/human-assisted/login-whatsapp-c943cd34988a4e36868ec8b6f0311c04')
    versions = Path('.runtime-state/skill_history/sms/generic/versions')
    if not run.exists() or not (versions / 'e0632ce5e35148a418a830758b074bb27b680eda52e8780e4152cfd789360e5b').exists():
        pytest.skip('retained live evidence not present')
    events = json.loads((run / 'agent-trace.json').read_bytes())['events']
    parent = json.loads((versions / 'f68e8f70884a2b38417b0903735350e755bdfa908e5b81b07b32a4e6c13607f4'
                         / 'provenance.json').read_bytes())
    teacher = json.loads((versions / 'e0632ce5e35148a418a830758b074bb27b680eda52e8780e4152cfd789360e5b'
                          / 'provenance.json').read_bytes())
    strategy = SimpleNamespace(metadata={'procedures': [{'id': row['id'], 'stage': row['stage'], 'field': row['field']}
                                                        for row in parent['document']['procedures']]})
    used = {row['procedure']: row for row in learning.exercises(strategy, events)}
    search = used['content-template-gallery-search']
    assert search['outcome'] == 'READBACK_UNRESOLVED'
    assert search['unresolved_ref'] == 'c943cd34988a4e36868ec8b6f0311c04:5846'
    assert used['content-owned-picker']['outcome'] == 'VERIFIED'
    statuses = learning.merge_statuses(parent['document'], parent['procedure_status'], list(used.values()),
                                       parent['document'])
    assert statuses['content-template-gallery-search'] == parent['procedure_status']['content-template-gallery-search']
    by_id = {event['id']: event for event in events if 'id' in event}
    with pytest.raises(learning.StrategyValidationError) as rejected:
        learning.validate_revision(teacher['document'], parent['document'], parent['procedure_status'], [],
                                   exercises=list(used.values()), events_by_id=by_id)
    assert str(rejected.value) == 'SMS_TEACHER_REWROTE_PROCEDURE_AWAITING_READBACK'
    assert rejected.value.location == 'procedures content-template-gallery-search'
    # A revision that leaves the procedure alone still validates.
    assert learning.validate_revision(parent['document'], parent['document'], parent['procedure_status'], [],
                                      exercises=list(used.values()), events_by_id=by_id)


def test_live_9a86e946_overlong_procedure_id_is_located_with_its_rule():
    """Live 9a86e946: Teacher's first revision added schedule-datetime-visible-control-discovery (43 characters);
    the validator allows 41 and rejected it as location "revision" with no rule, costing a second request."""
    run = Path('outputs/human-assisted/login-whatsapp-9a86e94611884385bd553b76630a11e8')
    versions = Path('.runtime-state/skill_history/sms/generic/versions')
    parent_dir = versions / 'e288884be02cbfb2705d242964d741644c40c693049b874607a3059a5daae1d8'
    if not run.exists() or not parent_dir.exists():
        pytest.skip('retained live evidence not present')
    review = json.loads((run / 'sms-teacher-review.json').read_bytes())
    rejected = review['corrections'][0]['rejected_structured_response']['revision']
    assert review['corrections'][0]['error'] == 'SMS_STRATEGY_PROCEDURE_ID_INVALID_OR_DUPLICATE'
    parent = json.loads((parent_dir / 'provenance.json').read_bytes())
    complete, origins = learning.apply_revision(parent['document'], rejected, [])
    with pytest.raises(learning.StrategyValidationError) as error:
        learning.validate_document(complete)
    location = error.value.location
    key = next(key for key in origins if location.startswith(key + ':'))
    assert origins[key].startswith('revision.add_procedures[0]')
    assert '43 characters' in location and '3-41' in location
    assert '3 to 41' in learning.Procedure.model_fields['id'].description
