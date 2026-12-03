"""WhatsApp campaign on the shared regular-campaign runtime: channel profile, tool contract, learning,
routes, grant, Preview semantics and (opt-in) actual local Chromium surface recognition."""

import json
import re
from types import SimpleNamespace

import pytest

from app.config import ConfigurationError
from modules.rcs.channel_profile import RCS
from modules.rcs.observer import Observer
from modules.rcs.surface import SURFACE
from modules.rcs.tools import CampaignTools, ObserveDomArgs, predispatch_transition_failure
from modules.rcs.workflow import iteration_retry_blockers
from modules.whatsapp import campaign_contract as contract
from modules.whatsapp import campaign_learning as learning
from modules.whatsapp.campaign_channel import WHATSAPP
from test_rcs_ttl import local_browser  # noqa: F401  (opt-in actual local Chromium fixture)

PAYLOAD = {
    'campaign_name': 'wa_fixture', 'waba': 'Fixture WABA - 100', 'business_number': 'Fixture (+91 1)',
    'tags': ['test'], 'google_analytics_tracking': False,
    'audience': {'type': 'Lists/Segments', 'include': ['agent_test'], 'exclude_enabled': True,
                 'exclude': ['NC WhatsApp Unreachable']},
    'content': {'template_name': 'tmpl_fixture'},
    'schedule': {'type': 'send_later', 'date': '2099-12-04', 'time': '16:00', 'timezone': 'Asia/Kolkata'},
    'delivery_controls': {'frequency_cap_enabled': True, 'contact_limit_enabled': False},
}
BASE = 'https://tprappin2r.netcoresmartech.com/bajajfinservmarket/admin/index.php/campaign'


class Trace:
    run_id = 'a' * 32

    def __init__(self):
        self.events = []

    def agent_event(self, kind, **data):
        self.events.append({'kind': kind, **data})


def tools_for(channel, stage='setup', payload=PAYLOAD):
    tools = CampaignTools.__new__(CampaignTools)
    observer = SimpleNamespace(stage=stage, last={}, payload=payload)
    tools.__dict__.update(channel=channel, browser=SimpleNamespace(trace=Trace(), page=None), payload=payload,
                          values=channel.approved_values(payload), observer=observer, stop=None, pending=False,
                          events=[], operation_source='model', current_tool=None, capabilities=None,
                          control_revision=0, transition_source=None, picker_observations={},
                          last_tool_failure=None, transition_obstruction=None)
    return tools


def test_rcs_profile_is_identity_and_whatsapp_names_are_its_own():
    assert RCS.c('PREVIEW_VERIFIED') == 'RCS_PREVIEW_VERIFIED' and RCS.public({'tool': 'advance_rcs'}) == {
        'tool': 'advance_rcs'}
    assert WHATSAPP.c('PREVIEW_VERIFIED') == 'WHATSAPP_PREVIEW_VERIFIED'
    assert WHATSAPP.public({'next': {'tool': 'advance_rcs'}, 'x': ['observe_rcs', 'other']}) == {
        'next': {'tool': 'advance_whatsapp'}, 'x': ['observe_whatsapp', 'other']}
    assert WHATSAPP.kind('stage_readback') == learning.CHANNEL.readback_kind
    assert WHATSAPP.evidence_file == learning.CHANNEL.sealed_evidence
    assert WHATSAPP.result_file == learning.CHANNEL.result_file
    assert predispatch_transition_failure('WHATSAPP_NEXT_STEP_OBSTRUCTED', WHATSAPP)
    assert not predispatch_transition_failure('RCS_NEXT_STEP_OBSTRUCTED', WHATSAPP)


def test_whatsapp_registers_only_supported_tools_and_events_use_public_names():
    tools = tools_for(WHATSAPP)
    names = [tool.name for tool in tools.registered_tools()]
    assert names == ['open_whatsapp_campaign', 'observe_whatsapp', 'advance_whatsapp']  # no RCS shortcuts
    observe = tools.registered_tools()[1]
    assert observe.args_schema is ObserveDomArgs
    with pytest.raises(ValueError):
        ObserveDomArgs(approach='visual')
    with pytest.raises(ValueError):
        ObserveDomArgs(approach='dom', focus='ttl')
    # The learning catalog equals the registered channel tools (a stored version must load).
    assert learning.CHANNEL.channel_tools == frozenset(names)
    row = tools.event('advance_rcs', ok=False, code=WHATSAPP.c('NEXT_STEP_OBSTRUCTED'))
    assert row['action'] == 'advance_whatsapp'
    assert tools.browser.trace.events[-1]['kind'] == 'whatsapp_browser_operation'
    assert tools.browser.trace.events[-1]['action'] == 'advance_whatsapp'
    from modules.rcs.contract import PAYLOAD_FILE

    rcs = tools_for(RCS, payload=json.loads(PAYLOAD_FILE.read_bytes()))
    assert [tool.name for tool in rcs.registered_tools()] == ['open_rcs_campaign', 'observe_rcs', 'set_rcs_field',
                                                             'rcs_picker', 'advance_rcs', 'rcs_pointer']


def test_whatsapp_execution_state_has_no_ttl_and_recommends_public_tools():
    tools = tools_for(WHATSAPP, 'schedule')
    tools.observer.last = {'stage': 'schedule', 'visible': True,
                           'fields': {'send_later': True, 'schedule': True, 'frequency_cap': True,
                                      'contact_limit': True}}
    state = WHATSAPP.public(tools.execution_state())
    assert state['ready_to_advance'] and state['next'] == {'tool': 'advance_whatsapp', 'arguments': {}}
    assert 'ttl' not in json.dumps(state)


def test_whatsapp_seed_lineage_is_isolated_and_untested():
    from modules.rcs import learning as rcs_learning

    strategy = learning.load_generic_strategy()
    assert strategy.metadata['version'] == 'whatsapp-generic-seed-v1'
    assert learning.generic_root() != rcs_learning.generic_root()
    procedures = {row['id']: row for row in strategy.metadata['procedures']}
    assert all(row['status'] == 'untested' for row in procedures.values())
    assert procedures['setup-business-number-owned-picker']['field'] == 'business_number'
    assert {'schedule-frequency-cap-state', 'schedule-contact-limit-state'} <= set(procedures)
    assert not re.search(r'_rcs|rcs_|TTL|time to live', strategy.content, re.I)
    document, _ = learning.strategy_document(strategy)
    bad = json.loads(json.dumps(document))
    bad['procedures'][0]['steps'].append({'tool': 'advance_rcs', 'instruction': 'advance'})
    with pytest.raises(ValueError, match='WHATSAPP_STRATEGY'):
        learning.validate_document(bad)


def test_whatsapp_routes_admit_only_owned_stages_and_preview_shapes():
    route = contract.ROUTE
    assert contract.campaign_route(route, 'setup') and contract.campaign_route(route + '#setup', 'setup')
    assert contract.campaign_route(route + '#audience', 'audience')
    assert not contract.campaign_route(route + '#audience', 'content')
    assert contract.campaign_route(BASE + '/whatsapp_campaign/preview?id=9', 'preview')
    assert contract.campaign_route(BASE + '/email_campaign/preview?channel=whatsapp&id=9', 'preview')
    assert not contract.campaign_route(BASE + '/email_campaign/preview?channel=whatsapp&id=9', 'schedule')
    assert not contract.campaign_route(BASE + '/email_campaign/preview?id=9', 'preview')
    assert not contract.campaign_route(route.replace('bajajfinservmarket', 'other'), 'setup')
    assert not contract.campaign_route(BASE + '/rcs_campaign/create/rcs/regular#setup', 'setup')


def test_whatsapp_payload_requires_the_exact_approved_bytes(tmp_path):
    path = tmp_path / 'payload.json'
    path.write_text(json.dumps(PAYLOAD))
    import hashlib

    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ConfigurationError, match='differs from the approved'):
        contract.load_payload(path, digest)
    with pytest.raises(ConfigurationError, match='does not match'):
        contract.load_payload(path, '0' * 64)
    values = contract.approved_values(PAYLOAD)
    assert set(values) == set(contract.FIELDS) - {'schedule'}
    assert values['frequency_cap'] is True and values['contact_limit'] is False


def test_whatsapp_retry_policy_uses_whatsapp_outcomes():
    report = {'cleanup': 'CLOSED_AND_PROFILE_REMOVED', 'status': 'WHATSAPP_PREVIEW_VERIFIED'}
    assert iteration_retry_blockers(report, autonomous=True, independent=True, channel=WHATSAPP) == []
    report['status'] = 'RCS_PREVIEW_VERIFIED'
    assert iteration_retry_blockers(report, autonomous=True, independent=True, channel=WHATSAPP)


def preview_facts(rows, visible=True):
    return {'visible_stage': visible, 'preview': rows}


def test_preview_reached_is_separate_from_field_verification():
    observer = Observer.__new__(Observer)
    observer.__dict__.update(channel=WHATSAPP, payload=PAYLOAD, original_ttl=None)
    scheduled = contract.schedule_time(PAYLOAD)
    # Only the campaign name is required; undisplayed values keep their earlier stage readback.
    result = observer.preview(preview_facts({'campaign_name': True}), scheduled)
    assert result['preview_verified'] and 'waba' in result['not_displayed_at_preview']
    # A displayed value must match.
    result = observer.preview(preview_facts({'campaign_name': True, 'waba': False}), scheduled)
    assert not result['preview_verified'] and result['unverified_fields'] == ['waba']
    assert observer.preview(preview_facts({'campaign_name': True, 'schedule': 'Dec 04, 2099 04:00 PM'}),
                            scheduled)['fields']['schedule'] is True
    assert not observer.preview(preview_facts({}), scheduled)['preview_verified']  # identity needs the name
    # RCS keeps its full required display and TTL.
    rcs = Observer.__new__(Observer)
    rcs.__dict__.update(channel=RCS, payload=PAYLOAD, original_ttl=None)
    assert 'ttl' in rcs.preview(preview_facts({'campaign_name': True}), scheduled)['fields']


# ----- actual local Chromium (opt-in RUN_RCS_TTL_FIXTURE=1) ----------------------------------------

SETUP = ('<main><form>'
         '<label for="name">Campaign name</label><input id="name" type="text" value="wa_fixture">'
         '<mat-form-field><mat-label>WABA ID</mat-label>'
         '<mat-select role="combobox" aria-expanded="false"><span>Fixture WABA - 100</span></mat-select></mat-form-field>'
         '<mat-form-field><mat-label>Business number</mat-label>'
         '<mat-select role="combobox" aria-expanded="false"><span></span></mat-select></mat-form-field>'
         '</form><button>Finish Later</button><button>Next Step</button></main>')
PREVIEW = ('<div><div class="card"><h4>Campaign details</h4>'
           '<div class="row"><span>Campaign name:</span><span>wa_fixture</span></div>'
           '<div class="row"><span>Business number:</span><span>Fixture (+91 1)</span></div>'
           '<div class="row"><span>Template:</span><span>tmpl_fixture</span></div></div>'
           '<button>Back</button><button>SAVE &amp; PUBLISH</button></div>')


async def surface(browser, html, stage):
    await browser.page.evaluate('(html=>{document.body.innerHTML=html})(' + json.dumps(html) + ')')
    settings = {'stage': stage, 'fields': WHATSAPP.stage_fields[stage], 'values': WHATSAPP.approved_values(PAYLOAD),
                'picker': None, 'setup_anchor': list(WHATSAPP.setup_anchor),
                'summary_labels': dict(WHATSAPP.summary_labels), 'preview_headings': list(WHATSAPP.preview_headings),
                'ttl': False, 'preview_optional': list(WHATSAPP.preview_optional), 'preview_name_scope': True}
    return await browser.page.evaluate(SURFACE.replace('SETTINGS', json.dumps(settings)))


@pytest.mark.asyncio
async def test_whatsapp_surface_on_live_shaped_setup_and_shared_preview(local_browser):  # noqa: F811
    facts = await surface(local_browser, SETUP, 'setup')
    assert facts['visible_stage'] is True
    assert facts['fields']['campaign_name']['selected'] is True
    assert 'waba' in facts['fields'] and 'business_number' in facts['fields']
    assert facts['fields']['business_number']['selected'] is False
    assert facts['ttl_state'] is None
    facts = await surface(local_browser, PREVIEW, 'preview')
    assert facts['visible_stage'] is True
    assert facts['preview']['campaign_name'] is True and facts['preview']['business_number'] is True
    assert facts['preview']['template_name'] is True
    assert facts['preview']['waba'] is None  # not displayed: the Setup readback stands
    observer = Observer.__new__(Observer)
    observer.__dict__.update(channel=WHATSAPP, payload=PAYLOAD, original_ttl=None)
    assert observer.preview(facts, contract.schedule_time(PAYLOAD))['preview_verified'] is True


@pytest.mark.asyncio
async def test_commit_guard_binds_document_identity_not_a_settling_fragment(monkeypatch):
    """Live 8f90fac8: the WhatsApp create route gains #setup after load; the guard stays bound to that document."""
    from modules.rcs import tools as rcs_tools
    from modules.whatsapp.campaign_channel import WHATSAPP
    from modules.whatsapp.contract import V2Stop

    identity = ('target', 'session', 1, 2, 'frame', 'loader')
    bare, settled = (*identity, 'https://h/create/whatsapp/regular'), (*identity, 'https://h/create/whatsapp/regular#setup')
    installs = []

    async def install_guard(self):
        installs.append(True)

    monkeypatch.setattr(rcs_tools.V2BrowserTools, 'install_guard', install_guard)

    def tools_after(document):
        tool = CampaignTools.__new__(CampaignTools)
        tool.channel, tool.guarded_document = WHATSAPP, None

        async def evaluate(_script):
            return True

        async def protect():
            return document

        tool.browser = SimpleNamespace(page=SimpleNamespace(evaluate=evaluate))
        tool.protect = protect
        return tool

    tool = tools_after(settled)
    await tool.guard_writes(bare)  # same document, URL settled to its fragment: guard installed and bound
    assert tool.guarded_document == identity and installs
    await tool.guard_writes(settled)  # already guarded for this document: no reinstall
    assert len(installs) == 1
    swapped = tools_after(('target', 'session', 1, 3, 'frame2', 'loader2', 'https://h/create/whatsapp/regular#setup'))
    with pytest.raises(V2Stop) as stop:  # a different document after installation still fails closed
        await swapped.guard_writes(bare)
    assert stop.value.code == 'WHATSAPP_COMMIT_GUARD_UNAVAILABLE' and swapped.guarded_document is None


def test_whatsapp_tool_events_use_public_tool_names():
    from modules.whatsapp.campaign_channel import WHATSAPP

    assert WHATSAPP.tool('open_rcs_campaign') == 'open_whatsapp_campaign'
    assert RCS.tool('open_rcs_campaign') == 'open_rcs_campaign'
