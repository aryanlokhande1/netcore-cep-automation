"""A picker left open is closed through its own verified dismissal before Next Step (live 8eb941c2, d3a1fc29).

Both WhatsApp runs advanced from Audience with the list picker still open; the transition closed it by its backdrop
and the requests that closing sent made the transition uncertain. The script closes every dropdown right after its
choice (close_panels); advance() now does the same through picker('dismiss') before anything reaches Next Step."""
from types import SimpleNamespace

import pytest

from modules.rcs.tools import CampaignTools
from modules.whatsapp.campaign_channel import WHATSAPP
from modules.whatsapp.contract import V2Stop

DOCUMENT = ('target', 'session', 1, 2, 'https://fixture/create/whatsapp/regular#audience')
AFTER = ('target', 'session', 1, 2, 'https://fixture/create/whatsapp/regular#audience')


def tools(open_fields, *, dismiss_raises=None):
    obj = CampaignTools.__new__(CampaignTools)
    order = []

    async def sample(picker=None):
        is_open = picker in open_fields
        return {'fields': {picker: {'picker': {'popup': '.panel' if is_open else None,
                                               'expanded': is_open}}}}, DOCUMENT

    async def picker(field, step):
        order.append(('dismiss', field, step))
        if dismiss_raises:
            raise dismiss_raises
        open_fields.discard(field)
        return {'ok': True, 'popup_open': False}

    async def protect():
        order.append(('protect',))
        return AFTER

    events = []
    obj.__dict__.update(channel=WHATSAPP, observer=SimpleNamespace(sample=sample), picker=picker, protect=protect,
                        event=lambda action, **details: events.append((action, details)))
    return obj, order, events


@pytest.mark.asyncio
async def test_an_open_audience_picker_is_dismissed_before_next_step():
    obj, order, events = tools({'exclude'})
    document = await obj.close_open_pickers('audience', DOCUMENT)
    assert order == [('dismiss', 'exclude', 'dismiss'), ('protect',)]
    assert document == AFTER
    assert events == [('transition_pickers_closed', {'ok': True, 'fields': ['exclude'],
                                                     'dispatch_status': 'NOT_DISPATCHED'})]


@pytest.mark.asyncio
async def test_nothing_happens_when_every_picker_is_closed():
    obj, order, events = tools(set())
    assert await obj.close_open_pickers('audience', DOCUMENT) == DOCUMENT
    assert order == [] and events == []


@pytest.mark.asyncio
async def test_only_picker_fields_of_the_source_stage_are_considered():
    obj, order, _ = tools({'template_name', 'waba'})          # other stages' pickers
    assert await obj.close_open_pickers('audience', DOCUMENT) == DOCUMENT
    assert order == []


@pytest.mark.asyncio
async def test_a_dismissal_that_cannot_be_verified_stops_before_next_step():
    error = V2Stop('WHATSAPP_PICKER_SELECTION_CHANGED', owner='uncertain_write', unsafe=True)
    obj, order, events = tools({'include'}, dismiss_raises=error)
    with pytest.raises(V2Stop) as stop:
        await obj.close_open_pickers('audience', DOCUMENT)
    assert stop.value is error and ('protect',) not in order and events == []


@pytest.mark.asyncio
async def test_advance_closes_the_picker_before_any_transition_dispatch(monkeypatch):
    obj, order, _ = tools({'include'})
    calls = []

    async def dispatch(original, *, allow_popup):
        calls.append(('dispatch', original))
        raise RuntimeError('stop after the first dispatch')

    async def read():
        return {'stage': 'audience', 'visible': True, 'summary_status': {},
                'fields': {f: True for f in WHATSAPP.stage_fields['audience']}}
    obj.observer.stage = 'audience'
    obj.__dict__.update(pending=False, read=read, dispatch_transition=dispatch,
                        operation_source='model', current_tool=None, events=[])
    obj.__dict__['event'] = lambda *a, **k: None
    with pytest.raises(RuntimeError):
        await obj.advance()
    assert order[0] == ('protect',) and order[1] == ('dismiss', 'include', 'dismiss')
    assert calls == [('dispatch', AFTER)]
