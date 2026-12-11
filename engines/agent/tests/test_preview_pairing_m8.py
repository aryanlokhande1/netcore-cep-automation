"""Preview label/value pairing shared by SMS and RCS/WhatsApp (live 9ccdebfc, d7961fc8, 0e50131c).

Live diagnostics: the Preview rendered several "Label:" / value pairs as alternating cells of one row
(SMS pair_diagnostics SHARED_CONTAINER with 2-3 labels per container). Neither the SMS single-label rule nor the
RCS/WhatsApp sibling/parent pairing could read them, so displayed, correct values stayed unverified. The exact DOM
nesting was not retained (captures keep accessibility order only): the layouts below are the structures consistent
with those diagnostics, plus the columnar layout that must stay unreadable. Local Chromium only (opt-in
RUN_RCS_TTL_FIXTURE=1); this is not live Netcore evidence.
"""

import json

import pytest

from modules.rcs import contract
from modules.rcs.channel_profile import RCS
from modules.rcs.observer import Observer, preview_display
from modules.rcs.surface import SURFACE
from modules.whatsapp.observation import PREVIEW_PAIR_HELPERS
from test_rcs_ttl import local_browser  # noqa: F401  (opt-in actual local Chromium fixture)

CELLS = lambda *pairs: '<div class="row">' + ''.join(f'<span>{l}</span><span>{v}</span>' for l, v in pairs) + '</div>'
COLUMNS = lambda *pairs: ('<div class="row"><div>' + ''.join(f'<span>{l}</span>' for l, _ in pairs) + '</div><div>'
                          + ''.join(f'<span>{v}</span>' for _, v in pairs) + '</div></div>')


async def pairs(browser, html):
    await browser.page.evaluate('(html=>{document.body.innerHTML=html})(' + json.dumps(html) + ')')
    script = ('(()=>{' + PREVIEW_PAIR_HELPERS + ' return previewPairsIn(document.body,e=>e.getClientRects().length>0)'
              '.map(p=>[p.key,p.reason,p.value]);})()')
    return await browser.page.evaluate(script)


@pytest.mark.asyncio
async def test_alternating_cells_are_read_and_columns_stay_unreadable(local_browser):
    cells = await pairs(local_browser, CELLS(('Campaign name:', 'c1'), ('Tags:', 't1'), ('Sender ID:', 's1')))
    assert cells == [['campaign name', 'READ_ALTERNATING', 'c1'], ['tags', 'READ_ALTERNATING', 't1'],
                     ['sender id', 'READ_ALTERNATING', 's1']]
    columns = await pairs(local_browser, COLUMNS(('Campaign name:', 'c1'), ('Tags:', 't1')))
    assert columns == [['campaign name', 'NEXT_IS_LABEL', None], ['tags', 'SHARED_CONTAINER', None]]
    # A value made of two text nodes inside a shared row is not guessed; the following pair still alternates.
    split = await pairs(local_browser, '<div><span>Campaign name:</span><span>c1</span><b>x</b>'
                                       '<span>Tags:</span><span>t1</span></div>')
    assert split == [['campaign name', 'SHARED_CONTAINER', None], ['tags', 'READ_ALTERNATING', 't1']]
    # One pair per row and dt/dd keep their earlier reasons.
    rows = await pairs(local_browser, '<div><span>Campaign name:</span><span>c1</span></div><dl><dt>Tags</dt><dd>t1</dd></dl>')
    assert rows == [['campaign name', 'READ', 'c1'], ['tags', 'DT_DD', 't1']]


# ----- WhatsApp: "Campaign details" heading, values in alternating cells (live d7961fc8) -----------------------

@pytest.mark.asyncio
async def test_whatsapp_preview_in_alternating_cells_verifies_campaign_name(local_browser):
    from test_whatsapp_campaign_channel import PAYLOAD, surface
    from modules.whatsapp import campaign_contract
    from modules.whatsapp.campaign_channel import WHATSAPP

    def page(name='wa_fixture', layout=CELLS):
        return ('<div><div class="card"><h4>Campaign details</h4>'
                + layout(('Campaign name:', name), ('WABA ID:', 'Fixture WABA - 100'),
                         ('Business number:', 'Fixture (+91 1)'))
                + layout(('Template:', 'tmpl_fixture'), ('When to send:', 'Send later')) + '</div>'
                '<button>Back</button><button>SAVE &amp; PUBLISH</button></div>')

    observer = Observer.__new__(Observer)
    observer.__dict__.update(channel=WHATSAPP, payload=PAYLOAD, original_ttl=None)
    facts = await surface(local_browser, page(), 'preview')
    assert facts['visible_stage'] is True and facts['preview']['campaign_name'] is True
    assert facts['preview']['business_number'] is True and facts['preview']['template_name'] is True
    verdict = observer.preview(facts, campaign_contract.schedule_time(PAYLOAD))
    assert verdict['preview_verified'] is True and verdict['display']['campaign_name'] == 'MATCH'
    assert facts['preview_diagnostics']['rows']['campaign_name']['reasons'] == ['READ_ALTERNATING']
    # A different displayed name never verifies (and does not identify this campaign's Preview).
    other = await surface(local_browser, page(name='other_campaign'), 'preview')
    assert other['preview'].get('campaign_name') is not True
    # Columns of labels then values stay unreadable: identified Preview, campaign_name unverified.
    columns = await surface(local_browser, page(layout=COLUMNS), 'preview')
    verdict = observer.preview(columns, campaign_contract.schedule_time(PAYLOAD))
    assert verdict['preview_verified'] is False and verdict['display']['campaign_name'] == 'UNREADABLE'


# ----- RCS: headingless Preview route, alternating cells (live 0e50131c) ------------------------------------------

def rcs_page(values, *, name=None, ttl='', layout=CELLS):
    return ('<div><div><button></button><button>SAVE &amp; PUBLISH</button></div>'
            '<div><p>Content</p>' + layout(('Campaign name:', name or values['campaign_name']),
                                           ('Bot name:', values['bot_name']), ('Tags:', values['tags'])) + '</div>'
            '<div><p>Audience</p>' + layout(('Exclude list/segment:', values['exclude'])) + '</div>'
            '<div><p>Content</p>' + layout(('Template:', values['template_name'])) + '</div>'
            '<div><p>Schedule</p>' + layout(('When to send:', 'Send later'), ('Time to live:', ttl)) + '</div></div>')


@pytest.mark.asyncio
async def test_rcs_headingless_preview_in_alternating_cells_is_identified_and_displayed_values_verify(local_browser):
    from test_live_preview_schedule_shapes import SCHEDULED, observer

    values = contract.approved_values(json.loads(contract.PAYLOAD_FILE.read_bytes()))

    async def facts(markup):
        await local_browser.page.evaluate('(html=>{document.body.innerHTML=html})(' + json.dumps(markup) + ')')
        settings = {'stage': 'preview', 'fields': RCS.stage_fields['preview'], 'values': values, 'picker': None,
                    'setup_anchor': list(RCS.setup_anchor), 'summary_labels': dict(RCS.summary_labels),
                    'preview_headings': list(RCS.preview_headings), 'ttl': RCS.ttl,
                    'preview_optional': list(RCS.preview_optional), 'preview_name_scope': RCS.preview_name_scope}
        return await local_browser.page.evaluate(SURFACE.replace('SETTINGS', json.dumps(settings)))

    obs = observer()
    obs.channel, obs.payload = RCS, {'schedule': {'timezone': 'Asia/Kolkata'}}
    good = await facts(rcs_page(values))
    # Before the correction the name anchor read nothing here, so the reached Preview was never identified.
    assert good['visible_stage'] is True and good['preview_diagnostics']['name_anchored'] is True
    verdict = obs.preview(good, SCHEDULED)
    for key in ('campaign_name', 'bot_name', 'tags', 'exclude', 'template_name', 'send_later'):
        assert verdict['fields'][key] is True and verdict['display'][key] == 'MATCH', key
    # The shared Preview rule (live fa0a8f92): the TTL label with no readable value and the undisplayed schedule and
    # timezone are not confirmed here; they rest on their Schedule-stage readback (required before Save and
    # Preview) and are reported as not displayed, never as confirmed at Preview.
    assert verdict['preview_verified'] is True and verdict['unverified_fields'] == []
    assert {'ttl', 'schedule', 'timezone'} <= set(verdict['not_displayed_at_preview'])
    assert not {'ttl', 'schedule', 'timezone'} & set(verdict['fields'])
    assert good['preview_diagnostics']['rows']['ttl']['reasons'] == ['NO_FOLLOWING_TEXT']
    # A displayed value that is not the approved one still fails: a TTL other than the retained default.
    obs.original_ttl = SCHEDULED.replace(tzinfo=None, day=5)
    shown = obs.preview(await facts(rcs_page(values, ttl='Dec 06, 2026 04:00 PM')), SCHEDULED)
    assert shown['preview_verified'] is False and shown['unverified_fields'] == ['ttl']
    assert obs.preview(await facts(rcs_page(values, ttl='Dec 05, 2026 04:00 PM')), SCHEDULED)['fields']['ttl'] is True
    # Identity still needs the exact approved name; columns never identify it.
    assert (await facts(rcs_page(values, name='other_campaign')))['visible_stage'] is False
    assert (await facts(rcs_page(values, layout=COLUMNS)))['visible_stage'] is False


def test_preview_display_classification():
    rows = {'a': {'labels': 1, 'distinct_values': 1}, 'b': {'labels': 1, 'distinct_values': 0},
            'c': {'labels': 0, 'distinct_values': 0}, 'd': {'labels': 2, 'distinct_values': 2}}
    assert preview_display({'a': False, 'b': False, 'c': False, 'd': False, 'e': True}, {'rows': rows}) == {
        'a': 'MISMATCH', 'b': 'UNREADABLE', 'c': 'NOT_DISPLAYED', 'd': 'UNREADABLE', 'e': 'MATCH'}
    assert preview_display({'a': False}, None) == {'a': 'NOT_DISPLAYED'}


# ----- SMS: the shared helper inside the executor's Preview readback (live 9ccdebfc) ------------------------------

@pytest.mark.asyncio
async def test_sms_preview_in_alternating_cells_verifies_and_columns_fail_closed(local_browser, monkeypatch):
    from hashlib import sha256
    from typing import get_args

    from browser.protected_tabs import bind_confirmed_primary_tab
    from modules.sms import executor as sms
    from modules.sms.contract import SMSPreviewPayload
    from modules.sms.workflow import verified_stage

    browser = local_browser
    route = await browser.page.url()
    path = '/bajajfinservmarket/admin/index.php/loopback-preview'
    monkeypatch.setattr(sms, 'OBSERVED_PREVIEW_PATH_SHA256', sha256(path.encode()).hexdigest(), raising=False)
    payload = SMSPreviewPayload.model_validate({
        name: get_args(field.annotation)[0] for name, field in SMSPreviewPayload.model_fields.items()})
    task = sms.SMSExecutor(browser, bind_confirmed_primary_tab(browser), payload, route=route)
    task.stage = 'schedule'
    source = await task.protect()
    task.stage = 'preview'
    task.transition_source_document = source
    task.preview_dispatched = task.terminal = True
    prior = {key: True for key in [*sms.FIELDS, 'timezone', 'template_id']}

    def page(layout=CELLS, sender=None):
        return ('<div class="page"><div class="bar"><button>Back</button><button>SAVE &amp; PUBLISH</button></div>'
                '<div class="card"><h4>Campaign details</h4>'
                + layout(('Campaign ID:', '123'), ('Campaign name:', payload.campaign_name), ('Tags:', payload.tag))
                + '</div><div class="card"><h4>Content</h4>'
                + layout(('Sender ID:', sender or payload.sender_id), ('Custom domain:', payload.custom_domain),
                         ('Template ID::', payload.template_id))
                + '</div><div class="card"><h4>Schedule</h4>' + layout(('When to send:', payload.send_type))
                + '</div></div>')

    async def read(markup):
        await browser.page.evaluate('(([html,path])=>{history.replaceState(null,"",path);document.body.innerHTML=html})('
                                    + json.dumps([markup, path]) + ')')
        return await task.readback()

    good = await read(page())
    assert good['stage_visible'], good
    assert {key: state['matched'] for key, state in good['preview'].items()
            if key != 'campaign_id' and state['displayed']} == {
        'campaign_name': True, 'tag': True, 'sender_id': True, 'custom_domain': True, 'template_id': True,
        'send_type': True}
    assert verified_stage({**good, 'prior_verified_fields': prior})
    assert {d['reason'] for d in good['shape']['pair_diagnostics']} == {'READ', 'READ_ALTERNATING'}
    # Approved-value matching is unchanged: a different displayed value fails closed.
    assert not verified_stage({**(await read(page(sender='OTHER1'))), 'prior_verified_fields': prior})
    # Columns are displayed but unreadable: fails closed.
    assert not verified_stage({**(await read(page(layout=COLUMNS))), 'prior_verified_fields': prior})
    assert task.mutation_count == 0


# ----- SMS terminal handling: an identified, unverified Preview is diagnosed read-only (live 9ccdebfc) ----------

@pytest.mark.asyncio
@pytest.mark.parametrize('identified', [True, False])
async def test_sms_identified_preview_gets_a_read_only_teacher_without_changing_safety(tmp_path, identified):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.trace import Trace
    from modules.sms.workflow import capture_campaign_evidence

    route = {'route_matches': True, 'same_as_dispatch_document': True, 'still_at_source': False}
    page = {'stage_visible': identified, 'still_at_source': not identified}
    trace = Trace()
    trace.enable_agent_trace()
    live_probe = AsyncMock()
    task = SimpleNamespace(browser=SimpleNamespace(trace=trace), stage='preview', preview_dispatched=True,
                           preview_route_sample=route, preview_observation=page, teacher_crops={},
                           failure_observation=live_probe, last_readbacks={'schedule': {'stage_visible': True}},
                           model_catalogs={}, payload_approval_ref='approval', possible_persistence=True,
                           generic_only=True, content_diagnostic=None,
                           payload=SimpleNamespace(model_dump=lambda: {'campaign_name': 'c'}))
    failure = {'code': 'SMS_PREVIEW_READBACK_UNVERIFIED', 'stage': 'preview', 'owner': 'observer',
               'unsafe': True, 'category': 'UNCERTAIN_CAMPAIGN_PERSISTENCE'}
    evidence = {'failure': dict(failure), 'preview_dispatched': True, 'guidance_application': {},
                'loaded_skill': {}, 'loaded_strategy': {}}
    run = SimpleNamespace(campaign_iteration=1, digest='approved')
    await capture_campaign_evidence(run, task, tmp_path, evidence, None, None, None, None)
    live_probe.assert_not_awaited()  # never a new DOM read or browser action
    assert evidence['failure'] == failure  # category, owner and unsafe are unchanged
    if identified:
        assert hasattr(run, 'after_campaign_cleanup') and 'teacher_review' not in evidence
        kinds = [row['agent_execution'] for row in trace.events if 'agent_execution' in row]
        diagnosis = next(e for e in kinds if e['kind'] == 'sms_preview_read_only_diagnosis')
        assert diagnosis['retry_authorized'] is False and diagnosis['persistence'] == 'UNCERTAIN_UNTIL_RECONCILED'
    else:
        assert not hasattr(run, 'after_campaign_cleanup')
        assert evidence['teacher_review']['status'] == 'NOT_INVOKED_PREVIEW_RECONCILIATION_REQUIRED'


# ----- Teacher checks judge Preview claims by the Preview readback (live d7961fc8) -------------------------------

def _ledger(preview_fields, *, identified=True):
    from learning.evidence_ledger import build_ledger, spec_for_channel
    from modules.whatsapp.campaign_channel import WHATSAPP

    events = [{'id': 'r-' + stage, 'kind': 'whatsapp_stage_readback', 'stage': stage, 'visible': True,
               'fields': {name: True for name in fields}}
              for stage, fields in WHATSAPP.stage_fields.items() if stage != 'preview'] + [
              {'id': 'r2', 'kind': 'whatsapp_stage_readback', 'stage': 'preview', 'visible': identified,
               'fields': preview_fields, 'display': {k: 'MATCH' if v else 'UNREADABLE' for k, v in preview_fields.items()}}]
    return build_ledger(events, spec_for_channel(WHATSAPP))


def _review(summary, classification='CODE_FIX_REQUIRED'):
    return {'classification': classification, 'verified_successes': [],
            'root_cause': 'PROCEDURAL_GUIDANCE' if classification == 'MODEL_STRATEGY' else 'OBSERVER_VERIFICATION',
            'observed_failures': [{'summary': summary, 'evidence_refs': ['r2'], 'field': 'campaign_name'}],
            'capability_defects': [], 'revision': None}


def test_preview_claims_are_judged_by_the_preview_readback():
    from learning.teacher_checks import TeacherCheckError, check_review

    unresolved = _ledger({'campaign_name': False})
    # Runs before 4 December's route facts: route arrival follows from the identified page, the rest is unknown.
    assert unresolved['preview'] == {'identified': True, 'verified': False, 'fields': {'campaign_name': 'UNRESOLVED'},
                                     'ref': 'r2', 'route_reached': True, 'page_ready': None, 'identity_verified': None}
    # True: Setup verified campaign_name and the Preview readback did not.
    check_review(_review('Preview was reached but its readback did not verify campaign_name.'),
                 ledger=unresolved, findings=[], failure={})
    # A stage claim is still judged by the stage outcome.
    with pytest.raises(TeacherCheckError, match='CONTRADICTS_OBSERVER'):
        check_review(_review('campaign_name was not verified in Setup.'), ledger=unresolved, findings=[], failure={})
    # A Preview claim the Preview readback disproves is rejected.
    with pytest.raises(TeacherCheckError, match='CONTRADICTS_OBSERVER'):
        check_review(_review('Preview did not verify campaign_name.'), ledger=_ledger({'campaign_name': True}),
                     findings=[], failure={})
    # Every stage field verified, Preview identified and unverified: never a strategy change.
    with pytest.raises(TeacherCheckError, match='TEACHER_PREVIEW_VERIFICATION_IS_NOT_STRATEGY'):
        check_review(_review('Preview did not verify campaign_name.', 'MODEL_STRATEGY'), ledger=unresolved,
                     findings=[], failure={})
    # No Preview readback: the stage outcomes apply as before.
    assert _ledger({}, identified=False)['preview']['identified'] is False


def test_sms_preview_outcome_is_a_preview_ledger_row():
    from learning.evidence_ledger import build_ledger, sms_spec

    ledger = build_ledger([{'id': 'p', 'kind': 'sms_preview_outcome', 'stage': 'preview', 'preview_reached': True,
                            'preview_fields_verified': False, 'unmatched_displayed': ['campaign_name'],
                            'not_displayed': ['timezone']}], sms_spec())
    assert ledger['preview'] == {'identified': True, 'verified': False, 'ref': 'p',
                                 'route_reached': True, 'page_ready': None, 'identity_verified': None,
                                 'fields': {'timezone': 'NOT_DISPLAYED', 'campaign_name': 'UNRESOLVED'}}


def test_the_sealed_whatsapp_rejection_is_reclassified():
    from pathlib import Path

    from learning.evidence_ledger import build_ledger, spec_for_channel
    from learning.teacher_checks import TeacherCheckError, check_review
    from modules.whatsapp.campaign_channel import WHATSAPP

    run = Path(__file__).resolve().parents[1] / 'outputs' / 'human-assisted' / 'login-whatsapp-d7961fc8586c48afa46460a631f438d6'
    if not (run / 'agent-trace.json').exists():
        pytest.skip('sealed d7961fc8 evidence is not in this checkout')
    ledger = build_ledger(json.loads((run / 'agent-trace.json').read_bytes())['events'], spec_for_channel(WHATSAPP))
    review = json.loads((run / 'whatsapp-teacher-review.json').read_bytes())
    rejected = review['corrections'][0]['rejected_structured_response']
    assert ledger['preview']['fields'] == {'campaign_name': 'UNRESOLVED'}
    # Its true Preview claim is accepted; its MODEL_STRATEGY classification is what is wrong.
    with pytest.raises(TeacherCheckError, match='TEACHER_PREVIEW_VERIFICATION_IS_NOT_STRATEGY'):
        check_review(rejected, ledger=ledger, findings=ledger['findings'], failure={})
    check_review({key: review[key] for key in ('classification', 'root_cause', 'observed_failures', 'verified_successes')},
                 ledger=ledger, findings=ledger['findings'], failure={})


# ----- RCS Schedule efficiency (live 0e50131c): one status for an owned, unbound control ---------------------------

def test_an_owned_widget_is_never_reported_unrecognized():
    from types import SimpleNamespace

    from browser.capabilities import BrowserCapabilities

    layer = BrowserCapabilities.__new__(BrowserCapabilities)
    layer.channel = SimpleNamespace(stage='schedule', capability_field_status=lambda: {
        'send_later': 'VERIFIED', 'schedule': 'CONTROL_UNRECOGNIZED', 'ttl': 'CONTROL_UNRECOGNIZED'})
    layer.owned_widgets = {}
    assert layer.field_status()['schedule'] == 'CONTROL_UNRECOGNIZED'
    # The latest observation owned the date field (part widget): recognized, value not verified. Fields without
    # an owned widget, other stages and verified fields are unchanged.
    layer.owned_widgets = {'schedule': {'schedule'}}
    assert layer.field_status() == {'send_later': 'VERIFIED', 'schedule': 'VALUE_NOT_VERIFIED',
                                    'ttl': 'CONTROL_UNRECOGNIZED'}
    layer.owned_widgets = {'setup': {'schedule'}}
    assert layer.field_status()['schedule'] == 'CONTROL_UNRECOGNIZED'
