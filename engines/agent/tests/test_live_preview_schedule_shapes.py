"""Live-captured page structures (SMS 37642105 Preview; RCS e7f2a87b/9453a84f Schedule Summary).

Local Chromium fixtures are engineering checks of the production surface scripts, not live Netcore evidence.
"""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from modules.rcs import contract
from modules.rcs.calendar import Calendar
from modules.rcs.observer import Observer
from modules.rcs.surface import SURFACE
from modules.sms.workflow import verified_stage
from test_rcs_ttl import local_browser  # noqa: F401  (opt-in actual local Chromium fixture)

SCHEDULED = datetime(2026, 12, 4, 16, 0, tzinfo=ZoneInfo('Asia/Kolkata'))

# ----- RCS Schedule: the Summary region holding "When to send:" (labels other than the schedule are unknown) -----

SEND = ('<section><h3>When to send</h3><label><input type="radio">Send now</label>'
        '<label><input type="radio" checked>Send later</label>'
        '<label for="d">Select date and time</label><input id="d" value="Dec 04, 2026 04:00 PM"></section>')
TTL = '<section><h3>Time to live</h3><label><input type="radio" checked>Specific date and time</label></section>'
ROWS = ('<div><span>When to send:</span><span>Send later</span></div>'
        '<div><span>Scheduled on:</span><span>{schedule}</span></div>'
        '<div><span>Time to live</span><span>Jan 01, 2027 05:18 PM</span></div>')
FLAT = ('<span>When to send:</span><span>Send later</span><span>Scheduled on:</span><span>{schedule}</span>'
        '<span>Time to live</span><span>Jan 01, 2027 05:18 PM</span>')
COLUMNS = ('<div><span>When to send:</span><span>Scheduled on:</span><span>Time to live</span></div>'
           '<div><span>Send later</span><span>{schedule}</span><span>Jan 01, 2027 05:18 PM</span></div>')
BEFORE_SEND_LATER = ('<div><span>When to send:</span><span>Send now</span></div>'
                     '<div><span>Time to live</span><span>Jan 01, 2027 05:18 PM</span></div>')


async def rcs_facts(browser, region, schedule='Dec 04, 2026 04:00 PM'):
    page = ('<main>' + SEND + TTL + '<div><h3>Summary</h3><button aria-expanded="true">Schedule</button>'
            '<div role="region">' + region.format(schedule=schedule) + '</div></div></main>')
    await browser.page.evaluate('(html=>{document.body.innerHTML=html})(' + json.dumps(page) + ')')
    settings = {'stage': 'schedule', 'fields': contract.STAGE_FIELDS['schedule'],
                'values': contract.approved_values(json.loads(contract.PAYLOAD_FILE.read_bytes())), 'picker': None}
    return await browser.page.evaluate(SURFACE.replace('SETTINGS', json.dumps(settings)))


def observer():
    obj = Observer.__new__(Observer)
    obj.original_ttl, obj.original_ttl_mode = None, None
    return obj


def calendar():
    obj = Calendar.__new__(Calendar)
    obj.expected, obj.zone = SCHEDULED.replace(tzinfo=None), 'Asia/Kolkata'
    return obj


def live_view(summary_text):
    # Calendar.view facts as live: committed field display, no timezone control, one "When to send:" region.
    return {'popup_count': 0, 'date_value': 'Dec 04, 2026 04:00 PM', 'send_later': True, 'timezone': [],
            'summary': [summary_text]}


@pytest.mark.asyncio
@pytest.mark.parametrize('region', [ROWS, FLAT])
async def test_rcs_summary_region_yields_schedule_and_unchanged_ttl(local_browser, region):
    obs = observer()
    before = await rcs_facts(local_browser, BEFORE_SEND_LATER)
    assert before['ttl_state']['status'] == 'CONTROL_MISSING'  # live: the TTL section binds no control
    assert before['summary_rows']['schedule'] is None and before['summary_rows']['ttl'] == 'Jan 01, 2027 05:18 PM'
    assert obs.ttl_check(before, SCHEDULED, remember=True)['status'] == 'VERIFIED'  # readiness baseline

    after = await rcs_facts(local_browser, region)
    rows = after['summary_rows']
    assert (rows['schedule'], rows['ttl']) == ('Dec 04, 2026 04:00 PM', 'Jan 01, 2027 05:18 PM')
    assert rows['basis']['schedule'] == 'SUMMARY_REGION' and rows['basis']['ttl'] in {'LABELED', 'SUMMARY_REGION'}
    assert obs.ttl_check(after, SCHEDULED)['status'] == 'VERIFIED'
    # Live predicates: both Summary dates break the WhatsApp same-line rule; the region rows do not.
    checks = calendar().predicates(live_view('When to send: Send later Dec 04, 2026 04:00 PM Time to live '
                                             'Jan 01, 2027 05:18 PM'), rows)
    assert all(checks.values()), checks


@pytest.mark.asyncio
async def test_rcs_summary_region_never_verifies_a_wrong_or_ambiguous_schedule(local_browser):
    obs = observer()
    obs.ttl_check(await rcs_facts(local_browser, BEFORE_SEND_LATER), SCHEDULED, remember=True)
    wrong = await rcs_facts(local_browser, ROWS, schedule='Dec 02, 2026 05:35 PM')  # live default before Apply
    assert calendar().predicates(live_view(''), wrong['summary_rows'])['summary_matches'] is False
    # Label column / value column: ownership is ambiguous. A mis-assignment can never verify both rows.
    columns = await rcs_facts(local_browser, COLUMNS)
    ttl = obs.ttl_check(columns, SCHEDULED)
    schedule = calendar().predicates(live_view(''), columns['summary_rows'])['summary_matches']
    assert not (ttl['status'] == 'VERIFIED' and schedule)


def test_rcs_timezone_is_deferred_only_when_none_is_displayed():
    rows = {'schedule': 'Dec 04, 2026 04:00 PM'}
    assert calendar().predicates(live_view(''), rows)['timezone_consistent'] is True
    assert calendar().predicates({**live_view(''), 'timezone': ['UTC']}, rows)['timezone_consistent'] is False


def test_rcs_read_but_unmatched_schedule_is_value_not_verified():
    from modules.rcs.capability_adapter import RCSCapabilityAdapter

    adapter = RCSCapabilityAdapter.__new__(RCSCapabilityAdapter)
    adapter.observer = type('O', (), {'stage': 'schedule', 'last': {
        'stage': 'schedule', 'visible': True, 'bound_controls': ['send_later'],
        'fields': {'send_later': True, 'schedule': False, 'ttl': False},
        'schedule_check': 'RCS_SCHEDULE_READBACK_UNVERIFIED'}})()
    type(adapter).stage = property(lambda self: self.observer.stage)
    status = adapter.capability_field_status()
    assert status == {'send_later': 'VERIFIED', 'schedule': 'VALUE_NOT_VERIFIED', 'ttl': 'CONTROL_UNRECOGNIZED'}


# ----- SMS Preview: the captured structure (no main landmark, form or dt/dd; "Label:" text then value) -----

def sms_preview(payload, *, name=None, sender=None, publish=True, tags_row=True):
    row = lambda label, value: f'<div class="row"><span>{label}</span><span>{value}</span></div>'
    header = ('<div class="bar"><button>Back</button>' + ('<button>SAVE &amp; PUBLISH</button>' if publish else '')
              + '</div>')
    details = ('<div class="card"><h4>Campaign details</h4>'
               + row('Campaign name:', name or payload.campaign_name)
               + ('<div class="row"><span>Tags:</span><div role="listbox"><button role="option">'
                  f'<span>{payload.tag}</span></button></div></div>' if tags_row else '')
               + '<button aria-expanded="true" disabled>EDIT</button></div>')
    content = ('<div class="card"><h4>Content</h4>' + row('Sender ID:', sender or payload.sender_id)
               + row('Custom domain:', payload.custom_domain)
               + f'<p><span>Template ID::</span> <span>{payload.template_id}</span></p>'
               f'<p>{payload.template}</p></div>')
    schedule = '<div class="card"><h4>Schedule</h4><p>Send later</p></div>'
    return '<div class="page">' + header + details + '<div class="card"><h4>Audience</h4></div>' + content + schedule + '</div>'


@pytest.mark.asyncio
async def test_sms_live_shaped_preview_is_recognized_and_values_verified(local_browser, monkeypatch):
    from hashlib import sha256
    from typing import get_args

    from browser.protected_tabs import bind_confirmed_primary_tab
    from modules.sms import executor as sms
    from modules.sms.contract import SMSPreviewPayload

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

    async def read(markup):
        await browser.page.evaluate('(([html,path])=>{history.replaceState(null,"",path);document.body.innerHTML=html})('
                                    + json.dumps([markup, path]) + ')')
        return await task.readback()

    good = await read(sms_preview(payload))
    assert good['stage_visible'] and good['shape']['scope_source'] == 'PREVIEW_DETAILS', good
    assert {key: state['matched'] for key, state in good['preview'].items()
            if key != 'campaign_id' and state['displayed']} == {
        'campaign_name': True, 'tag': True, 'sender_id': True, 'custom_domain': True, 'template_id': True}
    assert verified_stage({**good, 'prior_verified_fields': prior})

    # Identity needs the exact name, one Campaign details heading and the final action (never clicked).
    assert not verified_stage({**(await read(sms_preview(payload, name='other_campaign'))), 'prior_verified_fields': prior})
    assert (await read(sms_preview(payload, publish=False)))['stage_visible'] is False
    # A displayed but different value fails closed.
    assert not verified_stage({**(await read(sms_preview(payload, sender='OTHER1'))), 'prior_verified_fields': prior})
    # A label whose value is not in its own row is displayed and unreadable: not a mismatch and not confirmed at
    # Preview. The field rests on its independent stage readback, and without one Preview fails closed.
    unreadable = sms_preview(payload).replace('<span>Sender ID:</span><span>' + payload.sender_id + '</span>',
                                              '<span>Sender ID:</span><span>Custom domain:</span>')
    shared = await read(unreadable)
    assert shared['preview']['sender_id'] == {'displayed': True, 'readable': False, 'matched': False,
                                              'mismatched': False}
    assert verified_stage({**shared, 'prior_verified_fields': prior})
    assert not verified_stage({**shared, 'prior_verified_fields': {**prior, 'sender_id': False}})
    # The Observer records why each fixed label was (not) read; no page text other than contract labels leaves.
    reasons = {d['label']: d['reason'] for d in shared['shape']['pair_diagnostics']}
    assert reasons['sender id'] == 'NEXT_IS_LABEL' and reasons['campaign name'] == 'READ'
    assert all(d['reason'] == 'READ' for d in good['shape']['pair_diagnostics'] if d['label'] != 'tags')
    assert task.mutation_count == 0


@pytest.mark.asyncio
async def test_rcs_failed_schedule_predicates_are_sealed_once_and_reach_the_teacher():
    from modules.rcs.learning import CHANNEL
    from modules.sms.review import generic_campaign_evidence
    from modules.whatsapp.contract import V2Stop

    events = []
    obj = calendar()
    obj.executor = type('E', (), {'event': lambda self, action, **d: events.append(
        {'kind': 'rcs_browser_operation', 'action': action, **d}) or events[-1]})()

    async def view():
        return {**live_view(''), 'popup_count': 0}
    obj.view = view
    for _ in range(3):  # settling samples of one unchanged failure
        with pytest.raises(V2Stop, match='RCS_SCHEDULE_READBACK_UNVERIFIED'):
            await obj.verify(wait=False, summary_rows={'schedule': 'Dec 02, 2026 05:35 PM'})
    assert len(events) == 1 and events[0]['summary_matches'] is False and events[0]['timezone_consistent'] is True
    started = {'kind': 'rcs_campaign_doer_invoked', 'id': 's'}
    rows, _ = generic_campaign_evidence([started, {**events[0], 'id': 'p'}], 20000, channel=CHANNEL)
    assert any(row.get('action') == 'schedule_readback_predicates' for row in rows)


# ----- RCS Preview: live 36ddb6c2 (protected campaign/campaign/preview?channel&id; unnamed section headings, ------
# no "Campaign details" text). Row nesting below is an assumption; the capture retained accessibility order only.

def rcs_preview(values, *, name=None, final=True, save_and_preview=False):
    row = lambda label, value: f'<div><span>{label}</span><span>{value}</span></div>'
    bar = ('<div><button></button>' + ('<button>SAVE &amp; PUBLISH</button>' if final else '')
           + ('<button>Save and Preview</button>' if save_and_preview else '') + '</div>')
    card = lambda title, body: f'<div><h4><i></i></h4><button aria-expanded="true" disabled>EDIT</button><p>{title}</p>{body}</div>'
    return ('<div>' + bar
            + card('Content', row('Campaign name:', name or values['campaign_name']) + row('Bot name:', values['bot_name'])
                   + f'<div><span>Tags:</span><div role="listbox"><button role="option">{values["tags"]}</button></div></div>')
            + card('Audience', f'<div><span>Exclude list/segment:</span><span>{values["exclude"]}</span></div>')
            + card('Schedule', '<p>Send later</p><div><span>Time to live:</span></div>')
            + '</div>')


@pytest.mark.asyncio
async def test_rcs_headingless_live_preview_is_reached_and_field_verification_is_separate(local_browser):
    from modules.rcs.channel_profile import RCS

    values = contract.approved_values(json.loads(contract.PAYLOAD_FILE.read_bytes()))

    async def facts(markup):
        await local_browser.page.evaluate('(html=>{document.body.innerHTML=html})(' + json.dumps(markup) + ')')
        # The settings Observer.sample builds for the preview stage of this channel.
        settings = {'stage': 'preview', 'fields': RCS.stage_fields['preview'], 'values': values, 'picker': None,
                    'setup_anchor': list(RCS.setup_anchor), 'summary_labels': dict(RCS.summary_labels),
                    'preview_headings': list(RCS.preview_headings), 'ttl': RCS.ttl,
                    'preview_optional': list(RCS.preview_optional), 'preview_name_scope': RCS.preview_name_scope}
        return await local_browser.page.evaluate(SURFACE.replace('SETTINGS', json.dumps(settings)))

    obs = observer()
    obs.channel, obs.payload = RCS, {'schedule': {'timezone': 'Asia/Kolkata'}}
    good = await facts(rcs_preview(values))
    assert good['visible_stage'] is True
    verdict = obs.preview(good, SCHEDULED)
    # Preview reached; displayed values verify. The TTL label without a readable value is not confirmed here and
    # rests on its Schedule-stage readback (the shared Preview rule, live fa0a8f92); it is reported, not verified.
    assert verdict['visible'] and verdict['fields']['campaign_name'] and verdict['fields']['bot_name']
    assert verdict['fields']['exclude'] and {'include', 'google_analytics_tracking'} <= set(verdict['not_displayed_at_preview'])
    assert 'ttl' in verdict['not_displayed_at_preview'] and 'ttl' not in verdict['fields']
    assert verdict['unverified_fields'] == [] and verdict['preview_verified'] is True
    # Identity still needs the exact name, the final action and no Save and Preview.
    assert (await facts(rcs_preview(values, name='other_campaign')))['visible_stage'] is False
    assert (await facts(rcs_preview(values, final=False)))['visible_stage'] is False
    assert (await facts(rcs_preview(values, save_and_preview=True)))['visible_stage'] is False
