"""Live 9453a84f: the committed RCS schedule and the default TTL are read back from their labeled displays."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from browser.calendar_targets import schedule_display
from modules.rcs import contract
from modules.rcs.calendar import Calendar
from modules.rcs.observer import Observer
from modules.rcs.surface import SURFACE
from test_rcs_ttl import local_browser  # noqa: F401  (opt-in actual local Chromium fixture)

SCHEDULED = datetime(2026, 12, 4, 16, 0, tzinfo=ZoneInfo('Asia/Kolkata'))
SECTION = {'status': 'CONTROL_MISSING', 'mode': 'Specific date and time',
           'diagnostics': {'configuration_count': 1, 'selected_mode_count': 1, 'control_count': 0}}


def fresh():
    obj = Observer.__new__(Observer)
    obj.original_ttl, obj.original_ttl_mode = None, None
    return obj


def test_default_ttl_is_verified_unchanged_from_the_labeled_summary_row():
    obj = fresh()
    facts = {'ttl_state': SECTION, 'summary_rows': {'ttl': 'Jan 01, 2027 04:45 PM'}}
    first = obj.ttl_check(facts, SCHEDULED, remember=True)
    assert first['status'] == 'VERIFIED' and first['basis'] == 'SUMMARY_TTL_ROW'
    assert obj.ttl_check(facts, SCHEDULED)['status'] == 'VERIFIED'  # after Apply: same value
    changed = {**facts, 'summary_rows': {'ttl': 'Jan 02, 2027 04:45 PM'}}
    assert obj.ttl_check(changed, SCHEDULED)['status'] == 'DEFAULT_CHANGED'


@pytest.mark.parametrize('state, rows', [
    ({**SECTION, 'diagnostics': {**SECTION['diagnostics'], 'configuration_count': 2}}, {'ttl': 'Jan 01, 2027 04:45 PM'}),
    ({**SECTION, 'mode': 'Duration'}, {'ttl': 'Jan 01, 2027 04:45 PM'}),
    ({**SECTION, 'status': 'SECTION_AMBIGUOUS'}, {'ttl': 'Jan 01, 2027 04:45 PM'}),
    (SECTION, {'ttl': None}),
])
def test_summary_ttl_needs_one_default_configuration_and_a_labeled_value(state, rows):
    assert fresh().ttl_check({'ttl_state': state, 'summary_rows': rows}, SCHEDULED, remember=True)['status'] != 'VERIFIED'


def test_summary_ttl_before_the_schedule_is_invalid():
    result = fresh().ttl_check({'ttl_state': SECTION, 'summary_rows': {'ttl': 'Dec 01, 2026 04:45 PM'}}, SCHEDULED)
    assert result['status'] == 'EXPIRY_INVALID'


def calendar():
    obj = Calendar.__new__(Calendar)
    obj.expected, obj.zone = SCHEDULED.replace(tzinfo=None), 'Asia/Kolkata'
    return obj


def view(**changes):
    return {'popup_count': 0, 'date_value': 'Dec 04, 2026 04:00 PM', 'send_later': True,
            'timezone': ['Asia/Calcutta'], 'summary': ['Scheduled date and time Dec 04, 2026 04:00 PM'], **changes}


def test_committed_schedule_predicates_use_the_shared_display_rules():
    rows = {'schedule': 'Dec 04, 2026 04:00 PM', 'timezone': 'Asia/Kolkata'}
    assert all(calendar().predicates(view(), rows).values())
    assert all(calendar().predicates(view(date_value='04 Dec 2026, 16:00 IST'), rows).values())
    checks = calendar().predicates(view(date_value='Dec 05, 2026 04:00 PM'), rows)
    assert checks['field_matches'] is False and checks['field_display_recognized'] is True
    assert calendar().predicates(view(popup_count=1), rows)['picker_closed'] is False
    assert calendar().predicates(view(), {'schedule': 'Dec 04, 2026 05:00 PM'})['summary_matches'] is False
    assert calendar().predicates(view(timezone=['Asia/Kolkata', 'UTC']), rows)['timezone_consistent'] is False
    assert calendar().predicates(view(timezone=['UTC']), rows)['timezone_consistent'] is False
    assert calendar().predicates(view(timezone=[]), rows)['timezone_consistent'] is True  # live: none displayed
    assert schedule_display('Dec 04, 2026 04:00 PM') == SCHEDULED.replace(tzinfo=None)


SCHEDULE_PAGE = (
    '<main><section><h3>When to send</h3><label><input type="radio" checked>Send later</label>'
    '<label for="d">Select date and time</label><input id="d" value="Dec 04, 2026 04:00 PM"></section>'
    '<section><h3>Time to live</h3><label><input type="radio" checked>Specific date and time</label></section>'
    '<div role="region" aria-label="Summary"><h3>Summary</h3>'
    '<div><span>Scheduled date and time</span><span>Dec 04, 2026 04:00 PM</span></div>'
    '<div><span>Timezone</span><span>Asia/Kolkata</span></div>'
    '<div><span>Time to live</span><span>Jan 01, 2027 04:45 PM</span></div></div></main>')


@pytest.mark.asyncio
async def test_live_shaped_schedule_summary_rows_and_ttl_in_chromium(local_browser):
    browser = local_browser
    await browser.page.evaluate('(html=>{document.body.innerHTML=html})(' + json.dumps(SCHEDULE_PAGE) + ')')
    payload = json.loads(contract.PAYLOAD_FILE.read_bytes())
    settings = {'stage': 'schedule', 'fields': contract.STAGE_FIELDS['schedule'],
                'values': contract.approved_values(payload), 'picker': None}
    facts = await browser.page.evaluate(SURFACE.replace('SETTINGS', json.dumps(settings)))
    assert facts['ttl_state']['status'] == 'CONTROL_MISSING'  # the live shape: no bound expiry control
    assert {key: facts['summary_rows'][key] for key in ('schedule', 'timezone', 'ttl')} == {'schedule': 'Dec 04, 2026 04:00 PM', 'timezone': 'Asia/Kolkata',
                                     'ttl': 'Jan 01, 2027 04:45 PM'}
    result = fresh().ttl_check(facts, SCHEDULED, remember=True)
    assert result['status'] == 'VERIFIED' and result['expiry'] == '2027-01-01T16:45:00'


@pytest.mark.parametrize('codes, contained', [
    (['RCS_WRITE_READBACK_CONTROL_UNRECOGNIZED'], True),  # live 9453a84f: committed value not read back
    (['RCS_FIELD_READBACK_UNVERIFIED'], True),
    (['RCS_STAGE_DOCUMENT_CHANGED'], False),
    (['RCS_CAMPAIGN_TENANT_OR_ORIGIN_CHANGED'], False),
    (['RCS_TRANSITION_DOCUMENT_OR_GUARD_CHANGED'], False),
    (['RCS_WRITE_READBACK_MISMATCH', 'MCP_TRANSPORT_FAILED'], False),
    ([], False),  # no recorded cause: not provably contained
])
def test_rcs_uncertain_history_needs_a_contained_cause(codes, contained):
    from modules.rcs.workflow import contained_uncertainty

    events = [{'action': 'failed_predicate', 'code': code} for code in codes]
    assert contained_uncertainty({'events': events}) is contained
