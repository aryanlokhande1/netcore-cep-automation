"""Agent intelligence milestone 6: cache-friendly Doer history and run telemetry.

Offline only. A stable prefix is a property of the request bytes; whether the provider reuses it, and any token
saving, is established only by live provider-reported usage.
"""

from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from learning.doer_context import history_window
from learning.run_metrics import campaign_metrics, load

ROOT = Path(__file__).resolve().parents[1]


def conversation(exchanges):
    messages = [HumanMessage(content='Start.')]
    for number in range(exchanges):
        messages.append(AIMessage(content=f'thinking {number}', tool_calls=[
            {'id': f'c{number}', 'name': 'browser_observe', 'args': {'mode': 'dom'}}]))
        messages.append(ToolMessage(content=f'result {number}', tool_call_id=f'c{number}'))
    return messages


@pytest.mark.parametrize('keep, block', [(2, 3), (2, 2)])
def test_history_window_keeps_the_minimum_and_moves_only_at_block_boundaries(keep, block):
    previous = None
    for count in range(1, 14):
        human, window, first = history_window(conversation(count), keep=keep, block=block)
        retained = [message for message in window if isinstance(message, AIMessage)]
        assert human.content == 'Start.'
        assert min(count, keep) <= len(retained) <= keep + block - 1
        assert retained[-1].tool_calls[0]['id'] == f'c{count - 1}'  # the newest exchange is always present
        assert all(message.content == '' for message in retained)  # reasoning text is not evidence
        if previous is not None and first == previous[1]:
            # Inside a block the previous request's history is repeated byte for byte, then extended.
            assert window[:len(previous[0])] == previous[0]
        previous = (window, first)


def test_tool_results_stay_paired_with_their_calls():
    _human, window, _first = history_window(conversation(7), keep=2, block=3)
    calls = [message.tool_calls[0]['id'] for message in window if isinstance(message, AIMessage)]
    results = [message.tool_call_id for message in window if isinstance(message, ToolMessage)]
    assert calls == results


def test_state_message_follows_the_history_in_both_runtimes():
    for path in ('modules/rcs/workflow.py', 'modules/sms/workflow.py'):
        source = (ROOT / path).read_text(encoding='utf-8')
        assert 'history_window(messages' in source
        assert '[*paired, context]' in source or '[*recent, state_message]' in source


def model_rows(role, phase, stage, usage, number):
    invocation = {'id': f'i{number}', 'kind': 'model_invocation', 'role': role, 'phase': phase, 'stage': stage,
                  'timestamp': f't{number}'}
    result = {'id': f'r{number}', 'kind': 'model_result', 'invocation_id': f'i{number}', 'role': role,
              'timestamp': f't{number}', **({'usage': usage} if usage else {})}
    return [invocation, result]


def test_metrics_separate_login_doer_task_doer_and_teacher_without_double_counting():
    usage = {'input_tokens': 1000, 'cached_input_tokens': 600, 'output_tokens': 50, 'reasoning_tokens': 10}
    events = [*model_rows('doer', 'login_doer', 'login', usage, 1),
              {'kind': 'rcs_stage_readback', 'stage': 'setup'},
              *model_rows('doer', 'rcs_campaign', 'login', usage, 2),  # legacy 'login' stamp: attributed to setup
              {'kind': 'browser_capability', 'stage': 'setup', 'tool': 'browser_click', 'dispatch_status': 'DISPATCHED'},
              {'kind': 'browser_capability', 'stage': 'setup', 'tool': 'browser_observe', 'unchanged': True},
              *model_rows('doer', 'rcs_campaign', 'setup', None, 3),  # usage not reported
              {'agent_execution': {'kind': 'rcs_doer_context_window', 'prefix_stable': True}},
              *model_rows('teacher', 'teacher', 'setup', usage, 4)]
    metrics = campaign_metrics(events)
    roles = metrics['requests_by_role']
    assert roles['login_doer']['requests'] == 1 and roles['teacher']['requests'] == 1
    assert roles['doer'] == {'requests': 2, 'usage_missing': 1, 'input_tokens': 1000, 'cached_input_tokens': 600,
                             'output_tokens': 50, 'reasoning_tokens': 10, 'uncached_input_tokens': 400}
    assert metrics['doer_by_stage']['setup']['requests'] == 2 and 'entry' not in metrics['doer_by_stage']
    assert metrics['dispatches'] == 1 and metrics['observations'] == {'unchanged': 1}
    assert metrics['context_window'] == {'requests': 1, 'prefix_stable': 1}


RETAINED = ROOT / 'outputs' / 'human-assisted'


@pytest.mark.parametrize('run, requests, input_tokens, cached', [
    ('login-whatsapp-cefbef90db1f4f0a8ad291379bef385d', 120, 1_118_492, 823_461),
    ('login-whatsapp-36ddb6c21fb24ffba51289ff9c581c11', 43, 477_573, 291_737),
])
def test_metrics_reproduce_the_recorded_live_baselines(run, requests, input_tokens, cached):
    if not (RETAINED / run / 'terminal-events.jsonl').exists():
        pytest.skip('retained live evidence is not present in this checkout')
    doer = campaign_metrics(load(RETAINED / run))['requests_by_role']['doer']
    assert (doer['requests'], doer['input_tokens'], doer['cached_input_tokens']) == (requests, input_tokens, cached)
