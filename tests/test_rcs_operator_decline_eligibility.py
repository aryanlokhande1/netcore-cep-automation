"""A declined initial handoff can be isolated, never resumed or replayed."""
import hashlib
import json

import pytest

from app.config import ConfigurationError
from modules.rcs import contract, workflow
from test_rcs_ttl import history, check


def declined(tmp_path, monkeypatch):
    root, evidence, outcome = history(tmp_path, monkeypatch, old_digest=contract.APPROVED_DIGEST)
    failure = {'code':'RCS_OPERATOR_STOP','owner':'authorization','terminal':True,'retry_safe':False}
    outcome.update(status='RCS_OPERATOR_STOP', failure=failure, login_verification='OPERATOR_CONFIRMED',
                   task_doer_invoked=True, operator_assisted=False)
    captured = {'attempt_id':root.name,'payload_sha256':contract.APPROVED_DIGEST,
                'status':'RCS_OPERATOR_STOP','failure':failure,'dispatch_uncertain':False,
                'operator_assisted':False,'field_readback':{'stage':'setup','visible':True,
                    'fields':dict.fromkeys(contract.STAGE_FIELDS['setup'],True),'summary_status':{}},
                'events':[{'action':'transition_operator_handoff','stage':'setup','dispatch_status':'NOT_DISPATCHED'},
                          {'action':'advance_rcs','stage':'setup','ok':False,'code':'RCS_OPERATOR_STOP'}]}
    log=evidence.with_name('terminal-events.jsonl')
    log.write_text(json.dumps({'run_id':outcome['run_id'],'kind':'operator_decision','event':'input_valid',
                              'prompt_id':'sms_rcs_handoff','choice':'no','status':'SELECTED'})+'\n')
    summary=tmp_path/'outputs'/(outcome['run_id']+'-summary.json')
    summary.write_text(json.dumps({'cleanup_diagnostic':{'state':'CONFIRMED','process_exit_confirmed':True,
                                                      'profile_removed':True,'transport_closed':True}}))
    return root,evidence,outcome,captured,log,summary


def save(root,evidence,outcome,captured):
    evidence.write_text(json.dumps(captured))
    outcome['attempt_evidence_sha256']=hashlib.sha256(evidence.read_bytes()).hexdigest()
    (root/'outcome.json').write_text(json.dumps(outcome))


def test_declined_initial_handoff_independent_only_and_history_unchanged(tmp_path,monkeypatch):
    root,evidence,outcome,captured,log,summary=declined(tmp_path,monkeypatch)
    save(root,evidence,outcome,captured)
    paths=[*root.glob('*.json'),evidence,log,summary]
    original={p:p.read_bytes() for p in paths}
    check()
    assert all(p.read_bytes()==raw for p,raw in original.items())
    assert outcome['failure']['retry_safe'] is False
    with pytest.raises(ConfigurationError):check(independent=False)


@pytest.mark.parametrize('defect',['uncertain','security','transition','assisted','missing_handoff',
                                  'missing_decline','cleanup','unverified_field','wrong_stop','tampered'])
def test_decline_exception_does_not_admit_other_stops(tmp_path,monkeypatch,defect):
    root,evidence,outcome,captured,log,summary=declined(tmp_path,monkeypatch)
    if defect=='uncertain':outcome['dispatch_uncertain']=captured['dispatch_uncertain']=True
    if defect=='security':outcome['failure']['owner']=captured['failure']['owner']='security'
    if defect=='transition':captured['events'].append({'action':'transition_dispatch','stage':'setup'})
    if defect=='assisted':outcome['operator_assisted']=captured['operator_assisted']=True
    if defect=='missing_handoff':captured['events']=captured['events'][1:]
    if defect=='missing_decline':log.write_text('')
    if defect=='cleanup':summary.write_text('{}')
    if defect=='unverified_field':captured['field_readback']['fields']['tags']=False
    if defect=='wrong_stop':outcome['status']=captured['status']='SOME_OTHER_OPERATOR_STOP'
    save(root,evidence,outcome,captured)
    if defect=='tampered':evidence.write_text('{}')
    with pytest.raises(ConfigurationError):check()
