"""Live c009388e: a covered, undispatched RCS transition waits, rebinds and retries; the loop learns from it."""

import json
from types import SimpleNamespace

import pytest

from modules.rcs import tools as rcs_tools
from modules.rcs import workflow
from modules.rcs.tools import CampaignTools
from modules.sms.review import generic_campaign_evidence
from modules.rcs import learning as rcs_learning
from modules.whatsapp.contract import V2Stop
from test_rcs_ttl import local_browser  # noqa: F401  (opt-in actual local Chromium fixture)

DOCUMENT = ('target', 'session', 1, 1, 'https://fixture/create/rcs/regular#setup')
SETUP_FIELDS = {'campaign_name': True, 'bot_name': True, 'tags': True, 'google_analytics_tracking': True}
IFRAME = {'hit_present': True, 'tag': 'IFRAME', 'popup': False, 'banner': False, 'dropdown': False,
          'iframe': {'src_origin': 'null', 'same_origin': False, 'position': 'fixed', 'security_title': False}}


def tools(dispatches, clears, *, autonomous=True):
    obj = CampaignTools.__new__(CampaignTools)
    trace = SimpleNamespace(agent_event=lambda *a, **k: None)
    async def no_open_picker(picker=None):   # advance() first closes a picker left open; none is here
        return {'fields': {}}, DOCUMENT
    observer = SimpleNamespace(stage='setup', sample=no_open_picker)
    obj.__dict__.update(browser=SimpleNamespace(trace=trace), observer=observer, events=[], pending=False,
                        operation_source='model', current_tool=None, transition_obstruction=None,
                        transition_dispatch_source='DOER', autonomous_mode=autonomous, stop=None,
                        transition_source=None, verified_stages={}, stage_progress=None, preview_verified=False,
                        applied_working_strategy=[], loaded_strategy={})
    reads = []

    async def read():
        reads.append(observer.stage)
        if observer.stage == 'setup':
            return {'stage': 'setup', 'visible': True, 'fields': SETUP_FIELDS, 'summary_status': {}}
        return {'stage': observer.stage, 'visible': True, 'fields': {}, 'summary_status': {}}

    async def protect():
        return DOCUMENT

    async def dispatch(original, *, allow_popup):
        result = dispatches.pop(0)
        if result == 'action_hit_blocked':
            obj.transition_obstruction = IFRAME if not isinstance(dispatches, list) or True else None
        return result, DOCUMENT

    waits = []

    async def wait(original):
        waits.append(1)
        return clears.pop(0)

    async def observe(*_):
        return {}

    async def guard(_):
        return None
    obj.read, obj.protect, obj.dispatch_transition, obj.await_obstruction_clear = read, protect, dispatch, wait
    obj.observe, obj.guard_writes = observe, guard
    return obj, waits


@pytest.mark.asyncio
async def test_transient_cover_waits_rebinds_and_retries_the_undispatched_transition():
    obj, waits = tools(['action_hit_blocked', 'dispatched'], [True])
    result = await obj.advance()
    assert result['ok'] and obj.observer.stage == 'audience' and waits == [1]
    assert obj.verified_stages['setup']['fields'] == SETUP_FIELDS  # verified Setup preserved as the source proof


@pytest.mark.asyncio
async def test_persistent_cover_returns_retry_safe_obstruction_to_the_doer_not_exhaustion():
    obj, waits = tools(['action_hit_blocked'] * 3, [False, False])
    with pytest.raises(V2Stop) as stop:
        await obj.advance()
    assert stop.value.code == 'RCS_NEXT_STEP_OBSTRUCTED' and stop.value.owner == 'recognition'
    assert stop.value.unsafe is False and not getattr(stop.value, 'terminal', False) and obj.pending is False
    assert len(waits) == 1  # a cover that outlasts the bounded wait goes back to the Doer at once
    again, waits = tools(['action_hit_blocked', 'action_hit_blocked', 'action_hit_blocked'], [True, True])
    with pytest.raises(V2Stop, match='RCS_NEXT_STEP_OBSTRUCTED'):
        await again.advance()  # covers that keep returning are bounded per advance call
    assert len(waits) == rcs_tools.OBSTRUCTION_WAITS_PER_ADVANCE
    assert 'RCS_NEXT_STEP_OBSTRUCTED' in rcs_tools.PREDISPATCH_TRANSITION_FAILURES


@pytest.mark.asyncio
async def test_security_frame_over_transition_stops_without_waiting():
    obj, waits = tools(['action_hit_blocked'], [True])
    secure = {**IFRAME, 'iframe': {**IFRAME['iframe'], 'security_title': True}}

    async def dispatch(original, *, allow_popup):
        obj.transition_obstruction = secure
        return 'action_hit_blocked', DOCUMENT
    obj.dispatch_transition = dispatch
    with pytest.raises(V2Stop) as stop:
        await obj.advance()
    assert stop.value.owner == 'security' and stop.value.unsafe and waits == []


SETUP_PAGE = ('<main><form><button type="button" id="next" style="position:absolute;top:10px;left:10px">'
              'Next Step</button></form></main>'
              '<iframe id="cover" title="notification" style="position:fixed;top:0;left:0;width:100%;height:100px;'
              'border:0;background:#fff"></iframe>')


@pytest.mark.asyncio
async def test_passive_obstruction_wait_in_actual_chromium(local_browser, monkeypatch):
    browser = local_browser
    await browser.page.evaluate('(html=>{document.body.innerHTML=html})(' + json.dumps(SETUP_PAGE) + ')')
    obj = CampaignTools.__new__(CampaignTools)
    events = []
    obj.__dict__.update(browser=browser, events=events, operation_source='model', current_tool=None, stop=None,
                        transition_obstruction=IFRAME, observer=SimpleNamespace(stage='setup'))

    async def sample(**_):
        return {'visible_stage': True, 'advance': '#next'}, DOCUMENT
    obj.observer.sample = sample
    obj.event = lambda action, **details: events.append(action)
    monkeypatch.setattr(rcs_tools, 'OBSTRUCTION_WAIT_SECONDS', 2)
    assert await obj.await_obstruction_clear(DOCUMENT) is False  # a cover that stays is not clicked through
    await browser.page.evaluate("setTimeout(()=>document.getElementById('cover').remove(), 700)")
    assert await obj.await_obstruction_clear(DOCUMENT) is True
    assert events.count('transition_obstruction_cleared') == 1 and await browser.page.evaluate(
        "!document.getElementById('cover')")


# ----- learning loop ------------------------------------------------------------------------------

def report(**changes):
    base = {'cleanup': 'CLOSED_AND_PROFILE_REMOVED', 'status': 'RCS_NEXT_STEP_OBSTRUCTED',
            'login_verification': 'AUTHENTICATED_AND_VERIFIED', 'authentication_verified': True,
            'task_doer_invoked': True, 'dispatch_uncertain': False, 'persistence_claim': True,
            'strategy_sha256': 'p' * 64,
            'failure': {'code': 'RCS_NEXT_STEP_OBSTRUCTED', 'owner': 'recognition', 'retry_safe': True},
            'teacher_review': {'status': 'ANALYZED', 'classification': 'ORCHESTRATION_DEFECT',
                               'working_strategy': {'status': 'VALIDATED_FOR_USE', 'source': 'TEACHER_GENERIC_REVISION',
                                                    'parent_sha256': 'p' * 64, 'content_sha256': 'c' * 64}}}
    for key, value in changes.items():
        base[key] = value
    return base


def blockers(**changes):
    return workflow.iteration_retry_blockers(report(**changes), autonomous=True, independent=True)


def test_retry_follows_shared_teacher_revision_of_the_loaded_strategy():
    assert blockers() == []
    status_only = {**report()['teacher_review'], 'working_strategy': {
        'status': 'VALIDATED_FOR_USE', 'source': 'OBSERVER_STATUS_UPDATE', 'parent_sha256': 'p' * 64}}
    assert blockers(teacher_review=status_only) == ['NO_VALIDATED_WORKING_STRATEGY']
    other_parent = {**report()['teacher_review'], 'working_strategy': {
        **report()['teacher_review']['working_strategy'], 'parent_sha256': 'x' * 64}}
    assert blockers(teacher_review=other_parent) == ['NO_VALIDATED_WORKING_STRATEGY']
    assert 'RETRY_SAFETY_UNESTABLISHED' in blockers(dispatch_uncertain=True)
    assert 'FAILURE_OWNER_NOT_ELIGIBLE' in blockers(failure={'code': 'X', 'owner': 'uncertain_write', 'retry_safe': False})
    assert 'CODE_FIX_REQUIRED' in blockers(teacher_review={**report()['teacher_review'], 'classification': 'CODE_FIX_REQUIRED'})
    assert blockers(cleanup='UNCONFIRMED') == ['OWNED_BROWSER_CLEANUP_UNCONFIRMED']
    assert blockers(status='RCS_PREVIEW_VERIFIED') == []
    assert 'PERSISTENCE_CLAIM_REQUIRES_INDEPENDENT_ATTEMPTS' in workflow.iteration_retry_blockers(
        report(), autonomous=True, independent=False)


def test_result_artifact_is_written_once_beside_the_seal(tmp_path):
    path = workflow.write_result_artifact({**report(), 'artifact_directory': str(tmp_path), 'run_id': 'r' * 32,
                                           'attempt_evidence_sha256': 'e' * 64,
                                           'iteration_retry': {'eligible': True, 'blockers': []}})
    data = json.loads(path.read_bytes())
    assert path.name == rcs_learning.CHANNEL.result_file and data['status'] == 'RCS_NEXT_STEP_OBSTRUCTED'
    assert data['attempt_evidence'] == {'file': 'rcs-attempt-evidence.json', 'sha256': 'e' * 64}
    with pytest.raises(Exception):
        workflow.write_result_artifact({**report(), 'artifact_directory': str(tmp_path)})


def test_teacher_receives_rcs_transition_outcomes_but_not_internal_noise():
    events = [{'id': 'r:0', 'kind': 'rcs_campaign_doer_invoked'},
              {'id': 'r:1', 'kind': 'rcs_browser_operation', 'action': 'readback', 'facts': {'big': 1}},
              {'id': 'r:2', 'kind': 'rcs_browser_operation', 'action': 'transition_obstruction', 'ok': False,
               'code': 'RCS_NEXT_STEP_OBSTRUCTED', 'dispatch_status': 'NOT_DISPATCHED', 'facts': IFRAME},
              {'id': 'r:3', 'kind': 'rcs_browser_operation', 'action': 'tool_started', 'operation': 'advance_rcs'}]
    rows, _ = generic_campaign_evidence(events, 10_000, channel=rcs_learning.CHANNEL)
    assert [row['id'] for row in rows] == ['r:2']


@pytest.mark.asyncio
async def test_sms_unrecognized_destination_capture_is_read_only_and_masked():
    from modules.sms.executor import SMSExecutor

    events = []
    sms = SMSExecutor.__new__(SMSExecutor)

    class Page:
        async def url(self):
            return 'https://host/tenant/admin/index.php/campaign/sms_campaign/preview?id=81234&step=2'

    class Capabilities:
        observations, observe_limit = {}, 90

        async def observe(self, mode='dom'):
            return {'ok': True, 'elements': [{'tag': 'h2', 'role': 'heading', 'name': 'Summary', 'ref': 'e1'}]}
    sms.__dict__.update(stage='preview', capabilities=Capabilities(), browser=SimpleNamespace(
        page=Page(), trace=SimpleNamespace(agent_event=lambda kind, **data: events.append((kind, data)))))
    capture = await sms.capture_unrecognized_destination()
    assert capture['path_template'].endswith('/sms_campaign/preview') and capture['query_keys'] == ['id', 'step']
    assert '81234' not in json.dumps(capture) and capture['dom']['elements'] == [
        {'tag': 'h2', 'role': 'heading', 'name': 'Summary'}]
    assert events[0][0] == 'sms_unrecognized_destination_capture'


def test_rcs_static_tool_registry_equals_the_registered_catalog():
    # Load-time validation uses this static set; a stored version naming any registered tool must load.
    obj = CampaignTools.__new__(CampaignTools)
    obj.capabilities = None
    registered = {tool.name for tool in obj.registered_tools()}
    assert registered == rcs_learning.CHANNEL.channel_tools
    seed, _ = rcs_learning.strategy_document(rcs_learning.load_seed())
    noted = json.loads(json.dumps(seed))
    noted['recovery'].append({'text': 'If set_rcs_field fails twice, continue with the generic tools.', 'evidence_refs': []})
    assert rcs_learning.validate_document(noted)
