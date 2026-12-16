"""Active Teacher (review_generic_campaign): an unexpected failure stays fail-safe and is diagnosable.

Synthetic and offline: no provider request, no retained evidence, no live strategy store.
"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from modules.sms import learning
from test_sms_procedural_learning import TASK, fake_teacher, trace

PRIVATE = 'SYNTHETIC-PRIVATE-PAYLOAD-VALUE'


@pytest.mark.parametrize('error,category', [
    (TimeoutError(), 'TIMEOUT'),
    (RuntimeError('MODEL_BUDGET_EXHAUSTED'), 'BUDGET_OR_OUTPUT_LIMIT'),
    (RuntimeError('OUTPUT_LIMIT_INCOMPLETE'), 'BUDGET_OR_OUTPUT_LIMIT'),
    (RuntimeError(PRIVATE), 'EXECUTION_FAILURE'),
    (OSError(PRIVATE), 'EXECUTION_FAILURE'),
    (KeyError(PRIVATE), 'PROGRAMMING_ERROR'),
    (AttributeError(PRIVATE), 'PROGRAMMING_ERROR'),
    (TypeError(PRIVATE), 'PROGRAMMING_ERROR'),
    (AssertionError(PRIVATE), 'PROGRAMMING_ERROR'),
])
def test_failure_category_is_fixed_and_never_the_message(error, category):
    from modules.sms.review import teacher_failure_category

    assert teacher_failure_category(error) == category


def test_programming_error_is_reported_with_stage_and_category_and_stays_fail_safe(tmp_path, monkeypatch, capsys):
    from modules.sms import review

    monkeypatch.setattr(learning, 'STRATEGY_ROOT', tmp_path)
    strategy = learning.load_generic_strategy(root=tmp_path)

    def broken(_packet):
        raise KeyError(PRIVATE)  # a defect in our own code during the model call

    calls = fake_teacher(monkeypatch, [broken])
    source = trace()
    captured = {'events': [], 'observations': {'terminal': None, 'capture_gaps': []}, 'catalogs': {},
                'payload': {}, 'exercises': [], 'crops': {}, 'stage': 'setup', 'attempt_sha256': 'x' * 64}
    assessment = asyncio.run(review.review_generic_campaign(
        source, SimpleNamespace(teacher_input=24000, sms_teacher_output=6000),
        SimpleNamespace(max_requests=3, requests=0), tmp_path, task_digest=TASK, strategy=strategy,
        failure={'owner': 'recognition'}, captured=captured))

    assert len(calls) == 1
    # Unchanged fail-safe result: unavailable, an integration failure, never a classification or a learned strategy.
    assert assessment['status'] == 'ANALYSIS_UNAVAILABLE' and assessment['error'] == 'KeyError'
    assert assessment['teacher_integration_failure'] is True and 'classification' not in assessment
    assert (assessment.get('working_strategy') or {}).get('source') in (None, 'OBSERVER_STATUS_UPDATE')
    # New: where it failed and what kind of failure it was.
    assert assessment['failure_stage'] == 'MODEL_EXECUTION'
    assert assessment['failure_category'] == 'PROGRAMMING_ERROR'
    events = [row['agent_execution'] for row in source.events
              if row.get('agent_execution', {}).get('kind') == 'sms_teacher_unavailable']
    assert [(row['failure_stage'], row['failure_category'], row['error']) for row in events] == [
        ('MODEL_EXECUTION', 'PROGRAMMING_ERROR', 'KeyError')]
    assert '[TEACHER] Analysis unavailable | MODEL_EXECUTION | PROGRAMMING_ERROR | KeyError' in capsys.readouterr().out
    # The exception message is never kept.
    stored = (tmp_path / 'sms-teacher-review.json').read_text(encoding='utf-8')
    assert PRIVATE not in stored and PRIVATE not in json.dumps(assessment, default=str)
    assert PRIVATE not in json.dumps(source.events, default=str)
