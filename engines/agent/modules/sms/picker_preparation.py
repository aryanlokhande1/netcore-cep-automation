"""Bind an explicitly named picker opener and its current read-only search surface."""

import json

from browser.observed_control import observed_node
from modules.whatsapp.contract import SetupStop, V2Stop


GALLERY_CONTROLS = r"""
const galleryText = value => String(value ?? '').replace(/\s+/g,' ').trim();
const galleryDirect = node => galleryText([...node.childNodes].filter(n=>n.nodeType===3)
  .map(n=>n.textContent).join(' '));
const galleryVisible = node => !!node?.getClientRects().length &&
  getComputedStyle(node).visibility==='visible' && !node.closest('nav,header,footer,aside,iframe,[inert],[aria-hidden=true]');
const galleryNames = node => [node.getAttribute('aria-label'),node.getAttribute('title'),galleryDirect(node),
  ...(node.getAttribute('aria-labelledby')||'').split(/\s+/).filter(Boolean)
    .map(id=>document.getElementById(id)?.textContent),
  galleryText(node.textContent).slice(0,120)]
  .map(galleryText).filter(Boolean);
const galleryControl = node => !!node?.matches('button,[role=button],a[href]') && galleryVisible(node) &&
  !node.matches(':disabled,[readonly]') && !node.closest('[disabled],[aria-disabled=true],[data-create],[formaction],a[target],a[download],a[ping]') &&
  !(node.type==='submit'&&node.form) && (!node.closest('a[href]') ||
  ['', '#', 'javascript:void(0)', 'javascript:void(0);'].includes(node.closest('a[href]').getAttribute('href').trim())) &&
  !galleryNames(node).some(name=>/\b(?:create|new|save|publish|activate|send|finish later|edit|duplicate|delete|use)\b/i.test(name));
const galleryIcon = node => !!node.querySelector('svg,i,mat-icon') ||
  /^(?:search|more_horiz|more_vert|[.\u2022\u2026\u22ee\u22ef]+)$/i.test(galleryText(node.textContent));
const galleryHeading = root => root && [...root.querySelectorAll('*')].find(node=>
  galleryVisible(node)&&/^select from existing templates(?: or)?$/i.test(galleryDirect(node)));
const galleryCategory = root => {
  if(!galleryHeading(root))return null;
  const nodes=[...root.querySelectorAll('*')].filter(node=>galleryVisible(node) &&
    /^category(?:\s*\(\d+\))?$/i.test(galleryDirect(node)));
  if(nodes.length!==1)return null;
  return nodes[0].closest('button,[role=button],[role=combobox]') || nodes[0];
};
const gallerySearchToggle = root => {
  const category=galleryCategory(root);
  if(!category)return null;
  const c=category.getBoundingClientRect();
  const controls=[...root.querySelectorAll('button,[role=button],a[href]')].filter(node=>{
    if(!galleryControl(node)||node.contains(category)||category.contains(node)||!galleryIcon(node))return false;
    const a=node.getBoundingClientRect(), gap=c.left-a.right;
    const names=galleryNames(node);
    return gap>=-2 && gap<=96 && Math.abs((c.top+c.bottom-a.top-a.bottom)/2)<=Math.max(a.height,c.height)/2 &&
      (!names.length || names.every(name=>/^(?:search(?: templates?)?|manage_search)$/i.test(name)));
  });
  return controls.length===1?controls[0]:null;
};
const galleryToolbarSearch = (root,node) => {
  const category=galleryCategory(root);
  if(!category||!galleryVisible(node))return false;
  const a=node.getBoundingClientRect(),c=category.getBoundingClientRect();
  return Math.abs((c.top+c.bottom-a.top-a.bottom)/2)<=Math.max(a.height,c.height) &&
    a.right>=c.left-500 && a.left<=c.right+96 &&
    (node.type==='search'||/^search$/i.test(node.getAttribute('placeholder')||''));
};
const galleryDots = (node,card,name) => {
  if(!galleryControl(node)||!card.contains(node)||!galleryIcon(node) ||
      (!node.hasAttribute('aria-expanded') && node.getAttribute('aria-haspopup')!=='menu'))return false;
  const n=node.getBoundingClientRect(),c=card.getBoundingClientRect(),label=name?.getBoundingClientRect();
  return n.right<=c.right+2 && c.right-n.right<=80 && n.top>=c.top-2 &&
    n.top-c.top<=72 && (!label || n.bottom<=label.top+4);
};
const galleryCardMenu = (root,node) => {
  const heading=galleryHeading(root);
  if(!heading||!root.contains(node)||!galleryControl(node))return false;
  for(let card=node.parentElement;card&&card!==root&&!card.contains(heading);card=card.parentElement){
    const ids=[...card.querySelectorAll('*')].filter(x=>galleryVisible(x)&&
      /^ID:\s*\d+\b/i.test(galleryDirect(x)||x.innerText||'') &&
      ![...x.children].some(child=>/^ID:\s*\d+\b/i.test(child.innerText||'')));
    if(ids.length>1)return false;
    if(ids.length===1&&galleryDots(node,card,ids[0]))return true;
  }
  return false;
};
"""


OPENER_CHECK = r"""
const openerCheck = (node, field) => {
  if (!node?.matches('button,a,[role=button],[role=combobox],[aria-haspopup]')) return 'NO_ACTIONABLE_TARGET';
  if (!visible(node) || node.closest(excluded+', [disabled],[aria-disabled=true],[data-create],[data-template-id],[role=option],[role=menuitem],[formaction]') ||
      node.matches(':disabled,[readonly]')) return 'EXCLUDED_TARGET';
  if (node.form && node.type==='submit') return 'FORM_SUBMISSION';
  if (node.matches('a[target],a[download],a[ping]') ||
      node.matches('a[href]') && !['','#','javascript:void(0)','javascript:void(0);'].includes(node.getAttribute('href').trim()))
    return 'NAVIGATIONAL_LINK';
  const names = namesOf(node);
  if (names.some(name=>/\b(?:create|new|add|delete|remove|save|publish|activate|send|finish later|manage|edit|import|export|download|use)\b/i.test(name)))
    return 'PROHIBITED_ACTION_LABEL';
  const noun = '(?:sms )?'+field+'s?';
  const intent = new RegExp('^(?:(?:click here to |click to )?(?:choose|select|open|view|browse|show|change|pick|search)(?: from)? (?:the |an? |existing )*)?'+noun+'(?: (?:library|picker|selection|list))?$', 'i');
  return names.some(name=>intent.test(name)) ? null : 'PICKER_OPENER_PURPOSE_UNVERIFIED';
};
"""

PICKER_SURFACE = r"""(s=>{
  const excluded='nav,header,footer,aside,iframe,[inert],[aria-hidden=true]';
  const visible=node=>!!node?.getClientRects().length && getComputedStyle(node).visibility==='visible' && !node.closest(excluded);
  const norm=value=>String(value??'').trim().replace(/\s+/g,' ');
  const namesOf=node=>[node.getAttribute('aria-label'),node.getAttribute('title'),node.getAttribute('placeholder'),
    ...(node.getAttribute('aria-labelledby')||'').split(/\s+/).map(id=>document.getElementById(id)?.textContent),
    node.textContent].map(norm).filter(Boolean);
  const one=q=>{const nodes=q?document.querySelectorAll(q):[];return nodes.length===1?nodes[0]:null};
  const path=node=>{
    const parts=[];
    for(let n=node;n&&n!==document.body;n=n.parentElement){
      const siblings=[...n.parentElement.children].filter(child=>child.localName===n.localName);
      parts.unshift(CSS.escape(n.localName)+':nth-of-type('+(siblings.indexOf(n)+1)+')');
    }
    return 'body > '+parts.join(' > ');
  };
""" + OPENER_CHECK + GALLERY_CONTROLS + r"""
  const scope=one(s.scope), opener=one(s.opener), target=one(s.target);
  if (s.checkOpener) {
    const blocker = !scope?.contains(target) ? 'OUTSIDE_STAGE' : gallerySearchToggle(scope)===target ? null : openerCheck(target,s.field);
    if(blocker) return {blocker};
    const r=target.getBoundingClientRect();
    const left=Math.max(0,r.left), top=Math.max(0,r.top), right=Math.min(innerWidth,r.right), bottom=Math.min(innerHeight,r.bottom);
    return {blocker:right>left&&bottom>top&&target.contains(document.elementFromPoint((left+right)/2,(top+bottom)/2)) ?
      null : 'PICKER_OPENER_HIT_TARGET_UNVERIFIED'};
  }
  const popupShape='[role=dialog],[role=listbox],[role=region],[role=tabpanel],dialog[open],form,section';
  const searchName=new RegExp('^(?:search|find|filter)(?: (?:for )?(?:sms )?'+s.field+'s?(?: (?:by )?(?:name|id))?)?$', 'i');
  const namedSearch=new RegExp('^(?:search|find|filter) (?:for )?(?:sms )?'+s.field+'s?(?: (?:by )?(?:name|id))?$', 'i');
  const purpose=new RegExp('^(?:(?:choose|select|browse|search) (?:an? |existing )*)?(?:sms )?'+s.field+'s?(?: (?:library|picker|selection|list))?$', 'i');
  const searches=region=>[...region.querySelectorAll('input[type=search],input[type=text],input:not([type])')]
    .filter(node=>visible(node) && !node.matches(':disabled,[readonly]') && !node.closest('[aria-disabled=true]') &&
      !['username','current-password','new-password','one-time-code'].includes(node.autocomplete));
  const named=region=>[region,...region.querySelectorAll('h1,h2,h3,h4,[role=heading]')].some(node=>
    visible(node) && namesOf(node).some(name=>purpose.test(name))) ||
    searches(region).some(node=>namesOf(node).some(name=>namedSearch.test(name)));
  const links=new Set(opener ? ['aria-controls','aria-owns'].flatMap(key=>
    (opener.getAttribute(key)||'').split(/\s+/).filter(Boolean)) : []);
  const linked=[...links].map(id=>one('#'+CSS.escape(id))).filter(region=>visible(region)&&region!==opener&&
    !region.contains(opener)&&region.matches(popupShape));
  const portals=document.querySelectorAll('[role=dialog],[role=listbox],dialog[open]');
  const semantic=[...new Set([...(scope?.querySelectorAll(popupShape)||[]),...portals])].filter(region=>
    visible(region) && !region.contains(opener) && named(region));
  const surfaces=[...new Set([...linked,...semantic])];
  if(!s.picker) {
    return surfaces.slice(0,13).map(region=>({selector:path(region), linked:linked.includes(region),
      portal:region.matches('[role=dialog],[role=listbox],dialog[open]')}));
  }
  const picker=one(s.picker);
  if (!visible(picker) || !surfaces.includes(picker)) return null;
  const inputs=searches(picker).filter(node=>node.type==='search'||node.getAttribute('role')==='searchbox'||
    namesOf(node).some(name=>searchName.test(name)));
  return {search_count:inputs.length, search:inputs.length===1?path(inputs[0]):null,
    search_exact:inputs.length===1&&inputs[0].value===s.expected};
})"""


async def picker_probe(executor, **settings):
    config = {'field': 'template', 'expected': executor.payload.template, **settings}
    return await executor.browser.page.evaluate(PICKER_SURFACE + '(' + json.dumps(config) + ')')


async def current_picker(executor, document):
    binding = executor.template_picker
    if not binding or binding['document'] != document:
        return None
    selector = binding['selector']
    result = await picker_probe(executor, scope=binding['scope'], opener=binding['opener'], picker=selector)
    if result is None:
        return None
    try:
        current = await observed_node(executor.browser, selector)
    except SetupStop as error:
        if error.code != 'CONTROL_IDENTITY_NOT_UNIQUE':
            raise
        return None
    if current != binding['identity'] or await executor.protect() != document:
        raise V2Stop('SMS_PICKER_OWNERSHIP_CHANGED', owner='browser', unsafe=True)
    return {**result, **binding}
