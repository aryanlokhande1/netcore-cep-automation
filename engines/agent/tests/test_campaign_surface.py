"""What the Observer reads on a page for one job's payload, in the real browser (RUN_RCS_TTL_FIXTURE=1). No Netcore."""
import json

import pytest

from modules.rcs.job import job_channel
from modules.rcs.surface import SURFACE
from test_campaign_job import BASE, RCS
from test_rcs_ttl import local_browser  # noqa: F401

SMS = {**{k: v for k, v in BASE.items() if k != 'content'}, 'channel': 'sms',
       'audience': {'type': 'Segments/Lists', 'include': ['A', 'B']},
       'content': {'sms_channel': 'C', 'sender_id': 'S', 'custom_domain': 'http://d.example/', 'template_name': 'T',
                   'template_id': 42}}


async def read(browser, payload, stage, html, picker=None):
    channel = job_channel(payload, 'f' * 64)
    await browser.page.evaluate('(html=>{document.body.innerHTML=html})(' + json.dumps('<main>' + html + '</main>') + ')')
    settings = {'stage': stage, 'fields': channel.stage_fields[stage], 'values': channel.approved_values(payload),
                'picker': picker, 'setup_anchor': list(channel.setup_anchor),
                'summary_labels': dict(channel.summary_labels), 'preview_headings': list(channel.preview_headings),
                'ttl': channel.ttl, 'preview_optional': list(channel.preview_optional),
                'preview_name_scope': channel.preview_name_scope}
    return await browser.page.evaluate(SURFACE.replace('SETTINGS', json.dumps(settings)))


def tags(*chips, popup=''):
    return ('<mat-form-field><mat-label>Add tags</mat-label><mat-chip-grid>'
            + ''.join(f'<mat-chip-row>{chip}<button matchipremove aria-label="Remove {chip}">x</button></mat-chip-row>'
                      for chip in chips)
            + '<input role="combobox" aria-label="Add tags"></mat-chip-grid></mat-form-field>' + popup)


@pytest.mark.parametrize('chips,verified,missing', [
    ((), False, 2), (('One',), False, 1), (('One', 'Two'), True, 0), (('Two', 'One'), True, 0),
    (('One', 'Two', 'Three'), False, 0)])
async def test_several_tags_need_all_of_them_and_no_other(local_browser, chips, verified, missing):  # noqa: F811
    row = (await read(local_browser, RCS, 'setup', tags(*chips), picker='tags'))['fields']['tags']
    assert row['selected'] is verified and row['picker']['missing'] == missing


def analytics(**values):
    return '<nxt-ga-analytics>' + ''.join(
        f'<mat-form-field><mat-label>{label}</mat-label><input aria-label="{label}" value="{values.get(name, "")}">'
        '</mat-form-field>' for name, label in (
            ('source', 'Source (utm_source)'), ('medium', 'Medium (utm_medium)'),
            ('campaign', 'Campaign (utm_campaign)'), ('content', 'Content (utm_content)'),
            ('term', 'Term (utm_term)'))) + '</nxt-ga-analytics>'


async def test_analytics_fields(local_browser):  # noqa: F811
    good = dict(source='INT_CAMP', medium='RCS', campaign='Fallback test', term='UseCase01')

    async def selected(**values):
        fields = (await read(local_browser, RCS, 'setup', analytics(**values)))['fields']
        return {name: fields[name]['selected'] for name in fields if name.startswith('utm_')}
    assert await selected(**good) == dict.fromkeys(
        ('utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term'), True)
    assert (await selected(**{**good, 'medium': ''}))['utm_medium'] is False
    assert (await selected(**{**good, 'content': 'left over'}))['utm_content'] is False
    assert (await selected(**{**good, 'source': 'int_camp'}))['utm_source'] is False


@pytest.mark.parametrize('lock,writable', [('', True), ('disabled', False), ('readonly', False)])
async def test_a_blank_medium_is_writable_only_when_editable(local_browser, lock, writable):  # noqa: F811
    html = analytics(source='INT_CAMP').replace('aria-label="Medium (utm_medium)"', f'aria-label="Medium (utm_medium)" {lock}')
    row = (await read(local_browser, RCS, 'setup', html))['fields']['utm_medium']
    assert row['selected'] is False and bool(row['target']) is writable


def card(name, number, n, menu_open=False):
    return (f'<nxt-sms-saved-template><div class="sms-template-thumbnail"><div id="preview_template_button_{n}">{name}</div>'
            f'<span>ID: {number}</span><div class="nxt-hover-action-btn"><button aria-haspopup="menu" '
            f'aria-controls="menu{n}" aria-expanded="{str(menu_open).lower()}">more</button></div></div>'
            '</nxt-sms-saved-template>' + (f'<div id="menu{n}" role="menu"><button role="menuitem">Edit</button>'
                                           '<button role="menuitem">Use</button></div>' if menu_open else ''))


GALLERY = ('<h4>Select from existing templates</h4><nxt-search-bar sit="sms-template-search">'
           '<input value="T"></nxt-search-bar>')


async def test_sms_gallery_offers_only_the_exact_card(local_browser):  # noqa: F811
    async def gallery(html):
        return (await read(local_browser, SMS, 'content', html))['fields']['template_name']
    row = await gallery(GALLERY + card('T', 42, 1) + card('T', 43, 2))
    assert not row['selected'] and row['gallery']['card'] and row['gallery']['menu'] and not row['gallery']['use']
    assert (await gallery(GALLERY + card('T', 42, 1, True)))['gallery']['use']
    for other in (card('T', 43, 1), card('TT', 42, 1), card('T', 42, 1) + card('T', 42, 2)):
        row = await gallery(GALLERY + other)
        assert not row['gallery']['card'] and not row['gallery']['use']


@pytest.mark.parametrize('name,number,verified', [('T', 42, True), ('T', 43, False), ('TT', 42, False)])
async def test_sms_template_summary(local_browser, name, number, verified):  # noqa: F811
    facts = await read(local_browser, SMS, 'content', f'<div><div><span>{name}</span><p>Template ID: {number}</p></div>'
                                                      '<button>Change Template</button></div>')
    assert facts['fields']['template_name']['selected'] is verified
    assert facts['message_populated'] is verified


@pytest.mark.parametrize('extra, bound', [('', True),
                                          ('<div role="combobox" aria-label="Other channel name">x</div>', False)])
async def test_the_sms_channel_combobox_without_an_exact_label_is_bound_by_its_name(local_browser, extra, bound):  # noqa: F811
    """Live 9a0876f9: SMS_PICKER_CONTROL_UNBOUND on Content. One combobox names a channel (not a sender, domain, type,
    category or group): that one is the field's control, as in the script; two such names bind nothing."""
    html = ('<div role="combobox" aria-label="Choose the SMS channel for this campaign">C</div>'
            '<div role="combobox" aria-label="Channel type">t</div>'
            '<div role="combobox" aria-label="Sender ID">S</div>'
            '<div role="combobox" aria-label="Custom domain">d</div>' + extra)
    row = (await read(local_browser, SMS, 'content', html, picker='sms_channel'))['fields'].get('sms_channel') or {}
    assert bool(row.get('control')) is bound


@pytest.mark.parametrize('shown, verified, shape', [('Enabled', True, 'on_word'), ('True', True, 'on_word'),
                                                    ('Active', False, 'other_6'), ('Off', False, 'off_word')])
async def test_a_preview_yes_no_row_is_read_like_the_script_and_its_shape_is_kept(local_browser, shown, verified, shape):  # noqa: F811
    """Live 05ece00e (RCS reached Preview): one Google Analytics row was read and did not match On, Enabled or Yes.
    The script's words are accepted too; an unmatched row reports only the shape of what it showed."""
    from test_live_preview_schedule_shapes import rcs_preview
    channel = job_channel(RCS, 'f' * 64)
    values = channel.approved_values(RCS)
    html = rcs_preview({**values, 'exclude': 'X'}).replace(
        '<p>Content</p>', f'<p>Content</p><div><span>Google Analytics tracking:</span><span>{shown}</span></div>', 1)
    facts = await read(local_browser, RCS, 'preview', html)
    assert facts['preview']['google_analytics_tracking'] is verified
    assert facts['preview_diagnostics']['rows']['google_analytics_tracking']['value_shapes'] == [shape]
