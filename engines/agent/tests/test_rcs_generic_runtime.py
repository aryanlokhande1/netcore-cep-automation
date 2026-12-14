"""RCS on the shared continuous Doer runtime: learning channel, capability adapter and Teacher evidence."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from browser.capabilities import BrowserCapabilities, Recoverable
from modules.rcs import learning as rcs_learning
from modules.rcs.capability_adapter import RCS_CAPABILITY_TOOLS
from modules.rcs.contract import PAYLOAD_FILE, STAGE_FIELDS, approved_values
from modules.rcs.observer import Observer
from modules.rcs.surface import SURFACE
from modules.rcs.tools import CampaignTools
from modules.sms import learning as sms_learning
from modules.sms.review import evidence_kinds, generic_campaign_evidence
from modules.whatsapp.contract import V2Stop
from test_rcs_ttl import local_browser  # noqa: F401  (opt-in actual local Chromium fixture)

PAYLOAD = json.loads(Path(PAYLOAD_FILE).read_bytes())


class Trace:
    run_id = 'a' * 32

    def __init__(self):
        self.events = []

    def agent_event(self, kind, **data):
        self.events.append({'agent_execution': {'kind': kind, 'id': f'{self.run_id}:{len(self.events) + 1}', **data}})


# ----- learning channel --------------------------------------------------------------------------

def test_rcs_strategy_lineage_is_isolated_from_sms():
    rcs, sms = rcs_learning.load_generic_strategy(), sms_learning.load_generic_strategy()
    assert rcs.metadata['version'] == 'rcs-generic-seed-v1' and sms.metadata['version'] == 'generic-seed-v2'
    assert rcs_learning.generic_root() != sms_learning.generic_root()
    assert all(row['status'] == 'untested' for row in rcs.metadata['procedures'])  # SMS-derived, unverified for RCS
    seed = json.loads(rcs_learning.SEED_PATH.read_bytes())
    assert seed['provenance']['imported_from']['channel'] == 'SMS'

    document, statuses = rcs_learning.strategy_document(rcs)
    trace = Trace()
    exercises = [{'procedure': 'setup-campaign-name-fill', 'stage': 'setup', 'field': 'campaign_name',
                  'action_refs': ['x:1'], 'readback_ref': 'x:2', 'outcome': 'VERIFIED'}]
    merged = rcs_learning.merge_statuses(document, statuses, exercises, document)
    update = rcs_learning.save_revision(trace, 'b' * 64, document, parent=rcs, statuses=merged, review_sha256=None,
                                        evidence_refs=['x:1', 'x:2'], retired=[], source='OBSERVER_STATUS_UPDATE')
    assert update and update['source'] == 'OBSERVER_STATUS_UPDATE'
    active = rcs_learning.load_generic_strategy()
    assert active.digest == update['content_sha256']
    assert {row['id']: row['status'] for row in active.metadata['procedures']}['setup-campaign-name-fill'] == 'verified'
    assert sms_learning.load_generic_strategy().digest == sms.digest  # SMS lineage untouched
    assert trace.events[-1]['agent_execution']['kind'] == 'rcs_working_strategy_validated'


def test_rcs_strategy_validation_uses_rcs_contract_and_tools():
    document, _ = rcs_learning.strategy_document(rcs_learning.load_seed())
    bad = json.loads(json.dumps(document))
    bad['procedures'][0]['steps'].append({'tool': 'advance_sms_stage', 'instruction': 'advance'})
    with pytest.raises(ValueError, match='RCS_STRATEGY_TOOL_NOT_REGISTERED_FOR_STAGE'):
        rcs_learning.validate_document(bad)
    unknown = json.loads(json.dumps(document))
    unknown['procedures'][0]['field'] = 'sender_id'  # an SMS field
    with pytest.raises(ValueError, match='RCS_STRATEGY_FIELD_NOT_IN_STAGE'):
        rcs_learning.validate_document(unknown)
    assert '# RCS working strategy' in rcs_learning.load_seed().content


def test_exercise_needs_rcs_observer_readback():
    strategy = rcs_learning.load_seed()
    events = [
        {'id': 'r:1', 'kind': 'browser_capability', 'role': 'doer', 'stage': 'setup', 'field': 'bot_name',
         'approach_label': 'setup-bot-owned-picker', 'dispatch_status': 'DISPATCHED'},
        {'id': 'r:2', 'kind': 'rcs_stage_readback', 'role': 'observer', 'stage': 'setup', 'fields': {'bot_name': True}},
    ]
    assert rcs_learning.exercises(strategy, events)[0]['outcome'] == 'VERIFIED'
    events[1]['kind'] = 'sms_stage_readback'  # another channel's readback never verifies an RCS procedure
    assert rcs_learning.exercises(strategy, events)[0]['outcome'] == 'NOT_VERIFIED'


def test_teacher_evidence_kinds_are_per_channel():
    causal, _context, start, readback, _result, operation = evidence_kinds(rcs_learning.CHANNEL)
    assert readback == 'rcs_stage_readback' and start == 'rcs_campaign_doer_invoked' and readback in causal
    assert evidence_kinds()[3] == 'sms_stage_readback'
    events = [{'id': 'r:0', 'kind': 'rcs_campaign_doer_invoked'},
              {'id': 'r:1', 'kind': 'rcs_stage_readback', 'role': 'observer', 'stage': 'setup', 'fields': {}},
              {'id': 'r:2', 'kind': 'sms_stage_readback', 'role': 'observer', 'stage': 'setup', 'fields': {}}]
    rows, _ = generic_campaign_evidence(events, 10_000, channel=rcs_learning.CHANNEL)
    assert [row['id'] for row in rows] == ['r:1']


# ----- capability adapter -------------------------------------------------------------------------

DOCUMENT = ('target', 'session', 1, 1, 'https://fixture/campaign#setup')


def adapter(stage='setup', facts=None):
    tools = CampaignTools.__new__(CampaignTools)
    browser = SimpleNamespace(trace=Trace(), page=None)
    observer = SimpleNamespace(stage=stage, last={}, payload=PAYLOAD, selected=Observer.selected,
                               schedule_readiness=lambda facts, document: {'ready': True})

    async def sample(*, picker=None, allow_source=None):
        return facts, DOCUMENT

    async def protect(**_):
        return DOCUMENT
    observer.sample, observer.protect = sample, protect
    tools.__dict__.update(browser=browser, payload=PAYLOAD, values=approved_values(PAYLOAD), observer=observer,
                          stop=None, pending=False, events=[], operation_source='model', current_tool=None,
                          claim=lambda: None, control_revision=0, transition_source=None)
    tools.capabilities = BrowserCapabilities(browser, tools)
    return tools


def facts(**fields):
    return {'visible_stage': True, 'fields': fields, 'ga_expand': None}


@pytest.mark.asyncio
async def test_rcs_field_targets_map_surface_bindings():
    surface = facts(campaign_name={'control': 'input#name', 'target': 'input#name', 'selected': True},
                    bot_name={'control': '#bot', 'target': '#bot', 'selected': False,
                              'picker': {'popup': '#pop', 'search': '#search', 'option': '#exact', 'searched': True}},
                    google_analytics_tracking={'control': '#ga', 'target': '#ga-label', 'selected': True})
    tools = adapter(facts=surface)
    bot = await tools.capability_field_targets('bot_name', DOCUMENT)
    assert bot['targets'] == {'#bot': {'part': 'widget', 'values': None, 'purpose': 'picker opener'},
                              '#search': {'part': 'search', 'values': None, 'purpose': 'owned search inside the open popup'},
                              '#exact': {'part': 'commit', 'values': None, 'purpose': 'exact approved option: click once'}}
    assert bot['pending'] == []
    ga = await tools.capability_field_targets('google_analytics_tracking', DOCUMENT)
    assert ga == {'targets': {}, 'pending': ['ALREADY_IN_APPROVED_STATE_OBSERVE_TO_VERIFY']}
    closed = adapter(facts=facts(bot_name={'control': '#bot', 'target': '#bot', 'picker': {}}))
    assert (await closed.capability_field_targets('bot_name', DOCUMENT))['pending'] == ['OPTION_AWAITS_OWNED_OPEN_POPUP']


@pytest.mark.asyncio
async def test_rcs_targets_reject_read_only_ttl_prerequisites_and_document_change():
    schedule = adapter('schedule', facts(send_later={'control': '#later', 'selected': False}))
    with pytest.raises(Recoverable, match='RCS_BROWSER_FIELD_NOT_WRITABLE_IN_STAGE'):
        await schedule.capability_field_targets('ttl', DOCUMENT)
    audience = adapter('audience', facts(audience_type={'control': '#lists', 'selected': True},
                                         exclude_enabled={'control': '#ex', 'selected': False},
                                         exclude={'control': '#exclude'}))
    with pytest.raises(Recoverable, match='RCS_BROWSER_FIELD_PREREQUISITE_UNVERIFIED'):
        await audience.capability_field_targets('exclude', DOCUMENT)
    with pytest.raises(Recoverable, match='RCS_BROWSER_FIELD_NOT_WRITABLE_IN_STAGE'):
        await audience.capability_field_targets('bot_name', DOCUMENT)  # another stage's field
    moved = adapter(facts=facts())
    with pytest.raises(V2Stop, match='RCS_STAGE_DOCUMENT_CHANGED'):
        await moved.capability_field_targets('campaign_name', ('other', 'session', 1, 1, 'https://fixture/x'))


def test_rcs_catalog_advertises_only_supported_generic_tools():
    tools = adapter()
    names = {tool.name for tool in tools.capability_tools()}
    assert names == RCS_CAPABILITY_TOOLS and not {'browser_screenshot', 'browser_pointer'} & names
    click = next(tool for tool in tools.capability_tools() if tool.name == 'browser_click')
    fields = click.args_schema.model_json_schema()['properties']['field']
    assert 'ttl' not in json.dumps(fields) and 'campaign_name' in json.dumps(fields)
    assert 'advance_sms_stage' not in click.description and 'advance_rcs' in click.description


@pytest.mark.asyncio
async def test_capability_stop_while_dispatch_pending_is_an_uncertain_write():
    tools = adapter()

    async def failing(**_):
        raise V2Stop('RCS_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
    tools.stage_value = 'setup'
    guarded = tools._guarded_capability('browser_click', failing)
    tools.pending = True
    result = await guarded(ref='e1', field='bot_name')
    assert result['code'] == 'RCS_DISPATCH_OUTCOME_UNVERIFIED' and result['owner'] == 'uncertain_write'
    assert result['retry_safe'] is False and tools.stop is result
    assert await guarded(ref='e1', field='bot_name') is result  # nothing further runs after a stop

    entry = adapter('entry')
    entry.observer.stage = 'entry'
    blocked = await entry._guarded_capability('browser_click', failing)(ref='e1', field='bot_name')
    assert blocked['code'] == 'RCS_TOOL_OUTSIDE_STAGE' and entry.stop is None


@pytest.mark.asyncio
async def test_safe_recognition_miss_in_a_generic_tool_returns_to_the_doer():
    tools = adapter()
    tools.stage_value = 'setup'

    async def missed(**_):
        raise V2Stop('RCS_TARGET_STALE', owner='recognition', unsafe=False)
    result = await tools._guarded_capability('browser_click', missed)(ref='e1', field='bot_name')
    assert result['ok'] is False and result['terminal'] is False and result['retry_safe'] is True
    assert result['code'] == 'RCS_TARGET_STALE' and tools.stop is None

    async def browser_stop(**_):
        raise V2Stop('RCS_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=False)
    stopped = await tools._guarded_capability('browser_click', browser_stop)(ref='e1', field='bot_name')
    assert stopped['terminal'] is True and tools.stop is stopped

    pending = adapter()
    pending.stage_value, pending.pending = 'setup', True
    uncertain = await pending._guarded_capability('browser_click', missed)(ref='e1', field='bot_name')
    assert uncertain['owner'] == 'uncertain_write' and uncertain['terminal'] is True and pending.stop is uncertain


@pytest.mark.asyncio
async def test_rcs_write_authorization_requires_claim_stage_and_no_stop():
    tools = adapter()
    await tools.capability_authorize_write()
    tools.stop = {'code': 'X'}
    with pytest.raises(V2Stop, match='RCS_SHARED_WRITE_NOT_AUTHORIZED'):
        await tools.capability_authorize_write()
    preview = adapter('preview')
    with pytest.raises(V2Stop, match='RCS_SHARED_WRITE_NOT_AUTHORIZED'):
        await preview.capability_authorize_write()


# ----- actual local Chromium ----------------------------------------------------------------------

SETUP = ('<main><h2>Setup</h2><form>'
         '<label for="cn">Campaign name</label><input id="cn" type="text">'
         '<label for="bot">Bot name</label><select id="bot"><option value="">Select bot</option>'
         '<option value="b1">BFDL_PS_1_071</option><option value="b2">Other bot</option></select>'
         '<button type="button" id="next">Next Step</button>'
         '<button type="button" id="publish" onclick="window.publishClicks++">Publish</button>'
         '</form></main>')


@pytest.mark.asyncio
async def test_rcs_generic_capabilities_on_actual_rcs_surface_in_chromium(local_browser):
    browser = local_browser
    browser.trace.enable_agent_trace()
    await browser.page.evaluate('(html=>{window.publishClicks=0;document.body.innerHTML=html})(' + json.dumps(SETUP) + ')')
    from browser.observed_control import protected_document
    from browser.protected_tabs import bind_confirmed_primary_tab

    browser.setup_binding, browser.setup_page = bind_confirmed_primary_tab(browser), browser.page
    claims = []
    tools = CampaignTools.__new__(CampaignTools)
    observer = SimpleNamespace(stage='setup', last={}, payload=PAYLOAD, selected=Observer.selected)

    async def protect(**_):  # the actual protected document identity of the owned fixture tab
        return protected_document(browser)

    async def sample(*, picker=None, allow_source=None):
        settings = {'stage': observer.stage, 'fields': STAGE_FIELDS[observer.stage],
                    'values': approved_values(PAYLOAD), 'picker': picker}
        return await browser.page.evaluate(SURFACE.replace('SETTINGS', json.dumps(settings))), await protect()
    observer.protect, observer.sample = protect, sample
    observer.readback = lambda facts: Observer.readback(observer, facts)

    class Client:
        async def read(self, name, arguments):
            return observer.readback((await sample())[0])

    async def no_guard(document):
        return None
    tools.__dict__.update(browser=browser, payload=PAYLOAD, values=approved_values(PAYLOAD), observer=observer,
                          stop=None, pending=False, events=[], operation_source='model', current_tool=None,
                          claim=lambda: claims.append(1), control_revision=0, transition_source=None,
                          observer_client=Client(), guard_writes=no_guard)
    tools.capabilities = BrowserCapabilities(browser, tools)
    caps = tools.capabilities

    seen = await caps.observe()
    owned = {row['field']: row['ref'] for row in seen.get('owned_targets', [])}
    assert 'campaign_name' in owned, seen.get('owned_targets')
    refused = await caps.type_text(owned['campaign_name'], 'another name', field='campaign_name')
    assert refused['code'] == 'TEXT_NOT_APPROVED_PAYLOAD_VALUE' and claims == []
    publish = next(row['ref'] for row in seen['elements'] if row.get('name') == 'Publish')
    assert (await caps.click(publish, field='bot_name'))['code'] == 'RCS_CONTROL_OUTSIDE_AUTHORIZED_SCOPE'
    typed = await caps.type_text(owned['campaign_name'], PAYLOAD['campaign_name'], field='campaign_name',
                                 approach='setup-campaign-name-fill')
    assert typed['ok'] and typed['field_verified'] is True and claims == [1] and tools.pending is False
    chosen = await caps.select(owned['bot_name'], PAYLOAD['bot_name'], field='bot_name')
    assert chosen['ok'] and chosen['field_verified'] is True, chosen
    assert await browser.page.evaluate('window.publishClicks') == 0
    kinds = [row['agent_execution']['kind'] for row in browser.trace.events if 'agent_execution' in row]
    assert 'rcs_stage_readback' in kinds and 'browser_capability' in kinds
