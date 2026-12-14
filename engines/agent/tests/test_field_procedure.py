"""The composed field procedure (set_<channel>_field) on every channel, with several approved values per field.

Live 8eb941c2 and d3a1fc29 (WhatsApp): without a composed procedure the Doer drove every control one primitive per model
turn (about 20 model turns for Setup) and advanced from Audience with the list picker still open. The script's
choose / choose_tags / close_panels pick each exact value, verify it and close the panel; set_field now does the same
through the agent's own safety boundary (owned targets, claim, Observer readback). No Netcore, no model.
"""
import json
from types import SimpleNamespace

import pytest

from learning import procedural
from modules.rcs.job import job_channel
from modules.rcs.tools import CampaignTools
from modules.whatsapp import campaign_learning
from modules.whatsapp.contract import V2Stop
from test_campaign_job import RCS
from test_campaign_surface import read, tags
from test_rcs_ttl import local_browser  # noqa: F401  (opt-in actual local Chromium fixture)

WHATSAPP_PAYLOAD = {
    'channel': 'whatsapp', 'campaign_name': 'Procedure test', 'waba': 'W1', 'business_number': '+10000000000',
    'tags': ['One', 'Two'], 'audience': {'type': 'Lists/Segments', 'include': ['L1', 'L2', 'L3'],
                                         'exclude_enabled': True, 'exclude': ['X1']},
    'content': {'template_name': 'T1'},
    'schedule': {'type': 'later', 'date': '2099-12-31', 'time': '10:00', 'timezone': 'Asia/Kolkata'},
}


def channel(payload=WHATSAPP_PAYLOAD):
    return job_channel(payload, 'f' * 64)


class Page:
    """A field with several approved values, as the Observer reads it: what is selected, whether its panel is open."""

    def __init__(self, wanted, *, closes_after_choice=False):
        self.wanted, self.chosen, self.open, self.searched = list(wanted), [], False, None
        self.closes_after_choice = closes_after_choice
        self.calls = []

    def row(self):
        missing = [value for value in self.wanted if value not in self.chosen]
        return {'selected': not missing, 'control': '#field', 'native': False,
                'picker': {'missing': len(missing), 'next_index': self.wanted.index(missing[0]) if missing else -1,
                           'popup': '#panel' if self.open else None, 'expanded': self.open,
                           'search': '#search' if self.open else None,
                           'searched': bool(missing) and self.searched == missing[0],
                           'option': '#option' if self.open else None}}


def procedure(page, field):
    """CampaignTools around a scripted page: picker steps change it the way the real widget does."""
    tools = CampaignTools.__new__(CampaignTools)
    tools.channel, tools.values = channel(), channel().approved_values(WHATSAPP_PAYLOAD)
    tools.pending, tools.control_revision, tools.picker_open_dispatches, tools.events = False, 0, set(), []
    tools.event = lambda action, **details: tools.events.append((action, details))

    async def sample(picker=None):
        return {'fields': {field: page.row()}}, ('document',)

    async def read():
        return {'stage': 'audience', 'visible': True, 'bound_controls': [field],
                'fields': {field: page.row()['selected']}}

    async def picker(name, step):
        page.calls.append(step)
        if step == 'open':
            page.open = True
            return {'ok': True}
        if step == 'search':
            page.searched = tools.next_value(name, page.row()['picker'])
            return {'ok': True}
        if step == 'dismiss':
            page.open = False
            return {'ok': True, 'popup_open': False}
        missing = page.row()['picker']['missing']
        page.chosen.append(page.wanted[page.row()['picker']['next_index']])
        page.open = page.open and not page.closes_after_choice
        if missing > 1:
            return {'ok': True, 'value_added': True}
        return {'ok': True, 'independently_verified': True}

    async def selected(name):
        if not page.row()['selected']:
            raise V2Stop('WHATSAPP_FIELD_READBACK_UNVERIFIED', owner='recognition')
        return {'ok': True, 'field': name, 'independently_verified': True}

    tools.observer = SimpleNamespace(sample=sample, last={'stage': 'audience'}, stage='audience')
    tools.read, tools.picker, tools.selected = read, picker, selected
    return tools


@pytest.mark.parametrize('closes', [False, True])
async def test_every_approved_value_is_chosen_and_the_panel_closed(closes):
    page = Page(['L1', 'L2', 'L3'], closes_after_choice=closes)
    tools = procedure(page, 'include')
    result = await tools.set_field('include')
    assert result['independently_verified'] is True and page.chosen == ['L1', 'L2', 'L3']
    # Each value is searched by its own text before it is chosen, and the panel is closed last.
    reopen = ['open'] if closes else []
    assert page.calls == ['open', 'search', 'select', *reopen, 'search', 'select', *reopen, 'search', 'select',
                          'dismiss']
    assert page.open is False


async def test_a_tag_panel_is_opened_by_typing_the_tag_never_by_enter():
    page = Page(['One', 'Two'], closes_after_choice=True)
    tools = procedure(page, 'tags')

    async def type_tag_filter(name, picker):
        page.calls.append('type')
        page.searched, page.open = tools.next_value(name, picker), True
    tools.type_tag_filter = type_tag_filter
    await tools.set_field('tags')
    assert page.chosen == ['One', 'Two']
    assert page.calls == ['type', 'select', 'type', 'select', 'dismiss']    # never 'open': typing opens the panel


@pytest.mark.asyncio
@pytest.mark.parametrize('misses, raises', [(1, False), (2, True)])
async def test_an_option_that_went_stale_before_its_click_is_bound_again_once(misses, raises):
    """Live 878a6990: the template option re-rendered after the search; nothing was dispatched."""
    page = Page(['T1'])
    tools = procedure(page, 'template_name')
    real, left = tools.picker, [misses]

    async def picker(name, step):
        if step == 'select' and left[0]:
            left[0] -= 1
            page.calls.append('stale')
            raise V2Stop('WHATSAPP_TARGET_STALE', owner='recognition')
        return await real(name, step)
    tools.picker = picker
    if raises:
        with pytest.raises(V2Stop, match='TARGET_STALE'):
            await tools.set_field('template_name')
        assert page.calls.count('stale') == 2 and 'select' not in page.calls
    else:
        assert (await tools.set_field('template_name'))['independently_verified']
        assert page.calls.count('stale') == 1 and page.calls.count('select') == 1
    assert any(action == 'picker_option_rebind' for action, _ in tools.events)


async def test_a_value_already_chosen_is_not_chosen_again():
    page = Page(['L1', 'L2', 'L3'])
    page.chosen = ['L2']
    await procedure(page, 'include').set_field('include')
    assert page.chosen == ['L2', 'L1', 'L3']


async def test_the_search_text_is_the_value_the_observer_names_next():
    tools = procedure(Page(['L1', 'L2', 'L3']), 'include')
    assert tools.next_value('include', {'next_index': 2}) == 'L3'
    with pytest.raises(V2Stop, match='PICKER_NEXT_VALUE_UNBOUND'):
        tools.next_value('include', {'next_index': None})
    assert tools.next_value('campaign_name', {}) == 'Procedure test'      # one value: the value itself


async def test_a_partial_choice_must_reduce_the_missing_count_by_exactly_one(monkeypatch):
    page = Page(['L1', 'L2', 'L3'])
    tools = procedure(page, 'include')
    tools.pending = True
    page.chosen = ['L1']                                                   # the click added L1: 3 -> 2
    assert (await tools.partial_selected('include', 3))['remaining'] == 2
    assert tools.pending is False and ('audience', 'include') not in tools.picker_open_dispatches

    import modules.rcs.tools as module

    async def no_wait(_):
        return None
    monkeypatch.setattr(module.asyncio, 'sleep', no_wait)
    tools.pending = True
    with pytest.raises(V2Stop, match='FIELD_READBACK_UNVERIFIED'):        # nothing was added (still 2): unknown
        await tools.partial_selected('include', 2)
    assert tools.pending is True                                           # stays an uncertain write


async def test_a_panel_that_cannot_be_closed_safely_is_left_to_advance():
    page = Page(['L1'])
    tools = procedure(page, 'include')

    async def picker(name, step):
        raise V2Stop('WHATSAPP_PICKER_ESCAPE_FOCUS_UNVERIFIED', owner='recognition')
    tools.picker = picker
    assert await tools.close_field_panel('include') is False
    assert tools.events[-1][0] == 'picker_close_deferred'


def test_every_channel_gets_its_own_field_procedure():
    whatsapp = CampaignTools.__new__(CampaignTools)
    whatsapp.channel = channel()
    fields = whatsapp.field_arguments().model_fields['field'].annotation.__args__
    assert {'campaign_name', 'waba', 'business_number', 'tags', 'include', 'exclude'} <= set(fields)
    assert whatsapp.channel.tool('set_rcs_field') == 'set_whatsapp_field'
    with pytest.raises(ValueError):
        whatsapp.field_arguments().model_validate({'field': 'bot_name'})   # an RCS field
    rcs = CampaignTools.__new__(CampaignTools)
    rcs.channel = job_channel(RCS, 'f' * 64)
    assert 'utm_source' in rcs.field_arguments().model_fields['field'].annotation.__args__
    assert rcs.channel.shortcuts is True                                   # several tags no longer turn it off
    sms = job_channel({**{k: v for k, v in RCS.items() if k not in ('bot_name', 'content')}, 'channel': 'sms',
                       'audience': {'type': 'Segments/Lists', 'include': ['A', 'B']},
                       'content': {'sms_channel': 'C', 'sender_id': 'S', 'custom_domain': 'http://d.example/',
                                   'template_name': 'T', 'template_id': 42}}, 'f' * 64)
    assert sms.tool('set_rcs_field') == 'set_sms_field'
    assert 'set_sms_field' in __import__('modules.sms.campaign_learning', fromlist=['x']).CHANNEL.channel_tools


@pytest.mark.parametrize('module, tool', [('modules.whatsapp.campaign_learning', 'set_whatsapp_field'),
                                          ('modules.sms.campaign_learning', 'set_sms_field')])
def test_the_teacher_and_the_strategy_name_the_field_procedure(module, tool):
    learning = __import__(module, fromlist=['x'])
    strategy = learning.load_generic_strategy() if hasattr(learning, 'load_generic_strategy') else None
    seed = procedural.load_seed(channel=learning.CHANNEL)        # the re-rendered seed still verifies
    assert f'- `{tool}`: ' in seed.content
    tools = procedural.allowed_tools('setup', channel=learning.CHANNEL)
    procedural.check_text(f'Call {tool} first for this field.', tools=tools, channel=learning.CHANNEL)
    with pytest.raises(ValueError, match='TOOL_NOT_REGISTERED'):
        procedural.check_text(f'Call {tool.replace("_field", "_template")} first.', tools=tools, channel=learning.CHANNEL)
    assert strategy is None or strategy.content


def test_a_revision_that_changes_only_its_version_line_is_not_published():
    strategy = campaign_learning.load_generic_strategy()
    document, statuses = campaign_learning.strategy_document(strategy)
    events = []
    trace = SimpleNamespace(run_id='a' * 32, agent_event=lambda kind, **data: events.append(kind))
    first = next(iter(statuses))
    evidence_only = {**statuses, first: {**statuses[first], 'evidence': ['x:1']}}
    assert campaign_learning.save_revision(trace, 'b' * 64, document, parent=strategy, statuses=evidence_only,
                                           review_sha256=None, evidence_refs=['x:1'], retired=[],
                                           source='OBSERVER_STATUS_UPDATE') is None
    assert events == ['whatsapp_working_strategy_unchanged']
    assert campaign_learning.load_generic_strategy().digest == strategy.digest
    verified = {**statuses, first: {'status': 'verified', 'evidence': ['x:1']}}   # visible to the Doer
    update = campaign_learning.save_revision(trace, 'b' * 64, document, parent=strategy, statuses=verified,
                                             review_sha256=None, evidence_refs=['x:1'], retired=[],
                                             source='OBSERVER_STATUS_UPDATE')
    assert update and campaign_learning.load_generic_strategy().digest == update['content_sha256']
    assert procedural._guidance_lines('Version: a\nx') == procedural._guidance_lines('Version: b\nx')


# ----- in the real browser (RUN_RCS_TTL_FIXTURE=1) --------------------------------------------------------------

@pytest.mark.parametrize('chips,next_index', [((), 0), (('One',), 1), (('Two',), 0)])
async def test_the_observer_names_the_next_value_to_choose(local_browser, chips, next_index):  # noqa: F811
    row = (await read(local_browser, RCS, 'setup', tags(*chips), picker='tags'))['fields']['tags']
    assert row['picker']['next_index'] == next_index and row['selected'] is False


async def test_a_complete_field_is_selected_and_its_next_index_is_not_used(local_browser):  # noqa: F811
    row = (await read(local_browser, RCS, 'setup', tags('One', 'Two'), picker='tags'))['fields']['tags']
    assert row['selected'] is True and row['picker']['missing'] == 0      # set_field stops on selected
    assert json.dumps(row['picker'])                                       # serializable for the trace
