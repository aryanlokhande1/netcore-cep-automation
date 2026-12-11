"""Teacher recovery must cite the failed operation rather than a later observation."""
import pytest

from modules.rcs.workflow import Attempt, Diagnosis


def test_autonomous_iteration_requires_independent_login_receipt():
    from modules.rcs.workflow import iteration_login_verified
    assert iteration_login_verified({'login_verification': 'OPERATOR_CONFIRMED'}, autonomous=False)
    assert not iteration_login_verified({'login_verification': 'OPERATOR_CONFIRMED'}, autonomous=True)
    receipt = {'login_verification': 'AUTHENTICATED_AND_VERIFIED', 'authentication_verified': True}
    assert iteration_login_verified(receipt, autonomous=True)
    assert not iteration_login_verified({**receipt, 'authentication_verified': False}, autonomous=True)


def attempt():
    obj = object.__new__(Attempt)
    obj.evidence = {'failure': {'code': 'RCS_STUCK_REPEATED_REJECTED_CALLS', 'retry_safe': True},
                    'field_readback': {'stage': 'schedule'}}
    obj.write_guidance = lambda *args: {'status': 'WORKING_STRATEGY_UPDATED'}
    return obj


def proposal(**kwargs):
    return Diagnosis(owner='recognition', field='schedule', approach='inspect_accessibility',
                     citations=['e1'], **kwargs)


def failed_schedule():
    return {'id': 'e1', 'stage': 'schedule', 'action': 'set_rcs_field', 'ok': False,
            'code': 'RCS_TTL_CONTROL_MISSING', 'arguments': {'field': 'schedule'},
            'dispatch_status': 'NOT_DISPATCHED', 'failed_sub_operation': 'preserve_default_ttl'}


def test_failed_other_focus_observation_does_not_exhaust_schedule_inspection():
    obj = attempt()
    events = [failed_schedule(), {'id': 'e2', 'stage': 'schedule', 'action': 'observe_rcs',
        'arguments': {'approach': 'accessibility', 'focus': 'send_later'}, 'ok': False}]
    assert obj.validate_review(proposal(), events)['status'] == 'WORKING_STRATEGY_UPDATED'


def test_failed_observation_cannot_substitute_for_failed_field_action():
    obj = attempt()
    event = {'id': 'e1', 'stage': 'schedule', 'action': 'observe_rcs', 'ok': False,
             'arguments': {'field': 'schedule'}}
    with pytest.raises(ValueError, match='failed action'):
        obj.validate_review(proposal(), [event])


def test_actual_ttl_focus_failure_exhausts_same_schedule_suboperation():
    obj = attempt()
    events = [failed_schedule(), {'id': 'e2', 'stage': 'schedule', 'action': 'observe_rcs',
        'arguments': {'approach': 'accessibility', 'focus': 'ttl'}, 'ok': False}]
    with pytest.raises(ValueError, match='already failed'):
        obj.validate_review(proposal(), events)


def test_code_defect_cannot_install_success_guidance_through_early_branch():
    obj = attempt()
    obj.evidence['failure'] = {'code': 'CODE_FIX_REQUIRED', 'retry_safe': False}
    obj.record_proven_guidance = lambda *args: 'successful_procedure'
    p = Diagnosis(owner='recognition', field='stage:schedule',
                  approach='verified_schedule_stabilization', citations=['e1'])
    with pytest.raises(ValueError, match='analysis only'):
        obj.validate_review(p, [failed_schedule()])


def test_teacher_context_retains_schedule_failure_after_failed_observation():
    obj = attempt()
    events = [failed_schedule(), {'id': 'e2', 'stage': 'schedule', 'action': 'observe_rcs',
        'arguments': {'approach': 'dom', 'focus': 'ttl'}, 'ok': False, 'code': 'RCS_DOM_UNAVAILABLE'}]
    sealed = {**obj.evidence, 'status': 'RCS_STUCK_REPEATED_REJECTED_CALLS', 'events': events,
        'catalog': {'set_rcs_field': {}, 'observe_rcs': {}}, 'working_strategy': '',
        'dispatch_uncertain': False}
    packet, causal = obj.teacher_packet(sealed)
    context = packet['failure_context']
    assert context['failed_operation'] == 'set_rcs_field'
    assert context['approved_field'] == 'schedule'
    assert context['operation_code'] == 'RCS_TTL_CONTROL_MISSING'
    assert context['dispatch_status'] == 'NOT_DISPATCHED'
    assert context['failed_sub_operation'] == 'preserve_default_ttl'
    assert any(e['id'] == 'e1' for e in causal)
