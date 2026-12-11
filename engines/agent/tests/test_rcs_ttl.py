"""Targeted TTL ownership and explicitly approved schedule-renewal regressions."""
import copy
import hashlib
import inspect
import json
import os
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio

from app.config import Config, ConfigurationError
from modules.rcs import contract, workflow
from modules.rcs.observer import Observer
from modules.rcs.surface import SURFACE
from modules.rcs.tools import CampaignTools, FieldArgs, ObserveArgs, ObserverMCP
from modules.whatsapp.contract import V2Stop


OLD_DIGEST = 'fa4fe9b1a96c2923d403650781298dff717570792169d06070da9083cc54d89f'
PREVIOUS_DIGEST = 'd1d6290894497a74f7e370d327a5a2a9146344f056e1583c133362e7f49cc72d'
SCHEDULED = datetime.fromisoformat('2026-12-02T16:00:00+05:30')
NOW = datetime.fromisoformat('2026-11-30T15:00:00+05:30')


def observer():
    obj = object.__new__(Observer)
    obj.original_ttl = None
    obj.original_ttl_mode = None
    return obj


@pytest.mark.parametrize('raw,status', [
    ('Dec 30, 2026 4:00 PM', 'VERIFIED'),
    ('30 December 2026 16:00', 'VERIFIED'),
    ('2026-12-30T16:00:00+05:30', 'VERIFIED'),
    ('', 'VALUE_UNREADABLE'),
    ('30 days', 'FORMAT_UNSUPPORTED'),
    ('31/12/2026', 'FORMAT_UNSUPPORTED'),
    ('2026-12-30', 'FORMAT_UNSUPPORTED'),
    ('Dec 32, 2026 4:00 PM', 'EXPIRY_INVALID'),
    ('Dec 01, 2026 4:00 PM', 'EXPIRY_INVALID'),
    ('Nov 30, 2026 4:00 PM', 'EXPIRY_INVALID'),
])
def test_ttl_value_and_expiry_classification(raw, status):
    facts = {'ttl_state': {'status': 'BOUND', 'value': raw, 'mode': 'Specify expiry'}}
    assert observer().ttl_check(facts, SCHEDULED)['status'] == status


def test_default_ttl_snapshot_never_changes():
    obj = observer()
    facts = {'ttl_state': {'status': 'BOUND', 'value': 'Dec 30, 2026 4:00 PM', 'mode': 'Specify expiry'}}
    assert obj.ttl_check(facts, SCHEDULED, remember=True)['status'] == 'VERIFIED'
    original = obj.original_ttl
    facts['ttl_state']['value'] = 'Dec 31, 2026 4:00 PM'
    assert obj.ttl_check(facts, SCHEDULED, remember=True)['status'] == 'DEFAULT_CHANGED'
    assert obj.original_ttl == original
    facts['ttl_state'].update(value='Dec 30, 2026 4:00 PM', mode='Other mode')
    assert obj.ttl_check(facts, SCHEDULED)['status'] == 'DEFAULT_CHANGED'


def test_schedule_only_renewal_and_exact_grant(tmp_path):
    data = json.loads(contract.PAYLOAD_FILE.read_bytes())
    assert data['schedule'] == {'type': 'send_later', 'date': '2026-12-05', 'time': '16:00',
                                'timezone': 'Asia/Kolkata', 'ttl': 'preserve_default'}
    assert contract.load_payload(contract.PAYLOAD_FILE, contract.APPROVED_DIGEST)[0] == data
    # Exact historical bytes, including original newline, establish all other fixed values.
    assert hashlib.sha256(contract.PAYLOAD_FILE.read_bytes().replace(b'2026-12-05', b'2026-12-04')).hexdigest() in contract.SCHEDULE_RENEWAL_FROM
    raw = contract.PAYLOAD_FILE.read_bytes()
    assert hashlib.sha256(raw.replace(b'2026-12-05', b'2026-12-02')).hexdigest() in contract.SCHEDULE_RENEWAL_FROM
    original = raw.replace(b'2026-12-05', b'2026-11-30')
    assert hashlib.sha256(original).hexdigest() == OLD_DIGEST
    assert hashlib.sha256(raw.replace(b'2026-12-05', b'2026-12-01')).hexdigest() == PREVIOUS_DIGEST
    changed = copy.deepcopy(data)
    changed['tags'] = ['new-tag']
    path = tmp_path / 'changed.json'
    path.write_text(json.dumps(changed))
    with pytest.raises(ConfigurationError):
        contract.load_payload(path, hashlib.sha256(path.read_bytes()).hexdigest())


def history(tmp_path, monkeypatch, *, old_digest=OLD_DIGEST):
    state = tmp_path / 'state'
    run_id = 'a' * 32
    attempt_id = str(uuid4())
    root = state / 'attempts' / attempt_id
    root.mkdir(parents=True)
    evidence = tmp_path / 'outputs' / 'human-assisted' / ('login-whatsapp-' + run_id) / 'rcs-attempt-evidence.json'
    evidence.parent.mkdir(parents=True)
    # A sealed uncertain stop records its cause; here a contained readback cause.
    evidence.write_text(json.dumps({'payload_sha256': old_digest, 'attempt_id': attempt_id, 'events': [
        {'action': 'failed_predicate', 'code': 'RCS_FIELD_READBACK_UNVERIFIED'}]}))
    claim = {'payload_sha256': old_digest, 'run_id': run_id, 'attempt_id': attempt_id, 'campaign_name': 'rcs_test'}
    outcome = {**claim, 'persistence_claim': True, 'cleanup': 'CLOSED_AND_PROFILE_REMOVED',
               'dispatch_uncertain': False, 'failure': {'retry_safe': True}, 'status': 'RCS_PREVIEW_UNREACHED',
               'attempt_evidence_sha256': hashlib.sha256(evidence.read_bytes()).hexdigest()}
    (root / 'claim.json').write_text(json.dumps(claim))
    (root / 'outcome.json').write_text(json.dumps(outcome))
    monkeypatch.setattr(workflow, 'STATE', state)
    monkeypatch.setattr(workflow, 'ROOT', tmp_path)
    return root, evidence, outcome


def check(independent=True, attempt_id=None):
    return workflow.prerequisites(contract.PAYLOAD_FILE, contract.APPROVED_DIGEST,
                                  [attempt_id or uuid4()], now=NOW, independent=independent)


@pytest.mark.parametrize('old_digest', [OLD_DIGEST, PREVIOUS_DIGEST, 'a63d849b70e80213a657686cf2e3b7652891a66ec99ad9edca755b2f2d7dbf3f'])
def test_renewed_independent_grant_preserves_history(tmp_path, monkeypatch, old_digest):
    root, evidence, _ = history(tmp_path, monkeypatch, old_digest=old_digest)
    before = {p: p.read_bytes() for p in (root / 'claim.json', root / 'outcome.json', evidence)}
    check()
    assert all(p.read_bytes() == raw for p, raw in before.items())
    evidence.unlink()
    with pytest.raises(ConfigurationError, match='Prior RCS claim'):
        check()
    with pytest.raises(ConfigurationError):
        check(independent=False)


@pytest.mark.parametrize('uncertain', [True, False])
def test_renewal_retains_prior_uncertainty_and_codefix_stops(tmp_path, monkeypatch, uncertain):
    root, _, outcome = history(tmp_path, monkeypatch)
    outcome['dispatch_uncertain'] = uncertain
    outcome['failure'] = {'owner':'uncertain_write' if uncertain else 'executor', 'retry_safe':False,
                          'code':'RCS_DISPATCH_OUTCOME_UNVERIFIED' if uncertain else 'CODE_FIX_REQUIRED'}
    (root / 'outcome.json').write_text(json.dumps(outcome))
    check()
    assert json.loads((root / 'outcome.json').read_text()) == outcome


def test_renewal_blocks_uncertainty_whose_cause_lost_containment(tmp_path, monkeypatch):
    root, evidence, outcome = history(tmp_path, monkeypatch)
    evidence.write_text(json.dumps({'payload_sha256': OLD_DIGEST, 'attempt_id': root.name, 'events': [
        {'action': 'failed_predicate', 'code': 'RCS_STAGE_DOCUMENT_CHANGED'}]}))
    outcome.update(dispatch_uncertain=True, attempt_evidence_sha256=hashlib.sha256(evidence.read_bytes()).hexdigest(),
                   failure={'owner': 'uncertain_write', 'retry_safe': False, 'code': 'RCS_DISPATCH_OUTCOME_UNVERIFIED'})
    (root / 'outcome.json').write_text(json.dumps(outcome))
    with pytest.raises(ConfigurationError, match='independent reconciliation'):
        check()


@pytest.mark.parametrize('defect', ['digest_mismatch', 'unknown_grant', 'evidence_changed', 'cleanup', 'run_id', 'attempt_id', 'sealed_identity', 'sealed_missing'])
def test_renewal_rejects_broken_historical_proof(tmp_path, monkeypatch, defect):
    root, evidence, outcome = history(tmp_path, monkeypatch, old_digest='b' * 64 if defect == 'unknown_grant' else OLD_DIGEST)
    if defect == 'digest_mismatch': outcome['payload_sha256'] = 'c' * 64
    if defect == 'cleanup': outcome['cleanup'] = 'UNCONFIRMED'
    if defect == 'run_id': outcome['run_id'] = 'd' * 32
    if defect == 'attempt_id': outcome['attempt_id'] = str(uuid4())
    if defect == 'evidence_changed': evidence.write_text('{}')
    if defect == 'sealed_missing': evidence.unlink()
    if defect == 'sealed_identity':
        evidence.write_text(json.dumps({'payload_sha256':OLD_DIGEST,'attempt_id':str(uuid4())}))
        outcome['attempt_evidence_sha256'] = hashlib.sha256(evidence.read_bytes()).hexdigest()
    (root / 'outcome.json').write_text(json.dumps(outcome))
    with pytest.raises(ConfigurationError): check()


def test_renewal_retains_lock_and_single_use_uuid(tmp_path, monkeypatch):
    history(tmp_path, monkeypatch)
    attempt_id = uuid4()
    used = workflow.STATE / 'attempts' / str(attempt_id)
    used.mkdir()
    (used / 'reserved.json').write_text('{}')
    with pytest.raises(ConfigurationError, match='already reserved'): check(attempt_id=attempt_id)
    lock = workflow.STATE / 'locks' / 'rcs_test.lock'
    lock.parent.mkdir()
    lock.write_text('{}')
    with pytest.raises(ConfigurationError, match='already locked'): check()


def test_ttl_observation_is_read_only_in_mcp_contract():
    assert ObserveArgs(approach='dom', focus='ttl').focus == 'ttl'
    with pytest.raises(ValueError): FieldArgs(field='ttl')
    tools = object.__new__(CampaignTools).registered_tools()
    names = {'open_rcs_campaign':'open', 'observe_rcs':'observe', 'set_rcs_field':'set_field',
             'rcs_picker':'picker', 'advance_rcs':'advance', 'rcs_pointer':'pointer'}
    for tool in tools:
        handler = getattr(CampaignTools, names[tool.name])
        assert set(tool.args_schema.model_fields) <= set(inspect.signature(handler).parameters)
    owner = ObserverMCP(SimpleNamespace(observer=SimpleNamespace(), browser=None))
    assert owner.registered_tools()[0].args_schema.model_fields == {}
    inspect.signature(owner.inspect).bind()
    for field, spec in contract.FIELDS.items():
        if spec.kind == 'read':
            with pytest.raises(ValueError): FieldArgs(field=field)
        else:
            assert FieldArgs(field=field).field == field
    for flag in ('value', 'initialize_dependency'):
        with pytest.raises(ValueError): FieldArgs.model_validate({'field':'schedule',flag:True})


async def test_ttl_observation_rejects_other_stages_before_browser_access():
    obj = object.__new__(CampaignTools)
    obj.observer = SimpleNamespace(stage='setup')
    obj.stop = None
    obj.schedule_rejected_calls = 0
    obj.event = lambda *args, **kwargs: None
    async def forbidden(**kwargs): raise AssertionError('browser invoked')
    result = await obj.invoke('observe_rcs', forbidden, {'approach':'dom', 'focus':'ttl'})
    assert result['code'] == 'RCS_VISUAL_FOCUS_OUTSIDE_SCOPE'
    obj.observer.stage = 'schedule'
    result = await obj.invoke('observe_rcs', forbidden, {'approach':'visual', 'focus':'ttl'})
    assert result['code'] == 'RCS_TTL_VISUAL_UNSUPPORTED'


async def test_missing_ttl_blocks_calendar_without_claim_or_pending_change():
    obj = object.__new__(CampaignTools)
    obj.observer = observer()
    obj.pending = False
    obj.calendar = SimpleNamespace()
    async def read():
        return {'fields':{'send_later':True, 'schedule':False, 'ttl':False}, 'bound_controls':[],
                'schedule_readiness':{'ready':True}, 'ttl_diagnostics':{'status':'CONTROL_MISSING'}}
    obj.read = read
    obj.recover_ttl = read
    with pytest.raises(V2Stop, match='RCS_TTL_CONTROL_MISSING'):
        await obj.set_field('schedule')
    assert obj.pending is False


@pytest_asyncio.fixture
async def local_browser():
    if os.getenv('RUN_RCS_TTL_FIXTURE') != '1': pytest.skip('Explicit local Chromium fixture')
    from app.trace import Trace
    from app.config import OriginPolicy
    from browser.stagehand_client import StagehandClient
    from test_whatsapp_navigation_repair import navigation_server
    with navigation_server('valid') as server:
        browser = StagehandClient(Config(Config.load().executable, headless=False, login_url='about:blank',
            expected_host='127.0.0.1', max_actions=250, timeout_seconds=120),
            OriginPolicy({server.origin}), Trace(), fixture=True)
        try:
            await browser.start()
            await browser.page.goto(server.dashboard)
            yield browser
        finally:
            receipt = await browser.close()
            assert receipt['state'] == 'CONFIRMED'
            assert receipt['process_exit_confirmed'] and receipt['profile_removed'] and receipt['transport_closed']


SEND = '<section><h3>When to send</h3><label><input type="radio" checked>Send later</label><label for="send_later_date">Select date and time</label><input id="send_later_date" value="Dec 02, 2026 4:00 PM"></section>'
TTL = '<section id="expiry-section"><h3>Time to live</h3><label><input type="radio" checked>Specific date and time</label><label for="expiry">Specify date and time</label><input id="expiry" value="Dec 30, 2026 4:00 PM"></section>'


async def sample(browser, ttl=TTL):
    await browser.page.evaluate('(html=>{document.body.innerHTML=html})(' + json.dumps('<main>' + SEND + ttl + '</main>') + ')')
    settings = {'stage':'schedule', 'fields':contract.STAGE_FIELDS['schedule'],
                'values':contract.approved_values(json.loads(contract.PAYLOAD_FILE.read_bytes())), 'picker':None}
    return await browser.page.evaluate(SURFACE.replace('SETTINGS', json.dumps(settings)))


async def test_scoped_ttl_discovery_in_actual_chromium(local_browser):
    browser = local_browser
    before = await sample(browser)
    assert before['ttl'] == 'Dec 30, 2026 4:00 PM'
    assert before['ttl_state']['status'] == 'BOUND'
    assert 'expiry' in before['ttl_state']['control']
    assert before['fields']['send_later']['selected']
    summary = '<div role="region"><h3>Summary</h3><div><span>Time to live</span><span>Dec 30, 2026 4:00 PM</span></div></div>'
    assert (await sample(browser, TTL + summary))['ttl_state']['status'] == 'BOUND'
    assert (await sample(browser, ''))['ttl_state']['status'] == 'SECTION_MISSING'
    assert (await sample(browser, TTL + TTL.replace('id="expiry-section"','id="second"')))['ttl_state']['status'] == 'SECTION_AMBIGUOUS'
    assert (await sample(browser, TTL.replace('<input id="expiry" value="Dec 30, 2026 4:00 PM">','')))['ttl_state']['status'] == 'CONTROL_MISSING'
    assert (await sample(browser, TTL.replace('</section>', '<input value="Dec 31, 2026 4:00 PM"></section>')))['ttl_state']['status'] == 'CONTROL_AMBIGUOUS'
    assert (await sample(browser, TTL.replace(' checked','')))['ttl_state']['status'] == 'MODE_UNVERIFIED'
    facts = await sample(browser)
    await browser.page.evaluate('window.ttlMutations=0;document.addEventListener("input",()=>window.ttlMutations++);document.addEventListener("change",()=>window.ttlMutations++)')
    # Repeated observations and the production recovery scroll cannot mutate configuration.
    settings = {'stage':'schedule', 'fields':contract.STAGE_FIELDS['schedule'], 'values':{}, 'picker':None}
    await browser.page.evaluate(SURFACE.replace('SETTINGS',json.dumps(settings)))
    obj = object.__new__(CampaignTools)
    obj.browser = browser
    obj.ttl_recovery_attempted = False
    obj.pending = True
    obj.image = 'old-image'
    events = []
    obj.event = lambda action, **kwargs: events.append((action, kwargs))
    obj.count_action = lambda: None
    doc = ('local-fixture',)
    async def current_sample():
        return await browser.page.evaluate(SURFACE.replace('SETTINGS',json.dumps(settings))), doc
    obj.observer = SimpleNamespace(sample=current_sample)
    async def protect(): return doc
    obj.protect = protect
    async def read():
        current, _ = await current_sample()
        diagnostic = observer().ttl_check(current, SCHEDULED)
        return {'fields':{'ttl':diagnostic['status']=='VERIFIED'}, 'ttl_diagnostics':diagnostic}
    obj.read = read
    assert (await obj.recover_ttl())['fields']['ttl']
    assert obj.pending is True
    assert obj.image is None
    assert any(action=='ttl_diagnostic' for action, _ in events)
    assert await browser.page.evaluate('window.ttlMutations') == 0
    assert await browser.page.evaluate('document.querySelector("#expiry").value') == 'Dec 30, 2026 4:00 PM'
