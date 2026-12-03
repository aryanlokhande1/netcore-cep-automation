"""Agent intelligence milestone 5: semantic evidence novelty for the read-only bound, and a distinct outcome when
every unresolved required field has no recognized control.

The Chromium test is opt-in (RUN_RCS_TTL_FIXTURE=1) and uses a local fixture page only.
"""

from types import SimpleNamespace

import pytest

from browser.capabilities import NO_EVIDENCE_LIMIT, BrowserCapabilities
from modules.whatsapp.contract import V2Stop
from test_browser_capabilities import chromium_executor
from test_rcs_ttl import local_browser  # noqa: F401  (opt-in actual local Chromium fixture)


class Trace:
    def __init__(self):
        self.events = []

    def agent_event(self, kind, **data):
        self.events.append({'kind': kind, **data})


def capabilities(verified, status):
    caps = BrowserCapabilities.__new__(BrowserCapabilities)
    caps.channel = SimpleNamespace(stage='schedule', capability_verified_fields=lambda: dict(verified),
                                   capability_field_status=lambda: dict(status))
    caps.browser, caps.history, caps.tried, caps.ledger = SimpleNamespace(trace=Trace()), [], {}, {}
    caps.no_evidence = {'epoch': None, 'count': 0}
    caps.code = lambda suffix: 'WHATSAPP_' + suffix
    return caps


def exhaust(caps):
    with pytest.raises(V2Stop) as stop:
        for _ in range(NO_EVIDENCE_LIMIT):
            caps.note_call('browser_observe', 'd1', outcome='unchanged')
    return stop.value, caps.browser.trace.events[-1]


def test_only_unrecognized_required_controls_end_with_a_distinct_retry_safe_outcome():
    stop, event = exhaust(capabilities({'send_later': True, 'contact_limit': False},
                                       {'send_later': 'VERIFIED', 'contact_limit': 'CONTROL_UNRECOGNIZED'}))
    assert stop.code == 'WHATSAPP_STUCK_REQUIRED_CONTROL_UNRECOGNIZED'
    assert stop.owner == 'recognition' and not stop.unsafe
    assert event['reason'] == 'REQUIRED_CONTROL_UNRECOGNIZED' and event['dispatch_status'] == 'NOT_DISPATCHED'
    assert event['unresolved_fields'] == ['contact_limit'] and event['field_status']['contact_limit'] == 'CONTROL_UNRECOGNIZED'


def test_a_recognized_unresolved_control_keeps_the_repeated_read_outcome():
    stop, event = exhaust(capabilities({'contact_limit': False, 'frequency_cap': False},
                                       {'contact_limit': 'CONTROL_UNRECOGNIZED', 'frequency_cap': 'VALUE_NOT_VERIFIED'}))
    assert stop.code == 'WHATSAPP_STUCK_REPEATED_READ_ONLY_WITHOUT_EVIDENCE'
    assert event['reason'] == 'REPEATED_READ_ONLY_WITHOUT_EVIDENCE'


def test_refusals_settling_and_reads_are_not_approaches():
    caps = capabilities({'tag': False}, {'tag': 'VALUE_NOT_VERIFIED'})
    caps.channel.stage = 'setup'
    caps.note_call('browser_click', 'd1', field='tag', outcome='refused:TARGET_NOT_OWNED_BY_PAYLOAD_FIELD')
    caps.note_call('browser_wait', 'd1', outcome='not_met')
    caps.note_call('browser_observe', 'd1', outcome='observed')
    assert caps.ledger == {} and 'approaches' not in caps.progress_summary()
    # Bounded waiting is preserved: an unmet wait is neither progress nor an identical read.
    assert caps.no_evidence['count'] == 0


@pytest.mark.asyncio
async def test_the_same_evidence_through_another_query_counts_as_unchanged(local_browser):
    browser = local_browser
    sms, _claims = await chromium_executor(browser)
    tools = sms.capabilities
    first = await tools.observe(mode='accessibility', query='Campaign name')
    assert first['ok'] and first['elements'] and not first.get('unchanged')
    again = await tools.observe(mode='accessibility', query='campaign name')  # another key, the same content
    assert again['unchanged'] is True and again['same_evidence_as_observation'] == tools.observation_count
    assert 'elements' not in again  # the earlier refs stay current; the inventory is not re-sent
    assert tools.history[-1]['outcome'] == 'unchanged' and tools.no_evidence['count'] == 1
    other = await tools.observe(mode='dom')  # genuinely different evidence is free
    assert other.get('elements') and not other.get('unchanged')
