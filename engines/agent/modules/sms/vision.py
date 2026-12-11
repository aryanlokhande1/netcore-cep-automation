"""Focused SMS geometry screenshot using the existing privacy inventory and masks."""

import base64
import io
import json
import math
import asyncio
import hashlib

from PIL import Image, ImageDraw

from browser.diagnostics import _MASK_PROBE
from browser.metadata_channel import metadata_channel
from browser.observed_control import observed_node
from browser.shadow_inventory import shadow_inventory


_NONPAINTING_HOST = r'''function(){
 for(let n=this;n;){
   if(getComputedStyle(n).display==='none')return {no_paint:true};
   n=n.parentElement || n.getRootNode().host || null;
 }
 return {no_paint:false};
}'''


async def nonpainting_host(browser, session, backend_id):
    group = 'sms-crop-host-proof'
    try:
        node = await browser.guard.send('DOM.resolveNode', {'backendNodeId': backend_id, 'objectGroup': group}, session)
        obj = node.get('object', {}).get('objectId')
        if not obj:
            return {}
        result = await browser.guard.send('Runtime.callFunctionOn', {
            'objectId': obj, 'functionDeclaration': _NONPAINTING_HOST, 'returnByValue': True, 'silent': True,
        }, session)
        return result.get('result', {}).get('value', {})
    finally:
        await browser.guard.send('Runtime.releaseObjectGroup', {'objectGroup': group}, session)


def closed_hosts_cannot_paint(coverage):
    roots = coverage.get('closed_root_ownership', [])
    return (len(roots) == coverage.get('inaccessible_shadow_roots') and not coverage.get('inventory_changed')
            and all(root.get('frame_depth') == 0 and root.get('persistent') and root.get('host_rendering_consistent')
                    and root.get('host_rendering') == {'no_paint': True} for root in roots))


def teacher_contact_sheet(directory, records):
    canvas = Image.new('RGB', (720, 140 * ((len(records) + 1) // 2)), '#181818')
    draw = ImageDraw.Draw(canvas)
    for index, (phase, record) in enumerate(records.items()):
        x, y = (index % 2) * 360, (index // 2) * 140
        draw.text((x + 8, y + 4), phase, fill='white')
        data = (directory / record['file']).read_bytes()
        if hashlib.sha256(data).hexdigest() != record['image_sha256']:
            raise ValueError('SMS_TEACHER_CROP_DIGEST_MISMATCH')
        with Image.open(io.BytesIO(data)) as crop:
            crop.thumbnail((348, 115))
            canvas.paste(crop, (x + 6, y + 21))
    data = io.BytesIO()
    canvas.save(data, format='PNG')
    return data.getvalue()


REGION = r'''(() => {
 const roots=[...document.querySelectorAll('main,[role=main]')].filter(n=>n.getClientRects().length &&
   getComputedStyle(n).visibility==='visible');
 if(roots.length!==1) return null;
 const b=roots[0].getBoundingClientRect();
 const x=Math.max(0,Math.ceil(b.left)), y=Math.max(0,Math.ceil(b.top));
 const w=Math.min(720,Math.floor(Math.min(innerWidth,b.right))-x);
 const h=Math.min(420,Math.floor(Math.min(innerHeight,b.bottom))-y);
 return w>32&&h>32 ? [x,y,w,h,devicePixelRatio] : null;
})()'''

TAG_CROP = r'''(selector => {
 const node=document.querySelector(selector), b=node?.getBoundingClientRect();
 if(!b||b.width<=0||b.height<=0||b.bottom<0||b.top>innerHeight||b.right<0||b.left>innerWidth) return null;
 const x=Math.max(0,Math.floor(b.left-24)),y=Math.max(0,Math.floor(b.top-28));
 const w=Math.min(720,Math.ceil(Math.min(innerWidth,b.right+28))-x);
 const h=Math.min(300,Math.ceil(Math.min(innerHeight,b.bottom+85))-y);
 return w>32&&h>32 ? [x,y,w,h,devicePixelRatio] : null;
})(SELECTOR)'''


STAGE_CROP = r'''(selector => {
 const r=document.querySelector(selector)?.getBoundingClientRect();
 if(!r || r.bottom<=0 || r.top>=innerHeight || r.right<=0 || r.left>=innerWidth)return null;
 const w=Math.min(1920,innerWidth),h=Math.min(960,innerHeight);
 return w>32&&h>32 ? [0,0,w,h,devicePixelRatio] : null;
})(SELECTOR)'''


async def stage_visual_controls(observer, document):
    if observer.stage != 'content':
        return []
    facts, current = await observer.snapshot(settling_setup=True)
    if current != document:
        return []
    field = facts['fields'].get('template', {})
    return [selector for selector in (field.get('gallery_search_toggle'), field.get('gallery_category'),
            field.get('menu', {}).get('selector'), field.get('gallery_menu_popup'),
            field.get('use', {}).get('selector')) if selector]


async def sms_screenshot(observer, *, popup=None, prove_hidden_hosts=False, stage_view=False):
    browser = observer.browser
    document = await observer.protect()
    session = document[1]
    tag_selector = popup or getattr(observer, 'tag_region', None)
    region_probe = REGION
    if tag_selector:
        identity = await observed_node(browser, tag_selector)
        if await observer.protect() != document or await observed_node(browser, tag_selector) != identity:
            browser.trace.agent_event('sms_teacher_screenshot_unavailable', role='teacher', code='SMS_CROP_CONTEXT_CHANGED')
            return None
        region_probe = (STAGE_CROP if stage_view else TAG_CROP).replace('SELECTOR', json.dumps(tag_selector))
    async def inventory(check=None):
        async with metadata_channel(browser, session) as reader:
            return await shadow_inventory(reader, session, browser.policy.origins, primary_frame=document[4],
                observe=check, host_observer=(lambda node: nonpainting_host(browser, session, node))
                if prove_hidden_hosts else None)

    coverage = await inventory()
    if (coverage.get('inventory_complete') is not True or coverage.get('inventory_limit_reached')
            or coverage.get('inventory_unavailable') or coverage.get('unknown_shadow_roots')
            or coverage.get('inaccessible_shadow_roots') and not
                (prove_hidden_hosts and closed_hosts_cannot_paint(coverage))):
        browser.trace.agent_event('sms_teacher_screenshot_unavailable', role='teacher', code='SMS_PIXEL_SCOPE_UNVERIFIED',
                                  complete=coverage.get('inventory_complete'), unavailable=coverage.get('inventory_unavailable'),
                                  unknown_roots=coverage.get('unknown_shadow_roots'), denied_roots=coverage.get('inaccessible_shadow_roots'),
                                  closed_root_context=[{k: root[k] for k in ('frame_depth', 'host_element_type',
                                      'semantic_ancestors', 'scope_classification') if k in root}
                                      for root in coverage.get('closed_root_ownership', ())[:8]])
        return None
    script = _MASK_PROBE.replace('SETTINGS', json.dumps({
        'origins': sorted(browser.policy.origins), 'bounded_effect_masks': prove_hidden_hosts,
        **({'visual_scope': tag_selector, 'approved_visual_controls': await stage_visual_controls(observer, document),
            'approved_visual_text': [
            'select from existing templates', 'create new template', 'category', 'send later', 'schedule', 'preview', 'date', 'time',
            'timezone', 'time zone', 'apply', 'next step', 'load more', 'show more templates',
            'next page', 'previous page', 'search templates', 'search by template id',
            'change template', 'use', 'edit', 'duplicate', 'more options', 'more actions', 'search',
            observer.payload.template.lower(), f'id: {observer.payload.template_id}',
            f'template id:: {observer.payload.template_id}', f'template id: {observer.payload.template_id}',
        ]} if stage_view else {}),
    }))
    region = await browser.page.evaluate(region_probe)
    if not region:
        browser.trace.agent_event('sms_teacher_screenshot_unavailable', role='teacher',
                                  code='SMS_FOCUSED_REGION_NOT_VISIBLE')
        return None
    mask = await browser.page.evaluate(script)
    if prove_hidden_hosts:
        for _ in range(6):
            if not mask.get('animations'):
                break
            await asyncio.sleep(.25)
            mask = await browser.page.evaluate(script)
    if (not mask.get('complete') or mask.get('animations') or mask.get('credential')
            or mask.get('unsupported') or await observer.protect() != document):
        browser.trace.agent_event('sms_teacher_screenshot_unavailable', role='teacher', code='SMS_CROP_PRIVACY_UNVERIFIED',
                                  region_visible=bool(region), **{name: mask.get(name) for name in
                                    ('complete', 'animations', 'credential', 'unsupported', 'unsupported_paint')})
        return None
    x, y, width, height, device_scale = region
    clip = {'x': mask['scrollX'] + x, 'y': mask['scrollY'] + y, 'width': width, 'height': height, 'scale': 1}
    raw = None

    async def capture():
        nonlocal raw
        raw = await browser.guard.send('Page.captureScreenshot', {'format': 'png', 'clip': clip,
                                       'captureBeyondViewport': False}, session)

    if prove_hidden_hosts:
        bracket = await inventory(capture)
        if (bracket.get('inventory_complete') is not True or bracket.get('unknown_shadow_roots')
                or bracket.get('inaccessible_shadow_roots') != coverage['inaccessible_shadow_roots']
                or not closed_hosts_cannot_paint(bracket) or not raw):
            browser.trace.agent_event('sms_teacher_screenshot_unavailable', role='teacher',
                                      code='SMS_PIXEL_SCOPE_CHANGED_DURING_CAPTURE')
            return None
    else:
        await capture()
    if (await browser.page.evaluate(region_probe) != region or await browser.page.evaluate(script) != mask
            or await observer.protect() != document or tag_selector and await observed_node(browser, tag_selector) != identity):
        browser.trace.agent_event('sms_teacher_screenshot_unavailable', role='teacher', code='SMS_CROP_CONTEXT_CHANGED')
        return None
    with Image.open(io.BytesIO(base64.b64decode(raw['data'], validate=True))) as source:
        matches_css = source.size == (width, height)
        matches_device = (1 <= device_scale <= 3 and abs(source.width - width * device_scale) <= 1
                          and abs(source.height - height * device_scale) <= 1)
        if (not matches_css and not matches_device) or source.width * source.height > 2800000:
            browser.trace.agent_event('sms_teacher_screenshot_unavailable', role='teacher', code='SMS_CROP_DIMENSION_MISMATCH')
            return None
        safe = source.convert('RGB')
        draw = ImageDraw.Draw(safe)
        sx, sy = source.width / width, source.height / height
        for left, top, w, h in mask['masks']:
            draw.rectangle((math.floor((left-x)*sx)-6, math.floor((top-y)*sy)-6,
                            math.ceil((left+w-x)*sx)+6, math.ceil((top+h-y)*sy)+6), fill='black')
        data = io.BytesIO()
        safe.save(data, format='PNG')
        image = data.getvalue()
        if popup:
            return image, {'region': region, 'size': safe.size, 'scroll': (mask['scrollX'], mask['scrollY']),
                           'document': document, 'popup': popup, 'identity': identity,
                           'viewport': (mask['width'], mask['height']), 'stage_view': stage_view}
        return image


async def terminal_paint_isolated_crop(observer, selector, *, stage_view=False, hide_generated=True):
    """Suppress unsafe decorations using a temporary inspector stylesheet. With hide_generated=False only
    animations are paused, so icon glyphs stay visible when they pass the mask checks."""
    browser = observer.browser
    document = await observer.protect()
    session, frame = document[1], document[4]
    guard = browser.guard
    sheet = None
    await guard.send('DOM.enable', session=session)
    await guard.send('CSS.enable', session=session)
    try:
        sheet = (await guard.send('CSS.createStyleSheet', {'frameId': frame, 'force': True}, session))['styleSheetId']
        # Hide rather than remove generated boxes so they retain layout space.
        controls = await stage_visual_controls(observer, document) if stage_view else []
        if controls:
            allowed = ', '.join(rule for selector in controls for rule in (selector, selector + ' *'))
            target = f'*:not(:is({allowed}))'
        else:
            target = '*'
        style = ((f'{target}::before, {target}::after {{ visibility: hidden !important; }} '
                  '*::marker { content: none !important; } ' if hide_generated else '')
                 + '* { animation-play-state: paused !important; }')
        await guard.send('CSS.setStyleSheetText', {'styleSheetId': sheet, 'text': style}, session)
        if await observer.protect() != document:
            return None
        # The original inventory, availability, stability and masking checks
        # still apply. Raw pixels never leave the local masking path.
        capture = await sms_screenshot(observer, popup=selector, prove_hidden_hosts=True, stage_view=stage_view)
        if await observer.protect() != document:
            return None
        return capture
    finally:
        if sheet is not None:
            await guard.send('CSS.setStyleSheetText', {'styleSheetId': sheet, 'text': ''}, session)
        await guard.send('CSS.disable', session=session)


async def save_teacher_crop(observer, directory, records, phase, selector, *, allow_paint_isolation=False, stage_view=False):
    trace = observer.browser.trace
    isolated = False
    try:
        async with asyncio.timeout(8):
            capture = await sms_screenshot(observer, popup=selector, prove_hidden_hosts=True, stage_view=stage_view)
        if not capture and (phase == 'terminal' or allow_paint_isolation):
            denial = next((entry['agent_execution'].get('code') for entry in reversed(trace.events)
                           if entry.get('agent_execution', {}).get('kind') == 'sms_teacher_screenshot_unavailable'), None)
            if denial in {'SMS_CROP_PRIVACY_UNVERIFIED', 'SMS_CROP_CONTEXT_CHANGED'}:
                async with asyncio.timeout(10):
                    capture = await terminal_paint_isolated_crop(observer, selector, stage_view=stage_view)
                isolated = bool(capture)
    except Exception as error:
        trace.agent_event('sms_teacher_screenshot_unavailable', role='teacher', phase=phase,
                          code=getattr(error, 'code', 'SMS_CROP_CAPTURE_FAILED'), error_type=type(error).__name__)
        return None
    if not capture:
        trace.agent_event('sms_teacher_screenshot_checkpoint', role='teacher', checkpoint=phase, status='UNAVAILABLE')
        return None
    return retain_teacher_crop(trace, directory, records, phase, capture[0], isolated=isolated)


def retain_teacher_crop(trace, directory, records, phase, image, *, isolated=False):
    """Retain already privacy-checked PNG bytes without another browser capture."""
    name = f'sms-teacher-{phase}-redacted.png'
    (directory / name).write_bytes(image)
    record = {'checkpoint': phase, 'file': name, 'image_sha256': hashlib.sha256(image).hexdigest(),
              'temporary_paint_isolation': isolated}
    evidence_id = trace.agent_event(
        'sms_teacher_screenshot_checkpoint', role='teacher', status='CAPTURED_REDACTED', **record)
    records[phase] = {**record, 'evidence_id': evidence_id}
    return records[phase]
