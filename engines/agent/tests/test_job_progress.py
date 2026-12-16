"""Live stage progress for the automation API (modules/job_progress.py): the real Trace feeds the job-scoped writer.
Offline; no browser, no model."""
import json

import pytest

from app import trace as trace_module
from app.trace import Trace
from modules.job_progress import ProgressWriter, install


@pytest.fixture
def progress(tmp_path):
    path = tmp_path / 'agent-progress.jsonl'
    writer = install('campaign_sms', 'a' * 64, {'NETCORE_AGENT_PROGRESS_FILE': str(path),
                                                'NETCORE_AGENT_PROGRESS_ID': 'token-1'})
    yield writer, path
    trace_module.PROGRESS_SINK = None


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def facts(path):
    return [(line['event'], line['stage'], line['verification']) for line in lines(path)]


def traced(private=()):
    trace = Trace(roles=('doer', 'observer', 'teacher'))
    trace.enable_agent_trace(private_values=private)
    return trace


def operation(trace, action, **fields):
    trace.agent_event('sms_browser_operation', role='doer', action=action, **fields)


def test_without_the_service_variables_nothing_is_installed(tmp_path):
    assert install('campaign_sms', 'a' * 64, {}) is None
    assert trace_module.PROGRESS_SINK is None


def test_a_campaign_run_reports_started_and_observer_verified_stages(progress):
    _, path = progress
    trace = traced()
    trace.agent_event('graph_started', role='controller')
    trace.agent_event('authentication_verified', role='doer', result='INDEPENDENTLY_VERIFIED')
    trace.agent_stage = 'setup'
    operation(trace, 'set_field', stage='setup', field='tags', ok=True)
    operation(trace, 'readback', stage='setup', ok=True)
    operation(trace, 'transition_dispatch', stage='setup', destination='audience', dispatch_status='DISPATCHED_PENDING')
    operation(trace, 'transition_verified', stage='audience', from_stage='setup', destination='audience', ok=True,
              dispatch_status='DESTINATION_VERIFIED')
    operation(trace, 'transition_verified', stage='preview', from_stage='schedule', destination='preview', ok=True,
              dispatch_status='DESTINATION_VERIFIED')
    assert facts(path) == [
        ('attempt_started', None, None), ('stage_started', 'login', None),
        ('stage_verified', 'login', 'independent_authentication'), ('stage_started', 'setup', None),
        ('stage_verified', 'setup', 'observer'), ('stage_started', 'audience', None),
        ('stage_verified', 'schedule', 'observer'), ('stage_verified', 'preview_verified', 'observer')]
    found = lines(path)
    assert [line['seq'] for line in found] == list(range(1, len(found) + 1))
    assert {line['progress_id'] for line in found} == {'token-1'}
    assert {line['operation'] for line in found} == {'campaign_sms'}
    assert {line['iteration'] for line in found[1:]} == {1}            # this run's first browser


def test_claims_reached_pages_and_the_teacher_verify_nothing(progress):
    _, path = progress
    trace = traced()
    trace.agent_stage = 'setup'
    operation(trace, 'transition_verified', stage='audience', from_stage='setup', destination='audience', ok=False,
              dispatch_status='DESTINATION_VERIFIED')
    operation(trace, 'destination_unverified', stage='audience', from_stage='setup', destination='audience')
    trace.agent_event('sms_browser_operation', role='teacher', phase='teacher', action='transition_verified',
                      from_stage='audience', destination='content', ok=True, dispatch_status='DESTINATION_VERIFIED')
    operation(trace, 'preview_reached', stage='preview', from_stage='schedule', ok=False,
              dispatch_status='DESTINATION_IDENTIFIED')
    verified = [(stage, how) for event, stage, how in facts(path) if event == 'stage_verified']
    assert verified == [('schedule', 'observer')]                 # Preview was reached, not verified
    assert ('stage_started', 'preview_verified', None) in facts(path)


def test_an_operator_confirmation_is_not_a_verification(progress):
    _, path = progress
    traced().agent_event('login_verification', role='operator', verification='OPERATOR_CONFIRMED',
                         authentication_verified=False)
    assert ('login_operator_confirmed', 'login', 'operator_confirmed') in facts(path)
    assert not [f for f in facts(path) if f[0] == 'stage_verified']


def test_a_fresh_iteration_is_numbered_and_its_stages_start_again(progress):
    _, path = progress
    for number in (1, 2):
        trace = traced()
        trace.iteration = number
        trace.agent_event('graph_started', role='controller')
    started = [(line['iteration'], line['stage']) for line in lines(path) if line['event'] == 'stage_started']
    assert started == [(1, 'login'), (2, 'login')]


def test_the_segment_agent_reports_its_list(tmp_path):
    path = tmp_path / 'p.jsonl'
    install('segment', 'b' * 64, {'NETCORE_AGENT_PROGRESS_FILE': str(path), 'NETCORE_AGENT_PROGRESS_ID': 't'})
    try:
        trace = traced()
        trace.agent_event('authentication_verified', role='doer', result='INDEPENDENTLY_VERIFIED')
        trace.agent_event('segment_browser_operation', role='doer', action='create', ok=False,
                          dispatch_status='DISPATCHED')
        trace.agent_event('segment_browser_operation', role='doer', action='create', ok=True,
                          dispatch_status='DISPATCHED', http_status=200)
    finally:
        trace_module.PROGRESS_SINK = None
    assert facts(path) == [('attempt_started', None, None), ('stage_started', 'segment', None),
                           ('stage_verified', 'segment', 'write_verified')]


def test_no_value_or_text_reaches_the_file(progress):
    _, path = progress
    trace = traced(private=('Diwali offer',))
    trace.agent_stage = 'setup'
    operation(trace, 'set_field', stage='setup', field='campaign_name', value='Diwali offer', reason='jane@corp.in',
              url='https://tenant.example/campaigns/123')
    text = path.read_text()
    for secret in ('Diwali', 'jane', 'corp.in', 'tenant.example', 'campaign_name', '/campaigns/'):
        assert secret not in text


def test_a_broken_file_never_stops_the_agent(progress):
    writer, _ = progress
    writer.stream.close()                                         # every later write fails
    trace = traced()
    trace.agent_event('graph_started', role='controller')         # no exception reaches the run
    assert writer.broken is True
    trace.agent_event('authentication_verified', role='doer', result='INDEPENDENTLY_VERIFIED')


def test_a_writer_that_cannot_open_its_file_is_not_installed(tmp_path):
    assert install('campaign_sms', 'a' * 64, {'NETCORE_AGENT_PROGRESS_FILE': str(tmp_path / 'missing' / 'x'),
                                              'NETCORE_AGENT_PROGRESS_ID': 't'}) is None
    assert trace_module.PROGRESS_SINK is None
    assert isinstance(ProgressWriter, type)
