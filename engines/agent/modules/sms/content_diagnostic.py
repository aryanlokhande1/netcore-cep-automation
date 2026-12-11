"""One protected diagnostic at Content after the Campaign Doer's scope is revoked."""

import asyncio
import hashlib
import json

from browser.observed_control import observed_node
from modules.sms.picker_preparation import GALLERY_CONTROLS, OPENER_CHECK
from modules.sms.vision import save_teacher_crop
from modules.whatsapp.contract import V2Stop


STAGE_REGIONS = r"""(settings => {
  const scope = document.querySelector(settings.scope);
  if (!scope) return null;
  const state = window.__netcoreContentDemonstration;
  const blocked = 'nav,header,footer,aside,[inert],[aria-hidden=true],iframe,script,style,input[type=password],input[type=hidden],input[type=file]';
  const visual = node => !!node && node.getClientRects().length > 0 &&
    getComputedStyle(node).visibility === 'visible' && !node.closest(blocked);
  const normalize = value => String(value || '').trim().replace(/\s+/g, ' ');
  const direct = node => normalize([...node.childNodes].filter(n=>n.nodeType===Node.TEXT_NODE)
    .map(n=>n.textContent).join(' '));
  const roleSet = new Set(['button','link','tab','tabpanel','region','dialog','alertdialog','combobox',
    'listbox','option','menu','menuitem','textbox','searchbox','list','listitem','heading','table','row']);
  const labelSet = new Set(['template','templates','sms template','sms templates','choose template','select template',
    'search','search template','search templates','template name','template id','use','use template','more options',
    'more actions','cancel','close','content','next step','select','edit','add template','change template']);
  const labels = node => [node.getAttribute('aria-label'), node.getAttribute('title'), node.getAttribute('placeholder'),
    ...[...(node.labels || [])].map(label=>label.textContent),
    ...(node.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
      .map(id=>document.getElementById(id)?.textContent),
    direct(node)].map(normalize).filter(Boolean);
  const tag = node => /^(?:[a-z]{1,18}|(?:mat|app|cdk)-[a-z-]{1,35})$/.test(node.localName) ?
    node.localName : 'custom';
  const selector = node => {
    const parts=[];
    for (let n=node; n && n!==document.body; n=n.parentElement) {
      if (!n.parentElement) return null;
      const matches=[...n.parentElement.children].filter(child=>child.localName===n.localName);
      parts.unshift(CSS.escape(n.localName)+':nth-of-type('+(matches.indexOf(n)+1)+')');
    }
    return parts.length ? 'body > '+parts.join(' > ') : null;
  };
  const ids = (node, name) => (node.getAttribute(name) || '').split(/\s+/).filter(Boolean);
  const path = node => {
    const rect=node.getBoundingClientRect();
    const style=getComputedStyle(node);
    const r=[rect.x,rect.y,rect.width,rect.height].map(Math.round);
    return {tag:tag(node), role:roleSet.has(node.getAttribute('role')) ? node.getAttribute('role') : null, rect:r,
      scroll:[Math.round(node.scrollLeft),Math.round(node.scrollTop),node.clientHeight,node.scrollHeight],
      scrollable:/^(auto|scroll|overlay)$/.test(style.overflowY)&&node.scrollHeight>node.clientHeight+1,
      viewport_overlap:rect.right>0&&rect.bottom>0&&rect.left<innerWidth&&rect.top<innerHeight,
      type:['search','text','button','submit','radio','checkbox'].includes(node.type) ? node.type : null};
  };
  const describe = node => {
    const names=labels(node);
    const values = ['id','value','data-id','data-template-id','data-selected-template-id','data-value',
      'aria-valuetext','title','aria-label'];
    const ancestors=[];
    for(let n=node.parentElement;n&&n!==document.documentElement&&ancestors.length<9;n=n.parentElement) ancestors.push(path(n));
    const own=['aria-controls','aria-owns','aria-labelledby'].filter(name=>ids(node,name).length);
    const linked = own.flatMap(name=>ids(node,name).map(id=>document.getElementById(id)).filter(visual)
      .map(target=>({relation:name,tag:tag(target),role:roleSet.has(target.getAttribute('role'))?target.getAttribute('role'):null})));
    const safeNames=names.map(name=>name.toLowerCase()).filter(name=>labelSet.has(name));
    const expanded=node.getAttribute('aria-expanded');
    return {...path(node), ancestor_path:ancestors, labels:[...new Set(safeNames)],
      template_label_cue:names.some(name=>/\btemplates?\b/i.test(name)),
      form_relation: node===scope||scope.contains(node)?'inside_content_form':
        node.closest('form')?'other_form':'outside_content_form',
      approved_name_match:names.includes(settings.name) || values.some(key=>node.getAttribute(key)===settings.name),
      approved_id_attributes:values.filter(key=>node.getAttribute(key)===settings.id),
      approved_id_text:names.includes(settings.id),
      disabled:node.matches(':disabled,[readonly]')||!!node.closest('[aria-disabled=true]'),
      expanded:['true','false'].includes(expanded)?expanded:null, linked};
  };
  const roots = new Map();
  const add = (node, kind) => {
    if(visual(node) && !roots.has(node) && selector(node)) roots.set(node, kind);
  };
  add(scope,'recognized_content_form');
  const forms = [...document.querySelectorAll('form')].filter(visual);
  forms.slice(0,6).forEach(node=>add(node,'visible_form'));
  for(let node=scope,d=0;node.parentElement && node.parentElement!==document.body && d<4;node=node.parentElement,d++){
    for(const sibling of node.parentElement.children) {
      if(sibling!==node && sibling.matches('section,form,article,div,[role=region],[role=tabpanel]') &&
          sibling.querySelector('button,input,select,[role],article,section,h1,h2,h3,h4')) add(sibling,'stage_sibling');
    }
  }
  const popupSelector='[role=dialog],[role=alertdialog],[role=listbox],[role=menu],dialog[open],.cdk-overlay-pane';
  const overlays=[...document.querySelectorAll(popupSelector)].filter(visual);
  overlays.slice(0,8).forEach(node=>add(node,'visible_overlay'));
  const opener=state?.opened?.at(-1);
  if(opener?.isConnected) add(opener,'operator_open_target');
  const pointed=state?.pointed;
  if(pointed?.isConnected && pointed!==opener && describe(pointed).template_label_cue) add(pointed,'operator_pointed_target');
  const candidateSelector='button,input,select,textarea,a,label,article,[role],[tabindex],[data-template-id],[data-selected-template-id],h1,h2,h3,h4';
  const priority = kind => ['recognized_content_form','visible_form','operator_open_target',
    'operator_pointed_target','visible_overlay'].includes(kind) ? 1 : 0;
  const result=[];
  const ordered = [...roots.entries()].sort((a,b)=>priority(b[1])-priority(a[1]));
  for(const [root,kind] of ordered.slice(0,10)){
    const rootPath=selector(root);
    const set=new Set([root,...[...root.querySelectorAll(candidateSelector)].slice(0,260)]);
    const candidates=[];
    for(const node of set){
      if(!visual(node)) continue;
      const candidate=describe(node);
      const score=Number(candidate.approved_name_match||candidate.approved_id_attributes.length||candidate.approved_id_text)*20+
        Number(candidate.template_label_cue)*10+
        Number(candidate.labels.some(name=>/^(?:search|use|more)/.test(name)))*8+
        Number(node.matches('input,button,[role=option]'))*2+Number(candidate.viewport_overlap);
      if(node!==root && (score || candidate.role)) candidates.push({score,...candidate});
    }
    candidates.sort((a,b)=>b.score-a.score);
    const relation=opener?.isConnected ? {
      same_form:!!root.closest('form') && root.closest('form')===opener.closest('form'),
      opener_contains_region:opener.contains(root),
      opener_aria_owner:['aria-controls','aria-owns'].some(name=>ids(opener,name)
        .some(id=>document.getElementById(id)?.contains(root) || root.contains(document.getElementById(id)))),
      region_labelled_by_opener:ids(root,'aria-labelledby').some(id=>document.getElementById(id)===opener)
    } : null;
    result.push({selector:rootPath,kind,shape:describe(root),candidate_count:candidates.length,
      candidates:candidates.slice(0,14).map(({score,...facts})=>facts),relation});
  }
  return {viewport:[innerWidth,innerHeight],page_scroll:[scrollX,scrollY],
    scrolling_element:document.scrollingElement?path(document.scrollingElement):null,
    visible_forms:forms.length,visible_overlays:overlays.length,root_count:roots.size,
    opened:state?.opened?.length || 0, denied:state?.denied || 0,
    click_rejections:state?.rejections || [], opened_targets:state?.openedTargets || [], regions:result};
})"""


DEMONSTRATION_GUARD = r"""(settings => {
  const root = document.querySelector(settings.scope);
  if(!root || window.__netcoreContentDemonstration) return false;
  const state={opened:[],openedTargets:[],denied:0,rejections:[],pointed:null,events:[],sequence:0};
  const controller=new AbortController();
  const listen=(name,handler,options={})=>window.addEventListener(name,handler,
    {capture:true,signal:controller.signal,...options});
  state.release=()=>{controller.abort();delete window.__netcoreContentDemonstration;};
  const initialURL=location.href;
  const eligibleSelector='button,a,[role=button],[role=combobox],[role=tab],[role=menuitem],[aria-haspopup],input';
  const started=performance.now();
  const candidate = event => event.target instanceof Element ? event.target.closest(eligibleSelector) : null;
  const namesOf = node => {
    const labelled=(node.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
      .map(id=>document.getElementById(id)?.textContent).join(' ');
    return [node.getAttribute('aria-label'),node.getAttribute('title'),node.getAttribute('placeholder'),
      labelled,...[...(node.labels || [])].map(label=>label.textContent),node.textContent]
      .filter(Boolean).map(s=>s.trim().replace(/\s+/g,' '));
  };
  const excluded='nav,header,footer,aside,iframe,[aria-hidden=true],[inert]';
  const visible=node=>!!node?.getClientRects().length&&getComputedStyle(node).visibility==='visible';
""" + OPENER_CHECK + GALLERY_CONTROLS + r"""
  const describeTarget = node => {
    if(!node) return null;
    const r=node.getBoundingClientRect();
    const path=[];
    for(let n=node;n?.parentElement&&n!==document.body;n=n.parentElement) {
      path.unshift([...n.parentElement.children].indexOf(n));
    }
    return {tag:['A','BUTTON','INPUT','DIV','SPAN'].includes(node.tagName)?node.tagName:'OTHER',
      role:['button','link','combobox','tab'].includes(node.getAttribute('role'))?node.getAttribute('role'):null,
      rect:[r.x,r.y,r.width,r.height].map(Math.round), document_path:path,
      template_label_cue:namesOf(node).some(value=>/\btemplates?\b/i.test(value))};
  };
  const findGallery = () => [...root.querySelectorAll('*')].find(node=>
    visible(node) && /^select from existing templates(?: or)?$/i.test(
      [...node.childNodes].filter(n=>n.nodeType===3).map(n=>n.textContent).join(' ').trim()));
  let gallery=findGallery();
  const inGallery = node => {
    if(!gallery?.isConnected)gallery=findGallery();
    return !!gallery && root.contains(node) && !node.contains(gallery) &&
      Boolean(gallery.compareDocumentPosition(node)&Node.DOCUMENT_POSITION_FOLLOWING);
  };
  const search = node => node?.matches?.('input[type=search],input[type=text],input:not([type])') &&
    inGallery(node) && visible(node) && !node.closest(excluded+', [aria-disabled=true]') &&
    !node.matches(':disabled,[readonly]') && !['username','current-password','new-password','one-time-code'].includes(node.autocomplete) &&
    (galleryToolbarSearch(root,node) ||
     namesOf(node).some(label=>/^(?:search|find|filter)(?: for)? (?:by )?(?:sms )?templates?(?: (?:by )?(?:name|id))?$/i.test(label)));
  const browse = node => node.matches('button,a,[role=button]') && inGallery(node) && visible(node) &&
    !node.closest(excluded+', [aria-disabled=true],[formaction],a[target],a[download],a[ping]') &&
    !node.matches(':disabled') && !(node.form && node.type==='submit') &&
    (!node.closest('a[href]') || ['', '#', 'javascript:void(0)', 'javascript:void(0);']
      .includes(node.closest('a[href]').getAttribute('href').trim())) &&
    namesOf(node).some(label=>/^(?:next page|previous page|load more|show more templates)$/i.test(label)) &&
    !namesOf(node).some(label=>/\b(?:send|publish|activate|finish later|save|use|create|edit|delete)\b/i.test(label));
  const record = (type,detail={}) => {
    state.sequence++;
    if(state.events.length<1200)state.events.push({n:state.sequence,ms:Math.round(performance.now()-started),type,...detail});
  };
  const rejectionReasons = (event,node) => {
    const reasons=[];
    if(!event.isTrusted) reasons.push('UNTRUSTED_EVENT');
    if(event.button!==0||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey) reasons.push('GESTURE_NOT_PRIMARY_CLICK');
    if(!node) return [...reasons,'NO_ACTIONABLE_TARGET'];
    if(!root.isConnected || !root.contains(node) || location.href!==initialURL) return [...reasons,'OUTSIDE_STAGE'];
    if(search(node)||browse(node)||gallerySearchToggle(root)===node||galleryCardMenu(root,node))return reasons;
    if(state.opened.length) reasons.push('OPEN_LIMIT');
    const blocker=openerCheck(node,'template');
    if(blocker) reasons.push(blocker);
    return reasons;
  };
  const block=event=>{event.preventDefault();event.stopImmediatePropagation();};
  const handle=event=>{
    const node=candidate(event);
    const reasons=rejectionReasons(event,node);
    if(reasons.length){
      if(event.type==='click') state.denied++;
      if(['pointerdown','click'].includes(event.type) && state.rejections.length<64)
        state.rejections.push({event:event.type,target:describeTarget(node),reasons});
      block(event);
    }
    if(event.type==='click') {
      const intent=node && search(node)?'search_focus':node && browse(node)?'gallery_browse':
        node && gallerySearchToggle(root)===node?'gallery_search_open':
        node && galleryCardMenu(root,node)?'gallery_card_menu':'picker_open';
      const exclusions=node ? ['[disabled]','[aria-disabled=true]','[data-create]','[data-template-id]',
        '[role=option]','[role=menuitem]','[formaction]','[aria-hidden=true]','[inert]']
        .filter(rule=>!!node.closest(rule)) : [];
      record('click',{intent,allowed:!reasons.length,reasons,target:describeTarget(node),
        exclusion_flags:exclusions,point:[event.clientX,event.clientY]});
      if(!reasons.length&&intent==='picker_open'){
        state.opened.push(node);
        state.openedTargets.push(describeTarget(node));
      }
    }
  };
  for(const name of ['pointerdown','pointerup','mousedown','mouseup','click','dblclick','auxclick','contextmenu'])
    listen(name,handle,{passive:false});
  for(const name of ['paste','drop','submit'])
    listen(name,block,{passive:false});
  listen('change',event=>{if(!search(event.target))block(event);});
  listen('keydown',event=>{
    if(event.key==='Enter' && search(event.target) && [settings.name,settings.id].includes(event.target.value)){
      record('search_commit',{exact_name:event.target.value===settings.name,exact_id:event.target.value===settings.id,
        target:describeTarget(event.target)});
      return;
    }
    const neutral = !event.target?.closest?.('input,textarea,select,[contenteditable],[role=combobox],button,a');
    if((!search(event.target) && (!neutral ||
         !['ArrowDown','ArrowUp','PageDown','PageUp','Home','End','Escape'].includes(event.key))) ||
       ['Enter','Tab'].includes(event.key))block(event);
  });
  listen('beforeinput',event=>{
    const node=event.target;
    if(!event.isTrusted || !search(node))return block(event);
    if(event.inputType.startsWith('delete'))return;
    if(event.inputType!=='insertText'||typeof event.data!=='string')return block(event);
    const next=node.value.slice(0,node.selectionStart??node.value.length)+event.data+
      node.value.slice(node.selectionEnd??node.value.length);
    if(![settings.name,settings.id].some(value=>value.toLowerCase().startsWith(next.toLowerCase())))block(event);
  });
  listen('input',event=>{
    if(search(event.target))record('search_input',{exact_name:event.target.value===settings.name,
      exact_id:event.target.value===settings.id,target:describeTarget(event.target)});
  });
  listen('scroll',event=>{
    const target=event.target;
    if(target===document||root.contains(target))
      record('scroll',{page:[scrollX,scrollY],nested:target===document?null:[target.scrollLeft,target.scrollTop],
        target:target===document?null:describeTarget(target)});
  },{passive:true});
  listen('pointermove',event=>{
    const next=candidate(event) || event.target;
    if(event.isTrusted&&next instanceof Element&&root.contains(next)&&state.pointed!==next) {
      state.pointed=next;
      if(namesOf(next).some(value=>value===settings.name))record('approved_name_hover',{target:describeTarget(next)});
    }
  },{passive:true});
  window.__netcoreContentDemonstration=state;
  return true;
})"""


async def capture_regions(executor, document, scope, scope_identity, *, directory, checkpoint):
    facts, current = await executor.snapshot()
    if current != document or await observed_node(executor.browser, scope) != scope_identity:
        raise V2Stop('SMS_DIAGNOSTIC_DOCUMENT_CHANGED', owner='browser', unsafe=True)
    # An open modal may hide the form from stage recognition. Retain only the
    # same independently identified form in the same protected document.
    settings = {'scope': scope, 'name': executor.payload.template, 'id': str(executor.payload.template_id)}
    raw = await executor.browser.page.evaluate(STAGE_REGIONS + '(' + json.dumps(settings) + ')')
    if not raw or await executor.protect() != document:
        raise V2Stop('SMS_DIAGNOSTIC_SCOPE_CHANGED', owner='browser', unsafe=True)
    captured = []
    for region in raw.pop('regions'):
        selector = region.pop('selector')
        if region['kind'] in {'recognized_content_form', 'visible_form', 'visible_overlay',
                              'operator_open_target', 'operator_pointed_target'} or any(
                row['template_label_cue'] or row['approved_name_match'] for row in region['candidates']):
            try:
                ax, _ = await executor.stage_discovery({**facts, 'discovery_anchor': selector}, document, semantic=True)
                region.update(accessibility=ax.get('accessibility', []),
                              accessibility_gap=ax.get('accessibility_gap'))
            except V2Stop as error:
                if error.unsafe:
                    raise
                region['accessibility_gap'] = error.code
        captured.append((selector, region))
    if directory:
        focused = sorted(captured, key=lambda item: (
            item[1]['kind'] in {'visible_overlay', 'operator_open_target'},
            any(row['template_label_cue'] or row['approved_name_match'] for row in item[1]['candidates']),
            item[1]['kind'] in {'visible_form', 'recognized_content_form'}), reverse=True)
        for index, (selector, region) in enumerate(
                [(selector, region) for selector, region in focused if region['shape']['viewport_overlap']][:2], 1):
            name = f'content-{checkpoint}-{index}'
            crop = await save_teacher_crop(executor, directory, executor.teacher_crops,
                                           name, selector, allow_paint_isolation=True)
            region['image_checkpoint'] = name if crop else None
    if await executor.protect() != document:
        raise V2Stop('SMS_DIAGNOSTIC_DOCUMENT_CHANGED', owner='browser', unsafe=True)
    return {**raw, 'regions': [region for _, region in captured]}


async def run_content_diagnostic(run, executor, directory):
    from modules.sms.skill import _atomic_write

    if not executor.content_diagnostic_ready():
        raise V2Stop('SMS_CONTENT_DIAGNOSTIC_PREREQUISITES_UNVERIFIED', owner='recognition')
    browser = executor.browser
    document = await executor.protect()
    facts, current = await executor.snapshot()
    if current != document or not all(facts['fields'].get(field, {}).get('matched') is True
                                      for field in ('channel', 'sender_id', 'custom_domain')):
        raise V2Stop('SMS_CONTENT_DIAGNOSTIC_PREREQUISITES_UNVERIFIED', owner='recognition')
    scope = facts.get('observation_anchor')
    if not scope:
        raise V2Stop('SMS_DIAGNOSTIC_SCOPE_UNAVAILABLE', owner='recognition')
    scope_identity = await observed_node(browser, scope)
    stage_scope = facts.get('discovery_anchor') or scope
    stage_scope_identity = await observed_node(browser, stage_scope)
    path = directory / 'sms-content-diagnostic.json'
    report = {'status': 'SMS_CONTENT_DIAGNOSTIC_IN_PROGRESS', 'checkpoints': {}, 'handoff': 'NOT_OFFERED',
              'autonomous_success': False, 'selected': False}

    def save():
        _atomic_write(path, (json.dumps(browser.trace.redact_agent(report), indent=2) + '\n').encode('utf-8'))

    async def checkpoint(name, attribution):
        print(f'[CONTENT DIAGNOSTIC] Capturing {name}.', flush=True)
        report['checkpoints'][name] = {'attribution': attribution, **await capture_regions(
            executor, document, scope, scope_identity, directory=directory, checkpoint=name)}
        save()

    try:
        await checkpoint('baseline', 'observer')
        if await executor.protect() != document:
            raise V2Stop('SMS_DIAGNOSTIC_DOCUMENT_CHANGED', owner='browser', unsafe=True)
        console = run.console(browser)
        print('[CONTENT DIAGNOSTIC] The Campaign Doer has stopped. Review the console checkpoint.', flush=True)
        report['handoff'] = await console.confirm_sms_content_demonstration(90)
        save()
        if report['handoff'] == 'yes':
            if (await executor.protect() != document
                    or await observed_node(browser, stage_scope) != stage_scope_identity
                    or not await browser.page.evaluate(DEMONSTRATION_GUARD + '(' + json.dumps({
                        'scope': stage_scope, 'name': executor.payload.template,
                        'id': str(executor.payload.template_id),
                    }) + ')')):
                raise V2Stop('SMS_DIAGNOSTIC_OPERATOR_GUARD_UNVERIFIED', owner='authorization', unsafe=True)
            async def sample_operator():
                last_sequence = 0
                samples = 0
                while True:
                    await asyncio.sleep(2)
                    if await executor.protect() != document:
                        raise V2Stop('SMS_DIAGNOSTIC_DOCUMENT_CHANGED', owner='browser', unsafe=True)
                    sample = await browser.page.evaluate('(()=>{const s=window.__netcoreContentDemonstration;'
                        'return s?{sequence:s.sequence,events:s.events}:null})()')
                    if sample and sample['sequence'] != last_sequence:
                        report['operator_interaction'] = sample
                        last_sequence = sample['sequence']
                        save()
                        if samples < 5:
                            samples += 1
                            step = f'operator-view-{samples}'
                            current, _ = await executor.snapshot()
                            template = current.get('fields', {}).get('template', {})
                            state = template.get('binding_checks', {})
                            inventory = hashlib.sha256(json.dumps(template.get('gallery_ids', [])).encode()).hexdigest()
                            crop = await save_teacher_crop(executor, directory, executor.teacher_crops,
                                                           step, stage_scope, stage_view=True)
                            report['checkpoints'][step] = {
                                'attribution': 'operator_assisted', 'interaction_sequence': last_sequence,
                                'template_binding': state, 'gallery_inventory_sha256': inventory,
                                'image_checkpoint': step if crop else None,
                            }
                            save()

            sampling = asyncio.create_task(sample_operator())
            console_wait = asyncio.create_task(console.confirm_sms_content_demonstration(600, done=True))
            try:
                completed, _ = await asyncio.wait({sampling, console_wait}, return_when=asyncio.FIRST_COMPLETED)
                if sampling in completed:
                    await sampling
                report['demonstration_confirmation'] = await console_wait
            finally:
                for task in (sampling, console_wait):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(sampling, console_wait, return_exceptions=True)
            report['operator_interaction'] = await browser.page.evaluate(
                '(()=>{const s=window.__netcoreContentDemonstration;'
                'return s?{sequence:s.sequence,events:s.events}:null})()')
            await checkpoint('operator', 'operator_assisted')
            latest, current = await executor.snapshot()
            if current != document:
                raise V2Stop('SMS_DIAGNOSTIC_DOCUMENT_CHANGED', owner='browser', unsafe=True)
            report['operator_template_binding'] = latest['fields'].get('template', {}).get('binding_checks', {})
        report['status'] = 'SMS_CONTENT_DIAGNOSTIC_CAPTURED'
    except Exception as error:
        report['status'] = getattr(error, 'code', 'SMS_CONTENT_DIAGNOSTIC_CAPTURE_FAILED')
        report['capture_gap'] = type(error).__name__
        if isinstance(error, V2Stop):
            raise
        raise V2Stop(report['status'], owner=getattr(error, 'owner', 'executor'),
                     unsafe=True) from error
    finally:
        save()
    return {'status': report['status'], 'file': path.name,
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'handoff': report['handoff'], 'autonomous_success': False}
