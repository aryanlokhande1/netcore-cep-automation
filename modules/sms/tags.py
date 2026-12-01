"""Read-only inspection of the Add tags region proven by the SMS Setup scope."""

import json

from browser.observed_control import observed_node
from modules.whatsapp.contract import V2Stop
from modules.whatsapp.observation import TAG_CHIP_HELPERS


TAG_POPUP_TARGET = r'''(s=>{
''' + TAG_CHIP_HELPERS + r'''
 const popup=document.querySelector(s.popup);
 if(!chipVisible(popup))return {status:'OUTSIDE_POPUP'};
 const selector=node=>{
   const path=[];
   for(let n=node;n!==popup;n=n.parentElement){
     path.unshift(':nth-child('+([...n.parentElement.children].indexOf(n)+1)+')');
   }
   return s.popup+' > '+path.join(' > ');
 };
 // The bound row keeps accessibility visibility; a decorative contained glyph
 // needs visual actionability only (see tagActionWithinRow).
 const safe=(n,row)=>(chipVisible(n)||chipVisible(row)&&tagActionWithinRow(row,n))&&
   !n.closest('a,[href],[formaction],[data-create],[data-select2-tag]')&&!n.matches(':disabled,[type=submit]');
 const result=(row,action)=>({status:'EXACT_ADD',row:selector(row),target:selector(action)});
 if(s.method==='dom'){
   // Start from visible exact text, independent of role=option and AX projection.
   const nodes=[...popup.querySelectorAll('*')];
   if(nodes.length>1200)return {status:'SCAN_LIMIT'};
   const labels=nodes.filter(n=>chipVisible(n)&&collectChipLabel(n,null)===s.value);
   const leaves=labels.filter(n=>!labels.some(child=>n!==child&&n.contains(child)));
   if(leaves.length!==1)return {status:'UNVERIFIED'};
   const candidates=new Map();
   for(const label of leaves){
     for(let row=label.parentElement;row!==popup;row=row.parentElement){
       const chip=chipParts(row,'+');
       if(chip.label!==s.value||!chip.action||chip.glyph.contains(label))continue;
       const action=chip.action===row?chip.glyph:chip.action;
       if(safe(action,row)&&!action.contains(label))candidates.set(action,row);
       break;
     }
   }
   if(candidates.size!==1)return {status:'UNVERIFIED'};
   const [action,row]=candidates.entries().next().value;
   return result(row,action);
 }
 const hit=document.elementFromPoint(s.x,s.y);
 if(!hit||hit===popup||!popup.contains(hit))return {status:'OUTSIDE_POPUP'};
 // Inspect the pointed item's local ancestors independently of option enumeration.
 for(let row=hit;row!==popup;row=row.parentElement){
   const chip=chipParts(row,'+');
   if(!chip.action||!(chip.action===hit||chip.action.contains(hit)))continue;
   if(chip.label===s.value){
     const action=chip.action===row?chip.glyph:chip.action;
     if(action===row||!(action===hit||action.contains(hit)))continue;
     if(!safe(action,row))return {status:'UNVERIFIED'};
     return result(row,action);
   }
   if(chip.label.toLowerCase()===s.value.toLowerCase()&&chip.label!==s.value)
     return {status:'CASE_MISMATCH'};
 }
 return {status:'UNVERIFIED'};
})(ARGS)'''


def tag_popup_target(popup, value, *, point=None):
    arguments = {'popup': popup, 'value': value, 'method': 'dom'}
    if point:
        arguments.update(method='point', x=point[0], y=point[1])
    return TAG_POPUP_TARGET.replace('ARGS', json.dumps(arguments))


# Diagnostic listeners never prevent or synthesize events. They retain only
# approved-value comparisons and bounded widget structure, never customer text.
TAG_DIAGNOSTICS = r'''(s=>{
 const key=Symbol.for('netcore.sms.tag.diagnostics');
 window[key]?.close();
 const group=document.querySelector(s.group),grid=document.querySelector(s.grid),
       popup=document.querySelector(s.popup),target=document.querySelector(s.target),
       input=document.querySelector(s.input);
 if(!group?.contains(grid)||!group.contains(input)||!popup?.contains(target))return null;
 const visible=n=>!!n&&n.getClientRects().length>0&&getComputedStyle(n).visibility==='visible';
 const text=n=>String(n?.innerText??'').replace(/\s+/g,' ').trim();
 const shape=n=>({tag:n?.localName??null,role:['option','button','combobox','grid','row'].includes(n?.getAttribute('role'))?
   n.getAttribute('role'):null});
 const state=()=>{
   const chips=[...group.querySelectorAll('mat-chip-grid mat-chip-row,mat-chip-grid mat-chip,mat-chip-grid mat-chip-option')].filter(visible);
   return {selected_chip_count:chips.length,grid_connected:grid.isConnected,
     exact_visible_label_count:chips.filter(chip=>{
       const labels=[...chip.querySelectorAll('.mat-mdc-chip-action-label,.mdc-evolution-chip__text-label')].filter(visible);
       return labels.length?labels.every(n=>text(n)===s.value):text(chip)===s.value;
     }).length,popup_visible:visible(popup),expanded:input.getAttribute('aria-expanded')==='true',
     query_matches_payload:input.value===s.value};
 };
 const history=[state()];let truncated=false;
 const sample=()=>{
   const now=state();if(JSON.stringify(now)===JSON.stringify(history.at(-1)))return;
   if(history.length<16)history.push(now);else truncated=true;
 };
 const clicks=[];
 const click=event=>{
   if(!popup.contains(event.target))return;
   if(clicks.length<2)clicks.push({...shape(event.target),bound_target_hit:target===event.target||target.contains(event.target),
     target_is_row:target.getAttribute('role')==='option',x:Math.round(event.clientX),y:Math.round(event.clientY),trusted:event.isTrusted});
 };
 const observer=new MutationObserver(sample);
 observer.observe(group,{childList:true,subtree:true,characterData:true,attributes:true,
   attributeFilter:['aria-selected','aria-expanded','class','hidden']});
 window.addEventListener('click',click,true);
 const close=()=>{sample();observer.disconnect();window.removeEventListener('click',click,true);
   delete window[key];return {states:history,clicks,truncated};};
 window[key]={close};
 return {...shape(target),target_is_row:target.getAttribute('role')==='option'};
})(ARGS)'''


async def begin_tag_diagnostics(executor, facts, document, target):
    tag = facts['fields']['tag']
    selectors = [tag[key] for key in ('selector', 'group', 'grid', 'popup')] + [target]
    identities = {selector: await observed_node(executor.browser, selector) for selector in selectors}
    if await executor.protect() != document:
        raise V2Stop('SMS_TAG_EVIDENCE_CHANGED', owner='browser', unsafe=True)
    config = dict(input=tag['selector'], group=tag['group'], grid=tag['grid'], popup=tag['popup'],
                  target=target, value=executor.payload.tag)
    shape = await executor.browser.page.evaluate(TAG_DIAGNOSTICS.replace('ARGS', json.dumps(config)))
    if await executor.protect() != document or any([
            await observed_node(executor.browser, selector) != identity for selector, identity in identities.items()]):
        raise V2Stop('SMS_TAG_EVIDENCE_CHANGED', owner='browser', unsafe=True)
    if shape is None:
        raise V2Stop('SMS_TAG_DIAGNOSTIC_TARGET_UNBOUND', owner='recognition')
    executor.tag_diagnostic_document = document
    executor.browser.trace.agent_event('sms_tag_selection_evidence', role='observer', stage='setup', field='tag',
        checkpoint='before_dispatch', dispatch_status='NOT_DISPATCHED', target_identity={**shape,
            'backend_node_id': identities[target][-1]}, predicate='EXACT_OWNED_SELECTED_CHIP',
        binding_checks={**facts.get('tag_checks', {}), 'query_matches_payload': tag.get('query_matches_payload'),
                        'selected_count': tag.get('selected_count')})


async def finish_tag_diagnostics(executor):
    document = getattr(executor, 'tag_diagnostic_document', None)
    if document is None:
        return
    executor.tag_diagnostic_document = None
    if await executor.protect() != document:
        raise V2Stop('SMS_TAG_EVIDENCE_CHANGED', owner='browser', unsafe=True)
    try:
        history = await executor.browser.page.evaluate(
            "window[Symbol.for('netcore.sms.tag.diagnostics')]?.close() ?? null")
    except (V2Stop, PermissionError):
        raise
    except Exception as error:
        history = None
        gap = getattr(error, 'code', type(error).__name__)
    else:
        gap = 'SMS_TAG_TRANSIENT_HISTORY_UNAVAILABLE' if history is None else None
    if await executor.protect() != document:
        raise V2Stop('SMS_TAG_EVIDENCE_CHANGED', owner='browser', unsafe=True)
    executor.browser.trace.agent_event('sms_tag_selection_evidence', role='observer', stage='setup', field='tag',
        checkpoint='after_dispatch', dispatch_status=(getattr(executor, 'tag_dispatch', None) or {}).get('dispatch_status', 'NOT_DISPATCHED'),
        tag_history=history, diagnostic_gap=gap)


TAG_REGION = r'''(rootSelector => {
 const root=document.querySelector(rootSelector);
 if(!root) return {anchor_count:0, controls:[], region:null};
 const norm=v=>String(v??'').replace(/\s+/g,' ').trim().replace(/[\s:*]+$/g,'').toLowerCase();
 const visible=n=>!!n&&n.getClientRects().length>0&&getComputedStyle(n).visibility==='visible'&&!n.closest('[aria-hidden=true],[inert]');
 const labelText=l=>[...l.childNodes].filter(n=>!n.matches?.('input,select,textarea,button')).map(n=>n.textContent).join(' ');
 const label=n=>norm(n.getAttribute('aria-label')||n.getAttribute('placeholder')||
  [...(n.labels||[])].map(labelText).join(' ')||n.getAttribute('title')||
  (n.matches('label,mat-label')?labelText(n):n.innerText));
 const action='input,select,button,[role=combobox],[role=button],[role=textbox],[contenteditable=true],[tabindex="0"]';
 const leads=[...root.querySelectorAll('label,mat-label,span,div,p,'+action)].filter(n=>visible(n)&&label(n)==='add tags');
 const leaf=leads.filter(n=>!leads.some(m=>m!==n&&n.contains(m)));
 const selector=n=>{
   const parts=[];
   for(let el=n;el&&el!==document.body;el=el.parentElement){
     const siblings=[...el.parentElement.children].filter(m=>m.localName===el.localName);
     parts.unshift(CSS.escape(el.localName)+':nth-of-type('+(siblings.indexOf(el)+1)+')');
   }
   return 'body > '+parts.join(' > ');
 };
 if(leaf.length!==1)return {anchor_count:leaf.length,controls:[],region:null};
 const marker=leaf[0];
 const tags=new Set(['label','mat-label','span','div','input','button','select','mat-form-field','mat-select',
    'mat-chip-list','mat-chip-grid','mat-chip-listbox','ng-select','tag-input','ul','li']);
 const role=new Set(['combobox','button','textbox','listbox','option','searchbox','group','none','presentation']);
 const tag=n=>tags.has(n.localName)?n.localName:n.localName.includes('-')?'custom_element':'other';
 const describe=n=>({tag:tag(n),role:role.has(n.getAttribute('role'))?n.getAttribute('role'):null,
     type:['text','search','button','select-one','select-multiple'].includes(n.type)?n.type:null,
     disabled:n.matches(':disabled')||!!n.closest('[aria-disabled=true]'), readonly:n.readOnly===true,
     offers_dropdown:n.getAttribute('aria-haspopup')==='listbox'||n.getAttribute('aria-haspopup')==='true',
     owns_popup:!!(n.getAttribute('aria-controls')||n.getAttribute('aria-owns')),
     exact_label:label(n)==='add tags'});
 const nearby='mat-select,mat-chip-grid,mat-chip-list,mat-chip-listbox,ng-select,tag-input,[aria-haspopup],[tabindex]';
 let region=marker, controls=[];
 const nearby_controls=[];
 for(let depth=0,n=marker;n&&n!==root&&root.contains(n)&&depth<6;depth++,n=n.parentElement){
   const candidates=[n,...n.querySelectorAll(action+','+nearby)]
     .filter(m=>m.matches(action+','+nearby)&&visible(m));
   if(candidates.some(m=>['campaign name','next step'].includes(label(m)))||candidates.length>6)break;
   const actual=candidates.filter(m=>m.matches(action));
   if(!controls.length&&actual.length){region=n;controls=actual;}
   if(candidates.length)nearby_controls.push({ancestor_depth:depth,tag:tag(n),controls:candidates.map(describe)});
 }
 return {anchor_count:1, marker_tag:tag(marker), container_tag:tag(region), region:selector(region),
   controls:controls.map(describe), nearby_controls};
})(ROOT_SELECTOR)'''


async def inspect_tag_region(executor):
    facts, doc = await executor.snapshot()
    root = facts['observation_anchor']
    if executor.stage != 'setup' or not facts['stage_visible'] or not facts['scope_available'] or not root:
        return {'complete': False, 'reason': 'SMS_SETUP_SCOPE_UNVERIFIED', 'controls': []}, None
    browser = executor.browser
    root_identity = await observed_node(browser, root)
    candidate = facts.get('tag_candidate') or {}
    candidate_ids = {selector: await observed_node(browser, selector) for selector in candidate.values() if selector}
    dom = await browser.page.evaluate(TAG_REGION.replace('ROOT_SELECTOR', json.dumps(root)))
    region = dom.pop('region')
    identity = await observed_node(browser, region) if region else root_identity
    tree = await browser.guard.send('Accessibility.queryAXTree', {'backendNodeId': identity[-1]}, identity[1])
    popup = facts['fields'].get('tag', {}).get('popup')
    popup_identity = await observed_node(browser, popup) if popup else None
    dom_target = await browser.page.evaluate(tag_popup_target(popup, executor.payload.tag)) if popup else {}
    popup_tree = (await browser.guard.send('Accessibility.queryAXTree',
                  {'backendNodeId': popup_identity[-1]}, popup_identity[1])) if popup_identity else {}
    if (await executor.protect() != doc
            or popup and await observed_node(browser, popup) != popup_identity or await observed_node(browser, root) != root_identity
            or region and await observed_node(browser, region) != identity):
        raise V2Stop('SMS_TAG_EVIDENCE_CHANGED', owner='browser', unsafe=True)
    binding_checks = dict(facts.get('tag_checks') or {})
    if candidate_ids:
        current_ids = {selector: await observed_node(browser, selector) for selector in candidate_ids}
        binding_checks['target_fresh'] = current_ids == candidate_ids
        if not binding_checks['target_fresh']:
            raise V2Stop('SMS_TAG_EVIDENCE_CHANGED', owner='browser', unsafe=True)
    allowed = {'combobox', 'button', 'textbox', 'listbox', 'option', 'searchbox', 'StaticText', 'LabelText', 'generic'}
    roles = {node.get('role', {}).get('value') for node in tree.get('nodes', ()) if not node.get('ignored')
             and str(node.get('name', {}).get('value', '')).strip().lower() == 'add tags'}
    tag = facts['fields'].get('tag', {})
    binding = tag.get('widget') if tag.get('enabled') else None
    return {'complete': bool(region), **dom, 'exact_label_ax_roles': sorted(roles & allowed),
            'binding_checks': binding_checks,
            'scoped_dom_exact_add': dom_target.get('status') == 'EXACT_ADD',
            'owned_popup_accessibility': {
                'captured': popup_identity is not None,
                'option_count': sum(node.get('role', {}).get('value') == 'option' and not node.get('ignored')
                                    for node in popup_tree.get('nodes', ())),
                'exact_label_roles': sorted({node.get('role', {}).get('value') for node in popup_tree.get('nodes', ())
                    if not node.get('ignored') and node.get('role', {}).get('value') in allowed
                    and str(node.get('name', {}).get('value', '')).strip() == executor.payload.tag}),
            },
            'binding_kind': binding, 'native_binding_found': binding == 'native_select',
            'owned_exact_option_visible': bool(tag.get('option', {}).get('enabled')),
            'selected_tag_matches_payload': tag.get('matched') is True}, region
