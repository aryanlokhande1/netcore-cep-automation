"""Shared generic browser capabilities for payload-driven campaign Doers.

One channel-agnostic tool layer: observation, discovery, inspection, screenshots
and bounded interaction over the owned protected document. Channels supply a
small adapter (``capability_*`` methods) for protection, write dispatch with
persistence claims, independent readback, approved texts and privacy-checked
pixels. The layer decides nothing about field order; the Doer chooses the
procedure and the channel Observer verifies the outcome.

Safety is layered rather than name-denylist only: authorization and the
protected document are checked before every write; text entry is limited to
approved payload renderings; interaction is limited to the campaign work area
and its overlays; stage transitions go through the channel's verified advance
tool; commit/out-of-scope controls are refused at the action boundary; and the
channel re-verifies the protected document and route after every dispatch.
"""

import asyncio
import base64
import hashlib
import json
import re
from collections import OrderedDict
from dataclasses import dataclass, field as dataclass_field
from time import monotonic
from typing import Literal
from uuid import uuid4

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict, Field, create_model

from browser.observed_control import observed_node, protected_document
from modules.whatsapp.contract import SetupStop, V2Stop


READ_TOOLS = frozenset({'browser_observe', 'browser_inspect', 'browser_screenshot', 'browser_scroll', 'browser_wait'})
WRITE_TOOLS = frozenset({'browser_click', 'browser_type', 'browser_select', 'browser_hover', 'browser_key', 'browser_pointer'})
TOOLS = READ_TOOLS | WRITE_TOOLS
ALLOWED_KEYS = ('Enter', 'Tab', 'Shift+Tab', 'Escape', 'ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight',
                'Home', 'End', 'PageUp', 'PageDown', 'Backspace', 'Delete', 'Space', 'Control+A')
# Button-like controls whose accessible name matches these are outside every
# campaign-creation scope. Stage transitions are routed to the channel's
# verified advance tool. Approved payload values are exempt (e.g. "Send later").
FORBIDDEN_CONTROL = (r'\b(publish|activate|launch|send|schedule campaign|save|draft|finish later|delete|discard|archive|'
                     r'duplicate|create|edit|approve|submit|export|import|upload|download|log ?out|sign ?out|settings|'
                     r'confirm schedule|finally schedule)\b|^schedule$')
# Inside a field's browse region, these control names commit a value and need the exact owned commit target.
COMMIT_CONTROL = r'\b(use|select|choose|apply|done|confirm|ok|add|insert|attach)\b'
TRANSITION_CONTROL = (r'\b(next step|save (and|&) preview|previous step)\b|'
                      r'^(next|preview|continue|back|previous|prev)\b(?!\s+(month|page)\b)')
MAX_REFS = 800
# Structural vocabulary the inventory emits (never page text).
KINDS = frozenset({'control', 'editable', 'label', 'icon', 'focusable', 'clickable', 'heading', 'message', 'text',
                   'scrollable'})
ICON_HINTS = frozenset({'expand', 'search', 'filter', 'more', 'close', 'next', 'previous', 'add', 'edit', 'delete',
                        'calendar', 'time', 'check', 'menu', 'refresh', 'settings', 'copy', 'view', 'sort', 'upload',
                        'download', 'info'})
EXPLORATION_TOOLS = ('browser_scroll', 'browser_screenshot', 'browser_hover', 'browser_wait')
# Read-only results that add no evidence: an identical observation/inspection of an unchanged page, or a
# scroll that moved nothing. Live cefbef90 spent over two minutes of the Doer budget on these.
NO_EVIDENCE_OUTCOMES = frozenset({'unchanged', 'did_not_move'})
NO_EVIDENCE_LIMIT = 6  # per page-state epoch; distinct new observations and any page change reset it
OBSERVE_TOOLS = frozenset({'browser_observe'})
PAGE_CHANGE_OUTCOMES = frozenset({'changed', 'moved'})
IMAGE_SECONDS = 30


@dataclass(frozen=True)
class ChannelContract:
    """What a channel campaign must achieve; not an action-by-action script."""

    channel: str
    objective: str
    stages: tuple[tuple[str, tuple[str, ...], str], ...]
    field_hints: dict = dataclass_field(default_factory=dict)
    verification: str = ''
    boundary: str = ''

    def render(self, payload):
        lines = [f'Channel: {self.channel}. Objective: {self.objective}', 'Stages in application order:']
        for stage, fields, completion in self.stages:
            described = ', '.join(f'{name} = {json.dumps(payload.get(name))}'
                                  + (f' (UI label: {self.field_hints[name]})' if name in self.field_hints else '')
                                  for name in fields)
            lines.append(f'- {stage}: {described or "no payload fields"}. Complete when: {completion}')
        lines += [f'Verification: {self.verification}', f'Boundary: {self.boundary}']
        return '\n'.join(lines)


HELPERS = r'''
 const norm = v => String(v ?? '').replace(/\s+/g, ' ').trim();
 const cut = (v, n=80) => { v = norm(v); return v.length > n ? v.slice(0, n - 1) + '…' : v; };
 const OVERLAY = '.cdk-overlay-container,[role=dialog],[role=listbox],[role=menu],[role=tooltip],mat-dialog-container';
 const CHROME = 'nav,header,aside,footer,[role=navigation],[role=banner],[role=contentinfo]';
 const BUTTONLIKE = 'button,a[href],[role=button],[role=link],[role=menuitem],input[type=submit],input[type=button]';
 const ROLES = new Set(['button','link','checkbox','radio','switch','tab','option','menuitem','menuitemcheckbox',
   'menuitemradio','combobox','listbox','textbox','searchbox','spinbutton','slider','treeitem','gridcell']);
 const visible = n => { if (!n || !n.getClientRects().length) return false; const s = getComputedStyle(n);
   if (s.visibility !== 'visible' || Number(s.opacity) === 0) return false;
   const r = n.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
 const implicitRole = n => { const t = n.localName, ty = (n.getAttribute('type') || '').toLowerCase();
   if (t === 'a' && n.hasAttribute('href')) return 'link'; if (t === 'button') return 'button';
   if (t === 'select') return n.multiple ? 'listbox' : 'combobox'; if (t === 'textarea') return 'textbox';
   if (t === 'input') { if (['button','submit','reset','image'].includes(ty)) return 'button';
     if (ty === 'checkbox') return 'checkbox'; if (ty === 'radio') return 'radio'; if (ty === 'range') return 'slider';
     if (ty === 'number') return 'spinbutton'; if (ty === 'search') return 'searchbox'; return 'textbox'; }
   if (t === 'option') return 'option'; if (/^h[1-6]$/.test(t)) return 'heading'; if (t === 'label') return 'label';
   return null; };
 const role = n => (n.getAttribute('role') || '').split(' ')[0] || implicitRole(n);
 const byIds = ids => ids.split(/\s+/).map(id => document.getElementById(id)).filter(Boolean)
   .map(x => x.innerText || x.textContent).join(' ');
 const CONTAINERS = new Set(['listbox','menu','dialog','radiogroup','tablist','grid','tree','group','list','region','form']);
 const fullName = n => norm(n.getAttribute('aria-label') ||
   (n.getAttribute('aria-labelledby') && byIds(n.getAttribute('aria-labelledby'))) ||
   (n.labels && n.labels.length ? [...n.labels].map(l => l.innerText).join(' ') : '') ||
   (['input','textarea','select'].includes(n.localName) ? (n.getAttribute('placeholder') || '') :
     CONTAINERS.has((n.getAttribute('role') || '').split(' ')[0]) ? '' : (n.innerText || n.textContent)) ||
   n.getAttribute('title') || n.getAttribute('alt') || n.getAttribute('placeholder') || '');
 const context = n => { for (let el = n.parentElement, i = 0; el && i < 6; el = el.parentElement, i++) {
     const l = el.querySelector(':scope > label, :scope > mat-label, :scope > legend, :scope > h1, :scope > h2, :scope > h3, :scope > h4, :scope > h5, :scope > h6, :scope .mat-mdc-floating-label, :scope .mdc-floating-label');
     if (l && !l.contains(n) && norm(l.innerText)) return cut(l.innerText, 60);
     const p = el.previousElementSibling; if (p && norm(p.innerText) && norm(p.innerText).length <= 60 && !p.contains(n)) return cut(p.innerText, 60);
   } return ''; };
 const path = n => { const parts = []; for (let el = n; el && el !== document.body; el = el.parentElement) {
     if (!el.parentElement) return null;
     const sib = [...el.parentElement.children].filter(x => x.localName === el.localName);
     parts.unshift(CSS.escape(el.localName) + ':nth-of-type(' + (sib.indexOf(el) + 1) + ')'); }
   return 'body > ' + parts.join(' > '); };
 const disabled = n => !!(n.disabled || n.getAttribute('aria-disabled') === 'true' || n.closest('[aria-disabled=true],[inert]') || n.closest('fieldset:disabled'));
 const state = n => { const o = {}, a = k => n.getAttribute(k);
   if (disabled(n)) o.disabled = true; if (n.checked === true || a('aria-checked') === 'true') o.checked = true;
   if (n.selected === true || a('aria-selected') === 'true') o.selected = true;
   if (a('aria-expanded') !== null) o.expanded = a('aria-expanded') === 'true';
   if (n.readOnly || a('aria-readonly') === 'true') o.readonly = true;
   if (n.required || a('aria-required') === 'true') o.required = true;
   if (document.activeElement === n) o.focused = true; if (a('aria-invalid') === 'true') o.invalid = true; return o; };
 const entered = n => { if (n.localName === 'input' && n.type === 'password') return null;
   if (['input','textarea'].includes(n.localName)) return cut(n.value, 80);
   if (n.localName === 'select') return cut(n.selectedOptions?.[0]?.text, 80);
   if (n.isContentEditable) return cut(n.innerText, 80); return null; };
 const viewportRect = n => { const r = n.getBoundingClientRect();
   const l = Math.max(0, r.left), t = Math.max(0, r.top), rr = Math.min(innerWidth, r.right), b = Math.min(innerHeight, r.bottom);
   return rr > l && b > t ? {left: l, top: t, right: rr, bottom: b} : null; };
 const kind = n => { const r = role(n);
   if (n.localName === 'input' && n.type === 'password') return null;
   if (r && ROLES.has(r)) return 'control'; if (n.isContentEditable && n.hasAttribute('contenteditable')) return 'editable';
   if (n.localName === 'label' && n.control) return 'label';
   if (n.matches('mat-icon,.material-icons,svg') && n.closest(BUTTONLIKE + ',[role=option],mat-option')) return 'icon';
   if (n.matches('i,mat-icon,svg,[class*=icon]') && !n.closest(BUTTONLIKE + ',[role=option],mat-option') &&
       !n.parentElement?.closest('i,mat-icon,svg') && iconHint(n) && iconHint(n) !== 'unrecognized') return 'icon';
   if (n.hasAttribute('tabindex') && n.tabIndex >= 0) return 'focusable';
   if (getComputedStyle(n).cursor === 'pointer' && !(n.parentElement && getComputedStyle(n.parentElement).cursor === 'pointer')) return 'clickable';
   if (r === 'heading') return 'heading';
   if (n.matches('[role=alert],mat-error,.mat-mdc-form-field-error,[aria-live=assertive]')) return 'message';
   if (scrollable(n)) return 'scrollable';
   return null; };
 const scopeOf = n => n.closest(OVERLAY) ? 'overlay' : n.closest(CHROME) ? 'app_chrome' : 'page';
 // Icon-only controls: a small generic vocabulary derived from icon class tokens, ligatures, data-icon
 // attributes and sprite references of the element and its icon descendants. Code vocabulary, not page text.
 const ICON_WORDS = [[/expand|chevron.?down|arrow.?down|angle.?down|caret|drop.?down|unfold/, 'expand'],
   [/search|magnif|lookup|zoom/, 'search'], [/filter|funnel/, 'filter'],
   [/more|dots|kebab|ellipsis|overflow|options/, 'more'], [/close|times|cross|clear|dismiss|cancel/, 'close'],
   [/chevron.?right|arrow.?right|angle.?right|next|forward/, 'next'],
   [/chevron.?left|arrow.?left|angle.?left|prev|back/, 'previous'], [/plus|add/, 'add'], [/edit|pencil/, 'edit'],
   [/delete|trash|remove/, 'delete'], [/calendar|date|event/, 'calendar'], [/clock|time|schedule/, 'time'],
   [/check|tick|done/, 'check'], [/menu|hamburger|bars/, 'menu'], [/refresh|reload|sync/, 'refresh'],
   [/setting|gear|cog/, 'settings'], [/copy|duplicate/, 'copy'], [/eye|view|visib|preview/, 'view'],
   [/sort/, 'sort'], [/upload/, 'upload'], [/download/, 'download'], [/info|help/, 'info']];
 const ICONISH = 'i,mat-icon,svg,use,[class*=icon],[data-icon],[data-mat-icon-name],[fonticon],[svgicon]';
 const iconSource = n => { const out = [];
   for (const el of [n, ...n.querySelectorAll(ICONISH)].slice(0, 6)) {
     for (const c of el.classList || []) if (/icon|^(fa|bi|mdi|ti|la|ri|ph|glyphicon|material)[-_]/i.test(c)) out.push(c);
     for (const a of ['data-icon', 'data-mat-icon-name', 'fonticon', 'svgicon']) if (el.getAttribute(a)) out.push(el.getAttribute(a));
     if (el.matches('mat-icon,[class*=material-icons],[class*=material-symbols]')) out.push(norm(el.textContent));
     if (el.localName === 'use') out.push(el.getAttribute('href') || el.getAttribute('xlink:href') || ''); }
   return out.join(' ').toLowerCase(); };
 const iconHint = n => { const source = iconSource(n); if (!source) return null;
   for (const [pattern, word] of ICON_WORDS) if (pattern.test(source)) return word; return 'unrecognized'; };
 const scrollable = n => { if (n === document.body || n === document.documentElement) return false;
   const s = getComputedStyle(n); return /^(auto|scroll|overlay)$/.test(s.overflowY) && n.scrollHeight > n.clientHeight + 1 && n.clientHeight >= 40; };
 const scrollFacts = n => ({top: Math.round(n.scrollTop), max: Math.round(n.scrollHeight - n.clientHeight)});
 // Laid out but not painted until the pointer reaches it (visibility hidden or opacity 0 nearby).
 const concealed = n => { if (!n.getClientRects().length) return false; const r = n.getBoundingClientRect();
   if (r.width <= 0 || r.height <= 0) return false;
   for (let el = n, i = 0; el && i < 5; el = el.parentElement, i++) { const s = getComputedStyle(el);
     if (s.display === 'none') return false; if (s.visibility === 'hidden' || Number(s.opacity) === 0) return true; }
   return false; };
 const directText = n => norm([...n.childNodes].filter(c => c.nodeType === 3).map(c => c.textContent).join(' '));
 const hash = s => { let h = 5381; for (let i = 0; i < s.length; i++) h = ((h << 5) + h + s.charCodeAt(i)) | 0; return (h >>> 0).toString(16); };
 const signature = n => [n.localName, role(n) || '', cut(fullName(n), 80), context(n)];
 const container = el => el && el.closest('mat-form-field,.mat-mdc-form-field,fieldset,[formcontrolname],label');
 const obstruction = (h, n) => { const r = h.getBoundingClientRect(); let fixed = false, interactive = false;
   for (let el = h; el && el !== document.body; el = el.parentElement) {
     const style = getComputedStyle(el);
     fixed ||= ['fixed', 'sticky'].includes(style.position);
     interactive ||= ROLES.has(role(el)) || el.tabIndex >= 0 || el.isContentEditable ||
       style.cursor === 'pointer' || typeof el.onclick === 'function';
   }
   const w = Math.max(0, Math.min(r.right, innerWidth) - Math.max(r.left, 0)), v = Math.max(0, Math.min(r.bottom, innerHeight) - Math.max(r.top, 0));
   return {scope: scopeOf(h), same_field_container: !!container(n) && container(n) === container(h),
     modal: !!h.closest('dialog:modal,[role=dialog],[role=alertdialog],[aria-modal=true],.cdk-overlay-backdrop,mat-dialog-container'),
     fixed_layer: fixed, viewport_coverage_percent: Math.round(100 * w * v / (innerWidth * innerHeight)),
     has_text: !!norm(h.innerText), interactive}; };
'''

INVENTORY = r'''(cfg => {''' + HELPERS + r'''
 const root = cfg.within ? document.querySelector(cfg.within) : document.body;
 if (!root) return null;
 const rows = [], digestParts = [location.hash];
 let chrome = 0, shadowHosts = 0, total = 0;
 for (const n of root.querySelectorAll('*')) {
   if (n.shadowRoot) shadowHosts++;
   if (['script','style','template','iframe','svg','path'].includes(n.localName) && n.localName !== 'svg') continue;
   let k = kind(n);
   // Plain text is read only on request (query or within), so the default inventory stays compact.
   if (!k && (cfg.query || cfg.within) && directText(n) && directText(n).length <= 200) k = 'text';
   if (!k) continue;
   const shown = visible(n);
   if (!shown && !(['control', 'icon', 'clickable', 'focusable'].includes(k) && concealed(n))) continue;
   const scope = scopeOf(n);
   const r = n.getBoundingClientRect();
   const row = {tag: n.localName, role: role(n) || null, name: cut(k === 'text' ? directText(n) : fullName(n)),
     label: context(n), kind: k, state: state(n), scope, in_viewport: !!viewportRect(n),
     box: [r.x, r.y, r.width, r.height].map(Math.round)};
   if (!shown) row.concealed = true;
   if (k !== 'text' && !row.name) { const hint = iconHint(n); if (hint && hint !== 'unrecognized') row.icon_hint = hint; }
   if (k === 'scrollable' || (k !== 'text' && scrollable(n))) row.scroll = scrollFacts(n);
   const e = entered(n); if (e !== null) row.entered = e;
   if (n.closest('[aria-hidden=true]')) row.aria_hidden = true;
   if (n.matches('mat-icon,.material-icons,svg,i') || (n.children.length === 1 && n.children[0].matches('mat-icon,.material-icons,svg'))) row.icon = true;
   digestParts.push([row.tag, row.role, row.name, JSON.stringify(row.state), row.entered ?? '', scope, row.box,
     row.concealed ? 1 : 0, row.scroll ? row.scroll.top : ''].join('|'));
   if (scope === 'app_chrome' && !cfg.include_chrome) { chrome++; continue; }
   total++;
   if (cfg.query) { const q = cfg.query.toLowerCase();
     if (![row.name, row.label, row.entered || ''].some(v => v.toLowerCase().includes(q))) continue; }
   if (!cfg.include_offscreen && !row.in_viewport && scope !== 'overlay') continue;
   const selector = path(n); if (!selector) continue;
   row.selector = selector; row.signature = signature(n); rows.push(row);
 }
 const rank = r => (r.scope === 'overlay' ? 0 : 2) + (r.in_viewport ? 0 : 1);
 rows.sort((a, b) => rank(a) - rank(b));
 return {fragment: location.hash, rows: cfg.digest_only ? [] : rows.slice(0, cfg.limit), matched: rows.length,
   truncated: rows.length > cfg.limit, candidates_in_scope: total, app_chrome_omitted: chrome,
   open_shadow_hosts: shadowHosts, overlays_open: document.querySelectorAll('.cdk-overlay-pane,[role=dialog],[role=listbox],[role=menu]').length,
   page_scroll: {y: Math.round(scrollY), max_y: Math.max(0, Math.round((document.scrollingElement || document.documentElement).scrollHeight - innerHeight)),
     viewport_height: innerHeight}, digest: hash(digestParts.join('\n'))};
})'''

MATCH = r'''(cfg => {''' + HELPERS + r'''
 if (!cfg.signature) return null;
 const found = [];
 for (const n of document.querySelectorAll(cfg.signature[0])) {
   const s = signature(n); if (s[1] === cfg.signature[1] && s[2] === cfg.signature[2] && s[3] === cfg.signature[3] && visible(n)) found.push(n);
   if (found.length > 1) break; }
 return found.length === 1 ? {selector: path(found[0]), rebound: path(found[0]) !== cfg.selector} : null;
})'''

INSPECT = r'''(cfg => {''' + HELPERS + r'''
 const n = document.querySelector(cfg.selector); if (!n) return null;
 const describe = (el, depth) => { const out = {tag: el.localName, role: role(el) || undefined, name: cut(fullName(el), 60) || undefined};
   const cls = [...el.classList].slice(0, 3).join(' '); if (cls) out.class = cls;
   for (const a of ['type','aria-haspopup','aria-controls','aria-owns','aria-autocomplete','placeholder','formcontrolname'])
     if (el.hasAttribute(a)) out[a] = cut(el.getAttribute(a), 40);
   const st = state(el); if (Object.keys(st).length) out.state = st;
   const e = entered(el); if (e !== null) out.entered = e;
   if (el.closest('[aria-hidden=true]')) out.aria_hidden = true;
   if (!visible(el)) out.hidden = true;
   if (depth > 0) { const kids = [...el.children].slice(0, 12).map(c => describe(c, depth - 1)); if (kids.length) out.children = kids; }
   return out; };
 const r = n.getBoundingClientRect(), vr = viewportRect(n);
 let hit = null, obstructed = null;
 if (vr) { const x = (vr.left + vr.right) / 2, y = (vr.top + vr.bottom) / 2, h = document.elementFromPoint(x, y);
   hit = !!h && (h === n || n.contains(h) || h.contains(n));
   if (h && !hit) obstructed = {tag: h.localName, role: role(h), name: cut(fullName(h), 60), ...obstruction(h, n)}; }
 const options = []; const owned = [];
 for (const id of (n.getAttribute('aria-controls') || n.getAttribute('aria-owns') || '').split(/\s+/).filter(Boolean)) {
   const el = document.getElementById(id); if (el) owned.push(el); }
 if (n.localName === 'select') for (const o of [...n.options].slice(0, 40)) options.push({text: cut(o.text, 80), selected: o.selected, disabled: o.disabled});
 for (const el of owned) for (const o of [...el.querySelectorAll('[role=option],mat-option')].slice(0, 40))
   options.push({text: cut(fullName(o), 80), selected: o.getAttribute('aria-selected') === 'true', disabled: disabled(o)});
 const field = n.closest('mat-form-field,.mat-mdc-form-field,[formcontrolname],fieldset') || n.parentElement;
 const chips = field ? [...field.querySelectorAll('mat-chip,mat-chip-row,mat-chip-option,[role=row] .mdc-evolution-chip,.mat-mdc-chip')].slice(0, 20).map(c => cut(c.innerText, 60)) : [];
 const errors = field ? [...field.querySelectorAll('mat-error,[role=alert],.mat-mdc-form-field-error')].slice(0, 5).map(e => cut(e.innerText, 100)) : [];
 return {element: describe(n, cfg.depth), label: context(n), box: [r.x, r.y, r.width, r.height].map(Math.round),
   visible: visible(n), in_viewport: !!vr, enabled: !disabled(n), hit_test_ok: hit, obstructed_by: obstructed,
   options, chips, errors, scope: scopeOf(n)};
})'''

# Precheck for the element that will actually receive the interaction. A
# decorative/aria-hidden icon is not rejected; the policy applies to the
# effective actionable element under the pointer.
PRECHECK = r'''(cfg => {''' + HELPERS + r'''
 const n = cfg.selector ? document.querySelector(cfg.selector) : null;
 const describe = el => ({tag: el.localName, role: role(el) || null, name: cut(fullName(el), 60)});
 const actionable = el => el.closest(BUTTONLIKE + ',[role=option],[role=tab],[role=radio],[role=checkbox],[role=switch],[role=combobox],label,input,select,textarea,mat-option,mat-chip,mat-chip-option,mat-chip-row,mat-radio-button,mat-checkbox,mat-select,.mat-step-header') || el;
 const classify = e => {
   const inOverlay = !!e.closest(OVERLAY);
   if (!inOverlay && e.closest(CHROME)) return 'OUTSIDE_CAMPAIGN_SCOPE';
   if (e.closest('[formaction],[data-create],[data-select2-tag],iframe') ||
       e.matches('input[type=file],input[type=password],input[type=image]') ||
       (e.form && e.type === 'submit')) return 'CONTROL_OUTSIDE_AUTHORIZED_SCOPE';
   const nm = fullName(e).toLowerCase();
   const approved = nm === 'send later' && cfg.approved.includes(nm);
   if (e.matches('a[href]')) { const h = e.getAttribute('href') || '';
     if (e.hasAttribute('download') || e.hasAttribute('ping') || !['','_self'].includes(e.target))
       return 'NAVIGATION_OUTSIDE_CAMPAIGN';
     if (!['','#','javascript:void(0)','javascript:void(0);'].includes(h.trim().toLowerCase())) {
       const u = new URL(e.href, location.href);
       if (u.href !== location.href) return 'NAVIGATION_OUTSIDE_CAMPAIGN'; } }
   const buttonLike = e.matches(BUTTONLIKE);
   const stepLike = e.matches('[role=tab],.mat-step-header,mat-step-header');
   if ((buttonLike || stepLike) && new RegExp(cfg.transition, 'i').test(nm)) return 'TRANSITION_REQUIRES_ADVANCE_TOOL';
   if (stepLike && new RegExp(cfg.stages, 'i').test(nm)) return 'TRANSITION_REQUIRES_ADVANCE_TOOL';
   if ((buttonLike || e.matches('[role=option],mat-option')) && !approved && new RegExp(cfg.forbidden, 'i').test(nm))
     return 'CONTROL_OUTSIDE_AUTHORIZED_SCOPE';
   return null; };
 let x = cfg.x, y = cfg.y, hit, passiveLayer = null;
 if (cfg.selector && !n) return {ok: false, code: 'TARGET_MISSING'};
 if (n) {
   // A hover may aim at a control painted only on hover (its box exists): that is how it is revealed.
   if (!visible(n) && !(cfg.mode === 'hover' && concealed(n))) return {ok: false, code: 'TARGET_NOT_VISIBLE'};
   const vr = viewportRect(n); if (!vr) return {ok: false, code: 'TARGET_OUTSIDE_VIEWPORT'};
   const points = [[.5, .5], [.25, .5], [.75, .5], [.5, .25], [.5, .75]];
   for (const [px, py] of points) { const cx = vr.left + (vr.right - vr.left) * px, cy = vr.top + (vr.bottom - vr.top) * py;
     const h = document.elementFromPoint(cx, cy); if (h && (h === n || n.contains(h) || h.contains(n))) { x = cx; y = cy; hit = h; break; } }
   if (!hit) { const h = document.elementFromPoint((vr.left + vr.right) / 2, (vr.top + vr.bottom) / 2);
     const facts = h ? obstruction(h, n) : null;
     // Text entry is delivered by focusing the element itself, not by a pointer event. A passive layer
     // (no text, not interactive, not modal, not a popup) cannot receive it, so it does not block entry.
     // Pointer actions still require the hit test.
     const passive = facts && !facts.modal && !facts.has_text && !facts.interactive && facts.scope === 'page';
     if (['fill', 'type'].includes(cfg.mode) && passive && !disabled(n)) { hit = n; x = null; passiveLayer = facts; }
     else return {ok: false, code: 'TARGET_OBSTRUCTED', obstructed_by: h ? describe(h) : null, obstruction: facts}; }
 } else if (x != null) { hit = document.elementFromPoint(x, y); if (!hit) return {ok: false, code: 'NO_ELEMENT_AT_POINT'}; }
 else { hit = document.activeElement && document.activeElement !== document.body ? document.activeElement : null;
   if (!hit) return {ok: !cfg.targets, code: 'TARGET_NOT_FOCUSED', effective: null, point: null}; }
 const effective = actionable(cfg.mode === 'focus' && n ? n : hit);
 const associated = effective.closest('label')?.control;
 const verdict = classify(effective) || (effective !== hit ? classify(hit) : null) ||
   (associated ? classify(associated) : null);
 if (verdict) return {ok: false, code: verdict, effective: describe(effective)};
 if (cfg.mode !== 'hover' && (disabled(effective) || (associated && disabled(associated))))
   return {ok: false, code: 'TARGET_DISABLED', effective: describe(effective)};
 let fill = null;
 if (['fill','type'].includes(cfg.mode) && n) { const editable = el =>
   el.matches('input,textarea,[contenteditable=true],[contenteditable=""]') &&
   (!el.matches('input') || ['text','search','url','tel','email','date','time','number'].includes(el.type)) &&
   !el.readOnly && !disabled(el) && !classify(el);
   if (editable(n)) fill = cfg.selector;
   else { const inner = [...n.querySelectorAll('input,textarea,[contenteditable]')].filter(el => editable(el) && visible(el));
     if (inner.length !== 1) return {ok: false, code: 'TARGET_NOT_TEXT_INPUT', effective: describe(effective)};
     fill = path(inner[0]); } }
 const target = fill ? document.querySelector(fill) : cfg.mode === 'focus' && n ? n : hit;
 // The innermost owned target that contains the receiver decides its part (a browse region
 // never overrides an exact owned control inside it).
 const owners = cfg.targets ? Object.entries(cfg.targets).map(([q, kind]) => [document.querySelector(q), kind])
   .filter(([el]) => el && (el === target || el.contains(target) || el === associated)) : [];
 const bound = owners.find(([el]) => !owners.some(([other]) => other !== el && el.contains(other)));
 if (cfg.targets && !bound) return {ok: false, code: 'TARGET_NOT_OWNED_BY_PAYLOAD_FIELD', effective: describe(effective)};
 const part = bound?.[1]?.part || null;
 const searchable = part === 'search' || (part === 'browse' && !!fill);
 if (part === 'browse' && !fill && (new RegExp(cfg.commit, 'i').test(fullName(effective)) ||
     new RegExp(cfg.commit, 'i').test(fullName(hit || effective))))
   return {ok: false, code: 'COMMIT_REQUIRES_OWNED_TARGET', effective: describe(effective)};
 if (cfg.mode === 'type' && (!searchable || target !== n))
   return {ok: false, code: 'KEYSTROKE_TARGET_NOT_OWNED_SEARCH'};
 // Enter in an owned search input holding exactly an approved value runs that search (no form submit).
 const approvedSearch = cfg.key === 'Enter' && searchable && target === n && n.matches('input') &&
   cfg.approved.includes(norm(n.value).toLowerCase());
 if (cfg.key && !approvedSearch && ((['Enter','Space'].includes(cfg.key) && (searchable || effective.matches('input,textarea,select'))) ||
     (['Enter','Space'].includes(cfg.key) && effective.getAttribute('aria-expanded') === 'true') ||
     (effective.matches('input,select,textarea') && !searchable &&
       !['Tab','Shift+Tab','Escape'].includes(cfg.key))))
   return {ok: false, code: 'KEY_NOT_SAFE_FOR_BOUND_CONTROL'};
 if (cfg.mode === 'select' && n && n.localName !== 'select') return {ok: false, code: 'TARGET_NOT_NATIVE_SELECT', effective: describe(effective)};
 if (cfg.mode === 'click' && effective.matches('select')) return {ok:false,code:'NATIVE_SELECT_REQUIRES_SELECT_TOOL'};
 let option = null;
 if (cfg.mode === 'select') {
   if (bound?.[1]?.values && !bound[1].values.includes(cfg.option)) return {ok:false,code:'OPTION_NOT_APPROVED_FOR_CONTROL'};
   const found = [...n.options].filter(o => norm(o.text).toLowerCase() === cfg.option && !disabled(o));
   if (found.length !== 1 || [...n.options].filter(o=>o.value===found[0].value).length !== 1)
     return {ok:false,code:'NATIVE_OPTION_NOT_UNIQUE'};
   option = found[0].value;
 }
 return {ok: true, code: null, effective: describe(effective), point: x != null ? [x, y] : null, fill,
   part, option, bound_values: bound?.[1]?.values || null,
   search_value: searchable && cfg.mode === 'type' ? target.value : null, approved_search: approvedSearch,
   scroll: [scrollX, scrollY], passive_layer: passiveLayer};
})'''

SUBMIT_GUARD = r'''(on => {
 if (on) { window.__capabilitySubmitBlocked = false;
   window.__capabilitySubmitGuard = e => { e.preventDefault(); e.stopImmediatePropagation(); window.__capabilitySubmitBlocked = true; };
   window.addEventListener('submit', window.__capabilitySubmitGuard, true); return false; }
 window.removeEventListener('submit', window.__capabilitySubmitGuard, true);
 return !!window.__capabilitySubmitBlocked;
})(ON)'''

WAIT_CHECK = r'''(cfg => {''' + HELPERS + r'''
 if (cfg.text !== null) { const present = norm(document.body.innerText).toLowerCase().includes(cfg.text.toLowerCase()); return {present}; }
 const n = document.querySelector(cfg.selector); return {present: !!n && visible(n)};
})'''

SCROLL = r'''(cfg => {''' + HELPERS + r'''
 const n = cfg.selector ? document.querySelector(cfg.selector) : null;
 const page = document.scrollingElement || document.documentElement;
 const pageFacts = () => ({top: Math.round(scrollY), max: Math.max(0, Math.round(page.scrollHeight - innerHeight))});
 let scroller = null;
 if (n) { for (let el = n; el; el = el.parentElement) if (scrollable(el)) { scroller = el; break; } }
 else if (pageFacts().max <= 1) {
   // The document does not scroll: one large visible scrollable container is the page's scroller.
   const big = [...document.querySelectorAll('*')].filter(el => scrollable(el) && visible(el) && !el.closest(OVERLAY) &&
     el.clientHeight >= innerHeight * 0.4);
   const outer = big.filter(el => !big.some(other => other !== el && other.contains(el)));
   if (outer.length === 1) scroller = outer[0]; }
 const facts = () => scroller ? scrollFacts(scroller) : pageFacts();
 const before = facts(), visibleBefore = n ? !!viewportRect(n) : null;
 if (cfg.delta !== null) { if (scroller) scroller.scrollBy({top: cfg.delta, behavior: 'instant'});
   else window.scrollBy({top: cfg.delta, behavior: 'instant'}); }
 const after = facts();
 return {scrolled_element: scroller ? 'container' : 'page', before: before.top, position: after.top, max: after.max,
   remaining_down: Math.max(0, after.max - after.top), remaining_up: after.top, moved: after.top !== before.top,
   container: scroller ? {tag: scroller.localName, role: role(scroller) || null} : null,
   target_in_viewport: n ? !!viewportRect(n) : null, target_was_in_viewport: visibleBefore};
})'''

SELECTOR_FOR_NODE = r'''function() {
 let n = this; if (n.nodeType !== 1) n = n.parentElement; const parts = [];
 for (let el = n; el && el !== document.body; el = el.parentElement) { if (!el.parentElement) return null;
   const sib = [...el.parentElement.children].filter(x => x.localName === el.localName);
   parts.unshift(CSS.escape(el.localName) + ':nth-of-type(' + (sib.indexOf(el) + 1) + ')'); }
 return 'body > ' + parts.join(' > ');
}'''

SIGNATURE_AT = r'''(selector => {''' + HELPERS + r''' const n = document.querySelector(selector); return n ? signature(n) : null; })'''

# Describe the channel-bound targets the action boundary accepts, so observation can
# report them with fresh refs. Read-only; never interacts.
DESCRIBE_SELECTORS = r'''(cfg => {''' + HELPERS + r'''
 const browse = new Set(cfg.browse || []);
 return cfg.selectors.map(q => { const n = document.querySelector(q); if (!n) return null;
   const icons = [];
   if (browse.has(q)) for (const el of n.querySelectorAll(ICONISH)) {
     if (scopeOf(el) === 'app_chrome' || !visible(el) || concealed(el)) continue;
     const hint = iconHint(el);
     if (!hint || hint === 'unrecognized') continue;
     icons.push({selector: path(el), signature: signature(el), icon_hint: hint, in_viewport: !!viewportRect(el)});
   }
   return {selector: q, signature: signature(n), tag: n.localName, role: role(n) || null, name: cut(fullName(n)),
     visible: visible(n), concealed: !visible(n) && concealed(n), in_viewport: !!viewportRect(n), state: state(n),
     icons: icons.sort((a, b) => Number(b.in_viewport) - Number(a.in_viewport)).slice(0, 6)}; });
})'''
SAMPLE_LIMIT = 40

AX_STATES = frozenset({'focused', 'disabled', 'expanded', 'checked', 'selected', 'required', 'readonly', 'invalid',
                       'pressed', 'haspopup', 'autocomplete', 'multiselectable'})
AX_ROLES = frozenset({'button', 'link', 'checkbox', 'radio', 'switch', 'tab', 'option', 'menuitem', 'menuitemcheckbox',
                      'menuitemradio', 'combobox', 'listbox', 'textbox', 'searchbox', 'spinbutton', 'slider', 'treeitem',
                      'gridcell', 'heading', 'alert', 'dialog', 'menu', 'radiogroup', 'tablist', 'StaticText'})


async def capture_unrecognized_destination(browser, capabilities, *, event, stage):
    """Read-only, masked structure of a post-dispatch destination the channel Observer could not recognize.

    Records the path shape (digits masked), query keys (no values) and the shared DOM and accessibility
    inventories with the Doer's public-text masking. It never acts, needs no stage binding, and never
    replaces the stop it accompanies (live a84c4bf8 retained nothing to correct SMS Preview recognition).
    """
    from urllib.parse import parse_qsl, urlsplit

    try:
        route = urlsplit(await browser.page.url())
        capture = {'path_template': re.sub(r'\d+', '{n}', route.path),
                   'query_keys': sorted({key for key, _ in parse_qsl(route.query, keep_blank_values=True)}),
                   'fragment_present': bool(route.fragment)}
    except Exception as error:  # diagnostics only
        capture = {'route_error': type(error).__name__}
    for mode in ('dom', 'accessibility'):
        limit = getattr(capabilities, 'observe_limit', None)
        try:
            if capabilities is None:
                seen = None
            else:
                capabilities.observations.clear()  # never an "unchanged" reply without elements
                capabilities.observe_limit = max(limit, 150)  # a whole summary page, not the Doer's working view
                seen = await capabilities.observe(mode=mode)
        except Exception as error:  # diagnostics only; the accompanying stop stands either way
            capture[mode] = {'error': type(error).__name__}
            continue
        finally:
            if capabilities is not None:
                capabilities.observe_limit = limit
        if not isinstance(seen, dict):
            capture[mode] = {'error': 'OBSERVATION_UNAVAILABLE'}
            continue
        capture[mode] = {'ok': seen.get('ok'), 'code': seen.get('code'), 'element_count': len(seen.get('elements') or ()),
                         'elements': [{key: row.get(key) for key in ('tag', 'role', 'name', 'kind', 'label', 'context', 'scope', 'matches_payload',
                                                                    'state', 'icon_hint') if row.get(key) is not None}
                                      for row in (seen.get('elements') or ())[:150]]}
    browser.trace.agent_event(event, role='observer', stage=stage, **capture)
    return capture


class Recoverable(Exception):
    """A retry-safe, pre-dispatch condition reported to the Doer as ok=false (never a terminal stop)."""

    def __init__(self, code, **details):
        super().__init__(code)
        self.code, self.details = code, details


def guarded(method):
    """Return recoverable conditions as results; unsafe stops and STUCK still propagate."""
    import functools

    @functools.wraps(method)
    async def run(self, *args, **kwargs):
        try:
            return await method(self, *args, **kwargs)
        except Recoverable as error:
            result = self.reject('browser_' + method.__name__.removesuffix('_text'), error.code, **error.details)
            if method.__name__ == 'screenshot':
                return [{'type': 'text', 'text': json.dumps(result)}], {}
            return result
    return run


def _normalize(value):
    return ' '.join(str(value).split()).casefold()


class BrowserCapabilities:
    """Generic owned-browser tools. ``channel`` is the trusted channel adapter."""

    def __init__(self, browser, channel, *, observe_limit=90):
        self.browser = browser
        self.channel = channel
        self.observe_limit = observe_limit
        self.refs = OrderedDict()
        self.counter = 0
        self.images = {}
        self.ledger = {}
        self.no_effect = set()
        self.observations = {}  # equivalent observation key -> last result on that page state
        self.observation_count = 0
        self.inspections = {}
        self.refusals = set()  # (operation, page digest, code) refused before dispatch
        self.page_states = {}  # stage -> recent page digests, to recognise an action that only toggles
        self.history = []  # compact per-call progress ledger: what was tried and what it changed
        self.tried = {}  # (stage, page digest) -> tool names used on that page state
        self.no_evidence = {'epoch': None, 'count': 0}  # identical read-only results since the last progress
        self.evidence_seen = OrderedDict()  # observation content (page digest, rows without refs, ownership) -> number
        self.owned_widgets = {}  # stage -> fields whose own control the latest observation owned (issued refs)

    # ----- helpers -------------------------------------------------------------------------

    def code(self, code):
        return self.channel.capability_code(code)

    def event(self, tool, **details):
        return self.browser.trace.agent_event('browser_capability', role='doer', stage=self.channel.stage,
                                              tool=tool, **details)

    async def evaluate(self, script, config):
        return await self.browser.page.evaluate(script + '(' + json.dumps(config) + ')')

    def issue(self, row=None, *, backend=None, document, prefix='e'):
        self.counter += 1
        ref = f'{prefix}{self.counter}'
        self.refs[ref] = {'selector': row.get('selector') if row else None,
                          'signature': row.get('signature') if row else None,
                          'backend': backend, 'document': document, 'stage': self.channel.stage}
        while len(self.refs) > MAX_REFS:
            self.refs.popitem(last=False)
        return ref

    def matches(self, *texts):
        """Name payload fields with an exact approved display match."""
        found = []
        for text in texts:
            if not text:
                continue
            current = _normalize(text).removesuffix(' +')
            for field, value in self.channel.capability_approved_texts():
                approved = _normalize(value)
                if current == approved and field not in found:
                    found.append(field)
        return found

    async def selector_for_backend(self, backend, session):
        resolved = await self.browser.guard.send('DOM.resolveNode', {'backendNodeId': backend}, session)
        object_id = resolved.get('object', {}).get('objectId')
        if not object_id:
            return None
        try:
            result = await self.browser.guard.send('Runtime.callFunctionOn', {
                'objectId': object_id, 'functionDeclaration': SELECTOR_FOR_NODE, 'returnByValue': True}, session)
        finally:
            try:
                await self.browser.guard.send('Runtime.releaseObject', {'objectId': object_id}, session)
            except Exception:
                pass
        return result.get('result', {}).get('value')

    async def resolve(self, ref):
        """Return (entry, identity) for a current ref, rebinding a stale DOM ref by unique signature."""
        entry = self.refs.get(ref)
        if entry is None:
            raise Recoverable(self.code('BROWSER_REFERENCE_UNKNOWN'))
        document = protected_document(self.browser)
        if entry['document'] != document or entry['stage'] != self.channel.stage:
            raise Recoverable(self.code('BROWSER_REFERENCE_STALE_DOCUMENT'))
        rebound = False
        if entry['selector'] is None:
            entry['selector'] = await self.selector_for_backend(entry['backend'], document[1])
            if not entry['selector']:
                raise Recoverable(self.code('BROWSER_REFERENCE_STALE'))
            entry['signature'] = await self.evaluate(SIGNATURE_AT, entry['selector'])
        try:
            identity = await observed_node(self.browser, entry['selector'])
        except SetupStop:
            identity = None
        if entry['backend'] is None and identity is not None and entry['signature'] is not None and (
                await self.evaluate(SIGNATURE_AT, entry['selector'])) == entry['signature']:
            # First use: the observed path still holds the element with the observed signature. Bind it, even
            # when the signature is not unique on the page (for example nested containers with the same text).
            entry['backend'] = identity[-1]
        if entry['backend'] is None or identity is None or identity[-1] != entry['backend']:
            if ref.startswith('a'):
                raise Recoverable(self.code('BROWSER_REFERENCE_STALE'))
            match = await self.evaluate(MATCH, {'selector': entry['selector'], 'signature': entry['signature']})
            if not match:
                raise Recoverable(self.code('BROWSER_REFERENCE_STALE'))
            rebound = match['rebound'] or (entry['backend'] is not None and identity is not None
                                           and identity[-1] != entry['backend'])
            try:
                identity = await observed_node(self.browser, match['selector'])
            except SetupStop:
                raise Recoverable(self.code('BROWSER_REFERENCE_STALE')) from None
            entry['selector'] = match['selector']
            entry['backend'] = identity[-1]
        if protected_document(self.browser) != document:
            raise V2Stop(self.code('BROWSER_DOCUMENT_CHANGED'), owner='browser', unsafe=False)
        entry['rebound'] = rebound
        return entry, identity

    async def digest(self):
        snapshot = await self.evaluate(INVENTORY, {'within': None, 'limit': 0, 'digest_only': True,
                                                   'include_chrome': False, 'include_offscreen': True, 'query': None})
        return (snapshot or {}).get('digest'), (snapshot or {}).get('overlays_open')

    async def settle(self, seconds, limit):
        """Wait until the rendered page digest is unchanged for ``seconds`` (bounded by ``limit``)."""
        deadline, previous, since = monotonic() + limit, None, None
        while monotonic() < deadline:
            current, _ = await self.digest()
            if current != previous:
                previous, since = current, monotonic()
            elif monotonic() - since >= seconds:
                return True
            await asyncio.sleep(.25)
        return False

    async def same_document(self, document):
        """Recheck the protected document after a read. A fragment-only route update on the same
        protected document is application settling (refs stay bound to the document); any other change
        stops. Nothing was dispatched here, so the stop is not an uncertain write."""
        current = await self.channel.capability_document()
        if current == document:
            return current
        same = getattr(self.channel, 'capability_same_document', None)
        if same is not None and same(document, current):
            self.event('browser_route_settled', ok=True, same_document=True)
            return current
        raise V2Stop(self.code('BROWSER_DOCUMENT_CHANGED'), owner='browser', unsafe=False)

    def note_call(self, tool, digest, **facts):
        """Record one call in the bounded progress ledger and the tools tried on this page state."""
        stage = self.channel.stage
        self.tried.setdefault((stage, digest), set()).add(tool)
        row = {'stage': stage, 'tool': tool, **{key: value for key, value in facts.items() if value not in (None, '', [], {})}}
        self.history = [*self.history, row][-40:]
        self.bound_no_evidence(stage, facts.get('outcome'))

    def bound_no_evidence(self, stage, outcome):
        """STUCK after repeated identical read-only results with no progress. A page-changing action, a verified-
        field change or a stage change starts a new epoch; a new distinct observation is not counted. Nothing is
        dispatched by this stop, so it is retry-safe recognition evidence, not an uncertain write."""
        verified = self.channel.capability_verified_fields()
        epoch = (stage, json.dumps(verified, sort_keys=True, default=str))
        if epoch != self.no_evidence['epoch'] or outcome in {'changed', 'moved', 'captured', 'met'}:
            self.no_evidence = {'epoch': epoch, 'count': 0}
        if outcome not in NO_EVIDENCE_OUTCOMES:
            return
        self.no_evidence['count'] += 1
        if self.no_evidence['count'] < NO_EVIDENCE_LIMIT:
            return
        unresolved = sorted(name for name, ok in verified.items() if ok is not True)
        status = self.field_status() or {}
        # When every unresolved field has no recognized control, rereading cannot help and the cause is control
        # recognition (live cefbef90: Contact limit), not the Doer's reading: say so with a distinct outcome.
        unrecognized = bool(unresolved) and all(status.get(name) == 'CONTROL_UNRECOGNIZED' for name in unresolved)
        reason = 'REQUIRED_CONTROL_UNRECOGNIZED' if unrecognized else 'REPEATED_READ_ONLY_WITHOUT_EVIDENCE'
        self.browser.trace.agent_event('browser_approaches_exhausted', role='observer', stage=stage,
                                       status='STUCK', reason=reason,
                                       dispatch_status='NOT_DISPATCHED', repeated_results=self.no_evidence['count'],
                                       unresolved_fields=unresolved, field_status=status or None,
                                       recent_calls=self.history[-NO_EVIDENCE_LIMIT:], verified_fields=verified)
        raise V2Stop(self.code('STUCK_' + reason), owner='recognition')

    def untried(self, digest):
        """Exploration tools not yet used on this exact page state (a hint, never an instruction)."""
        used = self.tried.get((self.channel.stage, digest), set())
        return [tool for tool in EXPLORATION_TOOLS if tool not in used]

    def progress_summary(self, limit=12):
        """Bounded memory for the Doer's context: the latest calls of this stage and what they changed."""
        stage = self.channel.stage
        rows = [{key: value for key, value in row.items() if key != 'stage'} for row in self.history
                if row['stage'] == stage][-limit:]
        repeated = len(rows) - len({json.dumps(row, sort_keys=True) for row in rows})
        summary = {'recent_calls': rows, 'repeated_identical_calls': repeated}
        # Attempted approaches per unverified field (dispatched counts), and how many distinct dispatched
        # approaches remain before the field ends the attempt as STUCK: the Doer's memory of what failed.
        approaches = {}
        for (row_stage, field), entry in self.ledger.items():
            if row_stage != stage or self.verified(field):
                continue
            failed = sum(1 for data in entry.values() if data['dispatches'])
            approaches[field] = {'tried': {name: data['dispatches'] for name, data in entry.items()},
                                 'distinct_dispatched_remaining': max(0, 2 - failed)}
        if approaches:
            summary['approaches'] = approaches
        refused = sum(1 for row in self.history if row['stage'] == stage
                      and str(row.get('outcome', '')).startswith('refused:'))
        if refused:
            summary['refused_before_dispatch'] = refused
        # Ref freshness: refs from an observation stay valid only until the page changes.
        observed = next((index for index in range(len(rows) - 1, -1, -1) if rows[index]['tool'] in OBSERVE_TOOLS), None)
        if observed is not None:
            summary['page_changed_since_last_observation'] = any(
                row.get('outcome') in PAGE_CHANGE_OUTCOMES for row in rows[observed + 1:])
        summary['unchanged_reads_before_stuck'] = max(0, NO_EVIDENCE_LIMIT - self.no_evidence['count'])
        return summary

    # ----- ownership: which targets the action boundary accepts (observation, not instruction) ---

    async def field_targets(self, field, document):
        """Channel-bound targets for one field plus the unmet conditions for its remaining parts."""
        adapter = getattr(self.channel, 'capability_field_targets', None)
        if adapter is not None:
            return await adapter(field, document)
        return {'targets': await self.channel.capability_action_targets(field, document), 'pending': []}

    async def ownership(self, document):
        """Owned targets of every unverified current-stage field. Never blocks observation."""
        if self.channel.capability_read_only() or not (
                hasattr(self.channel, 'capability_field_targets') or hasattr(self.channel, 'capability_action_targets')):
            return None
        verified = self.channel.capability_verified_fields()
        result = {'targets': {}, 'pending': {}, 'gaps': {}}
        for field in self.channel.capability_stage_fields():
            if verified.get(field) is True:
                continue
            try:
                found = await self.field_targets(field, document)
            except Recoverable as error:
                result['gaps'][field] = error.code
                continue
            except V2Stop:
                raise
            except Exception as error:  # recognition gaps stay observable; they never block observation
                result['gaps'][field] = self.code('OWNERSHIP_UNAVAILABLE_' + type(error).__name__.upper())
                continue
            for selector, spec in found['targets'].items():
                result['targets'].setdefault(selector, []).append(
                    {'field': field, 'part': spec.get('part'), **({'purpose': spec['purpose']} if spec.get('purpose') else {})})
            if found.get('pending'):
                result['pending'][field] = list(found['pending'])
        return result

    async def owned_refs(self, ownership, identity, issued=None, *, include_browse_icons=False):
        """Issue fresh refs for owned targets (reusing refs already issued for the same element)."""
        if not ownership or not ownership['targets']:
            return []
        issued = {} if issued is None else issued
        selectors = list(ownership['targets'])
        browse = [selector for selector in selectors if any(owner['part'] == 'browse'
                  for owner in ownership['targets'][selector])] if include_browse_icons else []
        described = await self.evaluate(DESCRIBE_SELECTORS, {'selectors': selectors, 'browse': browse}) or []
        rows = []
        for selector, row in zip(selectors, described):
            for owner in ownership['targets'][selector]:
                if not row or not (row['visible'] or row.get('concealed')):
                    rows.append({**owner, 'visible': False})
                    continue
                ref = issued.get(selector) or self.issue(row, document=identity)
                issued[selector] = ref
                item = {'ref': ref, **owner, 'tag': self.public_facts(row['tag'], 'tag'),
                        'role': self.public_facts(row['role'], 'role') if row['role'] else None,
                        'name': self.public_text(row['name']) if row['name'] else None,
                        'in_viewport': row['in_viewport'], 'concealed': row.get('concealed') or None}
                if owner['part'] == 'browse' and row.get('icons'):
                    item['icon_candidates'] = []
                    for icon in row['icons']:
                        candidate = issued.get(icon['selector']) or self.issue(icon, document=identity)
                        issued[icon['selector']] = candidate
                        item['icon_candidates'].append({'ref': candidate, 'icon_hint': icon['icon_hint'],
                                                        'in_viewport': icon['in_viewport']})
                rows.append({key: value for key, value in item.items() if value is not None})
        return rows

    def field_status(self):
        """The Observer's per-field status, reconciled with ownership: a field whose own control (part widget) the
        latest observation of this stage owned is recognized, so it is VALUE_NOT_VERIFIED, never
        CONTROL_UNRECOGNIZED (live 0e50131c: the RCS Schedule date field was an owned, in-viewport target with
        "click once to open the calendar" while the status said unrecognized and the state said scroll to reveal
        it; 18 scrolls followed). Verification is unchanged: only the Observer readback verifies a field."""
        status = getattr(self.channel, 'capability_field_status', None)
        status = status() if status else None
        owned = getattr(self, 'owned_widgets', {}).get(getattr(self.channel, 'stage', None)) or set()
        if status and owned:
            status = {name: 'VALUE_NOT_VERIFIED' if value == 'CONTROL_UNRECOGNIZED' and name in owned else value
                      for name, value in status.items()}
        return status

    def policy(self, mode, selector=None, point=None, *, targets=None, key=None, option=None):
        approved = sorted({_normalize(value) for _, value in self.channel.capability_approved_texts()})
        stages = '^\\d*\\s*(' + '|'.join(map(re.escape, self.channel.capability_stage_names())) + ')\\b'
        return {'selector': selector, 'mode': mode, 'x': point[0] if point else None, 'y': point[1] if point else None,
                'approved': approved, 'transition': TRANSITION_CONTROL, 'forbidden': FORBIDDEN_CONTROL,
                'commit': COMMIT_CONTROL,
                'stages': stages, 'targets': targets, 'key': key, 'option': option}

    def allowed_text(self, field, text, *, partial=False):
        values = [value for name, value in self.channel.capability_approved_texts() if name == field]
        if partial:
            return bool(values) and (text == '' or bool(text.strip()) and any(
                _normalize(text) in _normalize(value) for value in values))
        return bool(text) and any(text == value for value in values)

    def public_text(self, value):
        text = _normalize(value).rstrip(' :*')
        safe = self.channel.capability_public_labels()
        if text in safe or self.matches(value):
            return value
        template_id = text.removeprefix('template id:').strip()
        if text.startswith('template id:') and template_id.isdecimal() and 'template' in self.matches(template_id):
            return value
        return None

    def public_query(self, value):
        query = _normalize(value)
        return bool(query) and any(query in text for text in self.channel.capability_public_labels()
                                   | {_normalize(value) for _, value in self.channel.capability_approved_texts()})

    def public_facts(self, value, key=None):
        """Return known UI vocabulary, approved values, and structured state only."""
        if isinstance(value, dict):
            return {name: self.public_facts(item, name) for name, item in value.items()
                    if name not in {'class', 'aria-controls', 'aria-owns', 'formcontrolname'}}
        if isinstance(value, list):
            return [self.public_facts(item, key) for item in value]
        if isinstance(value, str):
            if key == 'kind' and value in KINDS:
                return value
            if key == 'icon_hint':
                return value if value in ICON_HINTS else None
            if key in {'tag', 'kind', 'scope', 'type', 'role', 'aria-haspopup', 'aria-autocomplete'}:
                return value if value in AX_ROLES | self.channel.capability_public_labels() or (
                    key == 'tag' and value in {'a','button','input','label','div','span','select','textarea',
                    'option','mat-option','mat-icon','mat-chip','mat-chip-row','mat-chip-grid','td','svg'}) else None
            return self.public_text(value)
        return value

    # ----- approach ledger (distinct valid recovery approaches per field) --------------------

    def verified(self, field):
        return self.channel.capability_verified_fields().get(field) is True

    def begin_attempt(self, field, approach):
        if not field:
            return
        key = (self.channel.stage, field)
        if self.verified(field):
            self.ledger.pop(key, None)
            return
        entry = self.ledger.setdefault(key, OrderedDict())
        if approach not in entry:
            failed = [name for name, data in entry.items() if data['dispatches']]
            if len(failed) >= 2:
                self.declare_stuck(field, entry)
            entry[approach] = {'dispatches': 0, 'operations': []}

    def record_attempt(self, field, approach, operation):
        entry = self.ledger.get((self.channel.stage, field), {}).get(approach)
        if entry is not None:
            entry['dispatches'] += 1
            entry['operations'] = (entry['operations'] + [operation])[-6:]

    def exhausted(self, field):
        entry = self.ledger.get((self.channel.stage, field), {})
        return not self.verified(field) and sum(1 for data in entry.values() if data['dispatches']) >= 2

    def declare_stuck(self, field, entry=None):
        entry = entry if entry is not None else self.ledger.get((self.channel.stage, field), {})
        self.browser.trace.agent_event('browser_approaches_exhausted', role='observer', stage=self.channel.stage,
                                       field=field, status='STUCK', approaches=[
                                           {'approach': name, 'dispatches': data['dispatches'],
                                            'operations': data['operations']} for name, data in entry.items()],
                                       verified_fields=self.channel.capability_verified_fields())
        raise V2Stop(self.code('STUCK_AFTER_TWO_VALID_APPROACHES'), owner='recognition')

    # ----- read-only tools ----------------------------------------------------------------

    @guarded
    async def observe(self, mode='dom', within=None, query=None, include_offscreen=True):
        if query and not self.public_query(query):
            raise Recoverable(self.code('OBSERVATION_QUERY_OUTSIDE_PUBLIC_VOCABULARY'))
        document = await self.channel.capability_document()
        identity = protected_document(self.browser)
        root = None
        if within:
            entry, _ = await self.resolve(within)
            root = entry['selector']
        issued = {}
        if mode == 'accessibility':
            rows, extra = await self.observe_accessibility(identity, root, query)
            fingerprint = hashlib.sha256(json.dumps(
                [[row['role'], row['name'], row.get('state')] for row in rows]).encode()).hexdigest()[:16]
        else:
            snapshot = await self.evaluate(INVENTORY, {'within': root, 'limit': self.observe_limit, 'digest_only': False,
                                                       'include_chrome': False, 'include_offscreen': include_offscreen,
                                                       'query': query})
            if snapshot is None:
                raise Recoverable(self.code('BROWSER_OBSERVATION_SCOPE_UNAVAILABLE'))
            snapshot.pop('fragment', None)
            rows, extra, fingerprint = snapshot.pop('rows'), snapshot, snapshot.get('digest')
        # An equivalent observation of an unchanged page adds no evidence. Its earlier refs stay
        # current; say so instead of re-sending the same inventory.
        key = json.dumps([self.channel.stage, mode, root, query, include_offscreen])
        previous = self.observations.get(key)
        if previous and previous['fingerprint'] == fingerprint and previous['document'] == identity:
            await self.same_document(document)
            untried = self.untried(extra.get('digest'))
            self.note_call('browser_observe', extra.get('digest'), mode=mode, query=bool(query), within=bool(within),
                           outcome='unchanged')
            result = {'ok': True, 'mode': mode, 'unchanged': True, 'same_as_observation': previous['number'],
                      'elements_omitted': previous['elements'], 'owned_targets': previous['owned_targets'],
                      **({'untried_on_this_page': untried} if untried else {}),
                      **({'page_scroll': extra['page_scroll']} if extra.get('page_scroll') else {}),
                      **({'target_conditions': previous['pending']} if previous['pending'] else {}),
                      'stage': self.channel.stage, 'verified_fields': self.channel.capability_verified_fields(),
                      **({'field_status': status} if (status := self.field_status()) else {}),
                      'note': ('Identical to an earlier observation of this unchanged page; its refs are still current. '
                               'Repeating it adds no evidence. '
                               + ('target_conditions name the next action on a listed owned target: take it. '
                                  if previous['pending'] else '') +
                               'Otherwise change the page or the evidence source: scroll the page '
                               'or a scrollable container, hover a card or row to reveal concealed controls, read text '
                               'with query/within, take a screenshot, or act on a current ref.')}
            self.event('browser_observe', mode=mode, query=bool(query), within=bool(within), unchanged=True,
                       same_as_observation=previous['number'], digest=extra.get('digest'), ok=True)
            return result
        elements = []
        for row in rows:
            if mode == 'accessibility':
                item = {'ref': self.issue(backend=row['backend'], document=identity, prefix='a'), 'role': row['role'],
                        'name': self.public_text(row['name'])}
                if row.get('state'):
                    item['state'] = self.public_facts(row['state'])
                matched = self.matches(row['name'])
            else:
                item = {'ref': self.issue(row, document=identity), **{key: row[key] for key in
                        ('tag', 'role', 'name', 'label', 'kind', 'scope', 'in_viewport', 'box') if row.get(key) not in (None, '')}}
                issued[row['selector']] = item['ref']
                for name in ('state', 'entered', 'aria_hidden', 'icon', 'icon_hint', 'concealed', 'scroll'):
                    if row.get(name):
                        value = self.public_facts(row[name], name)
                        if value is not None:
                            item[name] = value
                item = {name: (self.public_facts(value, name) if name in {'name','label','tag','role','kind','scope'} else value)
                        for name, value in item.items()}
                item = {name: value for name, value in item.items() if value is not None}
                matched = self.matches(row.get('name'), row.get('entered'))
            if matched:
                item['matches_payload'] = matched
            elements.append(item)
        ownership = await self.ownership(document)
        owned = await self.owned_refs(ownership, identity, issued, include_browse_icons=True)
        self.owned_widgets = {self.channel.stage: {row['field'] for row in owned
                                                   if row.get('ref') and row.get('part') == 'widget'}}
        owners = {}
        for row in owned:
            if 'ref' in row:
                owners.setdefault(row['ref'], []).append({'field': row['field'], 'part': row['part']})
        for item in elements:
            if item['ref'] in owners:
                item['owned_by'] = owners[item['ref']]
        result = {**extra, 'mode': mode, 'elements': elements}
        if ownership is not None:
            result['owned_targets'] = owned
            if ownership['pending']:
                result['target_conditions'] = ownership['pending']
            if ownership['gaps']:
                result['target_gaps'] = ownership['gaps']
        await self.same_document(document)
        result.update(stage=self.channel.stage, verified_fields=self.channel.capability_verified_fields())
        status = self.field_status()
        if status:
            result['field_status'] = status
        # Evidence novelty: the same content (rows without refs, ownership, conditions, gaps and field status on
        # the same page) reached through another query, mode or scope adds no evidence. It counts toward the
        # read-only bound like an identical observation, and its refs from the earlier observation stay current.
        content = hashlib.sha256(json.dumps(
            [self.channel.stage, result.get('digest') or fingerprint, mode,
             [{name: value for name, value in item.items() if name != 'ref'} for item in elements],
             [{name: value for name, value in row.items() if name != 'ref'} for row in owned],
             (ownership or {}).get('pending'), (ownership or {}).get('gaps'), status],
            sort_keys=True, default=str).encode()).hexdigest()
        earlier = self.evidence_seen.get(content)
        if earlier is not None:
            self.note_call('browser_observe', result.get('digest'), mode=mode, query=bool(query), within=bool(within),
                           outcome='unchanged')
            self.event('browser_observe', mode=mode, query=bool(query), within=bool(within), unchanged=True,
                       same_evidence_as_observation=earlier, digest=result.get('digest'), ok=True)
            return {'ok': True, 'mode': mode, 'unchanged': True, 'same_evidence_as_observation': earlier,
                    **({'owned_targets': owned} if ownership is not None else {}),
                    **({'target_conditions': ownership['pending']} if (ownership or {}).get('pending') else {}),
                    'stage': self.channel.stage, 'verified_fields': result['verified_fields'],
                    **({'field_status': status} if status else {}),
                    'note': ('This read returned the same evidence as an earlier observation of this unchanged page '
                             '(another query, mode or scope does not change that); its refs are still current. '
                             'Act on a current ref, change the page, or use a different evidence source.')}
        self.observation_count += 1
        self.evidence_seen[content] = self.observation_count
        while len(self.evidence_seen) > 64:
            self.evidence_seen.popitem(last=False)
        self.note_call('browser_observe', result.get('digest'), mode=mode, query=bool(query), within=bool(within),
                       elements=len(elements), outcome='observed')
        untried = self.untried(result.get('digest'))
        if untried and self.observation_count > 1:
            result['untried_on_this_page'] = untried
        self.observations[key] = {'fingerprint': fingerprint, 'document': identity, 'number': self.observation_count,
                                  'elements': len(elements), 'owned_targets': owned,
                                  'pending': (ownership or {}).get('pending') or {}}
        self.event('browser_observe', mode=mode, query=bool(query), within=bool(within),
                   elements=len(elements), digest=result.get('digest'), observation=self.observation_count,
                   overlays_open=result.get('overlays_open'), truncated=result.get('truncated'),
                   sample=[self.sample(item) for item in elements[:SAMPLE_LIMIT]], owned_targets=owned,
                   page_scroll=result.get('page_scroll'),
                   target_conditions=(ownership or {}).get('pending') or None,
                   target_gaps=(ownership or {}).get('gaps') or None, field_status=status, ok=True)
        return {'ok': True, **result}

    @staticmethod
    def sample(item):
        """Sanitized observation row for evidence (public names and structured state only)."""
        return {key: item[key] for key in ('ref', 'tag', 'role', 'name', 'label', 'kind', 'scope', 'in_viewport',
                                          'state', 'entered', 'matches_payload', 'owned_by', 'aria_hidden', 'icon',
                                          'icon_hint', 'concealed', 'scroll')
                if item.get(key) not in (None, '', [], {})}

    async def observe_accessibility(self, identity, root, query):
        session = identity[1]
        if root:
            node = await observed_node(self.browser, root)
            tree = await self.browser.guard.send('Accessibility.queryAXTree', {'backendNodeId': node[-1]}, session)
        else:
            tree = await self.browser.guard.send('Accessibility.getFullAXTree', {}, session)
        rows, total = [], 0
        for node in tree.get('nodes', ()):
            role = node.get('role', {}).get('value')
            backend = node.get('backendDOMNodeId')
            if node.get('ignored') or role not in AX_ROLES or type(backend) is not int:
                continue
            name = ' '.join(str(node.get('name', {}).get('value', '')).split())
            if role == 'StaticText' and not self.public_text(name):
                continue
            total += 1
            if query and query.casefold() not in name.casefold():
                continue
            if len(rows) >= self.observe_limit:
                continue
            states = {prop['name']: prop['value'].get('value') for prop in node.get('properties', ())
                      if prop.get('name') in AX_STATES and prop.get('value', {}).get('value') not in (None, False, '')}
            rows.append({'backend': backend, 'role': role, 'name': name, **({'state': states} if states else {})})
        return rows, {'matched': total, 'truncated': total > len(rows)}

    @guarded
    async def inspect(self, ref):
        document = await self.channel.capability_document()
        entry, identity = await self.resolve(ref)
        page, _ = await self.digest()
        key = (self.channel.stage, entry['selector'])
        if page and self.inspections.get(key) == (page, identity[:6]):
            self.note_call('browser_inspect', page, ref=ref, outcome='unchanged')
            self.event('browser_inspect', ref=ref, unchanged=True, ok=True)
            return {'ok': True, 'ref': ref, 'unchanged': True,
                    'verified_fields': self.channel.capability_verified_fields(),
                    'note': 'This element and page are unchanged since its last inspection; the earlier facts still hold.',
                    **({'untried_on_this_page': untried} if (untried := self.untried(page)) else {})}
        facts = await self.evaluate(INSPECT, {'selector': entry['selector'], 'depth': 3})
        if facts is None:
            raise Recoverable(self.code('BROWSER_REFERENCE_STALE'))
        handlers = await self.event_handlers(identity)  # structural event names; added after privacy filtering
        try:
            async with asyncio.timeout(3):
                tree = await self.browser.guard.send('Accessibility.getPartialAXTree',
                                                     {'backendNodeId': identity[-1], 'fetchRelatives': False}, identity[1])
            node = next((row for row in tree.get('nodes', ()) if row.get('backendDOMNodeId') == identity[-1]), {})
            facts['accessibility'] = {'role': node.get('role', {}).get('value'), 'ignored': node.get('ignored', False),
                                      'name': ' '.join(str(node.get('name', {}).get('value', '')).split())[:80],
                                      'states': {prop['name']: prop['value'].get('value') for prop in node.get('properties', ())
                                                 if prop.get('name') in AX_STATES}}
        except (RuntimeError, TimeoutError) as error:
            facts['accessibility_gap'] = getattr(error, 'code', type(error).__name__)
        await self.same_document(document)
        matched = self.matches(facts['element'].get('name'), facts['element'].get('entered'),
                               *(option['text'] for option in facts['options'] if option['selected']), *facts['chips'])
        ownership = await self.ownership(document)
        owned_by = (ownership or {}).get('targets', {}).get(entry['selector'])
        public = self.public_facts(facts)
        if handlers is not None:
            public['event_handlers'] = facts['event_handlers'] = handlers
        # The page digest excludes application chrome, so a failed hit test (live eb174a55: a fixed chrome text
        # layer over the gallery search) is rechecked rather than reported unchanged after the layer goes.
        if page and facts.get('hit_test_ok') is not False:
            self.inspections[key] = (page, identity[:6])
        self.note_call('browser_inspect', page, ref=ref, outcome='inspected')
        self.event('browser_inspect', ref=ref, rebound=entry.get('rebound', False), ok=True, owned_by=owned_by,
                   event_handlers=facts.get('event_handlers'),
                   facts={'element': {name: public['element'].get(name) for name in ('tag', 'role', 'name', 'state', 'entered')
                                      if public['element'].get(name) not in (None, '')},
                          'scope': public.get('scope'), 'in_viewport': public.get('in_viewport'),
                          'enabled': public.get('enabled'), 'hit_test_ok': public.get('hit_test_ok'),
                          'obstructed_by': public.get('obstructed_by'), 'options': public.get('options', [])[:12],
                          'option_count': len(facts['options']), 'chips': public.get('chips'),
                          'errors': public.get('errors'), 'accessibility': public.get('accessibility'),
                          'matches_payload': matched or None})
        return {'ok': True, 'ref': ref, 'rebound': entry.get('rebound', False), **public,
                **({'matches_payload': matched} if matched else {}),
                **({'owned_by': owned_by} if owned_by else {}),
                'verified_fields': self.channel.capability_verified_fields()}

    async def event_handlers(self, identity, levels=5):
        """Pointer/keyboard listeners on the element and its nearest ancestors (read-only CDP). An icon
        glyph often has none; the ancestor that does is the actual interactive control."""
        session, group = identity[1], 'capability-handlers'
        interesting = {'click', 'mousedown', 'mouseup', 'pointerdown', 'pointerup', 'keydown', 'mouseenter', 'mouseover'}
        found = []
        try:
            resolved = await self.browser.guard.send('DOM.resolveNode', {'backendNodeId': identity[-1],
                                                                         'objectGroup': group}, session)
            obj = resolved.get('object', {}).get('objectId')
            for level in range(levels):
                if not obj:
                    break
                listeners = await self.browser.guard.send('DOMDebugger.getEventListeners',
                                                          {'objectId': obj, 'depth': 0}, session)
                kinds = sorted({row.get('type') for row in listeners.get('listeners', ())} & interesting)
                if kinds:
                    found.append({'level': level, 'events': kinds})
                parent = await self.browser.guard.send('Runtime.callFunctionOn', {
                    'objectId': obj, 'functionDeclaration': 'function(){return this.parentElement}',
                    'objectGroup': group}, session)
                obj = parent.get('result', {}).get('objectId')
        except Exception:
            return None
        finally:
            try:
                await self.browser.guard.send('Runtime.releaseObjectGroup', {'objectGroup': group}, session)
            except Exception:
                pass
        return {'levels_checked': levels, 'handlers': found,
                'note': 'level 0 is the element; level N is its Nth ancestor'}

    @guarded
    async def screenshot(self, ref=None):
        document = await self.channel.capability_document()
        if ref:
            entry, _ = await self.resolve(ref)
            selector, stage_view = entry['selector'], False
        else:
            selector, stage_view = await self.channel.capability_visual_anchor(), True
        before, _ = await self.digest()
        capture = await self.channel.capability_screenshot(selector, stage_view=stage_view) if selector else None
        self.images = {}
        if not capture:
            gap = self.channel.capability_last_capture_gap()
            self.note_call('browser_screenshot', before, ref=ref, outcome='unavailable')
            self.event('browser_screenshot', ok=False, code='SCREENSHOT_UNAVAILABLE', capture_gap=gap)
            return [{'type': 'text', 'text': json.dumps({'ok': False, 'code': 'SCREENSHOT_UNAVAILABLE', 'capture_gap': gap,
                                                         'next': 'Use browser_observe or browser_inspect.'})}], {}
        png, shot = capture
        current = await self.same_document(document)
        if shot.get('document', document) not in (document, current):
            raise V2Stop(self.code('BROWSER_DOCUMENT_CHANGED'), owner='browser', unsafe=False)
        if not before or (await self.digest())[0] != before:
            raise Recoverable(self.code('SCREENSHOT_LAYOUT_CHANGED'))
        key = uuid4().hex[:12]
        region, size = shot['region'], shot['size']
        self.images[key] = {'document': protected_document(self.browser), 'time': monotonic(), 'region': region,
                            'size': size, 'scroll': list(shot['scroll']) if shot.get('scroll') is not None else None,
                            'digest': before}
        metadata = {'ok': True, 'screenshot_id': key, 'width': size[0], 'height': size[1],
                    'expires_seconds': IMAGE_SECONDS, 'masked': 'privacy masks cover unapproved text',
                    'pointer': 'browser_pointer accepts this id with crop-pixel x/y'}
        self.note_call('browser_screenshot', before, ref=ref, outcome='captured')
        self.event('browser_screenshot', ok=True, focused=bool(ref))
        return [{'type': 'text', 'text': json.dumps(metadata)},
                {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,' + base64.b64encode(png).decode('ascii')}}], {}

    @guarded
    async def scroll(self, ref=None, delta_y=None):
        """Scroll a ref into view, or scroll the nearest scrollable container of a ref (else the page) by
        delta_y. Reports which element scrolled, whether it moved, and the remaining range."""
        if ref is None and delta_y is None:
            return {'ok': False, 'code': 'SCROLL_REQUIRES_REF_OR_DELTA'}
        document = await self.channel.capability_document()
        before, _ = await self.digest()
        selector = None
        if ref:
            entry, identity = await self.resolve(ref)
            selector = entry['selector']
        if ref and delta_y is None:
            was = await self.evaluate(SCROLL, {'selector': selector, 'delta': None})
            await self.browser.guard.send('DOM.scrollIntoViewIfNeeded', {'backendNodeId': identity[-1]}, identity[1])
            moved = await self.evaluate(SCROLL, {'selector': selector, 'delta': None})
            moved.update(scrolled_into_view=True, target_was_in_viewport=was['target_in_viewport'],
                         before=was['position'], moved=moved['position'] != was['position'])
        else:
            moved = await self.evaluate(SCROLL, {'selector': selector, 'delta': delta_y})
        await self.same_document(document)
        self.images = {}
        after, _ = await self.digest()
        self.note_call('browser_scroll', before, ref=ref, delta_y=delta_y, element=moved.get('scrolled_element'),
                       outcome='moved' if moved.get('moved') or after != before else 'did_not_move')
        self.event('browser_scroll', ok=True, ref=ref, delta_y=delta_y, digest=after, scrolled_element=moved.get('scrolled_element'),
                   moved=moved.get('moved'), remaining_down=moved.get('remaining_down'))
        if not moved.get('moved') and delta_y is not None:
            moved['note'] = ('Nothing moved: this element is at the end of its range or not scrollable. Scroll a '
                             'different scrollable ref (kind scrollable in browser_observe) or the other direction.')
        return {'ok': True, **moved, 'page_changed': after != before, 'next': 'Observe again for fresh positions.'}

    @guarded
    async def wait(self, condition, text=None, ref=None, timeout_ms=3000):
        document = await self.channel.capability_document()
        deadline = monotonic() + min(max(timeout_ms, 200), 10000) / 1000
        selector = None
        if condition in {'ref_visible', 'ref_gone'}:
            if not ref:
                return {'ok': False, 'code': 'WAIT_REQUIRES_REF'}
            entry = self.refs.get(ref)
            if (not entry or not entry['selector'] or entry['stage'] != self.channel.stage
                    or entry['document'] != protected_document(self.browser)):
                return {'ok': False, 'code': 'WAIT_REF_UNKNOWN_OR_UNRESOLVED'}
            selector = entry['selector']
        elif condition in {'text_visible', 'text_gone'}:
            if not text:
                return {'ok': False, 'code': 'WAIT_REQUIRES_TEXT'}
            if not self.public_query(text):
                raise Recoverable(self.code('OBSERVATION_QUERY_OUTSIDE_PUBLIC_VOCABULARY'))
        previous, stable_since, met = None, None, False
        while True:
            if condition == 'stable':
                current, _ = await self.digest()
                if current == previous:
                    stable_since = stable_since or monotonic()
                    met = monotonic() - stable_since >= .5
                else:
                    stable_since, previous = None, current
            else:
                probe = await self.evaluate(WAIT_CHECK, {'text': text if condition.startswith('text') else None,
                                                         'selector': selector})
                met = probe['present'] if condition.endswith('visible') else not probe['present']
            if met or monotonic() >= deadline:
                break
            await asyncio.sleep(.25)
        await self.same_document(document)
        self.note_call('browser_wait', previous, condition=condition, outcome='met' if met else 'not_met')
        self.event('browser_wait', condition=condition, met=met, ok=True)
        return {'ok': True, 'condition': condition, 'met': met}

    # ----- interaction ---------------------------------------------------------------------

    async def interact(self, tool, *, ref=None, mode, operation, field=None, approach=None, point=None,
                       detail=None, writes=True, image=None, text=None, option=None, key=None):
        """Common action boundary: resolve, precheck, authorize, dispatch, observe the effect."""
        document = await self.channel.capability_document()
        if writes and self.channel.capability_read_only():
            return self.reject(tool, 'STAGE_IS_READ_ONLY', field=field)
        if writes and field is None:
            return self.reject(tool, 'PAYLOAD_FIELD_REQUIRED')
        if field is not None and field not in self.channel.capability_stage_fields():
            return self.reject(tool, 'FIELD_NOT_IN_CURRENT_STAGE', field=field)
        entry, identity = (await self.resolve(ref)) if ref else (None, None)
        if ref and mode != 'focus':
            await self.browser.guard.send('DOM.scrollIntoViewIfNeeded', {'backendNodeId': identity[-1]}, identity[1])
        signature = json.dumps([tool, ref and entry['signature'], detail, point and [round(v) for v in point]])
        method = ('pointer' if tool == 'browser_pointer' else 'keyboard' if key or mode == 'type' else
                  'native-select' if mode == 'select' else 'accessibility' if ref and ref.startswith('a') else 'dom')
        check = None
        before = overlays_before = None
        text_relation = None

        async def prepare():
            nonlocal check, before, overlays_before, text_relation
            current = await self.channel.capability_document()
            if current != document:
                same = getattr(self.channel, 'capability_same_document', None)
                if same is not None and same(document, current):
                    # Settled route on the same document before dispatch: re-observe, nothing was sent.
                    raise Recoverable(self.code('BROWSER_ROUTE_SETTLED_REOBSERVE'), field=field)
                raise V2Stop(self.code('BROWSER_DOCUMENT_CHANGED'), owner='browser', unsafe=False)
            found = await self.field_targets(field, document) if writes else None
            targets = found['targets'] if found is not None else None
            current_entry, current_identity = (await self.resolve(ref)) if ref else (None, None)
            if current_identity != identity:
                raise Recoverable(self.code('BROWSER_REFERENCE_STALE'), field=field)
            before, overlays_before = await self.digest()
            if before is None:
                raise Recoverable(self.code('BROWSER_OBSERVATION_SCOPE_UNAVAILABLE'), field=field)
            if (signature, before) in self.no_effect:
                raise Recoverable(self.code('IDENTICAL_OPERATION_HAD_NO_EFFECT'), field=field)
            if image is not None:
                scroll = await self.browser.page.evaluate('[Math.round(scrollX),Math.round(scrollY)]')
                if (monotonic() - image['time'] > IMAGE_SECONDS or image['scroll'] != list(map(round, scroll))
                        or image['digest'] != before):
                    raise Recoverable(self.code('SCREENSHOT_ID_STALE'), field=field)
            check = await self.evaluate(PRECHECK, self.policy(mode, current_entry['selector'] if ref else None,
                         point, targets=targets, key=key, option=_normalize(option) if option is not None else None))
            if not check['ok']:
                details = {}
                if check.get('obstruction'):
                    details.update(obstruction=check['obstruction'],
                                   obstructed_by=self.public_facts(check.get('obstructed_by')))
                refusal = (signature, before, check['code'])
                chrome = (check.get('obstruction') or {}).get('scope') == 'app_chrome'
                if chrome:
                    # The digest excludes application chrome: a covering notification can go while the page is
                    # unchanged (live eb174a55 typed successfully into the same input 35 s later).
                    details['note'] = ('Covered by an application chrome layer outside the page content, for example '
                                       'a notification, which can disappear on its own. browser_wait, then retry.')
                elif refusal in self.refusals:
                    # Same operation, same page, same refusal: another identical attempt cannot differ.
                    details.update(repeated_refusal=True, note='This exact operation was already refused on this '
                                   'unchanged page. Change the page state or the method, or stop.')
                self.refusals.add(refusal)
                self.note_call(tool, before, ref=ref, field=field, outcome='refused:' + check['code'])
                if check['code'] == 'TARGET_NOT_OWNED_BY_PAYLOAD_FIELD' and found is not None:
                    # Say which elements this field's boundary accepts now, and what its other parts await.
                    details['owned_targets'] = await self.owned_refs(
                        {'targets': {selector: [{'field': field, 'part': spec.get('part'),
                                                 **({'purpose': spec['purpose']} if spec.get('purpose') else {})}]
                                     for selector, spec in targets.items()}}, protected_document(self.browser))
                    if found.get('pending'):
                        details['target_conditions'] = {field: list(found['pending'])}
                raise Recoverable(self.code(check['code']), field=field, ref=ref,
                                  effective=self.public_facts(check.get('effective')), **details)
            if text is not None:
                search = check['part'] in {'search', 'browse'}
                entered = (check['search_value'] or '') + text if mode == 'type' else text
                text_relation = ('empty' if entered == '' else 'exact_approved' if self.allowed_text(field, entered)
                                 else 'approved_part')
                if not self.allowed_text(field, entered, partial=search):
                    raise Recoverable(self.code('TEXT_NOT_APPROVED_PAYLOAD_VALUE'), field=field)
                if check.get('bound_values') and _normalize(entered) not in check['bound_values']:
                    raise Recoverable(self.code('TEXT_NOT_APPROVED_FOR_CONTROL'), field=field)
            if option is not None and not self.allowed_text(field, option):
                raise Recoverable(self.code('OPTION_NOT_APPROVED_PAYLOAD_VALUE'), field=field)
            return operation(check, current_entry, current_identity)

        if writes:
            await self.channel.capability_authorize_write()
            if self.exhausted(field):
                self.declare_stuck(field)
            await self.channel.capability_dispatch(prepare, field=field, tool=tool,
                                                   interaction='generic_' + tool.removeprefix('browser_'))
        else:
            await (await prepare())()
            await asyncio.sleep(.3)
            await self.channel.capability_document()
        after, overlays_after = await self.digest()
        if writes and after is None:
            raise V2Stop(self.code('WRITE_OUTCOME_UNCERTAIN'), owner='uncertain_write', unsafe=True)
        changed = after != before
        if not changed:
            self.no_effect.add((signature, before))
        history = self.page_states.setdefault(self.channel.stage, [])
        revisited = changed and after in history
        history[:] = [*history, before][-40:]
        self.images = {}
        effective = self.public_facts(check.get('effective'))
        result = {'ok': True, 'dispatched': True, 'tool': tool, 'effective_target': effective,
                  'page_changed': changed, 'overlays_open': overlays_after,
                  'overlay_change': (overlays_after or 0) - (overlays_before or 0)}
        if ref:
            try:
                target = await self.evaluate(INSPECT, {'selector': self.refs[ref]['selector'], 'depth': 0})
            except Exception:
                target = None
            if target:
                target = self.public_facts(target)
                result['target_after'] = {key: target['element'].get(key) for key in ('state', 'entered', 'name')
                                          if target['element'].get(key) is not None}
                if target['chips']:
                    result['target_after']['chips'] = target['chips']
        if text_relation:
            result['entered_text'] = text_relation
        if check.get('passive_layer'):
            result['delivered_by_focus'] = True
            result['passive_layer'] = check['passive_layer']
        self.note_call(tool, before, ref=ref, field=field, approach=approach,
                       outcome='changed' if changed else 'no_visible_change',
                       field_verified=result.get('field_verified') if field else None)
        if revisited:
            result.update(page_state_revisited=True, note=(
                'This action returned the page to a state seen earlier in this stage: it toggles rather than '
                'advances. Repeating it alternates between the same states; use a different control or method.'))
        failed_approach = False
        if field is not None:
            fields = await self.channel.capability_readback()
            settled = False
            commit = writes and check['part'] == 'commit' and key not in {'Tab', 'Shift+Tab', 'Escape'}
            if commit and fields.get(field) is not True and changed:
                # Bounded read-only settling: re-read the independent Observer until the field verifies
                # or the window ends. Nothing is re-dispatched.
                fields = await self.channel.capability_readback(settle_field=field)
                settled = True
            result.update(field=field, field_verified=fields.get(field) is True, verified_fields=fields)
            if self.history and self.history[-1].get('tool') == tool:
                self.history[-1]['field_verified'] = fields.get(field) is True
            status = self.field_status()
            if status:
                result['field_status'] = status
            if fields.get(field) is True:
                self.ledger.pop((self.channel.stage, field), None)
            elif commit:
                if changed or field not in fields:
                    # Still uncertain: stop. The predicate says whether the Observer recognized the
                    # control and saw another value, or could no longer recognize the control at all.
                    unrecognized = (status or {}).get(field) == 'CONTROL_UNRECOGNIZED'
                    self.event(tool, ok=False, dispatch_status='OUTCOME_UNVERIFIED', field=field,
                               approach=method, effective_target=effective, field_status=status,
                               settled_readback=settled)
                    raise V2Stop(self.code('WRITE_READBACK_CONTROL_UNRECOGNIZED' if unrecognized
                                           else 'WRITE_READBACK_MISMATCH'), owner='observer', unsafe=True)
                self.begin_attempt(field, method)
                self.record_attempt(field, method, {'tool': tool, 'target': effective})
                failed_approach = True
        else:
            result['verified_fields'] = self.channel.capability_verified_fields()
            result['note'] = 'Action effect is not field verification; pass field= or call observe_sms_stage.'
        self.event(tool, ok=True, dispatch_status='DISPATCHED' if writes else 'PERFORMED', field=field,
                   approach=method if writes else None, approach_label=approach, ref=ref, page_changed=changed,
                   action_part=check.get('part'), failed_approach=failed_approach, digest=after,
                   effective_target=effective, field_verified=result.get('field_verified'),
                   entered_text=text_relation, target_after=result.get('target_after'),
                   overlay_change=result['overlay_change'], field_status=result.get('field_status'),
                   page_state_revisited=revisited or None)
        if writes:
            self.channel.capability_finish_write()
        return result

    def reject(self, tool, code, **details):
        if hasattr(self.channel, 'last_blocker'):
            self.channel.last_blocker = code
        self.event(tool, ok=False, dispatch_status='NOT_DISPATCHED', code=code,
                   **{key: value for key, value in details.items()
                      if key in {'field', 'effective', 'ref', 'owned_targets', 'target_conditions', 'obstruction',
                                 'obstructed_by', 'repeated_refusal'}})
        return {'ok': False, 'dispatched': False, 'code': code, 'retry_safe': True,
                **{key: value for key, value in details.items() if value is not None}}

    @guarded
    async def click(self, ref, field=None, approach=None):
        def operation(check, entry, identity):
            point = check['point']
            return lambda: self.browser.page.click(point[0], point[1])
        return await self.interact('browser_click', ref=ref, mode='click', operation=operation, field=field,
                                   approach=approach)

    @guarded
    async def hover(self, ref):
        def operation(check, entry, identity):
            point = check['point']
            return lambda: self.browser.page.hover(point[0], point[1])
        return await self.interact('browser_hover', ref=ref, mode='hover', operation=operation, writes=False)

    @guarded
    async def type_text(self, ref, text, mode='fill', field=None, approach=None):
        if not self.allowed_text(field, text, partial=True):
            return self.reject('browser_type', 'TEXT_NOT_APPROVED_PAYLOAD_VALUE', field=field,
                               next='Type an approved payload value or a part of one.')
        if mode == 'type' and text == '':
            return self.reject('browser_type', 'EMPTY_KEYSTROKE_TEXT', field=field)

        def operation(check, entry, identity):
            if mode == 'fill':
                return lambda: self.browser.page.locator(check['fill']).fill(text, timeout=3000)

            async def keystrokes():
                await self.focus_bound_target(entry, identity)
                await self.browser.page.type(text, delay=40)
            return keystrokes
        return await self.interact('browser_type', ref=ref, mode=mode,
                                   operation=operation, field=field, approach=approach, detail=[mode, text], text=text)

    @guarded
    async def select(self, ref, option, field=None, approach=None):
        if not self.allowed_text(field, option):
            return self.reject('browser_select', 'OPTION_NOT_APPROVED_PAYLOAD_VALUE', field=field)

        def operation(check, entry, identity):
            return lambda: self.browser.page.locator(entry['selector']).select_option(check['option'], timeout=3000)
        return await self.interact('browser_select', ref=ref, mode='select', operation=operation, field=field,
                                   approach=approach, detail=option, option=option)

    @guarded
    async def key(self, key, ref=None, field=None, approach=None):
        def operation(check, entry, identity):
            async def press():
                if identity is not None:
                    await self.focus_bound_target(entry, identity)
                if not check.get('approved_search'):
                    await self.browser.page.key_press(' ' if key == 'Space' else key)
                    return
                # Enter runs an owned search holding exactly approved text. A form submission it could
                # trigger (implicit submission) is blocked before any page handler sees it.
                await self.browser.page.evaluate(SUBMIT_GUARD.replace('ON', 'true'))
                try:
                    await self.browser.page.key_press('Enter')
                finally:
                    blocked = await self.browser.page.evaluate(SUBMIT_GUARD.replace('ON', 'false'))
                if blocked:
                    self.event('browser_key', form_submission_blocked=True, ok=True)
            return press
        return await self.interact('browser_key', ref=ref, mode='focus', operation=operation, field=field,
                                   approach=approach, detail=key, key=key)

    async def focus_bound_target(self, entry, identity):
        await self.browser.guard.send('DOM.focus', {'backendNodeId': identity[-1]}, identity[1])
        focused = await self.browser.page.evaluate(
            '(q=>document.activeElement===document.querySelector(q))(' + json.dumps(entry['selector']) + ')')
        if not focused or protected_document(self.browser) != identity[:6]:
            raise V2Stop(self.code('FOCUSED_TARGET_CHANGED'), owner='browser', unsafe=True)

    @guarded
    async def pointer(self, screenshot_id, x, y, gesture='click', delta_y=None, field=None, approach=None):
        image = self.images.get(screenshot_id)
        if (not image or monotonic() - image['time'] > IMAGE_SECONDS
                or image['document'] != protected_document(self.browser)):
            return self.reject('browser_pointer', 'SCREENSHOT_ID_STALE', field=field,
                               next='Take a fresh browser_screenshot.')
        width, height = image['size']
        if not (0 <= x < width and 0 <= y < height):
            return self.reject('browser_pointer', 'POINT_OUTSIDE_SCREENSHOT', field=field)
        if (gesture == 'wheel') != bool(delta_y) or gesture != 'wheel' and delta_y is not None:
            return self.reject('browser_pointer', 'DELTA_Y_REQUIRES_WHEEL_GESTURE', field=field)
        region = image['region']
        scroll = await self.browser.page.evaluate('[Math.round(scrollX),Math.round(scrollY)]')
        if image['scroll'] is not None and list(image['scroll']) != list(map(round, scroll)):
            return self.reject('browser_pointer', 'SCREENSHOT_STALE_AFTER_SCROLL', field=field)
        point = (region[0] + x * region[2] / width, region[1] + y * region[3] / height)

        def operation(check, entry, identity):
            page = self.browser.page
            if gesture == 'hover':
                return lambda: page.hover(*point)
            if gesture == 'wheel':
                return lambda: page.scroll(point[0], point[1], 0, delta_y)
            return lambda: page.click(*point)
        return await self.interact('browser_pointer', mode='hover' if gesture != 'click' else 'click', point=point,
                                   operation=operation, field=field, approach=approach,
                                   detail=[gesture, delta_y], writes=gesture == 'click', image=image)

    # ----- registration ---------------------------------------------------------------------

    def registered_tools(self, *, fields):
        strict = ConfigDict(extra='forbid', strict=True)
        Field_ = Literal.__getitem__(tuple(fields)) if fields else str
        target = dict(field=(Field_, Field(..., description='The receiving control must belong to this approved field.')),
                      approach=(str | None, Field(None, max_length=40, description='Short label of the method; '
                                                  'the action and reference determine the recovery method.')))

        def model(name, **spec):
            return create_model(name, __config__=strict, **spec)

        Ref = (str, Field(..., pattern=r'^[ea]\d{1,6}$', description='Element ref from browser_observe.'))
        catalog = [
            ('browser_observe', self.observe, model('BrowserObserve',
                mode=(Literal['dom', 'accessibility'], 'dom'),
                within=(str | None, Field(None, pattern=r'^[ea]\d{1,6}$')),
                query=(str | None, Field(None, max_length=60)), include_offscreen=(bool, True)),
             'Discover visible controls, dropdowns, popups/overlays, chips, menus, calendars, headings and messages '
             'with refs, roles, names, labels, state and entered text. mode=accessibility reads the AX tree. '
             'query filters by text and also returns plain text elements that contain it (for example a card '
             'title); within scopes to a ref and lists its text too. Unnamed icon-only controls carry icon_hint '
             '(search, more, filter, next, ...); concealed=true marks a control painted only on hover (hover its '
             'card or row first); kind scrollable rows are nested scroll containers with scroll.top/max; '
             'page_scroll gives the page position and range. owned_targets lists the refs that field writes may '
             'currently target (field, part and purpose); target_conditions describe the observed state of each '
             'field and the next action it makes available. part browse is a region: any control inside it may be clicked, '
             'hovered, keyed or searched with that field to browse (pages, filters, menus), except controls that '
             'commit a value, which need the commit target. target_conditions names what a field\'s other parts '
             'still await. Browse regions list visible icon_candidates even when query returns no matches. '
             'Inspect a relevant candidate or try its current ref with the region field; normal write checks apply. '
             'An identical observation of an unchanged page returns unchanged=true and keeps earlier refs current.'),
            ('browser_inspect', self.inspect, model('BrowserInspect', ref=Ref),
             'Inspect one ref: DOM subtree, accessibility node, state, entered text, owned options, nearby chips, '
             'validation errors, viewport/hit-test, obstruction, and event_handlers (which ancestor level actually '
             'listens for clicks: an icon glyph is often handled by a parent).'),
            ('browser_screenshot', self.screenshot, model('BrowserScreenshot', ref=(str | None, Field(None, pattern=r'^[ea]\d{1,6}$'))),
             'Privacy-checked PNG of the stage (or around a ref). Returns screenshot_id for browser_pointer.'),
            ('browser_scroll', self.scroll, model('BrowserScroll', ref=(str | None, Field(None, pattern=r'^[ea]\d{1,6}$')),
                delta_y=(int | None, Field(None, ge=-2000, le=2000))),
             'Scroll a ref into view, or scroll by delta_y pixels: with a ref, its nearest scrollable container '
             '(or the ref itself if scrollable); without one, the page (or its single main scroll container). '
             'Reports scrolled_element, moved, position, max and remaining_down/up. browser_pointer gesture=wheel '
             'scrolls whatever is under a screenshot point.'),
            ('browser_wait', self.wait, model('BrowserWait',
                condition=(Literal['text_visible', 'text_gone', 'ref_visible', 'ref_gone', 'stable'], ...),
                text=(str | None, Field(None, max_length=80)), ref=(str | None, Field(None, pattern=r'^[ea]\d{1,6}$')),
                timeout_ms=(int, Field(3000, ge=200, le=10000))),
             'Wait for text or a ref to appear/disappear, or for the page to stop changing.'),
            ('browser_click', self.click, model('BrowserClick', ref=Ref, **target),
             'Click the actionable element at a ref (decorative icons resolve to their control). With field=, the '
             'element under the pointer must be one of that field\'s owned_targets; a refusal lists them. '
             'Stage transitions use advance_sms_stage.'),
            ('browser_type', self.type_text, model('BrowserType', ref=Ref, text=(str, Field(..., max_length=200)),
                mode=(Literal['fill', 'type'], 'fill'), **target),
             'Enter text into an input at a ref (or its single inner input). fill replaces; type sends keystrokes '
             '(for search-as-you-type). Text must be an approved payload value or a part of one; fill "" clears. '
             'Entry is delivered by focus, so a passive transparent layer does not block it (a modal, a popup or '
             'an interactive cover still does).'),
            ('browser_select', self.select, model('BrowserSelect', ref=Ref, option=(str, Field(..., max_length=200)), **target),
             'Choose an option by visible text in a native <select>.'),
            ('browser_hover', self.hover, model('BrowserHover', ref=Ref), 'Hover over a ref (reveals menus/actions).'),
            ('browser_key', self.key, model('BrowserKey', key=(Literal[ALLOWED_KEYS], ...),
                ref=(str | None, Field(None, pattern=r'^[ea]\d{1,6}$')), **target),
             'Press a key on a ref (focused first) or on the currently focused element.'),
            ('browser_pointer', self.pointer, model('BrowserPointer', screenshot_id=(str, Field(..., max_length=20)),
                x=(float, ...), y=(float, ...), gesture=(Literal['click', 'hover', 'wheel'], 'click'),
                delta_y=(int | None, Field(None, ge=-2000, le=2000)),
                field=(Field_ | None, Field(None, description='Approved field required for click.')),
                approach=target['approach']),
             'Coordinate fallback on a fresh browser_screenshot (crop pixels). The element under the point gets the '
             'same scope and control checks as browser_click.'),
        ]
        tools = []
        for name, handler, schema, description in catalog:
            tools.append(StructuredTool.from_function(
                coroutine=handler, name=name, description=description, args_schema=schema,
                **({'response_format': 'content_and_artifact'} if name == 'browser_screenshot' else {})))
        return tools
