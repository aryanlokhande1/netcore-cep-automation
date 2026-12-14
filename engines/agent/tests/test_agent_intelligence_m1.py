"""Milestone 1 of the agent-intelligence plan (docs/AGENT_INTELLIGENCE_PLAN.md).

- Model-free Observer field outcomes and deterministic implementation findings for the Teacher.
- The shared runtime's Doer state carries its progress memory and why each remaining field is unresolved,
  and never recommends re-reading a page for a field whose control the Observer cannot recognize.

Retained live evidence (outputs/, private and untracked) is replayed when present; synthetic events cover the
same rules everywhere.
"""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from learning.evidence_ledger import deterministic_findings, field_outcomes, has_confirmed
from modules.rcs.channel_profile import RCS
from modules.rcs.tools import UNRECOGNIZED_FIELD_METHOD
from modules.whatsapp.campaign_channel import WHATSAPP
from test_whatsapp_campaign_channel import PAYLOAD, tools_for

ROOT = Path(__file__).resolve().parents[1]
CEFBEF90 = ROOT / 'outputs' / 'human-assisted' / 'login-whatsapp-cefbef90db1f4f0a8ad291379bef385d'


def ledger(channel):
    return {'readback_kind': channel.kind('stage_readback'),
            'stage_fields': {name: tuple(fields) for name, fields in channel.stages.items()},
            'operation_kind': channel.kind('browser_operation'), 'observe_tools': (channel.tool('observe_rcs'),)}


def readback(number, stage, **fields):
    return {'id': f'r:{number}', 'kind': 'whatsapp_stage_readback', 'stage': stage, 'visible': True, 'fields': fields}


def operation(number, action, **details):
    return {'id': f'o:{number}', 'kind': 'whatsapp_browser_operation', 'action': action, **details}


# ----- deterministic evidence ledger ------------------------------------------------------------------------

def test_a_preset_verified_field_is_verified_and_needed_no_action():
    """Live cefbef90: Audience exclusion was already applied; the Teacher called it unverified."""
    events = [readback(1, 'audience', audience_type=False, include=False, exclude_enabled=True, exclude=True),
              operation(2, 'dispatch', stage='audience', field='audience_type'),
              readback(3, 'audience', audience_type=True, include=False, exclude_enabled=True, exclude=True)]
    outcomes = field_outcomes(events, **ledger(WHATSAPP))['audience']
    assert outcomes['exclude'] == {'final': True, 'verified_ref': 'r:1', 'action_needed': False}
    assert outcomes['audience_type'] == {'final': True, 'verified_ref': 'r:3', 'action_needed': True}
    assert outcomes['include'] == {'final': False, 'verified_ref': None, 'action_needed': None}


def test_an_observer_predicate_outside_the_channel_contract_is_a_confirmed_defect():
    events = [readback(1, 'schedule', send_later=False, schedule=False, frequency_cap=True, contact_limit=False,
                       ttl=False)]
    findings = deterministic_findings(events, **ledger(WHATSAPP))
    assert [(row['code'], row['field'], row['confirmed'], row['evidence_refs']) for row in findings] == [
        ('OBSERVER_PREDICATE_OUTSIDE_CONTRACT', 'ttl', True, ['r:1'])]
    # RCS owns TTL: its Schedule readback with TTL is within its contract.
    rcs = [{'id': 'r:2', 'kind': 'rcs_stage_readback', 'stage': 'schedule', 'visible': True,
            'fields': {name: False for name in RCS.stages['schedule']}}]
    assert 'ttl' in rcs[0]['fields']
    assert deterministic_findings(rcs, **ledger(RCS)) == []


def test_a_verified_value_regressing_after_only_reads_is_suspected_and_a_write_resets_the_span():
    """Milestone 2 refinement: a regression after only reads is a suspected Observer fault (an asynchronous
    application change is not excluded); only a re-verification with no write in between proves it."""
    events = [operation(1, 'dispatch', stage='schedule', field='schedule'),
              readback(2, 'schedule', send_later=True, schedule=True),
              operation(3, 'browser_dom', stage='schedule'),
              {'id': 'c:4', 'kind': 'browser_capability', 'tool': 'browser_scroll', 'stage': 'schedule'},
              readback(5, 'schedule', send_later=True, schedule=True),
              readback(6, 'schedule', send_later=True, schedule=False)]
    findings = deterministic_findings(events, **ledger(WHATSAPP))
    assert [(row['code'], row['field'], row['evidence_refs'], row['confidence']) for row in findings] == [
        ('VERIFIED_FIELD_REGRESSED_WITHOUT_WRITE', 'schedule', ['r:2', 'r:6'], 'suspected')]
    assert not has_confirmed(findings)
    flicker = deterministic_findings(events + [readback(7, 'schedule', send_later=True, schedule=True)],
                                     **ledger(WHATSAPP))
    assert [(row['confidence'], row['evidence_refs']) for row in flicker] == [('proven', ['r:2', 'r:6', 'r:7'])]
    assert has_confirmed(flicker)
    # A dispatch between verification and the unverified read may legitimately have changed the value.
    written = events[:5] + [operation(7, 'dispatch', stage='schedule', field='schedule')] + events[5:]
    assert deterministic_findings(written, **ledger(WHATSAPP)) == []


def test_an_unrecognized_required_control_at_the_stop_is_only_a_candidate():
    final = {'stage': 'schedule', 'visible': True, 'bound_controls': ['send_later', 'frequency_cap'],
             'fields': {'send_later': True, 'schedule': True, 'frequency_cap': True, 'contact_limit': False}}
    findings = deterministic_findings([], final_readback=final, **ledger(WHATSAPP))
    assert [(row['code'], row['field'], row['confirmed']) for row in findings] == [
        ('REQUIRED_CONTROL_UNRECOGNIZED_AT_STOP', 'contact_limit', False)]
    assert not has_confirmed(findings)
    assert deterministic_findings([], final_readback={**final, 'visible': False}, **ledger(WHATSAPP)) == []


def test_without_a_channel_operation_stream_any_capability_write_is_a_boundary():
    """SMS logs no channel operation events; its browser_capability writes bound the read-only span."""
    events = [{'id': 'r:1', 'kind': 'sms_stage_readback', 'stage': 'setup', 'visible': True, 'fields': {'tag': True}},
              {'id': 'c:2', 'kind': 'browser_capability', 'tool': 'browser_click', 'stage': 'setup'},
              {'id': 'r:3', 'kind': 'sms_stage_readback', 'stage': 'setup', 'visible': True, 'fields': {'tag': False}}]
    kwargs = {'readback_kind': 'sms_stage_readback', 'stage_fields': {'setup': ('tag',)}}
    assert deterministic_findings(events, **kwargs) == []
    assert deterministic_findings([events[0], events[2]], **kwargs)[0]['code'] == 'VERIFIED_FIELD_REGRESSED_WITHOUT_WRITE'


@pytest.mark.skipif(not CEFBEF90.is_dir(), reason='retained live evidence is private and untracked')
def test_retained_cefbef90_yields_the_three_missed_defects_and_a_verified_exclusion():
    events = json.loads((CEFBEF90 / 'agent-trace.json').read_bytes())['events']
    sealed = json.loads((CEFBEF90 / 'whatsapp-attempt-evidence.json').read_bytes())
    findings = deterministic_findings(events, final_readback=sealed['field_readback'], **ledger(WHATSAPP))
    # The schedule regression (4203 -> 5665) re-verified only after the dispatch at 5931: suspected, not proven.
    assert [(row['code'], row['field'], row['confirmed'], row['confidence']) for row in findings] == [
        ('OBSERVER_PREDICATE_OUTSIDE_CONTRACT', 'ttl', True, 'proven'),
        ('VERIFIED_FIELD_REGRESSED_WITHOUT_WRITE', 'schedule', False, 'suspected'),
        ('REQUIRED_CONTROL_UNRECOGNIZED_AT_STOP', 'contact_limit', False, 'candidate')]
    outcomes = field_outcomes(events, **ledger(WHATSAPP))
    assert outcomes['audience']['exclude']['final'] is True and outcomes['audience']['exclude']['action_needed'] is False


# ----- Teacher packet and classification --------------------------------------------------------------------

@pytest.mark.skipif(not CEFBEF90.is_dir(), reason='retained live evidence is private and untracked')
def test_teacher_receives_citable_facts_and_a_confirmed_defect_forces_code_fix(tmp_path, monkeypatch):
    from modules.sms import review
    from modules.whatsapp import campaign_learning as learning
    from test_sms_procedural_learning import fake_teacher

    monkeypatch.setattr(learning, 'STRATEGY_ROOT', tmp_path)
    strategy = learning.load_generic_strategy(root=tmp_path)
    events = json.loads((CEFBEF90 / 'agent-trace.json').read_bytes())['events']
    sealed = json.loads((CEFBEF90 / 'whatsapp-attempt-evidence.json').read_bytes())
    readbacks = {row['id'] for row in events if row.get('kind') == 'whatsapp_stage_readback'}

    def model_strategy(packet):  # the model repeats the live answer: strategy, no defects
        cited = next(row['E'] for row in packet['chronological_events'] if row.get('kind') == 'whatsapp_stage_readback')
        return {'diagnosis': 'Budget spent re-observing.', 'classification': 'MODEL_STRATEGY', 'evidence_refs': [cited],
                'verified_successes': [], 'observed_failures': [], 'capability_defects': [], 'revision': None,
                'retired': []}

    calls = fake_teacher(monkeypatch, [model_strategy])
    captured = {'events': events, 'field_outcomes': field_outcomes(events, **ledger(WHATSAPP)),
                'deterministic_findings': deterministic_findings(events, final_readback=sealed['field_readback'],
                                                                 **ledger(WHATSAPP)),
                'observations': {'terminal': None, 'capture_gaps': [], 'schedule': sealed['field_readback']},
                'catalogs': {'schedule': sealed['catalog']}, 'payload': {}, 'exercises': [], 'crops': {},
                'stage': 'schedule', 'attempt_sha256': 'x' * 64}
    assessment = asyncio.run(review.review_generic_campaign(
        SimpleNamespace(run_id='cefbef90db1f4f0a8ad291379bef385d', events=[], boundary_diagnostics=[],
                        model_diagnostics=[], agent_event=lambda *args, **kwargs: None,
                        redact_agent=lambda value: value, agent_phase=None),
        SimpleNamespace(teacher_input=24000, sms_teacher_output=6000), SimpleNamespace(max_requests=3, requests=0),
        tmp_path, task_digest='t' * 64, strategy=strategy, failure={'owner': 'doer', 'code': 'MODEL_BUDGET_EXHAUSTED'},
        captured=captured, learning=learning))
    packet = calls[0]
    exclude = packet['observer_field_outcomes']['audience']['exclude']
    aliases = {row['E'] for row in packet['chronological_events']}
    assert exclude['final'] is True and exclude['action_needed'] is False and exclude['verified_ref'] in aliases
    # Every offered citation is an E alias of a supplied event; raw trace ids never reach the Teacher.
    offered = [ref for row in packet['deterministic_findings'] for ref in row['evidence_refs']]
    assert offered and set(offered) <= aliases and not readbacks & set(offered)
    assert 'deterministic_findings' in review.GENERIC_TEACHER_PROMPT
    assert assessment['status'] == 'ANALYZED'
    assert assessment['classification'] == 'CODE_FIX_REQUIRED'
    assert assessment['teacher_classification'] == 'MODEL_STRATEGY'
    assert [row['code'] for row in assessment['deterministic_findings'] if row['confirmed']] == [
        'OBSERVER_PREDICATE_OUTSIDE_CONTRACT']


def test_doer_tool_usage_counts_channel_campaign_phases():
    from modules.sms.review import doer_tool_usage

    events = [{'kind': 'tool_invocation', 'phase': 'whatsapp_campaign', 'stage': 'schedule', 'tool': 'browser_observe'},
              {'kind': 'tool_invocation', 'phase': 'task_doer', 'stage': 'setup', 'tool': 'browser_click'},
              {'kind': 'tool_invocation', 'phase': 'login_doer', 'stage': 'login', 'tool': 'read_approved_skill'}]
    usage = doer_tool_usage(events, {'schedule': ['browser_observe', 'browser_scroll'], 'setup': ['browser_click']})
    assert usage == {'schedule': {'calls': {'browser_observe': 1}, 'never_called': ['browser_scroll']},
                     'setup': {'calls': {'browser_click': 1}, 'never_called': []}}


# ----- Doer state ---------------------------------------------------------------------------------------------

def schedule_tools(fields, bound):
    tools = tools_for(WHATSAPP, 'schedule')
    tools.observer.last = {'stage': 'schedule', 'visible': True, 'fields': fields, 'bound_controls': bound}
    history = [{'stage': 'schedule', 'tool': 'browser_observe', 'mode': 'dom', 'outcome': 'unchanged'}]
    tools.capabilities = SimpleNamespace(progress_summary=lambda: {'recent_calls': history, 'repeated_identical_calls': 0})
    tools.verified_stages = {'setup': {}, 'audience': {}, 'content': {}}
    return tools


def test_doer_state_carries_progress_and_why_each_field_is_unresolved():
    tools = schedule_tools({'send_later': True, 'schedule': True, 'frequency_cap': False, 'contact_limit': False},
                           ['send_later', 'frequency_cap'])
    state = WHATSAPP.public(tools.execution_state())
    assert state['completed_stages'] == ['setup', 'audience', 'content']
    assert state['unresolved'] == {'frequency_cap': {'observer': 'VALUE_NOT_VERIFIED'},
                                   'contact_limit': {'observer': 'CONTROL_UNRECOGNIZED'}}
    assert state['progress']['recent_calls'][0]['outcome'] == 'unchanged'
    # A recognized control gets its field procedure first (2026-12-14, tests/test_field_procedure.py).
    assert state['next'] == {'tool': 'set_whatsapp_field', 'arguments': {'field': 'frequency_cap'}}


def test_an_unrecognized_last_field_is_never_answered_with_another_read():
    """Live cefbef90: 76 requests followed the first schedule verification, mostly re-reading an unrecognized Contact limit."""
    tools = schedule_tools({'send_later': True, 'schedule': True, 'frequency_cap': True, 'contact_limit': False},
                           ['send_later', 'frequency_cap'])
    state = tools.execution_state()
    assert state['next'] == {'field': 'contact_limit', 'method': UNRECOGNIZED_FIELD_METHOD}
    assert 'page-changing action' in UNRECOGNIZED_FIELD_METHOD and 'report this field unresolved' in UNRECOGNIZED_FIELD_METHOD


def test_a_field_awaiting_its_prerequisite_is_not_recommended_ahead_of_it():
    tools = tools_for(WHATSAPP, 'setup')
    tools.observer.last = {'stage': 'setup', 'visible': True, 'bound_controls': ['campaign_name', 'business_number'],
                           'fields': {'campaign_name': True, 'waba': False, 'business_number': False, 'tags': True,
                                      'google_analytics_tracking': True}}
    tools.capabilities = SimpleNamespace(progress_summary=lambda: {'recent_calls': [], 'repeated_identical_calls': 0})
    tools.verified_stages = {}
    state = tools.execution_state()
    assert state['unresolved']['business_number'] == {'observer': 'VALUE_NOT_VERIFIED', 'awaits': ['waba']}
    # waba is unrecognized and business_number awaits it: the earliest field keeps its reveal guidance.
    assert state['next'] == {'field': 'waba', 'method': UNRECOGNIZED_FIELD_METHOD}


def test_without_generic_capabilities_the_state_is_unchanged():
    tools = tools_for(WHATSAPP, 'schedule')
    tools.observer.last = {'stage': 'schedule', 'visible': True,
                           'fields': {'send_later': True, 'schedule': True, 'frequency_cap': True, 'contact_limit': True}}
    state = tools.execution_state()
    assert not {'progress', 'unresolved', 'completed_stages'} & set(state)
