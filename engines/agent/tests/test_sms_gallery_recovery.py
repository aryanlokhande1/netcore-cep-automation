"""Real local Chromium regressions for SMS gallery readiness and ownership."""
import json
import os
from datetime import datetime
from typing import get_args

import pytest


GALLERY = r'''(p=>{
 document.body.innerHTML=`<main><h1>Content</h1>
 <label>Channel<select><option>${p.channel}</option></select></label>
 <label>Sender ID<select><option>${p.sender_id}</option></select></label>
 <label>Custom domain<select><option>${p.custom_domain}</option></select></label>
 <h2>Select from existing templates</h2><div style="height:1000px"></div>
 <article style="border:1px solid;width:400px;padding:20px">
 <button type="button" aria-label="More options" aria-haspopup="menu" aria-expanded="false"
 style="visibility:hidden">⋮</button><h3>${p.template}</h3><p>ID: ${p.template_id}</p></article>
 <div id="selected"></div></main>`;
 const card=document.querySelector('article'), trigger=card.querySelector('button');
 window.galleryClicks=0;window.useClicks=0;
 card.addEventListener('pointerover',()=>setTimeout(()=>trigger.style.visibility='visible',350),{once:true});
 trigger.addEventListener('click',()=>{
   window.galleryClicks++;
   trigger.setAttribute('aria-expanded','true');
   setTimeout(()=>{
     const menu=document.createElement('div');menu.setAttribute('role','menu');
     const r=trigger.getBoundingClientRect();
     menu.style.cssText=`position:fixed;left:${r.left}px;top:${r.bottom}px;background:white;z-index:10`;
     menu.innerHTML='<button type="button" role="menuitem">Use</button><button disabled>Edit</button>';
     menu.querySelector('button').onclick=()=>{
       window.useClicks++;
       const selected=document.getElementById('selected');
       selected.dataset.selectedTemplateId=String(p.template_id);selected.textContent=p.template;
       menu.remove();trigger.setAttribute('aria-expanded','false');
     };
     document.body.append(menu);
   },350);
 });
})(PAYLOAD)'''


@pytest.fixture
async def gallery_browser():
    from app.config import Config, OriginPolicy
    from app.trace import Trace
    from browser.protected_tabs import bind_confirmed_primary_tab
    from browser.stagehand_client import StagehandClient
    from modules.sms.contract import SMSPreviewPayload
    from modules.sms.executor import SMSExecutor
    from test_whatsapp_navigation_repair import navigation_server

    payload = SMSPreviewPayload.model_validate({name: get_args(field.annotation)[0]
        for name, field in SMSPreviewPayload.model_fields.items()})
    with navigation_server('valid') as server:
        browser = StagehandClient(Config(os.environ['CHROMIUM_EXECUTABLE_PATH'], headless=False,
            login_url='about:blank', expected_host='127.0.0.1', max_actions=300, timeout_seconds=90),
            OriginPolicy({server.origin}), Trace(), fixture=True)
        try:
            await browser.start()
            await browser.page.goto(server.dashboard)
            await browser.page.evaluate(GALLERY.replace('PAYLOAD', json.dumps(payload.model_dump())))
            executor = SMSExecutor(browser, bind_confirmed_primary_tab(browser), payload,
                route=server.dashboard, clock=lambda: datetime.fromisoformat('2026-11-30T12:00:00+05:30'))
            executor.stage = 'content'
            executor.continuous = True
            executor.early_progression_approved = True
            executor.before_first_write = lambda: None
            executor.last_readbacks['content'] = {'fields': dict(channel=True, sender_id=True, custom_domain=True)}
            yield executor
        finally:
            await browser.close()
            assert browser.close_started


pytestmark = [pytest.mark.asyncio, pytest.mark.skipif(os.getenv('RUN_SMS_DOM_FIXTURE') != '1',
    reason='Explicit local Chromium only')]


async def test_delayed_hover_and_portal_use_without_edit_duplicate(gallery_browser):
    executor = gallery_browser
    facts, document = await executor.snapshot()
    await executor.use_template(facts['fields']['template'], document)
    assert (await executor.snapshot())[0]['fields']['template']['matched']
    assert await executor.browser.page.evaluate('[window.galleryClicks,window.useClicks]') == [1, 1]
    assert not executor.terminal


async def test_menu_preparation_failure_remains_observable(gallery_browser):
    from modules.whatsapp.contract import V2Stop
    executor = gallery_browser
    await executor.browser.page.evaluate("document.querySelector('article button').replaceWith(document.querySelector('article button').cloneNode(true))")
    facts, document = await executor.snapshot()
    with pytest.raises(V2Stop) as failure:
        await executor.use_template(facts['fields']['template'], document)
    assert not failure.value.unsafe
    assert not executor.terminal
    assert (await executor.snapshot())[0]['stage_visible']
    assert await executor.browser.page.evaluate('window.useClicks') == 0


async def test_ambiguous_new_portal_menus_never_select(gallery_browser):
    from modules.whatsapp.contract import V2Stop
    executor = gallery_browser
    await executor.browser.page.evaluate('''new MutationObserver(records=>{
      for(const record of records)for(const node of record.addedNodes)
        if(node.nodeType===1&&node.matches('[role=menu]')&&!node.dataset.clone){
          const clone=node.cloneNode(true);clone.dataset.clone='true';document.body.append(clone);
        }
    }).observe(document.body,{childList:true})''')
    facts, document = await executor.snapshot()
    with pytest.raises(V2Stop, match='SMS_TEMPLATE_USE_NOT_READY'):
        await executor.use_template(facts['fields']['template'], document)
    assert not executor.terminal
    assert executor.possible_persistence  # retained claim, never proof of absence
    assert await executor.browser.page.evaluate('window.useClicks') == 0


async def test_uncertain_use_is_not_replayed(gallery_browser):
    from modules.whatsapp.contract import V2Stop
    executor = gallery_browser
    await executor.browser.page.evaluate('''new MutationObserver(records=>{
      for(const record of records)for(const node of record.addedNodes)
        if(node.nodeType===1&&node.matches('[role=menu]'))
          node.querySelector('button').onclick=()=>{window.useClicks++;};
    }).observe(document.body,{childList:true})''')
    facts, document = await executor.snapshot()
    with pytest.raises(V2Stop, match='SMS_WRITE_READBACK_MISMATCH') as failure:
        await executor.use_template(facts['fields']['template'], document)
    assert failure.value.unsafe and executor.terminal
    with pytest.raises(V2Stop, match='SMS_ACTION_OUTSIDE_SCOPE'):
        await executor.mutate('use_sms_template', 'template')
    assert await executor.browser.page.evaluate('window.useClicks') == 1


@pytest.mark.parametrize(('markup', 'matched'), [
    ('<mat-chip-row><span class="mat-mdc-chip-action-label"><span class="mdc-evolution-chip__text-label">test</span></span><button type="button">close</button></mat-chip-row>', True),
    ('<mat-chip-row><span class="mat-mdc-chip-action-label">test</span><span class="mdc-evolution-chip__text-label">other</span></mat-chip-row>', False),
    ('<mat-chip-row>test</mat-chip-row><mat-chip-row>other</mat-chip-row>', False),
])
async def test_selected_tag_nested_label_readback(gallery_browser, markup, matched):
    from test_sms_workflow import FIXTURE
    executor = gallery_browser
    await executor.browser.page.evaluate(FIXTURE.replace('PAYLOAD', json.dumps(
        {**executor.payload.model_dump(), 'custom_tags': True})))
    executor.stage = 'setup'
    await executor.browser.page.evaluate('(html=>document.querySelector("mat-chip-grid").innerHTML=html)('
        + json.dumps(markup) + ')')
    facts, _ = await executor.snapshot()
    assert facts['fields']['tag']['matched'] is matched
    assert facts['tag_checks']['selected_chip_count'] >= 1


async def test_schedule_final_transition_uses_exact_authorized_labels(gallery_browser):
    executor = gallery_browser
    executor.stage = 'schedule'
    for name, accepted in [('Save and Preview', True), ('Save & Preview', True),
                           ('Preview', True), ('Save & Publish', False), ('Save', False)]:
        await executor.browser.page.evaluate('(name=>document.body.innerHTML=`<main><h1>Schedule</h1>'
            '<label><input type="radio">Send later</label><button type="button">${name}</button></main>`)('
            + json.dumps(name) + ')')
        facts, document = await executor.snapshot(semantic_transition=True)
        assert bool(facts['next']['selector']) is accepted
        semantic = await executor.bind_transition(facts, document, 'semantic')
        assert bool(semantic['selector']) is accepted
