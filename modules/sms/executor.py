"""Deterministic SMS actions and fresh readback for the protected campaign tab."""

import asyncio
import calendar
import base64
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from time import monotonic
from typing import Literal
from urllib.parse import urlsplit

from langchain_core.tools import StructuredTool
from pydantic import StrictFloat, StrictStr, create_model

from app.browser_mcp import EmptyArguments
from browser.discovery import login_page_context
from browser.observed_control import observed_node, protected_document, stagehand_locator
from modules.sms.picker_preparation import GALLERY_CONTROLS, OPENER_CHECK, current_picker, picker_probe
from modules.sms.preflight import SETUP_DESCRIPTION
from modules.whatsapp.browser_baseline import reject_security_negatives
from modules.whatsapp.contract import FieldBinding, V2Stop
from modules.whatsapp.destination import campaign_step_route
from modules.whatsapp.observation import (CAMPAIGN_PICKER_HELPERS, CAMPAIGN_RADIO_LABEL_HELPER, PREVIEW_PAIR_HELPERS,
                                         TAG_CHIP_HELPERS, V2_LABEL_HELPERS)
from modules.whatsapp.page1_transition import CAMPAIGN_HEADER_BINDING


# Live 3aa002bf: paired SDK/CDP retained only the exact pathname digest.
OBSERVED_PREVIEW_PATH_SHA256 = '89322532bfb6971f93c3f23debe5e50489d0ecc7a74f74212e1001f36bdbb85b'


from browser.calendar_targets import schedule_calendar_view  # noqa: E402  (shared; re-exported)


from browser.calendar_targets import schedule_display as sms_schedule_display  # noqa: E402,F401  (shared)


def sms_schedule_renderings(when):
    """Lower-case renderings of the approved wall time, for comparing with displayed summary text."""
    days = {when.strftime('%d'), str(when.day)}
    times = {when.strftime('%H:%M'), when.strftime('%I:%M %p'), when.strftime('%I:%M %p').lstrip('0')}
    dates = {pattern.replace('DD', day) for day in days for pattern in (
        when.strftime('%b DD, %Y'), when.strftime('DD %b %Y'), when.strftime('%B DD, %Y'), when.strftime('DD %B %Y'),
        when.strftime('DD/%m/%Y'))}
    return {f'{date} {clock}'.casefold() for date in dates for clock in times} | {
        f'{date}, {clock}'.casefold() for date in dates for clock in times}


@dataclass(frozen=True)
class Field:
    kind: str
    labels: tuple[str, ...]


STAGES = {
    'setup': {'campaign_name': Field('text', ('campaign name',)), 'tag': Field('select', ('tag', 'add tag', 'add tags', 'tags'))},
    'audience': {'audience_type': Field('radio', ('segments/lists',)),
                 'include_audience': Field('select', ('included audience', 'include list/segment', 'include audience'))},
    'content': {'channel': Field('select', ('channel', 'sms channel', 'channel name')), 'sender_id': Field('select', ('sender id',)),
                'custom_domain': Field('select', ('custom domain',)), 'template': Field('template', ('template',))},
    'schedule': {'send_type': Field('radio', ('send later',)), 'schedule_datetime': Field('schedule', ('scheduled datetime',))},
    'preview': {},
}
FIELD_PREREQUISITES = {
    'include_audience': ('audience_type',),
    'sender_id': ('channel',),
    'custom_domain': ('channel',),
    'template': ('channel', 'sender_id', 'custom_domain'),
    'schedule_datetime': ('send_type',),
}


def unresolved_prerequisites(field, verified):
    return tuple(name for name in FIELD_PREREQUISITES.get(field, ()) if verified.get(name) is not True)


FIELDS = {name: field for stage in STAGES.values() for name, field in stage.items()}
ACTION_FIELDS = {'set_sms_field': frozenset(name for name, field in FIELDS.items() if field.kind in {'text', 'radio', 'select'}),
                 'select_sms_audience_label': frozenset({'audience_type'}),
                 'use_sms_template': frozenset({'template'}), 'apply_sms_schedule': frozenset({'schedule_datetime'})}
CAPABILITIES = frozenset((stage, action, name) for stage, fields in STAGES.items() for action, allowed in ACTION_FIELDS.items()
                         for name in allowed & fields.keys())
AUDIENCE_PICKER_ACTIONS = {'open_sms_audience_picker', 'search_sms_audience_picker', 'select_sms_audience_option'}
AUDIENCE_PICKER_NAMES = ('target audience', 'included audience', 'include audience', 'include list/segment',
                         'include lists', 'include segments', 'include lists/segments')
SHARED_BROWSER_ACTIONS = frozenset('browser_' + action for action in
    ('observe', 'dom', 'inspect', 'scroll', 'wait', 'options', 'click', 'type', 'search', 'select', 'verify', 'screenshot', 'pointer', 'key'))
PICKER_PREPARATION = {('content', 'template', 'opener'): 'click', ('content', 'template', 'search'): 'search'}


SURFACE = r'''(config => {
''' + V2_LABEL_HELPERS + SETUP_DESCRIPTION + TAG_CHIP_HELPERS + GALLERY_CONTROLS + PREVIEW_PAIR_HELPERS + r'''
 const norm = value => String(value ?? '').replace(/\s+/g, ' ').trim();
 const label = node => {
   const labels = [...(node.labels || [])];
   const implicit = labels.length === 1 && labels[0].contains(node) && !node.hasAttribute('aria-label') ?
     [...labels[0].childNodes].filter(child=>child!==node).map(child=>child.textContent).join(' ') : null;
   return norm(implicit ?? fieldLabel(node, 'dom')).replace(/[\s:*]+$/g, '').toLowerCase();
 };
 const text = node => norm(node?.innerText ?? node?.textContent);
 const visible = node => !!node && node.getClientRects().length > 0 &&
   getComputedStyle(node).visibility === 'visible' && !node.closest('[aria-hidden=true],[inert]');
 const enabled = node => visible(node) && !node.matches(':disabled,[readonly]') && !node.closest('[aria-disabled=true]');
''' + CAMPAIGN_HEADER_BINDING + CAMPAIGN_RADIO_LABEL_HELPER + CAMPAIGN_PICKER_HELPERS + r'''
 const unique = nodes => nodes.length === 1 ? nodes[0] : null;
 const selector = node => {
   if (!node) return null;
   const parts = [];
   for (let el=node; el && el!==document.body; el=el.parentElement) {
     const siblings=[...el.parentElement.children].filter(n=>n.localName===el.localName);
     parts.unshift(CSS.escape(el.localName)+':nth-of-type('+(siblings.indexOf(el)+1)+')');
   }
   return 'body > '+parts.join(' > ');
 };
 const state = n => {
   const r = n?.getBoundingClientRect();
   return {selector:selector(n), enabled:!!n&&enabled(n), tag:n?.tagName??null,
     role:n?.getAttribute('role')??null, type:n?.type??null,
     in_viewport:!!r&&r.width>0&&r.height>0&&r.right>0&&r.bottom>0&&r.left<innerWidth&&r.top<innerHeight};
 };
 const title = config.stage;
 const activeStep = n => [n,n.parentElement].filter(Boolean).some(p=>
   ['page','step','true'].includes(p.getAttribute('aria-current')) || p.getAttribute('aria-selected')==='true' ||
   [...p.classList].some(c=>/(^|[-_])(active|current|selected)([-_]|$)/i.test(c)));
 const headings = [...document.querySelectorAll('h1,h2,h3,h4,[role=heading]')].filter(visible);
 const stepName = n => text(n).toLowerCase();
 const titled = n => [title, 'sms '+title, 'campaign '+title, 'sms campaign '+title].includes(stepName(n));
 const landmarks = [...document.querySelectorAll('main,[role=main]')].filter(visible);
 const landmark = unique(landmarks);
 const setup = title === 'setup' ? describeSmsSetup() : null;
 const setupControl = setup?.control;
 const nameInputs = [...document.querySelectorAll('input')].filter(n=>visible(n)&&label(n)==='campaign name');
 const nameErrors = nameInputs.flatMap(n=>[
   n.getAttribute('aria-errormessage')||'', n.getAttribute('aria-describedby')||''
 ].join(' ').split(/\s+/).filter(Boolean).map(id=>document.getElementById(id))).filter(visible);
 const duplicate = /\b(?:already (?:exists|in use|used|taken)|must be unique|duplicate)\b/i;
 const messages = [...document.querySelectorAll('[role=alert],[aria-live=assertive],mat-error,.invalid-feedback')]
   .filter(visible).map(text).filter(value=>value.length<=240);
 const duplicateName = nameErrors.some(n=>text(n).length<=240&&duplicate.test(text(n))) ||
   messages.some(value=>/\b(?:campaign name|campaign (?:with|by) (?:this|that|the same) name)\b/i.test(value)&&duplicate.test(value));
 const visibleForms = [...document.querySelectorAll('form')].filter(visible);
 const stageNames = ['setup','audience','content','schedule','preview'];
 const stageName = n => norm(n.getAttribute('aria-label') || text(n)).toLowerCase().replace(/^[1-5][ .]+/,'');
 const activeNames = [...new Set([...document.querySelectorAll(
   '[aria-current="step"],[aria-selected="true"],[role="tab"].active')]
   .filter(visible).map(stageName).filter(name=>stageNames.includes(name)))];
 const stageLabels = Object.values(config.fields || {}).flatMap(spec=>spec.labels);
 // Preview label/value pairs (shared PREVIEW_PAIR_HELPERS). Live 37642105 rendered "Label:" text followed by its
 // value text in the same row; live 9ccdebfc rendered several such pairs as alternating cells of one row. dt/dd
 // pairs remain supported. A displayed label whose value is not read stays displayed and unmatched (fail closed).
 const previewPairs = title!=='preview' ? [] : previewPairsIn(document.body, visible);
 const anchors = title==='setup' ? [] : title==='preview' ? previewPairs.filter(p=>p.key==='campaign name').map(p=>p.label) :
   [...document.querySelectorAll(controlSelector)]
   .filter(n=>(visible(n) || title==='audience' && campaignRadioLabel(n,document,config.values.audience_type)) &&
     stageLabels.includes(label(n)));
 // Preview identity (live 37642105): one "Campaign details" heading and one SAVE & PUBLISH action (never clicked).
 const detailsHeadings = title==='preview' ? headings.filter(n=>stepName(n)==='campaign details') : [];
 const finalActions = title==='preview' ? [...document.querySelectorAll('button,[role=button],input[type=button]')]
   .filter(n=>visible(n) && norm(n.getAttribute('aria-label') || n.value || text(n)).toLowerCase()==='save & publish') : [];
 let previewRoot = title==='preview' && anchors.length===1 && detailsHeadings.length===1 ? anchors[0] : null;
 while (previewRoot && !previewRoot.contains(detailsHeadings[0])) previewRoot = previewRoot.parentElement;
 const scopedRoots = !setup && !landmark && anchors.length ? [...document.querySelectorAll(
   '[role=tabpanel],form,[role=form],section,[role=region],.mat-horizontal-stepper-content,.mat-vertical-stepper-content')]
   .filter(n=>visible(n) && anchors.every(anchor=>n.contains(anchor))) : [];
 const explicitPanel = unique(scopedRoots.filter(n=>n.matches('[role=tabpanel],.mat-horizontal-stepper-content,.mat-vertical-stepper-content')));
 const ownedScope = explicitPanel || unique(scopedRoots.filter(n=>!scopedRoots.some(other=>other!==n && n.contains(other))));
 const scope = setup ? (landmark?.contains(setupControl) ? landmark :
                        visible(setupControl?.form) ? setupControl.form : landmark || unique(visibleForms)) :
   title==='preview' ? landmark || previewRoot || ownedScope : landmark || ownedScope;
 const markers = scope ? [...scope.querySelectorAll('li,button,a,[aria-current],[aria-selected]')].filter(visible) : [];
 const conflicting = markers.some(n=>['setup','audience','content','schedule','preview'].includes(stepName(n)) &&
                                      stepName(n)!==title && activeStep(n)) || activeNames.some(name=>name!==title);
 const scopedAnchors = scope ? anchors.filter(anchor=>scope.contains(anchor)).length : 0;
 const namedScope = !!scope && (headings.some(n=>scope.contains(n)&&titled(n)) || markers.some(n=>titled(n)&&activeStep(n)));
 const activeIdentity = activeNames.length===1 ? activeNames[0]===title : !activeNames.length && location.hash==='#'+title;
 const previewIdentity = title==='preview' && !!scope && scopedAnchors===1 && detailsHeadings.length===1 &&
   scope.contains(detailsHeadings[0]) && finalActions.length===1;
 const stageVisible = setup ? !!setupControl && setup.setup_view : !!scope && !conflicting &&
   (landmark && namedScope || scopedAnchors>0 && (namedScope || activeIdentity) || previewIdentity);
 // Content can render its template library beside the bound fields form.
 // Use the nearest common container of that form and its template-labeled sibling.
 const outsideContent = 'nav,header,footer,aside,iframe,[inert],[aria-hidden=true]';
 const contentParent = scope?.parentElement;
 const templateSibling = title==='content' && stageVisible && scope.matches('form') &&
   contentParent?.matches('div,section,[role=region],[role=tabpanel]') && !contentParent.closest(outsideContent) &&
   [...contentParent.children].some(sibling=>sibling!==scope && visible(sibling) &&
     [...sibling.querySelectorAll('a,button,h1,h2,h3,h4,[role=heading],[role=button]')].some(n=>
       visible(n) && !n.closest(outsideContent) &&
       [n.getAttribute('aria-label'),n.getAttribute('title'),text(n)]
         .some(value=>/\btemplates?\b/i.test(norm(value)))));
 // Discovery does not establish field ownership or stage completion.
 const panels = [...document.querySelectorAll('[role=tabpanel]')].filter(visible);
 const discoveryRoot = !conflicting ? (stageVisible ? (templateSibling ? contentParent : scope) :
   activeIdentity ? landmark || unique(panels) : null) : null;
 const shape = {visible_landmarks:landmarks.length,visible_forms:visibleForms.length,
   conflicting_active_stage:conflicting,active_steps:activeNames,stage_anchor_count:anchors.length,
   scoped_stage_anchors:scopedAnchors,candidate_scope_count:scopedRoots.length,
   scope_source:scope===landmark && scope ? 'MAIN' : scope && scope===previewRoot ? 'PREVIEW_DETAILS' :
     ownedScope ? 'STAGE_CONTAINER' : null,
   ready_state:document.readyState,
   ...(title==='preview' ? {details_headings:detailsHeadings.length, final_actions:finalActions.length,
     label_pairs:previewPairs.length, readable_pairs:previewPairs.filter(p=>p.value!==null).length,
     // Why each Preview label was or was not read. Only fixed contract labels leave the page; others are 'other'.
     pair_diagnostics:previewPairs.slice(0,40).map(p=>({
       label:Object.values(config.preview_labels||{}).flat().includes(p.key) ? p.key : 'other',
       reason:p.reason, row_labels:p.row_labels, trailing_unlabeled:p.trailing_unlabeled}))} : {})};
 const buttons = (root, names, transition=false) => unique([...root.querySelectorAll('button,input[type=button],[role=button]')]
   .filter(n=>enabled(n) && !n.closest('a,[formaction]') &&
     (transition || n.type !== 'submit' || !n.form) &&
     names.includes(norm(n.getAttribute('aria-label') || n.value || text(n)).toLowerCase())));
 const ownedPicker = title==='content' && !conflicting && config.owned_template_picker ?
   document.querySelector(config.owned_template_picker) : null;
 const templateState = () => {
   const wanted = config.values.template;
   const templateVisible = n => visible(n) && !n.closest(outsideContent);
   const cards = [...((ownedPicker || discoveryRoot)?.querySelectorAll('article,[role=listitem]') || [])]
     .filter(templateVisible);
   const nameMatches = cards.filter(n=>norm(n.getAttribute('aria-label'))===wanted ||
     [...n.querySelectorAll('h1,h2,h3,h4,[role=heading]')].some(h=>visible(h)&&text(h)===wanted));
   const idMatches = cards.filter(n=>n.getAttribute('data-template-id')===String(config.template_id));
   const exact = idMatches.filter(n=>nameMatches.includes(n));
   const root = ownedPicker || discoveryRoot;
   const direct = n => norm([...n.childNodes].filter(child=>child.nodeType===Node.TEXT_NODE)
     .map(child=>child.textContent).join(' '));
   const nodes = [...(root?.querySelectorAll('*') || [])];
   const gallery = unique(nodes.filter(n=>templateVisible(n) &&
     /^select from existing templates(?: or)?$/i.test(direct(n))));
   const afterHeading = n => !n.contains(gallery) &&
     !!(gallery.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_FOLLOWING);
   const inline = gallery ? nodes.filter(n=>afterHeading(n) && templateVisible(n)) : [];
   const names = inline.filter(n=>[direct(n), norm(n.getAttribute('title')),
     norm(n.getAttribute('aria-label'))].includes(wanted));
   const namesOnly = names.filter(n=>!names.some(child=>child!==n && n.contains(child)));
   const idOf = n => /^ID:\s*(\d+)(?:\s*\|?\s*DLT ID:\s*\S+)?$/i.exec(text(n))?.[1] ?? null;
   const ids = inline.filter(n=>idOf(n) && ![...n.children].some(child=>idOf(child)===idOf(n)));
   const matches = [];
   for (const name of namesOnly) {
     const owners = [];
     for (let owner=name.parentElement; owner && owner!==root && afterHeading(owner); owner=owner.parentElement) {
       const ownedIds = ids.filter(node=>owner.contains(node));
       if (ownedIds.length>1 || namesOnly.some(n=>n!==name && owner.contains(n))) break;
       if (ownedIds.length===1 && idOf(ownedIds[0])===String(config.template_id)) owners.push(owner);
     }
     if (owners.length) matches.push({name, owners});
   }
   const match = unique(matches);
   const card = match?.owners[0] || (!matches.length ? unique(exact) : null);
   const namedAction = n => [n.getAttribute('aria-label'),n.getAttribute('title'),n.value,direct(n)]
     .map(value=>norm(value).toLowerCase()).filter(Boolean);
   const labels = n => [...namedAction(n),text(n).toLowerCase(),
     ...[...n.children].filter(templateVisible).map(child=>direct(child).toLowerCase())];
   const prohibited = n => namedAction(n).some(label=>
     /\b(?:publish|activate|send|save|finish later|create|edit|duplicate|delete)\b/i.test(label));
   const safeActions = owner => [...owner.querySelectorAll('button,input[type=button],[role=button],[role=menuitem],a[href]')]
     .filter(n=>enabled(n) && !n.closest('[formaction]') && !(n.type==='submit' && n.form) &&
       !n.closest('a[target],a[download],a[ping]') && (!n.closest('a[href]') ||
       ['','#','javascript:void(0)','javascript:void(0);'].includes(n.closest('a[href]').getAttribute('href').trim())));
   let menu = null, popup = null, use = null;
   if (match) {
     for (const owner of match.owners) {
       const actions = safeActions(owner);
       const triggers = actions.filter(n=>!prohibited(n) && (n.getAttribute('aria-haspopup')==='menu' ||
         galleryDots(n,owner,match.name) ||
         labels(n).some(label=>['more options','more actions','more_horiz','more_vert',
           '\u2026','\u22ef','\u22ee','...','\u2022\u2022\u2022'].includes(label))));
       if (triggers.length>1) break;
       if (triggers.length!==1) continue;
       menu = triggers[0];
       const linked = new Set(['aria-controls','aria-owns'].flatMap(k=>
         (menu.getAttribute(k)||'').split(/\s+/).filter(Boolean)));
       const associated = [...linked].map(id=>unique([...document.querySelectorAll('#'+CSS.escape(id))]))
         .filter(n=>templateVisible(n) && n.matches('[role=menu]'));
       const opened = config.template_menu_context;
       const newlyOpened = opened?.trigger===selector(menu) ? [...document.querySelectorAll('[role=menu]')]
         .filter(n=>templateVisible(n)&&!opened.prior.includes(selector(n))) : [];
       const nearby = menu.getAttribute('aria-expanded')==='true' && newlyOpened.length===1 ? newlyOpened
         .filter(n=>{
           if(!templateVisible(n))return false;
           const a=menu.getBoundingClientRect(), b=n.getBoundingClientRect();
           return b.left<=a.right+60 && b.right>=a.left-60 && b.top<=a.bottom+60 && b.bottom>=a.top-60 &&
             safeActions(n).some(action=>labels(action).includes('use'));
         }) : [];
       popup = unique(associated.length ? associated : nearby);
       use = unique([...new Set([...actions,...(popup ? safeActions(popup) : [])])].filter(n=>
         labels(n).includes('use') && !prohibited(n)));
       break;
     }
   }
   // Netcore replaces the gallery with a summary headed by Change Template.
   // Bind the visible name and Template ID within that summary, independently of the clicked card.
   const selectedIdOf = n => /^Template ID\s*:{1,2}\s*(\d+)$/i.exec(text(n))?.[1] ?? null;
   const summaryIds = inline.filter(n=>selectedIdOf(n) &&
     ![...n.children].some(child=>selectedIdOf(child)===selectedIdOf(n)));
   const changes = inline.filter(n=>n.matches('button,[role=button],a') && labels(n).includes('change template'));
   const change = unique(changes);
   let summary = null;
   if (change && !ownedPicker) {
     // The smallest block around Change Template holding one Template ID and one exact name (its own text
     // node). Live c943cd34: the name element held the ID line as a child, so a name that "does not contain
     // the ID" and a fixed document order rejected the genuine summary. Gallery card IDs end the climb.
     for (let owner=change.parentElement; owner && owner!==root && afterHeading(owner); owner=owner.parentElement) {
       const found = summaryIds.filter(n=>owner.contains(n));
       const displayedNames = inline.filter(n=>owner.contains(n) && direct(n)===wanted);
       if (found.length>1 || displayedNames.length>1 || ids.some(n=>owner.contains(n))) break;
       if (!found.length) continue;
       summary = {name_matches:displayedNames.length===1, id_matches:selectedIdOf(found[0])===String(config.template_id)};
       if (displayedNames.length===1) break;
     }
   }
   const selected = unique([...(discoveryRoot?.querySelectorAll('[data-selected-template-id]') || [])]
     .filter(templateVisible));
   const filterNames = n => [label(n), norm(n.getAttribute('placeholder')), norm(n.getAttribute('title'))]
     .map(value=>value.toLowerCase());
   const searchLabel = /^(?:search|find|filter)(?: for)? (?:by )?(?:sms )?templates?(?: (?:by )?(?:name|id))?$/;
   const searchToggle = gallerySearchToggle(root);
   const searches = nodes.filter(n=>enabled(n) && n.matches('input[type=search],input[type=text],input:not([type])') &&
     !['username','current-password','new-password','one-time-code'].includes(n.autocomplete) &&
     (inline.includes(n) && filterNames(n).some(value=>searchLabel.test(value)) || galleryToolbarSearch(root,n)));
   const search = unique(searches);
   const byId = !!search && filterNames(search).some(value=>searchLabel.test(value) && /\bid$/.test(value));
   const pagination = inline.filter(n=>n.matches('button,[role=button],a[href]') &&
     namedAction(n).some(value=>/^(?:load more|show more templates|next page|previous page)$/.test(value)) &&
     !prohibited(n) && safeActions(n.parentElement).includes(n));
   const enclosing = list => { let a = list[0]; while (a && !list.every(x => a.contains(x))) a = a.parentElement; return a; };
   const galleryRegion = gallery && ids.length ? enclosing([gallery, ...ids, ...pagination]) : null;
   const selectedMatch = changes.length || summaryIds.length ? !!summary?.name_matches && summary.id_matches :
     !!selected && selected.getAttribute('data-selected-template-id')===String(config.template_id) && text(selected)===wanted;
   return {...state(card), hover:state(match?.name || card), pointer_over: !!card && card.matches(':hover'),
     binding_checks:{visible_card_count:cards.length, inline_gallery_visible:!!gallery,
       exact_name_count:gallery?namesOnly.length:nameMatches.length,
       exact_id_count:gallery?ids.filter(n=>idOf(n)===String(config.template_id)).length:idMatches.length,
       exact_name_and_id_count:matches.length || exact.length,
       rendered_id_label_count:ids.length, named_gallery_search_count:searches.length,
       pagination_cue_count:pagination.length, gallery_search_toggle_bound:!!searchToggle,
       selected_summary_bound:!!summary, selected_name_matches:summary?.name_matches ?? false,
       selected_id_matches:summary?.id_matches ?? false},
     menu: state(match ? menu : card && buttons(card,['more options','more actions','\u22ee','...'])),
     use: state(match ? use : card && buttons(card,['use'])),
     gallery_ids:ids.map(idOf), pagination:pagination.map(selector),
     gallery_search_toggle:selector(searchToggle), gallery_category:selector(galleryCategory(root)),
     gallery_region:selector(galleryRegion && root.contains(galleryRegion) ? galleryRegion : null),
     gallery_heading:selector(gallery),
     gallery_menu_popup:selector(popup),
     visible_menus:[...document.querySelectorAll('[role=menu]')].filter(templateVisible).map(selector),
     gallery_search:{search:selector(search), by_id:byId, search_count:searches.length,
       search_exact:!!search && search.value===(byId ? String(config.template_id) : wanted)},
     matched: selectedMatch};
 };
 if (!stageVisible || !scope) return {stage_visible:stageVisible, scope_available:!!scope, fields:ownedPicker?{template:templateState()}:{},
   owned_template_picker:!!ownedPicker,
   duplicate_campaign_name:duplicateName,
   observation_anchor:selector(setupControl || scope), discovery_anchor:selector(discoveryRoot),
   shape};
 const controls = [...scope.querySelectorAll('input,select,textarea')].filter(visible);
 const field = (labels, kind) => unique(controls.filter(n=>labels.includes(label(n)) &&
   (kind==='select' ? n.matches('select:not([multiple])') : n.type===kind)));
 const tagOwners = n => `${n.getAttribute('aria-controls') ?? ''} ${n.getAttribute('aria-owns') ?? ''}`
   .split(/\s+/).filter(Boolean);
 const tag_checks = {};
 let tag_candidate = null;
 const tagWidget = wanted => {
   const markers = [...scope.querySelectorAll('mat-label')].filter(visible);
   const exact = n=>text(n).toLowerCase()==='add tags';
   const anchors = markers.filter(n=>text(n).replace(/[\s:*]+$/g,'').toLowerCase()==='add tags');
   const anchor = unique(anchors);
   Object.assign(tag_checks,{label_count:anchors.length,legacy_label_count:markers.filter(exact).length,
     setup_scope:scope.contains(setupControl),initial_binding:false,popup_owned:false,exact_option_visible:false,
     target_fresh:null});
   for(let group=anchor?.parentElement, depth=1;group&&group!==scope&&depth<=5;group=group.parentElement,depth++){
     const inputs=[...group.querySelectorAll('input,select,textarea')].filter(visible);
     const grids=[...group.querySelectorAll('mat-chip-grid')].filter(visible);
     Object.assign(tag_checks,{ancestor_depth:depth,visible_input_count:inputs.length,visible_grid_count:grids.length,
       includes_campaign_name:inputs.includes(setupControl)});
     if(inputs.length>1 || inputs.includes(setupControl)) return null;
     if(!grids.length||!inputs.length)continue;
     const grid=unique(grids), input=unique(inputs);
     const dropdown=input?.matches('input[role=combobox]:is([aria-haspopup=listbox],[aria-haspopup=true])');
     const safe=!!input&&!input.closest('a,[formaction],[contenteditable=true]');
     const form=!!input&&input.form===setupControl.form;
     const gridOwner=!!grid&&grid.closest('form')===setupControl.form;
     const textInput=!!input&&input.type==='text';
     tag_candidate={input:selector(input),grid:selector(grid),group:selector(group)};
     Object.assign(tag_checks,{enabled:enabled(input),setup_form_owner:form,chip_grid_owner:gridOwner,
       combobox_dropdown:!!dropdown,safe_target:safe,effective_text_type:textInput,
       legacy_explicit_text_type:!!input?.matches('input[type=text]')});
     if(!gridOwner||!form||!dropdown||!textInput||!safe||!enabled(input))return null;
     tag_checks.initial_binding=true;
     const chips=[...grid.querySelectorAll('mat-chip-row,mat-chip,mat-chip-option')].filter(visible);
     const chip=unique(chips);
     const chipLabels=chip ? [...chip.querySelectorAll('.mat-mdc-chip-action-label,.mdc-evolution-chip__text-label')].filter(visible) : [];
     // Material nests the text label inside its action label. Collapse only
     // labels on one containment chain; sibling labels remain ambiguous.
     const labelLeaves=chipLabels.filter(n=>!chipLabels.some(other=>other!==n&&n.contains(other)));
     const chipLabel=unique(labelLeaves);
     const labelAgrees=!!chipLabel&&chipLabels.every(n=>n===chipLabel||
       n.contains(chipLabel)&&text(n)===text(chipLabel));
     const selectedMatches=!!chip&&(chipLabels.length ? labelAgrees&&text(chipLabel)===wanted : text(chip)===wanted);
     Object.assign(tag_checks,{selected_chip_count:chips.length,selected_label_count:chipLabels.length,
       selected_label_leaf_count:labelLeaves.length,selected_label_chain_agrees:labelAgrees,
       selected_label_matches:selectedMatches,
       selected_chips:chips.slice(0,4).map(n=>({tag:n.localName,role:n.getAttribute('role'),
         label_nodes:n.querySelectorAll('.mat-mdc-chip-action-label,.mdc-evolution-chip__text-label').length,
         button_count:n.querySelectorAll('button,[role=button]').length,whole_text_matches:text(n)===wanted}))});
     const ids=[...new Set(tagOwners(input))], id=unique(ids);
     const list=id && unique([...document.querySelectorAll('#'+CSS.escape(id))]);
     const contested=id && [...document.querySelectorAll('[aria-controls],[aria-owns]')]
       .some(n=>n!==input&&tagOwners(n).includes(id));
     const owned=list?.matches?.('[role=listbox]')&&!contested&&visible(list)&&input.getAttribute('aria-expanded')==='true';
     const rows=owned?ownedTagRows(list):[];
     const existing=n=>!n.closest('a,[href],[formaction],[data-create],[data-select2-tag]')&&
       !n.querySelector('[data-create],[data-select2-tag]')&&!/^create\b/i.test(text(n));
     const classified=rows.map(n=>{
       const chip=chipParts(n,'+');
       const plain=n.matches('mat-option[role=option]')&&!n.querySelector('button,a,[role=button]');
       // A label and a distinct add glyph do not make the row itself the add
       // control. Match the existing SMS DOM procedure; bubbling still reaches
       // row handlers, while glyph-only Angular handlers receive the click.
       const exact=chip.label===wanted;
       const action=(exact?(chip.action===n?chip.glyph:chip.action):null)||(plain&&text(n)===wanted?n:null);
       // Material icons are decorative (aria-hidden) yet receive the click.
       // Accessibility visibility stays required for the owned row; its
       // contained target needs visual actionability only.
       const selectable=existing(n)&&existing(action||n)&&enabled(n)&&!!action&&
         (enabled(action)||tagActionWithinRow(n,action));
       return {action:selectable?action:null, row:n, facts:{visible:visible(n),enabled:enabled(n),
         target_actionability:!selectable?null:enabled(action)?'ACCESSIBLE':'VISUAL_WITHIN_OWNED_ROW',
         whole_row_exact:text(n)===wanted,label_exact:chip.label===wanted,
         safe_exact_target:selectable,target_is_row:selectable&&action===n,
         existing_row:existing(n),child_binding:chip.reason,...tagChipShape(n,chip,wanted)}};
     });
     const option=unique(classified.map(x=>x.action).filter(Boolean));
     const optionRow=option?classified.find(x=>x.action===option).row:null;
     Object.assign(tag_checks,{expanded:input.getAttribute('aria-expanded')==='true',popup_reference_count:ids.length,
       popup_visible:!!list&&visible(list),popup_contested:!!contested,popup_owned:!!owned,exact_option_visible:!!option,
       owned_option_count:rows.length, exact_action_count:classified.filter(x=>x.action).length,
       options:classified.slice(0,20).map(x=>x.facts), option_evidence_truncated:rows.length>20});
     return {...state(input), widget:'chip_combobox', group:selector(group), grid:selector(grid),
       selected_count:chips.length, matched:selectedMatches,
       query_empty:input.value==='', query_matches_payload:input.value===wanted,
       expanded:input.getAttribute('aria-expanded')==='true', popup:owned?selector(list):null,
       option:{...state(option),enabled:!!option&&(enabled(option)||tagActionWithinRow(optionRow,option))}};
   }
   return null;
 };
 const exactOption = (n,wanted) => n ? unique([...n.options].filter(o=>!o.disabled && !o.closest('optgroup[disabled]') &&
   norm(o.textContent)===wanted)) : null;
 const audienceMode = () => {
   const wanted = config.values.audience_type;
   const radios = [...scope.querySelectorAll('input[type=radio]')].filter(n=>
     (visible(n) || campaignRadioLabel(n,scope,wanted)) && label(n)===wanted.toLowerCase());
   const input = unique(radios);
   const custom = !radios.length ? unique([...scope.querySelectorAll('[role=radio]:not(input)')]
     .filter(n=>visible(n) && label(n)===wanted.toLowerCase() && ['true','false'].includes(n.getAttribute('aria-checked')))) : null;
   return {...state(input || custom), label_target:state(campaignRadioLabel(input,scope,wanted)),
     matched:input?.checked===true || custom?.getAttribute('aria-checked')==='true'};
 };
 const audiencePickerFacts = {};
 let audienceCandidateRows = [];
 const audiencePicker = (wanted, native) => {
   const modeSelector = audienceMode().selector;
   const mode = modeSelector ? document.querySelector(modeSelector) : null;
   const checkedInput = mode?.matches('input[type=radio]:checked') && scope.contains(mode) ? mode : null;
   const included = campaignPickerOwners('audience',checkedInput).include_audience;
   const roots = [...new Set([scope, checkedInput?.form, ...scopedRoots])].filter(Boolean);
   const inside = n => !!n && roots.some(root=>root.contains(n));
   const candidates = [...new Set(roots.flatMap(root=>[...root.querySelectorAll(
     'select,[role=combobox],[aria-haspopup=listbox]')]))].filter(n=>enabled(n)&&!n.closest('a,[formaction],[data-create]'));
   const exactListLabel = n => /^(?:select\s+)?(?:lists?\s*\/\s*segments?|segments?\s*\/\s*lists?)$/i.test(label(n));
   const exclusion = campaignHeadings('audience').exclude_audience;
   const formOwned = candidates.filter(n=>checkedInput?.form?.contains(n)&&exactListLabel(n)&&
     !exclusion.some(heading=>checkedInput.form.contains(heading)));
   const retained = config.audience_readback_selector ? unique(candidates.filter(n=>
       n.matches(config.audience_readback_selector)&&checkedInput?.form?.contains(n))) : null;
   const semantic = candidates.filter(n=>config.audience_picker_names.includes(
     norm(fieldLabel(n,'semantic')).replace(/[\s:*]+$/g,'').toLowerCase()) &&
     !/\bexclud/i.test(label(n)));
   const trigger = retained || (config.audience_picker_approach==='semantic' ? unique(semantic) :
     native || (inside(included) ? included : unique(formOwned)));
   audienceCandidateRows = candidates.slice(0,12).map(n=>({...state(n), role:n.matches('select')?'combobox':
     n.getAttribute('role')==='combobox'?'combobox':'button', evidence:{
       exact_list_label:exactListLabel(n),same_checked_mode_form:!!checkedInput?.form?.contains(n),
       in_stage_scope:scope.contains(n),inclusion_name:config.audience_picker_names.includes(label(n)),
       exclusion_heading_in_form:!!checkedInput?.form&&exclusion.some(heading=>checkedInput.form.contains(heading)),
       popup_relationship:!!(n.getAttribute('aria-controls')||n.getAttribute('aria-owns'))}}));
   Object.assign(audiencePickerFacts,{scope_roots:roots.length,scoped_controls:candidates.length,
     native_exact_label:!!native,whatsapp_owner:!!included,owner_in_campaign_scope:inside(included),
     semantic_exact_name_count:semantic.length,checked_form_exact_list_count:formOwned.length,
     retained_trigger:!!retained,trigger_bound:!!trigger,
     unclassified_shapes:candidates.slice(0,12).map(n=>({native:n.matches('select'),combobox:n.matches('[role=combobox]'),
       listbox_trigger:n.matches('[aria-haspopup=listbox]'),has_label:!!label(n),
       inclusion_cue:/\b(?:includ|target audience)/i.test(label(n)),exclusion_cue:/\bexclud/i.test(label(n)),
       popup_relationship:!!(n.getAttribute('aria-controls')||n.getAttribute('aria-owns'))}))});
   if (!trigger) return null;
   if (trigger.matches('select:not([multiple])')) {
     const option = exactOption(trigger,wanted);
     const bound = !!option && [...trigger.options].filter(o=>o.value===option.value).length===1;
     return {...state(trigger), option_value:bound ? option.value : null,
       matched:bound && trigger.selectedOptions[0]===option};
   }
   if (!trigger.matches('[role=combobox],[aria-haspopup=listbox]')) return null;
   const links = n => [...new Set(`${n.getAttribute('aria-controls') ?? ''} ${n.getAttribute('aria-owns') ?? ''}`
     .split(/\s+/).filter(Boolean))];
   const ids = links(trigger);
   const popup = unique(ids.flatMap(id=>[...document.querySelectorAll('#'+CSS.escape(id))]
     .filter(n=>visible(n)&&n.matches('[role=listbox]')&&!trigger.contains(n))));
   const owned = popup && ![...document.querySelectorAll('[aria-controls],[aria-owns]')]
     .some(n=>n!==trigger&&!popup.contains(n)&&links(n).some(id=>ids.includes(id)));
   const panel = owned ? popup : null;
   const searchInputs = [...(panel?.querySelectorAll('input') || [])].filter(n=>enabled(n) && ['text','search'].includes(n.type));
   const search = unique(searchInputs.filter(n=>n.type==='search'||n.getAttribute('role')==='searchbox'||
       /\bsearch\b/i.test(label(n)||n.placeholder)));
   const optionRows = [...(panel?.querySelectorAll('[role=option]') || [])].filter(visible);
   const option = unique(optionRows.filter(n=>enabled(n)&&!n.closest('[data-create],[data-select2-tag=true],a,[formaction]')&&
       campaignOptionExact(n,wanted,'include_audience')));
   const selected = campaignSelection(trigger);
   Object.assign(audiencePickerFacts,{popup_owned:!!panel,expanded:trigger.getAttribute('aria-expanded'),
     search_bound:!!search,search_exact:search?.value===wanted,owned_text_inputs:searchInputs.length,
     owned_visible_options:optionRows.length,exact_existing_option_bound:!!option,selected_count:selected?.length??null,
     exact_row_selected:option?.getAttribute('aria-selected')==='true',
     exact_row_checked:!!option?.querySelector('input[type=checkbox]:checked,[role=checkbox][aria-checked=true]')});
   return {...state(trigger), widget:'audience_combobox', popup:selector(panel), search:state(search), option:state(option),
     expanded:trigger.getAttribute('aria-expanded')==='true', search_exact:search?.value===wanted,
     option_rows:optionRows.slice(0,20).map(n=>({...state(n),exact:n===option,
       create:!!n.closest('[data-create],[data-select2-tag=true],a,[formaction]')})),
     matched:selected?.length===1&&selected[0]===wanted, selected_count:selected?.length??null};
 };
 const contentPickers = {};
 const contentCandidates = title==='content' ? [...scope.querySelectorAll('[role=combobox],[aria-haspopup=listbox]')]
     .filter(n=>enabled(n)&&!n.closest('a,[formaction],[data-create]')) : [];
 const contentAssociations = spec => {
   const matchesLabel = n => spec.labels.includes(label(n)) ||
     spec.labels.some(name=>label(n)==='select '+name);
   return contentCandidates.filter(n=>matchesLabel(n) || [...scope.querySelectorAll('mat-form-field')]
     .some(form=>form.contains(n)&&form.querySelectorAll('[role=combobox],[aria-haspopup=listbox],select').length===1&&
       [...form.querySelectorAll('mat-label,label')].filter(m=>visible(m)&&spec.labels.includes(
         text(m).replace(/[\s:*]+$/g,'').toLowerCase())).length===1));
 };
 const contentPicker = (key, spec, wanted) => {
   const associated=contentAssociations(spec);
   let trigger=unique(associated), complementaryOwner=false;
   if(key==='channel'&&!associated.length&&contentCandidates.length===3){
     const sender=unique(contentAssociations(config.fields.sender_id));
     const domain=unique(contentAssociations(config.fields.custom_domain));
     if(sender&&domain&&sender!==domain){
       trigger=unique(contentCandidates.filter(n=>n!==sender&&n!==domain&&n.matches('mat-select[role=combobox]')&&
         /\bchannel\b/i.test(label(n))&&!/\b(?:sender|domain|type|category|group)\b/i.test(label(n))));
       complementaryOwner=!!trigger;
     }
   }
   contentPickers[key]={scoped_comboboxes:contentCandidates.length,exact_associations:associated.length,
     channel_companion_ownership:complementaryOwner};
   if(!trigger)return null;
   const links=n=>[...new Set(((n.getAttribute('aria-controls')||'')+' '+(n.getAttribute('aria-owns')||''))
     .split(/\s+/).filter(Boolean))];
   const ids=links(trigger);
   const popup=unique(ids.flatMap(id=>[...document.querySelectorAll('#'+CSS.escape(id))])
     .filter(n=>visible(n)&&n.matches('[role=listbox]')&&!trigger.contains(n)));
   const panel=popup&&![...document.querySelectorAll('[aria-controls],[aria-owns]')]
     .some(n=>n!==trigger&&!popup.contains(n)&&links(n).some(id=>ids.includes(id)))?popup:null;
   const search=unique([...(panel?.querySelectorAll('input')||[])].filter(n=>enabled(n)&&
     ['text','search'].includes(n.type)&&(n.type==='search'||n.getAttribute('role')==='searchbox'||
     /\bsearch\b/i.test(label(n)||n.placeholder))));
   const visibleRows=[...(panel?.querySelectorAll('[role=option]')||[])].filter(visible);
   const rows=visibleRows.filter(n=>!n.querySelector('input,textarea,[role=searchbox]'));
   const eligible=rows.filter(n=>enabled(n)&&!n.closest('[data-create],[data-select2-tag=true],a,[formaction]'));
   const option=unique(eligible.filter(n=>campaignOptionExact(n,wanted,key)));
   const selectedEvidence={};
   const selected=campaignSelection(trigger,selectedEvidence);
   const matchCounts = {whitespace_only_display:0, case_only_display:0, exact_accessible_label:0,
                        exact_value_attribute:0, exact_title_attribute:0};
   for(const row of eligible.slice(0,30)){
     const display=String(row.innerText??row.textContent??'');
     const accessible=row.getAttribute('aria-label');
     if(display!==wanted&&norm(display)===wanted)matchCounts.whitespace_only_display++;
     if(norm(display)!==wanted&&norm(display).toLowerCase()===wanted.toLowerCase())matchCounts.case_only_display++;
     if(accessible===wanted)matchCounts.exact_accessible_label++;
     if(row.getAttribute('value')===wanted||row.getAttribute('data-value')===wanted)matchCounts.exact_value_attribute++;
     if(row.getAttribute('title')===wanted)matchCounts.exact_title_attribute++;
   }
   // Root URLs can omit the trailing slash without changing their destination.
   // Require the full absolute URL; bare hostnames, credentials and extra components are ambiguous.
   const rootURL=v=>{
     if(typeof v!=='string'||!/^https?:\/\/[a-z0-9.-]+\/?$/i.test(v))return null;
     try{return new URL(v).href;}catch{return null;}
   };
   const sameDomain=key==='custom_domain'&&rootURL(wanted)&&rootURL(selected?.[0])===rootURL(wanted);
   const matched=selected?.length===1&&(selected[0]===wanted||sameDomain);
   const expanded=trigger.getAttribute('aria-expanded')==='true';
   const searchExact=search?.value===wanted;
   const busy=!!(panel?.matches('[aria-busy=true]') || panel?.querySelector('[aria-busy=true],[role=progressbar]'));
   const soleDisplay=eligible.length===1 ? text(eligible[0]) : '';
   const optionMismatch=!!panel&&searchExact&&!busy&&!option&&!!soleDisplay&&soleDisplay!==wanted&&
     Object.values(matchCounts).every(count=>count===0);
   const nextOperation=matched?'verify':!panel?(expanded?'inspect_obstruction':'open'):
     option?'select_exact':search&&!searchExact?'replace_search':'inspect_options';
   Object.assign(contentPickers[key],{popup_owned:!!panel,expanded,search_bound:!!search,
     search_matches_approved:searchExact,selected_matches_approved:matched,exact_existing_option_bound:!!option,
     visible_option_rows:visibleRows.length,search_container_rows:visibleRows.length-rows.length,
     eligible_option_rows:eligible.length,disabled_option_rows:rows.filter(row=>!enabled(row)).length,
     loading:busy,approved_query_option_mismatch:optionMismatch,match_counts:matchCounts,next_operation:nextOperation});
   return {...state(trigger),widget:'content_combobox',popup:selector(panel),search:state(search),option:state(option),
     expanded,search_exact:searchExact,selection_state:selected,
     selected_attributes:{trigger_value:trigger.getAttribute('value'), trigger_data_value:trigger.getAttribute('data-value'),
       accessible_value_text:trigger.getAttribute('aria-valuetext')},
     selected_evidence:selectedEvidence,
     match_basis:matched ? (selectedEvidence.excluded_clear_control ? 'OWNED_VALUE_EXCLUDING_CLEAR_CONTROL'
       : selected[0]===wanted ? 'EXACT_DISPLAY' : 'EQUIVALENT_ABSOLUTE_ROOT_URL') : null,
     sole_search_result:key==='channel'&&searchExact&&eligible.length===1 ? {
       display:text(eligible[0]).slice(0,160),
       accessible:(eligible[0].getAttribute('aria-label') || '').slice(0,160),
       value:(eligible[0].getAttribute('data-value') || eligible[0].getAttribute('value') || '').slice(0,160)
     } : null,
     option_rows:rows.slice(0,20).map(n=>({...state(n),exact:n===option,
       create:!!n.closest('[data-create],[data-select2-tag=true],a,[formaction]'),
       ...(n===option ? {option_identity:{display:text(n).slice(0,160),
         accessible:n.getAttribute('aria-label'),
         identifier:(n.getAttribute('data-value')||n.getAttribute('value')||'').slice(0,160)}} : {})})),
     matched};
 };
 const fields = {};
 for (const [key,spec] of Object.entries(config.fields)) {
   const v = config.values[key];
   if (key==='audience_type') { fields[key]=audienceMode(); continue; }
   if (['text','radio','select'].includes(spec.kind)) {
     const n = field(spec.labels,spec.kind);
     if(key==='include_audience'){
       const widget=audiencePicker(v,n);
       if(widget){fields[key]=widget;continue;}
       fields[key]={...state(null),matched:false};continue;
     }
     if(key==='tag'&&!n&&!controls.some(c=>spec.labels.includes(label(c))&&c.matches('select'))){
       const widget=tagWidget(v);
       if(widget){fields[key]=widget;continue;}
     }
     if(title==='content'&&spec.kind==='select'&&!n){
       const widget=contentPicker(key,spec,v);
       if(widget){fields[key]=widget;continue;}
     }
     const option = spec.kind==='select' ? exactOption(n,v) : null;
     const optionBound = !!option && [...n.options].filter(o=>o.value===option.value).length===1;
     fields[key] = {...state(n), ...(key==='tag'&&n?{widget:'native_select'}:{}),
       option_value: optionBound ? option.value : null,
       matched: !!n && (spec.kind==='radio' ? n.checked : spec.kind==='select' ?
         optionBound && n.selectedOptions[0]===option : n.value===v)};
   }
 }
 if (title==='content') fields.template = templateState();
 if (title==='schedule') {
   const date = field(['date','schedule date'],'date'), time = field(['time','schedule time'],'time');
   const zoneLabels = ['time zone','timezone','schedule timezone','scheduling timezone'];
   const zones = [...scope.querySelectorAll('select:not([multiple]),input,[role=combobox],output,[role=status]')]
     .filter(n=>visible(n) && zoneLabels.includes(label(n)));
   const zone = unique(zones);
   const rawZone = norm(zone?.matches('select') ? zone.selectedOptions[0]?.textContent :
                        zone?.matches('input') ? zone.value : text(zone));
   const zoneName = /^(?:UTC|GMT|[A-Za-z_]+(?:\/[A-Za-z0-9_+-]+)+)$/.test(rawZone) ? rawZone : null;
   const zoneMatches = !!zoneName && config.zone_labels.includes(zoneName);
   const summary = unique([...scope.querySelectorAll('[aria-label="Schedule summary"]')].filter(visible));
   const dateMatches = !!date && date.value===config.date, timeMatches = !!time && time.value===config.time;
   fields.schedule_datetime = {date:state(date), time:state(time), apply:state(buttons(scope,['apply'])),
     zone_matches:zoneMatches, zone_name:zoneName, zone_control_count:zones.length, date_matches:dateMatches, time_matches:timeMatches,
     summary_matches:!!summary && text(summary)===config.values.schedule_datetime,
     matched:!!summary && text(summary)===config.values.schedule_datetime && dateMatches && timeMatches && zoneMatches};
 }
 const previewActions = ['preview','save and preview','save & preview'];
 const scopedNext = buttons(scope,title==='schedule' ? previewActions : ['next step'],true);
 // Live 50613451: Schedule's PREVIEW is the campaign header action beside FINISH LATER (as Next Step is on the
 // earlier stages), not a button inside the Schedule form. Bind it the same way: one visible enabled action with
 // the label, paired in the header with Finish later, outside the field scope.
 const headerPreview = scope => {
   const actions=[...document.querySelectorAll(actionKind)].filter(visible);
   const found=actions.filter(e=>previewActions.includes(actionLabel(e)));
   const finish=actions.filter(e=>actionLabel(e)==='finish later');
   const result={visible_next:found.length,visible_finish_later:finish.length,
     next_inside_field_scope:found.length===1&&scope.contains(found[0]),header_pair:false,enabled:false,target:null};
   if(found.length!==1||finish.length!==1)return result;
   const parents=[];
   for(let n=found[0].parentElement;n&&n!==document.body&&parents.length<5;n=n.parentElement)parents.push(n);
   result.header_pair=parents.some(n=>n.contains(finish[0])&&!n.contains(scope));
   result.enabled=actionable(found[0]);
   if(result.enabled&&(result.header_pair||result.next_inside_field_scope))result.target=found[0];
   return result;
 };
 const {target:headerNext,...headerChecks} = ['setup','audience','content'].includes(title)&&!scopedNext ?
   headerBinding(scope) : title==='schedule'&&!scopedNext ? headerPreview(scope) : {};
 const nextControl = scopedNext || (headerNext && enabled(headerNext) && !headerNext.closest('a,[formaction]') ?
   headerNext : null);
 const next = {...state(nextControl), native_form_submission:!!nextControl?.form && nextControl.type==='submit',
   form_method: nextControl?.form && nextControl.type==='submit' ? nextControl.form.method.toUpperCase() : null,
   binding:{source:scopedNext?'FIELD_SCOPE':nextControl?'CAMPAIGN_HEADER':null,...headerChecks}};
 const semanticCandidates = config.semantic_transition ? [...scope.querySelectorAll(actionKind+',input[type=button]')]
   .filter(n=>actionable(n) && !n.closest('a,[formaction]') &&
     ![actionLabel(n), norm(n.getAttribute('aria-label')).toLowerCase()].some(label=>
       /\b(?:finish later|save|publish|activate|send)\b/.test(label) &&
       !(title==='schedule' && previewActions.includes(label)))).slice(0,33)
   .map(n=>({...state(n), native_form_submission:!!n.form && n.type==='submit',
     form_method:n.form && n.type==='submit' ? n.form.method.toUpperCase() : null})) : [];
 const preview = {};
 if (title==='preview') {
   // matched: exactly one value read, and it is the approved one. mismatched: a value was read that is not the
   // approved one (fails Preview). A displayed label whose value could not be read is neither: the field then
   // rests on its independent stage readback (workflow.verified_stage).
   const byLabel = labels => previewPairs.filter(p=>labels.includes(p.key)).map(p=>p.value);
   for (const [key,labels] of Object.entries(config.preview_labels)) {
     const values = byLabel(labels);
     const allowed = key==='timezone' ? config.zone_labels : [String(config.values[key] ?? config[key] ?? '')];
     const read = values.filter(value=>value!==null);
     preview[key] = {displayed:values.length>0, readable:read.length>0,
       matched:values.length===1 && values[0]!==null && allowed.includes(values[0]),
       mismatched:read.some(value=>!allowed.includes(value))};
   }
   const ids = byLabel(['campaign id']).filter(value=>value!==null);
   preview.campaign_id = ids.length===1 && /^\d{1,30}$/.test(ids[0]) ? ids[0] : null;
 }
 return {stage_visible:true, scope_available:true, fields, next, preview, semanticCandidates, observation_anchor:selector(scope), discovery_anchor:selector(discoveryRoot),
   duplicate_campaign_name:duplicateName, ...(title==='setup'?{}:{shape}),
   ...(title==='content'?{content_pickers:contentPickers,content_candidates:contentCandidates.slice(0,12)
      .map(n=>({...state(n),evidence:{scoped_unclassified_combobox:true,
          has_explicit_label:!!label(n),channel_name_cue:/\bchannel\b/i.test(label(n))}}))}:{}),
   ...(title==='audience'?{audience_picker:audiencePickerFacts,audience_candidate_rows:audienceCandidateRows}:{}),
   ...(title==='setup'?{tag_checks,tag_candidate}:{})};
})(CONFIG)'''


# Only fixed UI labels and exact approved matches leave the protected page.
# Locations and selectors are internal. The shared adapter issues opaque references.
DISCOVERY_LABELS = tuple(sorted({
    *(label for spec in FIELDS.values() for label in spec.labels),
    'apply', 'cancel', 'clear', 'close', 'content', 'date', 'dialog', 'more actions',
    'more options', 'next step', 'preview', 'save and preview', 'save & preview', 'schedule', 'schedule date', 'schedule time',
    'search', 'search template', 'search templates', 'select a template', 'select template',
    'send later', 'template id', 'templates', 'time', 'time zone', 'timezone', 'use',
    'use template', 'choose template', 'sms templates',
}))
DISCOVERY_ROLES = frozenset({
    'article', 'button', 'checkbox', 'combobox', 'dialog', 'grid', 'heading', 'link', 'list',
    'listbox', 'listitem', 'menu', 'menuitem', 'option', 'radio', 'row', 'searchbox',
    'table', 'tab', 'tabpanel', 'textbox', 'tree', 'treeitem',
})
DISCOVERY_SURFACE = r"""(config => {
  const roots = document.querySelectorAll(config.scope);
  if (roots.length !== 1) return null;
  const root = roots[0];
  const norm = value => String(value ?? '').trim().replace(/\s+/g, ' ');
  const safeTag = node => /^(?:mat-[a-z-]{1,30}|[a-z]{1,12})$/.test(node.localName) ?
    node.localName : 'custom';
  const role = node => config.roles.includes(node.getAttribute('role')) ? node.getAttribute('role') : null;
  const rect = node => {
    const r = node.getBoundingClientRect();
    return [r.x,r.y,r.width,r.height].map(Math.round);
  };
  const scrollable = node => /^(auto|scroll|overlay)$/.test(getComputedStyle(node).overflowY) &&
    node.scrollHeight > node.clientHeight + 1;
  const hidden = (config.templateId !== null ? 'nav,header,footer,aside,' : '') +
    '[aria-hidden=true],[inert],iframe,script,style,template,input[type=password],input[type=hidden],input[type=file]';
  const visible = node => node.getClientRects().length && getComputedStyle(node).visibility === 'visible';
  const excluded = hidden;
  const namesOf = node => [node.getAttribute('aria-label'),node.getAttribute('title'),node.textContent,
    ...(node.getAttribute('aria-labelledby')||'').split(/\s+/).map(id=>document.getElementById(id)?.textContent)]
    .map(norm).filter(Boolean);
""" + OPENER_CHECK + r"""
  const clipped = (node,x,y,w,h) => {
    let left=Math.max(0,x), top=Math.max(0,y), right=Math.min(innerWidth,x+w), bottom=Math.min(innerHeight,y+h);
    for(let p=node.parentElement; p && p!==document.body; p=p.parentElement) {
      const style=getComputedStyle(p), r=p.getBoundingClientRect();
      if(style.overflowX!=='visible') { left=Math.max(left,r.left); right=Math.min(right,r.right); }
      if(style.overflowY!=='visible') { top=Math.max(top,r.top); bottom=Math.min(bottom,r.bottom); }
      if(right<=left || bottom<=top) break;
    }
    return right>left && bottom>top ? [(left+right)/2,(top+bottom)/2] : null;
  };
  const describe = node => {
    const direct = [...node.childNodes].filter(n=>n.nodeType===Node.TEXT_NODE)
      .map(n=>n.textContent).join(' ');
    const labels = [direct, node.getAttribute('aria-label'), node.getAttribute('placeholder'), node.getAttribute('title'),
      ...(node.labels || []), ...(node.getAttribute('aria-labelledby') || '').split(/\s+/)
        .map(id=>document.getElementById(id)).filter(label=>label && root.contains(label))]
      .map(item=>norm(item instanceof Element ? item.textContent : item)).filter(Boolean);
    return {tag:safeTag(node), role:role(node),
      labels:[...new Set(labels.map(label=>label.toLowerCase()).filter(label=>config.labels.includes(label)))],
      template_label_cue:config.templateId !== null && labels.some(label=>/\btemplates?\b/i.test(label)),
      approved_name_match:!!config.expected && labels.includes(config.expected),
      approved_identifier_match:config.templateId !== null && ['data-template-id','data-selected-template-id']
        .some(key=>node.getAttribute(key)===String(config.templateId))};
  };
  const selector = node => {
    if (node===root) return config.scope;
    const path = [];
    for (let current=node; current!==root; current=current.parentElement) {
      const siblings = [...current.parentElement.children].filter(n=>n.localName===current.localName);
      path.unshift(CSS.escape(current.localName)+':nth-of-type('+(siblings.indexOf(current)+1)+')');
    }
    return config.scope+' > '+path.join(' > ');
  };
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT, {acceptNode(node) {
    return node.matches(hidden) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT;
  }});
  const rows = [];
  const semantic = 'label,input,textarea,select,button,a,article,li,table,dialog,h1,h2,h3,h4,[role],[tabindex],[data-template-id],[data-selected-template-id]';
  const local = new Set([root]);
  // Sample the current viewport before the bounded tree walk so scrolling can
  // reveal new candidates even when a long earlier subtree exhausts the walk.
  for (const u of [.15,.35,.55,.75,.9]) for (const v of [.15,.35,.55,.75,.9]) {
    const hit=document.elementFromPoint(innerWidth*u,innerHeight*v);
    if (hit?.closest(hidden)) continue;
    for (let node=hit; node && root.contains(node); node=node.parentElement) local.add(node);
  }
  let scanned = 0;
  for (let node=walker.nextNode(); node && scanned<900; node=walker.nextNode(), scanned++) local.add(node);
  for (const node of local) {
    if (!visible(node)) continue;
    const scroll = scrollable(node);
    const semanticNode = node.matches(semantic);
    if (node!==root && !scroll && !semanticNode && config.templateId===null) continue;
    const shape = describe(node);
    if (node!==root && !scroll && !semanticNode &&
        !shape.approved_name_match && !shape.approved_identifier_match) continue;
    const [x,y,w,h] = rect(node);
    const point = clipped(node,x,y,w,h);
    const inViewport = !!point;
    const hierarchy = [];
    for (let parent=node.parentElement; parent && root.contains(parent) && hierarchy.length<5; parent=parent.parentElement) {
      hierarchy.push(describe(parent));
    }
    const relevantOpener = config.prepareTemplate && node.matches('button,a,[role=button],[role=combobox],[aria-haspopup]')
      && (shape.template_label_cue || namesOf(node).some(name=>/\btemplates?\b/i.test(name)));
    const openerBlocker = relevantOpener ? openerCheck(node,'template') : undefined;
    const preparation = openerBlocker===null ? 'opener' : null;
    const evidence = {...shape, hierarchy, rect:[x,y,w,h], scrollable:scroll,
      ...(openerBlocker === undefined ? {} : {template_label_cue:true, preparation_blocker:openerBlocker}),
      scroll:scroll ? [Math.round(node.scrollTop),node.clientHeight,node.scrollHeight] : null,
      disabled:node.matches(':disabled,[readonly]') || !!node.closest('[aria-disabled=true]'),
      obstructed:inViewport && !node.contains(document.elementFromPoint(...point))};
    const score = node===root ? 100 : Number(shape.approved_name_match || shape.approved_identifier_match)*20 +
      Number(shape.template_label_cue)*10 +
      Number(shape.labels.some(label=>/template|search|schedule|date|time/.test(label)))*10 +
      Number(scroll)*8 + Number(inViewport)*3 + Number(node.matches('input,button,select,[role]'));
    rows.push({selector:selector(node), part:node===root ? 'region' : scroll ? 'scroller' : 'candidate',
      field:preparation?'template':null, preparation, in_viewport:inViewport, ...shape, evidence,
      score:score+Number(!!preparation)*20});
  }
  rows.sort((a,b)=>b.score-a.score);
  return {nodes:rows.slice(0,12).map(({score,...row})=>row), viewport:[innerWidth,innerHeight],
    page_scroll:[Math.round(window.scrollY),document.scrollingElement?.scrollHeight ?? 0],
    candidate_count:rows.length, truncated:scanned===900 || rows.length>12};
})"""


GALLERY_SEARCH_INPUTS = r"""(parts => {
 const shown = n => !!n.getClientRects().length && getComputedStyle(n).visibility === 'visible' &&
   Number(getComputedStyle(n).opacity) > 0 && !n.disabled && !n.readOnly;
 const path = n => { const out = []; for (let el = n; el && el !== document.body; el = el.parentElement) {
     const sib = [...el.parentElement.children].filter(x => x.localName === el.localName);
     out.unshift(CSS.escape(el.localName) + ':nth-of-type(' + (sib.indexOf(el) + 1) + ')'); }
   return 'body > ' + out.join(' > '); };
 const found = [];
 for (const q of parts) { const region = document.querySelector(q); if (!region) continue;
   for (const n of region.querySelectorAll('input[type=search],input[type=text],input:not([type])'))
     if (shown(n) && !['username','current-password','new-password','one-time-code'].includes(n.autocomplete))
       found.push({selector: path(n), value: n.value}); }
 return found.slice(0, 2);
})"""


# Live 9a86e946: the SMS Schedule form holds the Send now / Send later radio group and one Material text input
# (the date/time field, with a click handler); no timezone control is shown. Its picker's controls are in the
# page but hidden until opened, with a Cancel button. Shape-based, no tenant text beyond fixed control names.
SMS_SCHEDULE_FORM = r"""(() => {
 const transparent = n => { for (let el = n; el; el = el.parentElement) if (Number(getComputedStyle(el).opacity) === 0) return true;
   return false; };  // opacity is not inherited: a hidden picker's controls report their own opacity 1
 const shown = n => !!n && !!n.getClientRects().length && getComputedStyle(n).visibility === 'visible' && !transparent(n);
 const norm = s => String(s || '').replace(/\s+/g, ' ').trim();
 const path = n => { const out = []; for (let el = n; el && el !== document.body; el = el.parentElement) {
     if (!el.parentElement) return null; const sib = [...el.parentElement.children].filter(x => x.localName === el.localName);
     out.unshift(CSS.escape(el.localName) + ':nth-of-type(' + (sib.indexOf(el) + 1) + ')'); }
   return 'body > ' + out.join(' > '); };
 const labelOf = r => norm(r.closest('mat-radio-button,label')?.innerText || [...(r.labels || [])].map(l => l.innerText).join(' '));
 const radios = [...document.querySelectorAll('input[type=radio]')].filter(r => /^send later$/i.test(labelOf(r)));
 if (radios.length !== 1) return {code: 'SEND_LATER_UNBOUND'};
 const later = radios[0];
 const group = later.closest('mat-radio-group,[role=radiogroup]') || later.closest('label') || later;
 let form = null, input = null;
 for (let n = group.parentElement, depth = 0; n && n !== document.body && depth < 6; n = n.parentElement, depth++) {
   const inputs = [...n.querySelectorAll('input:not([type]),input[type=text],input[type=date],input[type=datetime-local]')]
     .filter(i => shown(i) && !group.contains(i));
   if (inputs.length > 1) break;
   if (inputs.length === 1) { form = n; input = inputs[0]; break; }
 }
 const name = b => norm(b.innerText || b.getAttribute('aria-label') || b.value);
 const buttons = [...document.querySelectorAll('button,[role=button]')].filter(b => shown(b) && !(form && form.contains(b)));
 const cancels = buttons.filter(b => /^cancel$/i.test(name(b)));
 let picker = null, commit = null;
 if (cancels.length === 1) {
   for (let n = cancels[0].parentElement, depth = 0; n && n !== document.body && depth < 8; n = n.parentElement, depth++) {
     if (form && n.contains(form)) break;
     const confirms = buttons.filter(b => n.contains(b) && /^(apply|set|ok|done|confirm)$/i.test(name(b)));
     if (confirms.length > 1) break;
     if (confirms.length === 1 && [...n.querySelectorAll('button,[role=button],[role=gridcell],td,input')].filter(shown).length >= 4) {
       picker = n; commit = confirms[0]; break; }
   }
 }
 // Live 46495247 shows a "Timezone:" text label on the Schedule page (not a control): read an IANA zone after it.
 const direct = n => norm([...n.childNodes].filter(c => c.nodeType === 3).map(c => c.textContent).join(' '));
 const zoneLabels = [...document.querySelectorAll('label,span,div,p,strong,b')].filter(n => shown(n) && /^time\s*zone\b/i.test(direct(n)));
 const zones = [];
 for (const n of zoneLabels) {
   const found = /time\s*zone\s*:?\s*[^A-Za-z]*([A-Za-z_]+\/[A-Za-z_]+(?:\/[A-Za-z_]+)?)/i.exec(norm((n.parentElement || n).innerText));
   if (found) zones.push(found[1]);
 }
 return {send_later: later.checked, date: input ? {selector: path(input), value: input.value} : null,
   picker: picker && path(picker), commit: commit && path(commit), picker_open: !!picker,
   zones: [...new Set(zones)], zone_label_count: zoneLabels.length};
})()"""


BROWSE_PARTS = r"""(c => {
 const region = document.querySelector(c.region); if (!region) return [];
 const others = c.others.map(q => document.querySelector(q)).filter(Boolean);
 const anchor = c.anchor ? document.querySelector(c.anchor) : null;
 const path = n => { const parts = []; for (let el = n; el && el !== document.body; el = el.parentElement) {
     if (!el.parentElement) return null; const sib = [...el.parentElement.children].filter(x => x.localName === el.localName);
     parts.unshift(CSS.escape(el.localName) + ':nth-of-type(' + (sib.indexOf(el) + 1) + ')'); }
   return 'body > ' + parts.join(' > '); };
 const clean = n => !others.some(o => n === o || n.contains(o));
 const relevant = n => !anchor || n.contains(anchor) || !!(anchor.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_FOLLOWING);
 const out = [];
 const visit = n => { if (out.length >= 24) return; if (clean(n)) { out.push(n); return; }
   for (const child of n.children) if (relevant(child)) visit(child); };
 visit(region);
 return out.map(path).filter(Boolean);
})"""


class SMSExecutor:
    def __init__(self, browser, binding, payload, *, route=None, clock=None, continuous=False):
        self.continuous = continuous
        self.capabilities = None  # browser.capabilities.BrowserCapabilities for the continuous Doer
        self.generic_only = False
        self.content_diagnostic = False
        self.template_picker = None
        self.template_opener_dispatched = False
        self.template_search_dispatched = False
        self.template_menu_context = None
        self.browser, self.binding, self.payload = browser, binding, payload
        self.route = route or payload.create_url
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.stage = 'entry' if continuous else 'setup'
        self.terminal = False
        self.preview_dispatched = False
        self.preview_route_sample = None
        self.preview_observation = None
        self.schedule_timezone_document = None
        self.early_progression_approved = False
        self.payload_approval_ref = None
        self.approved_session = None
        self.actions = []
        self.observations = set()
        self.transition_misses = set()
        self.audience_mode_attempts = set()
        self.audience_picker_approach = 'dom'
        self.audience_picker_misses = set()
        self.audience_readback_target = None
        self.audience_dismissal_methods = set()
        self.teacher_crop_directory = None
        self.teacher_crops = {}
        self.model_catalogs = {}
        self.last_blocker = None
        self.discovery_states = set()
        self.shortcut_failures = {}
        self.last_observer_snapshot = {}
        self.last_readbacks = {}
        self.last_verified_stage = None
        self.last_visible_stage = None
        self.transition_source_document = None
        self.possible_persistence = False
        self.persistence_claim_basis = None
        self.before_first_write = None
        self.stop = None
        self.mutation_count = 0
        self.tag_preparation = None
        self.tag_dispatch = None
        self.tag_preparation_dispatched = False
        self.tag_approach = None
        self.tag_attempts = set()
        self.tag_recovery_operation = None
        self.tag_screenshot = None
        self.engineering_recovery_seconds = 0
        self.engineering_deadline = None
        self.engineering_mark = None
        self.browser.setup_binding = binding
        self.browser.setup_page = browser.page
        self.values = payload.model_dump()
        date = datetime.fromisoformat(payload.schedule_datetime)
        self.date = date.date().isoformat()
        self.time = date.strftime('%H:%M')

    @property
    def mcp_scope_stage(self):
        return 'sms_campaign' if self.continuous else self.stage

    async def capture_unrecognized_destination(self):
        """Masked structure of an unrecognized post-dispatch destination (shared capture; live a84c4bf8)."""
        from browser.capabilities import capture_unrecognized_destination

        return await capture_unrecognized_destination(self.browser, self.capabilities, stage=self.stage,
                                                      event='sms_unrecognized_destination_capture')

    def observed_preview_destination(self, current, document):
        if self.stage != 'preview' or not self.preview_dispatched or self.transition_source_document is None:
            return False
        expected = urlsplit(self.route)
        return (document == self.transition_source_document[:-1]
                and (current.scheme, current.netloc) == (expected.scheme, expected.netloc)
                and current.path.split('/')[1:2] == [self.payload.tenant]
                and current.fragment in {'', 'preview'}
                and sha256(current.path.encode()).hexdigest() == OBSERVED_PREVIEW_PATH_SHA256)

    async def protect(self, *, settling_setup=False):
        grant = getattr(self, 'launch_grant', None)
        if grant is not None:
            grant.require_unexpired()
        await self.binding.require_current(self.browser)
        before = protected_document(self.browser)
        if self.approved_session is not None and before[:3] != self.approved_session:
            raise V2Stop('SMS_PAYLOAD_APPROVAL_SESSION_CHANGED', owner='authorization', unsafe=True)
        # As in WhatsApp, resample SDK/CDP agreement while the owned document settles.
        # Never resample across a changed document, inactive tab or unauthorized route.
        attempts = 1 if self.terminal and not settling_setup else 3
        route = urlsplit(self.route)
        for attempt in range(attempts):
            context = await login_page_context(self.browser)
            url = await self.browser.page.url()
            current = urlsplit(url)
            valid_route = (current.scheme == route.scheme and current.netloc == route.netloc
                           and current.path.split('/')[1:2] == [self.payload.tenant]
                           if self.stage == 'entry' else url == self.route or campaign_step_route(url, self.stage, self.route))
            observed_preview = self.observed_preview_destination(current, before)
            valid_route = valid_route or observed_preview
            if settling_setup and self.transition_source_document and self.terminal:
                valid_route = valid_route or url == self.transition_source_document[-1]
            active = context['sdk_page_active']
            origin_permitted = active and self.browser.policy.permits(url)
            admitted_document = origin_permitted and valid_route and before == protected_document(self.browser)
            if self.stage == 'preview' and self.preview_dispatched:
                source = self.transition_source_document
                self.preview_route_sample = {
                    'path_sha256': sha256(current.path.encode()).hexdigest(),
                    'route_matches': valid_route, 'observed_preview_path': observed_preview,
                    'origin_permitted': origin_permitted, 'sdk_page_active': active,
                    'document_coherent': context['primary_document_coherent'],
                    'same_as_dispatch_document': (context['primary_document_coherent']
                                                  and source is not None and before == source[:-1]),
                    'still_at_source': source is not None and url == source[-1],
                }
            if not admitted_document:
                break
            coherent = context['primary_document_coherent']
            if observed_preview:
                coherent = coherent and context.get('page_path_sha256') == OBSERVED_PREVIEW_PATH_SHA256
            if coherent:
                await reject_security_negatives(self.browser)
                self.browser.budget()
                return (*before, url)
            if attempt + 1 < attempts:
                await asyncio.sleep(.2)
        raise V2Stop('SMS_STAGE_ROUTE_UNVERIFIED', owner='browser', unsafe=True)

    def surface_config(self, *, semantic_transition=False, audience_picker_approach=None):
        preview_labels = {key: list(spec.labels) for key, spec in FIELDS.items()}
        preview_labels.update(audience_type=['audience mode'], send_type=['send mode', 'when to send'],
                              template_id=['template id'], timezone=['timezone', 'time zone'])
        return {'stage': self.stage, 'fields': {name: vars(spec) for name, spec in STAGES[self.stage].items()},
                  'values': self.values, 'template_id': self.payload.template_id, 'date': self.date, 'time': self.time,
                  'zone_labels': [self.payload.timezone, 'Asia/Calcutta'], 'preview_labels': preview_labels,
                  'semantic_transition': semantic_transition, 'audience_picker_names': AUDIENCE_PICKER_NAMES,
                  'audience_picker_approach': audience_picker_approach or self.audience_picker_approach,
                  'template_menu_context': self.template_menu_context}

    async def snapshot(self, *, settling_setup=False, semantic_transition=False, opening_setup=False,
                       audience_picker_approach=None, settling_transition=False):
        config = self.surface_config(semantic_transition=semantic_transition,
                                     audience_picker_approach=audience_picker_approach)
        expression = SURFACE.replace('CONFIG', json.dumps(config))
        transition_source = self.transition_source_document if settling_transition and self.terminal else None
        resampled_destination = None
        for attempt in range(2 if opening_setup or transition_source is not None else 1):
            bound = await self.protect(settling_setup=settling_setup)
            if resampled_destination is not None and bound != resampled_destination:
                raise V2Stop('SMS_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
            target = self.audience_readback_target if self.stage == 'audience' else None
            if target and target[1] == bound:
                selector, _, identity = target
                if await self.browser.page.evaluate('(q=>document.querySelectorAll(q).length===1)(' +
                                                     json.dumps(selector) + ')'):
                    if await observed_node(self.browser, selector) == identity:
                        retained = {**config, 'audience_readback_selector': selector}
                        facts = await self.browser.page.evaluate(SURFACE.replace('CONFIG', json.dumps(retained)))
                        if await self.protect(settling_setup=settling_setup) != bound:
                            raise V2Stop('SMS_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
                        if await self.browser.page.evaluate('(q=>document.querySelectorAll(q).length===1)(' +
                                                            json.dumps(selector) + ')'):
                            if await observed_node(self.browser, selector) == identity:
                                return facts, bound
            picker = await current_picker(self, bound) if self.stage == 'content' else None
            facts = await self.browser.page.evaluate(SURFACE.replace('CONFIG', json.dumps(
                {**config, 'owned_template_picker': picker['selector']})) if picker else expression)
            if picker and await observed_node(self.browser, picker['selector']) != picker['identity']:
                raise V2Stop('SMS_PICKER_OWNERSHIP_CHANGED', owner='browser', unsafe=True)
            current = await self.protect(settling_setup=settling_setup)
            if current == bound:
                if self.stage == 'schedule':
                    await self.read_operator_schedule(facts, current)
                return facts, bound
            # Discard samples that span the expected same-document route change.
            opening_fragment = (opening_setup and self.stage == 'setup' and not self.possible_persistence
                                and bound[-1] == self.route and current[-1] == self.route + '#setup')
            source_route, dest_route = urlsplit(bound[-1]), urlsplit(current[-1])
            transition_fragment = (transition_source == bound and dest_route.fragment == self.stage
                                   and source_route._replace(fragment='') == dest_route._replace(fragment='')
                                   and campaign_step_route(current[-1], self.stage, self.route))
            preview_path_change = (transition_source == bound
                                   and self.observed_preview_destination(dest_route, current[:-1]))
            if attempt or bound[:-1] != current[:-1] or not (opening_fragment or transition_fragment or preview_path_change):
                if transition_source is not None:
                    self.browser.trace.agent_event(
                        'sms_transition_read_identity_mismatch', role='observer', stage=self.stage,
                        same_session=bound[:3] == current[:3], same_document_generation=bound[3] == current[3],
                        same_frame=bound[4] == current[4], same_loader=bound[5] == current[5],
                        same_path=source_route.path == dest_route.path, query_changed=source_route.query != dest_route.query,
                        source_fragment=source_route.fragment if source_route.fragment in STAGES else None,
                        destination_fragment=dest_route.fragment if dest_route.fragment in STAGES else None)
                raise V2Stop('SMS_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
            if transition_fragment or preview_path_change:
                resampled_destination = current
                self.browser.trace.agent_event(
                    'sms_transition_read_resampled', role='observer', stage=self.stage,
                    reason=('OBSERVED_SAME_DOCUMENT_PREVIEW_PATH' if preview_path_change
                            else 'APPROVED_SAME_DOCUMENT_STAGE_FRAGMENT'),
                    source_fragment=source_route.fragment if source_route.fragment in STAGES else None,
                    destination_fragment=dest_route.fragment, same_frame=True, same_loader=True)
            else:
                self.browser.trace.agent_event('sms_setup_read_resampled', role='observer',
                                               reason='APPROVED_SAME_DOCUMENT_SETUP_FRAGMENT')

    async def read_operator_schedule(self, facts, document):
        from modules.whatsapp.schedule_draft import _parse_display, _summary_matches

        schedule = facts['fields'].get('schedule_datetime')
        if not facts['stage_visible'] or not schedule or schedule.get('matched'):
            return
        when = datetime.fromisoformat(self.payload.schedule_datetime)
        observed = await self.browser.page.evaluate(schedule_calendar_view(when))
        if await self.protect() != document:
            raise V2Stop('SMS_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
        if not observed or observed.get('code'):
            return
        form = await self.browser.page.evaluate(SMS_SCHEDULE_FORM) or {}
        if await self.protect() != document:
            raise V2Stop('SMS_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
        zone = observed['timezone'] or form.get('zones') or []
        zone_matches = len(zone) == 1 and zone[0] in {self.payload.timezone, 'Asia/Calcutta'}
        # No timezone control on this Schedule (live 9a86e946): the timezone is then verified at Preview, which
        # requires it (prior_verified_fields carries no Schedule timezone proof).
        zone_deferred = not zone
        schedule.update(zone_matches=zone_matches, zone_name=zone[0] if len(zone)==1 else None,
                        zone_control_count=len(zone), zone_deferred=zone_deferred)
        wall_time = when.replace(tzinfo=None)
        displayed = observed.get('date_value') or (form.get('date') or {}).get('value')
        if (form.get('date') or {}).get('selector'):
            schedule['enabled'] = True  # the date field is this field's control (as the summary is the template's)
        # Live 50613451: Apply closed the calendar and the field showed a value, but the date/summary comparison
        # failed and the run recorded nothing about which predicate. The SMS display parser accepts the shared
        # formats plus their comma/seconds/zone-suffix variants and dd/mm/yyyy (the tenant shows Asia/Calcutta).
        exact = sms_schedule_display(displayed) == wall_time
        # A displayed summary that names a time must name the approved one; the field value is the readback.
        summary_text = ' '.join(observed['summary'])
        summary_times = re.findall(r'\b\d{1,2}:\d\d\b', summary_text)
        summary_matches = (not summary_times or _summary_matches(observed['summary'], wall_time, self.payload.timezone)
                           or any(rendering in re.sub(r'\s+', ' ', summary_text).casefold()
                                  for rendering in sms_schedule_renderings(wall_time)))
        closed = not observed['popup_count'] and not form.get('picker_open')
        self.browser.trace.agent_event(
            'sms_schedule_readback_check', role='observer', stage='schedule', send_later=observed['send_later'],
            calendar_closed=closed, date_value_shape=re.sub(r'[A-Za-z]', 'a', re.sub(r'\d', '9', str(displayed or '')))[:40],
            date_matches=exact, summary_count=len(observed['summary']), summary_has_time=bool(summary_times),
            summary_matches=summary_matches, zone_matches=zone_matches, zone_deferred=zone_deferred)
        if observed['send_later'] and closed and (zone_matches or zone_deferred) and exact and summary_matches:
            facts['fields']['send_type']['matched'] = True
            schedule.update(matched=True, date_matches=True, time_matches=True, summary_matches=True)

    async def readback(self):
        facts, document = await self.snapshot(settling_setup=True, settling_transition=True)
        schedule = facts['fields'].get('schedule_datetime', {})
        timezone = ({'matched': schedule.get('zone_matches') is True, 'displayed_iana': schedule.get('zone_name'),
                    'labeled_control_count': schedule.get('zone_control_count', 0), 'source': 'LIVE_SCHEDULE_UI',
                    'deferred_to_preview': schedule.get('zone_deferred') is True}
                    if self.stage == 'schedule' else None)
        if (timezone and timezone['matched'] and facts['stage_visible']
                and facts['fields'].get('send_type', {}).get('matched') is True):
            self.schedule_timezone_document = document
        elif self.stage == 'schedule':
            self.schedule_timezone_document = None
        source = self.transition_source_document
        route = urlsplit(document[-1])
        expected = urlsplit(self.route)
        still_at_source = source is not None and document[-1] == source[-1]
        source_route = urlsplit(source[-1]) if source is not None else None
        transition_shape = ({'shape': facts['shape'], 'route': {
            'same_as_source': document[-1] == source[-1], 'same_create_path': route.path == expected.path,
            'source_fragment': source_route.fragment if source_route.fragment in STAGES else None,
            'destination_fragment': route.fragment if route.fragment in STAGES else None,
            'query_changed': route.query != source_route.query,
            'document_changed': document[3:-1] != source[3:-1]}} if source is not None and 'shape' in facts else {})
        proof = {'stage': self.stage, 'stage_visible': facts['stage_visible'] and not still_at_source,
                'scope_available': facts['scope_available'],
                # After Use the clicked card is gone; the bound selected summary is the template's control.
                'bound_controls': sorted(name for name, state in facts['fields'].items()
                                         if state.get('enabled') is True or state.get('date', {}).get('enabled') is True
                                         or (state.get('binding_checks') or {}).get('selected_summary_bound') is True),
                'fields': {name: data.get('matched') is True for name, data in facts['fields'].items()},
                **({'duplicate_campaign_name': True} if facts.get('duplicate_campaign_name') else {}),
                **({'timezone': timezone} if timezone else {}),
                **transition_shape,
                **({'preview': facts.get('preview', {})} if self.stage == 'preview' else {})}
        if self.stage == 'audience':
            mode = facts['fields'].get('audience_type', {})
            proof['audience_recovery'] = {'label_bound': bool(mode.get('label_target', {}).get('enabled')),
                                          'picker': facts.get('audience_picker', {})}
        if self.stage == 'content':
            proof['content_pickers'] = facts.get('content_pickers', {})
            target = getattr(self, 'content_readback_target', None)
            if target is not None:
                field, selector, source_document, trigger = target
                state = facts['fields'].get(field, {})
                if (document != source_document or state.get('selector') != selector
                        or await observed_node(self.browser, selector) != trigger or await self.protect() != document):
                    raise V2Stop('SMS_CONTENT_READBACK_TARGET_CHANGED', owner='observer', unsafe=True)
                selected = state.get('selection_state')
                attributes = dict(state.get('selected_attributes') or {})
                display_evidence = state.get('selected_evidence', {})
                if display_evidence.get('raw_display'):
                    attributes['raw_display'] = display_evidence['raw_display']
                if field == 'custom_domain':
                    tree = await self.browser.guard.send('Accessibility.getPartialAXTree',
                        {'backendNodeId': trigger[-1], 'fetchRelatives': False}, trigger[1])
                    ax = next((node for node in tree.get('nodes', ())
                               if node.get('backendDOMNodeId') == trigger[-1]), {})
                    attributes['ax_value'] = ax.get('value', {}).get('value')
                    attributes['ax_name'] = ax.get('name', {}).get('value')
                    if await self.protect() != document or await observed_node(self.browser, selector) != trigger:
                        raise V2Stop('SMS_CONTENT_READBACK_TARGET_CHANGED', owner='observer', unsafe=True)
                self.browser.trace.agent_event(
                    'sms_content_selection_sample', role='observer', field=field,
                    matched=state.get('matched') is True, match_basis=state.get('match_basis'),
                    selected_count=len(selected) if selected is not None else None,
                    excluded_clear_control=display_evidence.get('excluded_clear_control') is True,
                    displayed_representations=self.option_representation(
                        field, {str(i): value for i, value in enumerate(selected or ())}),
                    selected_attributes=self.option_representation(field, attributes),
                    picker_expanded=state.get('expanded') is True)
        if self.stage == 'preview':
            self.preview_observation = {
                'stage_visible': proof['stage_visible'], 'scope_available': proof['scope_available'],
                'path_sha256': sha256(route.path.encode()).hexdigest(), 'still_at_source': still_at_source,
                'shape': facts.get('shape', {}),
                'fields': {name: value for name, value in proof['preview'].items() if name != 'campaign_id'},
            }
        self.last_observer_snapshot = proof
        return proof

    async def observe_stage(self, approach, *, opening_setup=False):
        if self.stage == 'entry':
            return {'ok': True, 'stage': 'entry', 'supported_operations': ['open_sms_campaign']}
        if not self.continuous and (self.stage, approach) in self.observations:
            return {'ok': False, 'code': 'SMS_OBSERVATION_APPROACH_ALREADY_USED'}
        facts, document = await (self.snapshot(opening_setup=True) if opening_setup else self.snapshot())
        result = {'stage': self.stage, 'stage_visible': facts['stage_visible'], 'scope_available': facts['scope_available'],
                  'fields': {name: state.get('matched') is True for name, state in facts['fields'].items()},
                  'supported_operations': self.stage_operations(),
                  **({'shape': facts['shape']} if 'shape' in facts else {}),
                  'bound_controls': sorted(name for name, state in facts['fields'].items() if state.get('enabled') is True)}
        if self.stage == 'audience':
            mode = facts['fields'].get('audience_type', {})
            picker = facts['fields'].get('include_audience', {})
            result['audience_recovery'] = {'input_bound': bool(mode.get('selector')),
                                           'label_bound': bool(mode.get('label_target', {}).get('enabled')),
                                           'picker_bound': bool(picker.get('selector')),
                                           'popup_owned': bool(picker.get('popup')),
                                           'picker': facts.get('audience_picker', {})}
        if approach == 'semantic':
            anchor = facts['observation_anchor']
            if not anchor:
                return {'ok': False, 'code': 'SMS_SEMANTIC_ANCHOR_UNVERIFIED', **result}
            identity = await observed_node(self.browser, anchor)
            tree = await self.browser.guard.send('Accessibility.queryAXTree', {'backendNodeId': identity[-1]}, identity[1])
            if await self.protect() != document or await observed_node(self.browser, anchor) != identity:
                raise V2Stop('SMS_OBSERVATION_ANCHOR_CHANGED', owner='browser', unsafe=True)
            labels = {label for field in STAGES[self.stage].values() for label in field.labels}
            names = {str(node.get('name', {}).get('value', '')).strip().lower() for node in tree.get('nodes', []) if not node.get('ignored')}
            result['observed_approved_labels'] = sorted(names & labels)
        self.observations.add((self.stage, approach))
        self.browser.trace.agent_event('sms_doer_approach', role='doer',
                                      approach=approach, status='VALID_OBSERVATION', **result)
        return {'ok': True, **result}

    async def inspect_tag(self):
        from modules.sms.tags import inspect_tag_region

        facts, _ = await inspect_tag_region(self)
        self.browser.trace.agent_event('sms_doer_tag_inspection', role='doer', stage=self.stage, **facts)
        return facts

    def shared_fields(self):
        # Workflows requiring a reviewed multi-control interaction keep their shortcuts.
        return tuple(name for name, spec in STAGES.get(self.stage, {}).items()
                     if spec.kind in {'text', 'radio', 'select'})

    def shared_action_fields(self, action):
        from modules.whatsapp.contract import V2_CAPABILITIES

        supported = V2_CAPABILITIES.get(action)
        if supported is None:
            return self.shared_fields()
        fields = []
        for field in self.shared_fields():
            kind = FIELDS[field].kind
            kinds = {kind} if kind != 'select' else {'native_select'}
            if field == 'include_audience' or self.stage == 'content':
                kinds.add('combobox')
            if action == 'click':
                kinds.discard('native_select')
            if any(kind in kinds for kind, _part in supported):
                fields.append(field)
        if not self.content_diagnostic:
            fields.extend(field for (stage, field, _), verb in PICKER_PREPARATION.items()
                          if stage == self.stage and verb == action)
        return tuple(fields)

    def stage_field_state(self, facts):
        states = {}
        for field, state in facts['fields'].items():
            control = state.get('date', state)
            bound = bool(control.get('selector'))
            states[field] = {'matched': state.get('matched') is True, 'bound': bound,
                             'enabled': control.get('enabled') if bound else None}
            if state.get('binding_checks'):
                states[field]['binding_checks'] = state['binding_checks']
        verified = {field: state['matched'] for field, state in states.items()}
        for field, state in states.items():
            state['blocked_by'] = list(unresolved_prerequisites(field, verified))
        return states

    def unresolved_field(self, facts):
        states = self.stage_field_state(facts)
        verified = {field: state['matched'] for field, state in states.items()}
        field = next((name for name in STAGES.get(self.stage, {}) if not verified.get(name)), None)
        if field is None:
            return None
        return {'field': field, 'state': states.get(field, {}),
                'blocks_fields': [name for name in states if field in unresolved_prerequisites(name, verified)]}

    async def stage_discovery(self, facts, document, *, semantic=False, target=None, settling=False):
        scope = target['scope'] if target else facts.get('discovery_anchor')
        picker = await current_picker(self, document) if self.stage == 'content' else None
        if not target and picker:
            scope = picker['selector']
        if not scope:
            return {'gap': 'SMS_DISCOVERY_STAGE_SCOPE_UNAVAILABLE'}, []
        scope_id = await observed_node(self.browser, scope)
        field = (self.unresolved_field(facts) or {}).get('field')
        expected = self.values.get(field)
        config = {'scope': scope, 'roles': sorted(DISCOVERY_ROLES), 'labels': DISCOVERY_LABELS,
                  'expected': expected if isinstance(expected, str) else None,
                  'templateId': self.payload.template_id if self.stage == 'content' else None,
                  'prepareTemplate': self.stage == 'content' and not self.content_diagnostic and not picker
                    and not self.template_opener_dispatched and field == 'template'}
        raw = await self.browser.page.evaluate(DISCOVERY_SURFACE + '(' + json.dumps(config) + ')')
        if not raw:
            raise V2Stop('SMS_DISCOVERY_SCOPE_CHANGED', owner='recognition')
        nodes = [{**row, 'scope': scope, 'scope_id': scope_id, 'basis': 'discovery', 'document': document}
                 for row in raw.pop('nodes')]
        search_surface = (picker if picker and scope == picker['selector'] else
                          facts['fields'].get('template', {}).get('gallery_search')
                          if scope == facts.get('discovery_anchor') and not picker else None)
        if search_surface and field == 'template':
            search = search_surface['search']
            raw['owned_picker'] = {'field': 'template', 'search_count': search_surface['search_count'],
                                   'search_exact': search_surface['search_exact']}
            if search and not self.template_search_dispatched and not search_surface['search_exact']:
                nodes = [row for row in nodes if row['selector'] != search]
                nodes.insert(0, {'selector': search, 'part': 'candidate', 'field': 'template',
                                 'preparation': 'search', 'tag': 'input', 'kind': 'picker_search',
                                 'scope': scope, 'scope_id': scope_id, 'basis': 'discovery', 'document': document,
                                 'evidence': {'owned_picker_search': True}})
        if config['prepareTemplate'] and scope == facts.get('discovery_anchor'):
            template = facts['fields'].get('template', {})
            opener = template.get('gallery_search_toggle')
            if opener and not template.get('gallery_search', {}).get('search_count'):
                nodes = [row for row in nodes if row['selector'] != opener]
                nodes.insert(0, {'selector': opener, 'part': 'candidate', 'field': 'template',
                                 'preparation': 'opener', 'tag': 'button', 'scope': scope,
                                 'scope_id': scope_id, 'basis': 'discovery', 'document': document,
                                 'evidence': {'gallery_search_opener': True}})
        for row in nodes:
            action = self.picker_preparation_action(row)
            if action:
                row['permitted_preparation'] = 'browser_' + action
        if semantic:
            identity = target['identity'] if target else scope_id
            try:
                async with asyncio.timeout(3):
                    tree = await self.browser.guard.send('Accessibility.queryAXTree',
                        {'backendNodeId': identity[-1]}, identity[1])
            except (RuntimeError, TimeoutError) as error:
                raw['accessibility_gap'] = getattr(error, 'code', type(error).__name__)
            else:
                ax = []
                ax_nodes = tree.get('nodes', ())
                parents = {child: node for node in ax_nodes for child in node.get('childIds', ())}
                for node in ax_nodes:
                    role = node.get('role', {}).get('value')
                    if node.get('ignored') or role not in DISCOVERY_ROLES:
                        continue
                    name = node.get('name', {}).get('value')
                    label = ' '.join(name.lower().split()) if isinstance(name, str) else None
                    ancestor_roles = []
                    parent = parents.get(node.get('nodeId'))
                    for _ in range(4):
                        if not parent:
                            break
                        ancestor = parent.get('role', {}).get('value')
                        ancestor_roles.append(ancestor if ancestor in DISCOVERY_ROLES else None)
                        parent = parents.get(parent.get('nodeId'))
                    ax.append({'role': role, 'label': label if label in DISCOVERY_LABELS else None,
                               'ancestor_roles': ancestor_roles, 'name_present': bool(name), 'approved_name_match': bool(expected and name == expected),
                               'state': {prop['name']: prop['value']['value'] for prop in node.get('properties', ())
                                         if prop.get('name') in {'expanded', 'selected', 'disabled', 'checked'}
                                         and type(prop.get('value', {}).get('value')) is bool}})
                ax.sort(key=lambda row: (row['approved_name_match'], bool(row['label'])), reverse=True)
                raw['accessibility'] = ax[:20]
                raw['accessibility_truncated'] = len(ax) > 20
        if await self.protect(settling_setup=settling) != document or await observed_node(self.browser, scope) != scope_id:
            raise V2Stop('SMS_OBSERVATION_ANCHOR_CHANGED', owner='browser', unsafe=True)
        return raw, nodes

    async def discovery_target(self, entry, facts, document):
        from modules.whatsapp.contract import SetupStop

        picker = await current_picker(self, document) if self.stage == 'content' else None
        scopes = {facts.get('discovery_anchor'), picker['selector'] if picker else None}
        if entry.get('document') != document or not entry.get('scope') or entry['scope'] not in scopes:
            raise V2Stop('SMS_SHARED_REFERENCE_STALE', owner='recognition')
        try:
            scope = await observed_node(self.browser, entry['scope'])
            identity = await observed_node(self.browser, entry['selector'])
        except SetupStop as error:
            if error.code != 'CONTROL_IDENTITY_NOT_UNIQUE':
                raise
            raise V2Stop('SMS_SHARED_REFERENCE_STALE', owner='recognition') from error
        if scope != entry['scope_id'] or identity != entry['identity']:
            raise V2Stop('SMS_SHARED_REFERENCE_STALE', owner='recognition')
        contained = await self.browser.page.evaluate(r"""(s=>{
          const scope=document.querySelector(s.scope), node=document.querySelector(s.target);
          const excluded = (s.content ? 'nav,header,footer,aside,' : '') + '[aria-hidden=true],[inert],iframe';
          return !!node && !!scope?.contains(node) && !node.closest(excluded);
        })(""" + json.dumps({'scope': entry['scope'], 'target': entry['selector'],
                              'content': self.stage == 'content'}) + ')')
        if not contained or await self.protect() != document:
            raise V2Stop('SMS_SHARED_REFERENCE_STALE', owner='recognition')
        return entry

    async def inspect_discovery(self, entry):
        facts, document = await self.snapshot()
        await self.discovery_target(entry, facts, document)
        evidence, nodes = await self.stage_discovery(facts, document, semantic=True, target=entry)
        fresh = next((row['evidence'] for row in nodes if row['selector'] == entry['selector']), None)
        await self.discovery_target(entry, facts, document)
        field = (self.unresolved_field(facts) or {}).get('field') or 'discovery'
        structure = await self.scoped_control_structure(entry['selector'], entry['identity'], document, field,
                                                        retain_representations=False)
        return {'target': fresh, 'structure': structure, 'discovery': evidence,
                'permitted_preparation': entry.get('permitted_preparation')}

    async def scroll_discovery(self, reference, delta_y):
        facts, document = await self.snapshot()
        target = None
        if reference:
            target, _ = await self.shared_browser.resolve(reference)
        picker = await current_picker(self, document) if self.stage == 'content' else None
        scope = ((target or {}).get('scope') or (picker['selector'] if picker and not target else None)
                 or facts.get('discovery_anchor'))
        if not scope:
            raise V2Stop('SMS_DISCOVERY_STAGE_SCOPE_UNAVAILABLE', owner='recognition')
        scope_id = await observed_node(self.browser, scope)
        if await self.protect() != document or await observed_node(self.browser, scope) != scope_id:
            raise V2Stop('SMS_OBSERVATION_ANCHOR_CHANGED', owner='browser', unsafe=True)
        expression = r"""(s=>{
          const root=document.querySelector(s.scope), node=s.target ? document.querySelector(s.target) : root;
          if(!node || !root?.contains(node)) return null;
          const scrollers=[];
          for(let n=node; n && root.contains(n); n=n.parentElement) {
            if(/^(auto|scroll|overlay)$/.test(getComputedStyle(n).overflowY) &&
                n.scrollHeight>n.clientHeight+1) scrollers.push(n);
          }
          const canMove=n=>s.delta<0 ? n.scrollTop>0 : n.scrollTop+n.clientHeight<n.scrollHeight-1;
          const scroller=s.container ? scrollers[0] : scrollers.find(canMove);
          const sample=()=>{
            const r=node.getBoundingClientRect();
            return [window.scrollY,...scrollers.map(n=>n.scrollTop),r.x,r.y].map(Math.round);
          };
          const before=sample();
          if(s.delta!==null) {
            if(scroller) scroller.scrollBy({top:s.delta,behavior:'instant'});
            else if(!s.container) window.scrollBy({top:s.delta,behavior:'instant'});
          }
          return before;
        })"""
        config = {'scope': scope, 'target': target['selector'] if target else None,
                  'container': bool(target and target['part'] == 'scroller'), 'delta': None}
        before = await self.browser.page.evaluate(expression + '(' + json.dumps(config) + ')')
        if before is None:
            raise V2Stop('SMS_DISCOVERY_SCROLL_TARGET_OUTSIDE_SCOPE', owner='recognition')
        if target and await observed_node(self.browser, target['selector']) != target['identity']:
            raise V2Stop('SMS_SHARED_REFERENCE_STALE', owner='recognition')
        if delta_y is None:
            await self.browser.guard.send('DOM.scrollIntoViewIfNeeded',
                {'backendNodeId': target['identity'][-1]}, target['identity'][1])
        else:
            await self.browser.page.evaluate(expression + '(' + json.dumps({**config, 'delta': delta_y}) + ')')
        after = await self.browser.page.evaluate(expression + '(' + json.dumps(config) + ')')
        if (await self.protect() != document or await observed_node(self.browser, scope) != scope_id or
                target and await observed_node(self.browser, target['selector']) != target['identity']):
            raise V2Stop('SMS_OBSERVATION_ANCHOR_CHANGED', owner='browser', unsafe=True)
        return {'scrolled': after is not None and before != after, 'before': before, 'after': after,
                'next': 'browser_dom or browser_observe'}

    async def shared_observation(self, basis, *, discovery=False):
        if self.stage == 'entry':
            return {'stage': 'entry', 'stage_visible': True, 'scope_selector': None, 'nodes': [], 'bindings': {}}
        facts, document = await self.snapshot(audience_picker_approach=basis)
        scope = facts['observation_anchor'] if facts['stage_visible'] else None
        bindings, nodes = {}, []
        if scope:
            scope_id = await observed_node(self.browser, scope)
            for field in self.shared_fields():
                state = facts['fields'].get(field) or {}
                if not state.get('selector') or state.get('widget') == 'chip_combobox':
                    continue
                if field == 'include_audience' and basis == 'semantic' and not await self.audience_semantic_target(state, document):
                    continue
                kind = ('combobox' if state.get('widget') in {'audience_combobox', 'content_combobox'} else
                        'native_select' if FIELDS[field].kind == 'select' else FIELDS[field].kind)
                trigger_id = await observed_node(self.browser, state['selector'])
                popup_id = await observed_node(self.browser, state['popup']) if state.get('popup') else None
                bindings[field] = FieldBinding(selector=state['selector'], kind=kind,
                    option_selector='[role=option]' if kind == 'combobox' else None,
                    search_selector=state.get('search', {}).get('selector'))
                targets = [('control', state), ('search', state.get('search'))]
                sole_result = state.get('sole_search_result')
                if field == 'channel' and sole_result:
                    targets[0] = ('control', {**state, 'option_facts': self.safe_channel_result(sole_result)})
                if kind == 'combobox':
                    targets.extend(('option', row) for row in state.get('option_rows', ()))
                    if state.get('option', {}).get('selector') and not any(row.get('exact') for row in state['option_rows']):
                        targets.append(('option', {**state['option'], 'exact': True}))
                for part, target in targets:
                    if target and target.get('selector'):
                        nodes.append({**target, 'field': field, 'part': part, 'kind': kind, 'basis': basis,
                            'scope_id': scope_id, 'trigger_id': trigger_id, 'popup_id': popup_id,
                            'create': target.get('create', False), 'exact': target.get('exact', False),
                            'expanded': part == 'control' and bool(state.get('popup') or
                                state.get('widget') == 'content_combobox' and state.get('expanded')),
                            'selected_exact': state.get('matched') is True})
            bound = {row['selector'] for row in nodes}
            nodes.extend({**row, 'part': 'candidate', 'field': None, 'basis': basis, 'scope_id': scope_id}
                         for row in (*facts.get('audience_candidate_rows', ()), *facts.get('content_candidates', ()))
                         if row['selector'] not in bound)
            transition = facts.get('next', {})
            if self.stage in {'audience', 'content', 'schedule'} and transition.get('selector'):
                nodes.append({**transition, 'part': 'candidate', 'field': None, 'basis': basis,
                              'scope_id': scope_id, 'evidence': {'approved_transition_control': True,
                                                              'dispatch_tool': 'advance_sms_stage'}})
        exploratory = {}
        if discovery:
            exploratory, candidates = await self.stage_discovery(facts, document, semantic=basis == 'semantic')
            bound = {row['selector'] for row in nodes}
            candidates = [row for row in candidates if row['selector'] not in bound]
            nodes.extend(candidates)
            # Ignore coordinates and opaque reference churn. Revisiting a known
            # layout does not give a blocked shortcut another attempt.
            unresolved = self.unresolved_field(facts)
            labels = set(FIELDS[unresolved['field']].labels) if unresolved else set()
            looking_for_template = bool(unresolved and unresolved['field'] == 'template')
            relevant = [(row['part'], row['tag'], row.get('role'), evidence.get('labels', ()),
                         evidence.get('disabled'), row.get('in_viewport'), row.get('preparation'))
                        for row in candidates for evidence in (row['evidence'],)
                        if row.get('preparation') or evidence.get('approved_name_match')
                        or evidence.get('approved_identifier_match')
                        or looking_for_template and evidence.get('template_label_cue')
                        or labels.intersection(evidence.get('labels', ()))]
            signature = json.dumps([self.stage, relevant], sort_keys=True)
            self.discovery_states.add(signature)
        return {'stage': self.stage, 'stage_visible': facts['stage_visible'], 'basis': basis,
                'discovery': exploratory,
                'scope_selector': scope, 'nodes': nodes, 'bindings': bindings,
                'picker_evidence': facts.get('audience_picker', facts.get('content_pickers', {})),
                'field_state': self.stage_field_state(facts),
                'earliest_unresolved': self.unresolved_field(facts) if facts['stage_visible'] else None,
                'unresolved_fields': sorted(set(self.shared_fields()) - bindings.keys())}

    async def validate_shared_reference(self, entry):
        if entry['basis'] == 'discovery':
            facts, document = await self.snapshot()
            return await self.discovery_target(entry, facts, document)
        fresh = await self.shared_observation(entry['basis'])
        matching = next((row for row in fresh['nodes'] if all(row.get(key) == entry.get(key)
                        for key in ('selector', 'field', 'part', 'kind', 'scope_id', 'trigger_id', 'popup_id'))), None)
        if not matching or await observed_node(self.browser, entry['selector']) != entry['identity']:
            raise V2Stop('SMS_SHARED_REFERENCE_STALE', owner='recognition')
        return matching

    async def authorize_shared_write(self):
        if (not self.early_progression_approved or not self.payload_approval_ref or not self.approved_session
                or self.terminal or self.stop):
            raise V2Stop('SMS_SHARED_WRITE_NOT_AUTHORIZED', owner='authorization')
        await self.protect()
        if self.stage == 'schedule':
            from modules.sms.schedule import require_schedule_ready

            await require_schedule_ready(self)

    def picker_preparation_action(self, entry):
        if self.content_diagnostic or entry.get('basis') != 'discovery':
            return None
        return PICKER_PREPARATION.get((self.stage, entry.get('field'), entry.get('preparation')))

    async def prepare_picker(self, action, entry, dispatch, *, click_at=None):
        await self.authorize_shared_write()
        facts, document = await self.snapshot()
        await self.discovery_target(entry, facts, document)
        verified = self.last_readbacks.get('content', {}).get('fields', {})
        fields = {field: state.get('matched') is True for field, state in facts['fields'].items()}
        if (unresolved_prerequisites('template', verified)
                or fields and unresolved_prerequisites('template', fields)):
            raise V2Stop('SMS_CONTENT_PREREQUISITE_UNVERIFIED', owner='recognition')
        if verified.get('template') or fields.get('template'):
            raise V2Stop('SMS_CONTENT_VALUE_ALREADY_SELECTED_VERIFY', owner='recognition')
        target = entry['selector']
        scope = entry['scope']
        if action == 'click':
            if not fields or self.template_opener_dispatched:
                raise V2Stop('SMS_PICKER_OPENER_ALREADY_DISPATCHED_OR_STAGE_UNVERIFIED', owner='recognition')
            before = await picker_probe(self, scope=scope, opener=target)
            if len(before) > 12:
                raise V2Stop('SMS_PICKER_SURFACE_NOT_UNIQUE', owner='recognition')
            linked = [row for row in before if row['linked']]
            if len(linked) > 1:
                raise V2Stop('SMS_PICKER_SURFACE_NOT_UNIQUE', owner='recognition')
            if linked:
                check = await picker_probe(self, scope=scope, target=target, checkOpener=True)
                if check['blocker']:
                    raise V2Stop(check['blocker'], owner='recognition')
                await self.discovery_target(entry, facts, document)
                selector = linked[0]['selector']
                identity = await observed_node(self.browser, selector)
                self.template_picker = {'selector': selector, 'identity': identity, 'scope': scope,
                                        'opener': target, 'document': document}
                picker = await current_picker(self, document)
                if not picker:
                    raise V2Stop('SMS_PICKER_OWNERSHIP_CHANGED', owner='recognition')
                return {'picker_open_verified': True, 'aria_associated': True, 'already_open': True,
                        'search_count': picker['search_count']}
            locator = await stagehand_locator(self.browser, target, entry['identity'])
            previously_visible = {await observed_node(self.browser, row['selector']) for row in before}
            await self.discovery_target(entry, facts, document)
            check = await picker_probe(self, scope=scope, target=target, checkOpener=True)
            if check['blocker']:
                raise V2Stop(check['blocker'], owner='recognition')
            await self.discovery_target(entry, facts, document)
            self.template_opener_dispatched = True
            if click_at is None:
                await dispatch(lambda: locator.click(timeout=3000))
            else:
                hit = await self.browser.page.evaluate(r'''(s=>{
                    const n=document.querySelector(s.target);
                    return !!n?.contains(document.elementFromPoint(s.x,s.y));
                })(''' + json.dumps({'target': target, 'x': click_at[0], 'y': click_at[1]}) + ')')
                if not hit:
                    self.template_opener_dispatched = False
                    raise V2Stop('VISUAL_TARGET_NOT_CONFIRMED', owner='recognition')
                await dispatch(lambda: self.browser.page.click(*click_at))
            for _ in range(10):
                if await self.protect(settling_setup=True) != document:
                    raise V2Stop('SMS_PICKER_DOCUMENT_CHANGED', owner='browser', unsafe=True)
                if facts['fields'].get('template', {}).get('gallery_search_toggle') == target:
                    current, bound = await self.snapshot()
                    field = current['fields'].get('template', {})
                    if (bound == document and current.get('discovery_anchor') == scope
                            and field.get('gallery_search', {}).get('search')):
                        self.terminal = False
                        self.last_blocker = None
                        return {'picker_open_verified': True, 'gallery_search_open': True, 'search_count': 1}
                surfaces = await picker_probe(self, scope=scope, opener=target)
                if len(surfaces) > 12:
                    break
                fresh = [(row, await observed_node(self.browser, row['selector'])) for row in surfaces]
                fresh = [(row, identity) for row, identity in fresh if identity not in previously_visible]
                eligible = ([item for item in fresh if item[0]['linked']]
                            or [item for item in fresh if item[0]['portal']] or fresh)
                if len(eligible) == 1:
                    candidate, identity = eligible[0]
                    selector = candidate['selector']
                    self.template_picker = {'selector': selector, 'identity': identity, 'scope': scope,
                                            'opener': target, 'document': document}
                    picker = await current_picker(self, document)
                    if picker:
                        self.terminal = False
                        self.last_blocker = None
                        return {'picker_open_verified': True, 'aria_associated': candidate['linked'],
                                'search_count': picker['search_count']}
                await asyncio.sleep(.25)
            self.browser.trace.agent_event('sms_picker_open_ownership_unverified', role='observer', stage=self.stage,
                                           field='template', surface_count=len(surfaces),
                                           code='SMS_PICKER_OPEN_OWNERSHIP_UNVERIFIED')
            raise V2Stop('SMS_PICKER_OPEN_OWNERSHIP_UNVERIFIED', owner='observer', unsafe=True)

        picker = await current_picker(self, document)
        inline = picker is None
        search = facts['fields'].get('template', {}).get('gallery_search') if inline else picker
        if (not search or search['search'] != target or self.template_search_dispatched or search['search_exact']
                or not facts.get('stage_visible') and inline):
            raise V2Stop('SMS_PICKER_SEARCH_NOT_ACTIONABLE', owner='recognition')
        query = str(self.payload.template_id) if search.get('by_id') else self.payload.template
        locator = await stagehand_locator(self.browser, target, entry['identity'])
        await self.discovery_target(entry, facts, document)
        self.template_search_dispatched = True
        await dispatch(lambda: locator.fill(query, timeout=3000))
        for _ in range(10):
            if inline:
                now, current = await self.snapshot()
                if current != document or now.get('discovery_anchor') != scope:
                    raise V2Stop('SMS_PICKER_DOCUMENT_CHANGED', owner='browser', unsafe=True)
                search = now['fields'].get('template', {}).get('gallery_search')
            else:
                search = await current_picker(self, document)
            if search and search['search'] == target and search['search_exact']:
                if await observed_node(self.browser, target) != entry['identity']:
                    raise V2Stop('SMS_PICKER_SEARCH_IDENTITY_CHANGED', owner='browser', unsafe=True)
                self.terminal = False
                self.last_blocker = None
                return {'search_verified': True, 'selection_verified': False}
            await asyncio.sleep(.25)
        raise V2Stop('SMS_PICKER_SEARCH_OUTCOME_UNVERIFIED', owner='observer', unsafe=True)

    async def prepare_shared_operation(self, action, entry):
        fresh = await self.validate_shared_reference(entry)
        field = entry.get('field')
        if field not in self.shared_fields():
            raise V2Stop('SMS_SHARED_TARGET_NOT_ACTIONABLE', owner='recognition')
        if self.stage == 'content' and FIELD_PREREQUISITES.get(field) and action in {'click', 'search', 'select', 'type'}:
            verified = self.last_readbacks.get(self.stage, {}).get('fields', {})
            if unresolved_prerequisites(field, verified):
                raise V2Stop('SMS_CONTENT_PREREQUISITE_UNVERIFIED', owner='recognition')
            facts, _ = await self.snapshot()
            current = {name: state.get('matched') is True for name, state in facts['fields'].items()}
            if unresolved_prerequisites(field, current):
                raise V2Stop('SMS_CONTENT_PREREQUISITE_UNVERIFIED', owner='recognition')
            fresh = await self.validate_shared_reference(entry)
        if not fresh.get('enabled'):
            raise V2Stop('SMS_SHARED_TARGET_NOT_ACTIONABLE', owner='recognition')
        if action == 'click' and entry['kind'] == 'native_select':
            raise V2Stop('SMS_NATIVE_PICKER_USE_OPTIONS_AND_SELECT', owner='recognition')
        if self.stage == 'content' and action == 'click' and entry['part'] == 'control' and fresh.get('expanded'):
            raise V2Stop('SMS_CONTENT_PICKER_ALREADY_OPEN', owner='recognition')
        if self.stage == 'content' and action in {'click', 'search', 'select'} and fresh.get('selected_exact'):
            raise V2Stop('SMS_CONTENT_VALUE_ALREADY_SELECTED_VERIFY', owner='recognition')
        dismiss = False
        if entry['field'] == 'include_audience':
            if not (await self.shared_readback())['fields'].get('audience_type'):
                raise V2Stop('SMS_AUDIENCE_INCLUDE_PREREQUISITE_UNVERIFIED', owner='recognition')
            self.audience_picker_approach = entry['basis']
            facts, _ = await self.snapshot()
            picker = facts['fields']['include_audience']
            dismiss = (action == 'click' and entry['part'] == 'control' and picker.get('popup')
                       and picker.get('matched') is True and (await self.shared_readback())['fields'].get('include_audience'))
            if (entry['kind'] == 'combobox' and picker.get('selected_count') != 0 and not dismiss
                    or action == 'click' and (picker.get('popup') or picker.get('expanded')) and not dismiss
                    or action == 'select' and (entry['kind'] == 'combobox' and not fresh.get('exact')
                                               or picker.get('search', {}).get('enabled') and not picker.get('search_exact'))):
                raise V2Stop('SMS_AUDIENCE_PICKER_PREPARATION_UNVERIFIED', owner='recognition')
            if action == 'click' and entry['part'] == 'control' and not dismiss:
                await self.capture_audience_crop('before-open')
            if action == 'select':
                self.audience_readback_target = (picker['selector'], await self.protect(), entry['trigger_id'])
        await self.validate_shared_reference(entry)
        return bool(dismiss)

    async def content_picker_checkpoint(self):
        facts, document = await self.snapshot()
        fields = ('channel', 'sender_id', 'custom_domain')
        controls = {field: facts['fields'].get(field) or {} for field in fields}
        if (not facts['stage_visible'] or any(not row.get('selector') or row.get('widget') != 'content_combobox'
                or not isinstance(row.get('selection_state'), list) for row in controls.values())):
            return None
        values = {field: (await observed_node(self.browser, row['selector']), row['selection_state'])
                  for field, row in controls.items()}
        if await self.protect() != document:
            return None
        return document, values, {field for field, row in controls.items() if row.get('popup') and row.get('expanded')}

    async def dismiss_audience_popup(self, trigger_id, dispatch):
        """Close a verified selection's owned popup without selecting any option."""
        await self.authorize_shared_write()
        document = await self.protect()

        async def state():
            facts, current = await self.snapshot(settling_setup=True)
            picker = facts['fields'].get('include_audience', {})
            if (current != document or not facts['stage_visible'] or not picker.get('selector')
                    or await observed_node(self.browser, picker['selector']) != trigger_id):
                raise V2Stop('SMS_AUDIENCE_DISMISSAL_IDENTITY_CHANGED', owner='browser', unsafe=True)
            if not all(facts['fields'].get(name, {}).get('matched') is True for name in STAGES['audience']):
                raise V2Stop('SMS_AUDIENCE_SELECTION_CHANGED_DURING_DISMISSAL', owner='observer', unsafe=True)
            return facts, picker

        async def targets(facts, picker):
            return await self.browser.page.evaluate(r'''(s=>{
              const find=q=>q&&document.querySelector(q);
              const popup=find(s.popup), trigger=find(s.trigger), scope=find(s.scope);
              if(!popup||!trigger||!scope)return {};
              const focus=popup.contains(document.activeElement)||trigger.contains(document.activeElement);
              const pane=popup.closest('.cdk-overlay-pane');
              const wrapper=pane?.parentElement?.classList.contains('cdk-overlay-connected-position-bounding-box')?
                pane.parentElement:pane;
              const backdrop=wrapper?.previousElementSibling;
              const points=[];
              if(backdrop?.classList.contains('cdk-overlay-backdrop')){
                for(const x of [innerWidth/4,innerWidth*3/4])for(const y of [innerHeight/4,innerHeight*3/4])
                  if(document.elementFromPoint(x,y)===backdrop)points.push([x,y]);
              }
              // A passive stage heading is also an eligible outside target.
              for(const h of scope.querySelectorAll('h1,h2,h3,h4,[role=heading]')){
                if(popup.contains(h)||trigger.contains(h)||h.closest(
                    'button,a,input,[role=button],[role=tab],label,[tabindex],[onclick],[contenteditable]'))continue;
                if(!/^(?:\d+\.?\s*)?audience$/i.test(h.innerText.trim()))continue;
                const r=h.getBoundingClientRect(), x=(r.left+r.right)/2,y=(r.top+r.bottom)/2;
                const hit=document.elementFromPoint(x,y);
                if(hit&&h.contains(hit)&&!hit.closest(
                    'button,a,input,[role=button],[role=tab],label,[tabindex],[onclick],[contenteditable]'))
                  points.push([x,y]);
              }
              return {focus,point:points[0]||null};
            })(''' + json.dumps({'popup': picker['popup'], 'trigger': picker['selector'],
                                'scope': facts['observation_anchor']}) + ')')

        for method in ('escape', 'outside_click'):
            facts, picker = await state()
            if not picker.get('popup') or method in self.audience_dismissal_methods:
                continue
            popup_id = await observed_node(self.browser, picker['popup'])
            target = await targets(facts, picker)
            if not target.get('focus' if method == 'escape' else 'point'):
                continue
            _, fresh = await state()
            if (fresh.get('popup') != picker['popup']
                    or await observed_node(self.browser, picker['popup']) != popup_id
                    or await targets(facts, fresh) != target):
                raise V2Stop('SMS_AUDIENCE_DISMISSAL_TARGET_CHANGED', owner='recognition')
            self.audience_dismissal_methods.add(method)
            self.browser.trace.agent_event('sms_audience_dismissal_dispatched', role='doer', stage='audience',
                                           field='include_audience', method=method)
            if method == 'escape':
                await dispatch(lambda: self.browser.page.key_press('Escape'))
            else:
                await dispatch(lambda: self.browser.page.click(*target['point']))
            for attempt in range(5):
                _, picker = await state()
                if not picker.get('popup') and not picker.get('expanded'):
                    break
                if attempt < 4:
                    await asyncio.sleep(.25)
            if picker.get('popup') and await observed_node(self.browser, picker['popup']) != popup_id:
                raise V2Stop('SMS_AUDIENCE_DISMISSAL_POPUP_CHANGED', owner='browser', unsafe=True)
            # This receipt proves the selected value after the dismissal gesture.
            # The pre-existing persistence claim still covers the field events.
            proof = await self.shared_readback()
            if not proof['stage_visible'] or not all(proof['fields'].get(name) for name in STAGES['audience']):
                raise V2Stop('SMS_AUDIENCE_SELECTION_CHANGED_DURING_DISMISSAL', owner='observer', unsafe=True)
            self.terminal = False
        _, picker = await state()
        closed = not picker.get('popup') and not picker.get('expanded')
        proof = await self.shared_readback()
        if not proof['stage_visible'] or not all(proof['fields'].get(name) for name in STAGES['audience']):
            raise V2Stop('SMS_AUDIENCE_SELECTION_CHANGED_DURING_DISMISSAL', owner='observer', unsafe=True)
        self.browser.trace.agent_event(
            'sms_audience_dismissal_verified' if closed else 'sms_audience_dismissal_pending',
            role='observer', stage='audience', field='include_audience',
            picker_closed=closed, selection_verified=True, persistence_claim_retained=self.possible_persistence)
        return {'picker_closed': closed, 'selection_verified': True}

    async def capture_audience_crop(self, phase, facts=None):
        if self.stage != 'audience' or not self.teacher_crop_directory or phase in self.teacher_crops:
            return
        from modules.sms.vision import save_teacher_crop

        try:
            async with asyncio.timeout(4):
                if facts is None:
                    facts, _ = await self.snapshot(settling_setup=True)
                picker = facts['fields'].get('include_audience', {})
                focus = picker.get('popup') or picker.get('selector') or facts.get('observation_anchor')
                if facts['stage_visible'] and focus:
                    await save_teacher_crop(self, self.teacher_crop_directory, self.teacher_crops, phase, focus)
        except (TimeoutError, V2Stop, OSError) as error:
            self.browser.trace.agent_event('sms_teacher_screenshot_checkpoint', role='teacher', checkpoint=phase,
                                           status='UNAVAILABLE', code=getattr(error, 'code', 'SMS_CROP_CAPTURE_TIMEOUT'))

    async def audience_selection_evidence(self, phase):
        facts, document = await self.snapshot(settling_setup=True)
        picker = facts['fields'].get('include_audience', {})
        exact_roles = []
        anchors = {'trigger': picker.get('selector'), 'popup': picker.get('popup')}
        if not any(anchors.values()):
            anchors = {'stage': facts.get('observation_anchor')}
        for surface, anchor in anchors.items():
            if not anchor:
                continue
            root = await observed_node(self.browser, anchor)
            tree = await self.browser.guard.send('Accessibility.queryAXTree', {
                'backendNodeId': root[-1], 'accessibleName': self.payload.include_audience,
            }, root[1])
            if await self.protect(settling_setup=True) != document or await observed_node(self.browser, anchor) != root:
                raise V2Stop('SMS_OBSERVATION_ANCHOR_CHANGED', owner='browser', unsafe=True)
            for node in tree.get('nodes', [])[:32]:
                if node.get('ignored') or node.get('name', {}).get('value') != self.payload.include_audience:
                    continue
                state = {item['name']: item.get('value', {}).get('value')
                         for item in node.get('properties', []) if item.get('name') in {'checked', 'selected', 'expanded'}}
                exact_roles.append({'surface': surface, 'role': node.get('role', {}).get('value'), 'state': state})
        self.browser.trace.agent_event('sms_audience_selection_observation', role='observer', stage='audience',
                                       checkpoint=phase, binding_checks=facts.get('audience_picker', {}),
                                       exact_selected=picker.get('matched') is True, exact_accessibility=exact_roles)
        await self.capture_audience_crop(phase, facts)

    async def observe_audience_selection(self):
        await self.audience_selection_evidence('after-select')
        deadline = monotonic() + 4
        while True:
            proof = await self.shared_readback()
            if proof['fields'].get('include_audience'):
                return proof
            if monotonic() >= deadline:
                await self.audience_selection_evidence('verification-failed')
                return proof
            await asyncio.sleep(.25)


    async def bind_selection_readback(self, field, entry, fresh):
        if self.stage != 'content':
            return
        if not fresh.get('exact') or not fresh.get('enabled') or fresh.get('create'):
            raise V2Stop('EXACT_EXISTING_OPTION_UNAVAILABLE', owner='recognition')
        selector = self.shared_browser.ui.fields[field].selector
        document = await self.protect()
        trigger = await observed_node(self.browser, selector)
        if trigger != entry['trigger_id'] or await self.protect() != document:
            raise V2Stop('SMS_SHARED_REFERENCE_STALE', owner='recognition')
        self.content_readback_target = (field, selector, document, trigger)
        self.browser.trace.agent_event(
            'sms_owned_option_before_dispatch', role='observer', field=field,
            option_representation=self.option_representation(field, fresh.get('option_identity', {})))

    def option_representation(self, field, values):
        approved = getattr(self.payload, field, '')
        expected = urlsplit(approved) if field == 'custom_domain' else None
        result = {}
        for key, observed in values.items():
            if not observed or not isinstance(observed, str):
                continue
            representation = {'length': len(observed), 'matches_exact': observed == approved,
                              'sha256': sha256(observed.encode('utf-8')).hexdigest()}
            if observed == approved and not expected:
                representation['display_text'] = observed
            if expected and len(observed) <= 96:
                # Keep the approved host and its bounded UI text. Separate URL
                # delimiters so the generic trace scrubber can still remove raw URLs.
                host = re.escape(expected.hostname)
                ui = r'[ A-Za-z()\[\]:,-]{0,28}'
                safe = re.fullmatch(
                    rf'({ui}?)(https?://)?({host})(/?)(?![\w./@?%#])({ui})', observed, re.I)
                if safe:
                    prefix, protocol, hostname, slash, suffix = safe.groups()
                    representation['display_segments'] = [
                        prefix, protocol[:-3] if protocol else '', '://' if protocol else '',
                        hostname, slash, suffix]
                elif re.fullmatch(r'(?:select|choose|custom domain|domain|none|no selection)(?: [A-Za-z ]{1,30})?', observed, re.I):
                    representation['display_text'] = observed
                elif 'identifier' in key or key.endswith('_value'):
                    if re.fullmatch(r'(?:mat-option-\d{1,6}|\d{1,6})', observed):
                        representation['selected_identifier'] = observed
            if expected and re.fullmatch(r'https?://[A-Za-z0-9.-]+/?', observed, re.I):
                parsed = urlsplit(observed)
                if parsed.hostname == expected.hostname:
                    representation.update(scheme=parsed.scheme, host=parsed.hostname, trailing_slash=parsed.path == '/')
            elif expected and observed.lower().rstrip('/') == expected.hostname:
                representation.update(host=expected.hostname, scheme_present=False, trailing_slash=observed.endswith('/'))
            result[key] = representation
        return result

    def safe_channel_result(self, option):
        # Retain safe tenant-scoped identifiers for the sole result of the
        # approved exact search. Represent other text by a digest and length.
        return {
            ('identifier' if key == 'value' else key): value if re.fullmatch(r'[A-Za-z0-9_.-]{1,160}', value)
            and value.lower().startswith(self.payload.tenant.lower() + '_')
            else {'sha256': sha256(value.encode('utf-8')).hexdigest(), 'length': len(value)}
            for key, value in option.items() if value
        }

    async def scoped_control_structure(self, selector, identity, document, field, *, retain_representations=True):
        # Read only the owned control. Keep the tree shape and known UI labels,
        # never serialize markup, arbitrary attributes or customer text.
        script = r'''(config => {
          const roots = document.querySelectorAll(config.selector);
          const permitted = value => config.retain || config.labels.includes(value.trim().toLowerCase());
          if (roots.length !== 1) return null;
          const rows = [];
          let truncated = false;
          function visit(node, parent, depth) {
            if (node.matches('input[type=password],input[type=hidden],input[type=file],iframe,script,style,[aria-hidden=true],[inert]')) return;
            if (rows.length === 24 || depth > 7) { truncated = true; return; }
            const index = rows.length;
            const attrs = {};
            const keys = config.retain ? ['aria-label','title','aria-valuetext','value','data-value','data-id','id'] :
              ['aria-label','title'];
            for (const key of keys) {
              const attr = node.getAttribute(key);
              if (attr !== null && permitted(attr)) attrs[key] = attr.slice(0,161);
            }
            const direct = [...node.childNodes].filter(n => n.nodeType === Node.TEXT_NODE)
              .map(n => n.textContent.trim()).filter(Boolean).join(' ').slice(0,161);
            const r = node.getBoundingClientRect();
            rows.push({parent, tag:node.localName, role:node.getAttribute('role'), attrs, direct:permitted(direct)?direct:'',
              classes:[...node.classList].slice(0,8), tabindex:node.getAttribute('tabindex'),
              action_hook:typeof node.onclick === 'function', aria_hidden:node.getAttribute('aria-hidden') === 'true',
              aria_selected:node.getAttribute('aria-selected') === 'true',
              rect:[r.x,r.y,r.width,r.height].map(Math.round),
              aggregate:config.retain ? (node.innerText || '').trim().slice(0,161) : ''});
            for (const child of node.children) {
              if (rows.length === 24) { truncated = true; break; }
              visit(child, index, depth + 1);
            }
          }
          visit(roots[0], null, 0);
          return {rows,truncated};
        })'''
        config = {'selector': selector, 'retain': retain_representations, 'labels': DISCOVERY_LABELS}
        raw = await self.browser.page.evaluate(script + '(' + json.dumps(config) + ')')
        if await self.protect(settling_setup=True) != document or await observed_node(self.browser, selector) != identity:
            raise V2Stop('SMS_OBSERVATION_ANCHOR_CHANGED', owner='browser', unsafe=True)
        if not raw:
            return None
        rows = []
        for node in raw['rows']:
            values = {'direct_text': node['direct'], 'subtree_display': node['aggregate'], **node['attrs']}
            labels = {key: val for key, val in values.items() if self.safe_structure_label(val)}
            representations = {}
            if retain_representations:
                representations = self.option_representation(field, {
                    (key.replace('-', '_') + '_identifier' if key in {'value', 'data-value', 'data-id'} else key): val
                    for key, val in values.items() if key not in labels and val and key != 'id'})
            rows.append({**{key: node[key] for key in ('parent', 'rect', 'action_hook', 'aria_hidden', 'aria_selected')},
                         'tag': node['tag'] if re.fullmatch(r'(?:[a-z]{1,14}|mat-[a-z-]{1,30})', node['tag']) else 'custom',
                         'role': node['role'] if node['role'] in {'button', 'combobox', 'generic', 'img', 'none', 'option', 'presentation'} else None,
                         'tabindex': node['tabindex'] if node['tabindex'] in {'0', '-1'} else None,
                         'classes': [name for name in node['classes'] if re.fullmatch(r'(?:mat|mdc|ng)-[a-z-]{1,45}', name)],
                         'ui_labels': labels, 'representations': representations,
                         'unreported_class_count': len(node['classes']) - sum(
                             bool(re.fullmatch(r'(?:mat|mdc|ng)-[a-z-]{1,45}', name)) for name in node['classes'])})
        return {'nodes': rows, 'truncated': raw['truncated']}

    @staticmethod
    def safe_structure_label(value):
        return ' '.join(value.lower().split()) in set(DISCOVERY_LABELS) | {
            'custom domain', 'domain', 'clear', 'clear selection', 'clear value', 'clear custom domain',
            'remove', 'remove selection', 'remove custom domain', 'reset', 'close', 'cancel',
        }

    async def failure_observation(self):
        facts, document = await self.snapshot(settling_setup=True)
        observed = await self.shared_observation('dom')
        discovery, candidates = await self.stage_discovery(facts, document, semantic=True, settling=True)
        route = urlsplit(document[-1])
        evidence = {
            'url': {'scheme': route.scheme, 'host': route.hostname, 'path': route.path,
                    'stage_fragment': route.fragment if route.fragment in STAGES else None},
            'stage': self.stage, 'stage_visible': facts['stage_visible'],
            'picker_evidence': observed.get('picker_evidence', {}),
            'field_state': observed.get('field_state', {}),
            'earliest_unresolved': observed.get('earliest_unresolved'),
            'controls': [{key: row[key] for key in ('field', 'part', 'tag', 'role', 'kind', 'type', 'enabled',
                                                    'expanded', 'exact', 'selected_exact', 'evidence', 'option_facts') if key in row}
                         for row in observed['nodes'][:30]],
            'discovery': {**discovery, 'candidates': [
                {**row['evidence'], 'part': row['part'], 'in_viewport': row.get('in_viewport')} for row in candidates]},
            'accessibility': [], 'capture_gaps': [],
        }
        states = facts['fields']
        field = (evidence['earliest_unresolved'] or {}).get('field')
        state = states.get(field, {})
        if field:
            expected = getattr(self.payload, field, None)
            if isinstance(expected, str):
                evidence.update(field=field, approved_value=expected)
        option = states.get('channel', {}).get('sole_search_result')
        if option:
            evidence['channel_result_identity'] = self.safe_channel_result(option)
        anchors = {'control': state.get('selector'), 'popup': state.get('popup')}
        if not any(anchors.values()):
            labels = set(FIELDS[field].labels) if field else set()
            focus = next((row['selector'] for row in candidates if row.get('in_viewport') and
                          (row['evidence'].get('approved_name_match') or row['evidence'].get('approved_identifier_match')
                           or field == 'template' and row['evidence'].get('template_label_cue')
                           or any(any(label in name for label in labels) for name in row['evidence'].get('labels', ())))), None)
            anchors['stage'] = focus or facts.get('discovery_anchor')
        if anchors.get('control') and state.get('in_viewport') is False:
            try:
                async with asyncio.timeout(3):
                    anchor = anchors['control']
                    identity = await observed_node(self.browser, anchor)
                    if await self.protect(settling_setup=True) != document:
                        raise V2Stop('SMS_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
                    await self.browser.guard.send('DOM.scrollIntoViewIfNeeded', {'backendNodeId': identity[-1]}, identity[1])
                    if await self.protect(settling_setup=True) != document or await observed_node(self.browser, anchor) != identity:
                        raise V2Stop('SMS_OBSERVATION_ANCHOR_CHANGED', owner='browser', unsafe=True)
                    evidence['diagnostic_scroll'] = 'DISPATCHED_READ_ONLY'
            except (RuntimeError, TimeoutError) as error:
                evidence['capture_gaps'].append({'surface': 'scroll', 'code': getattr(error, 'code', type(error).__name__)})
        for surface, anchor in anchors.items():
            if not anchor:
                continue
            try:
                async with asyncio.timeout(3):
                    identity = await observed_node(self.browser, anchor)
                    if surface == 'control' and field == 'custom_domain':
                        evidence['control_structure'] = await self.scoped_control_structure(anchor, identity, document, field)
                    tree = await self.browser.guard.send('Accessibility.queryAXTree',
                                                        {'backendNodeId': identity[-1]}, identity[1])
                    if await self.protect(settling_setup=True) != document or await observed_node(self.browser, anchor) != identity:
                        raise V2Stop('SMS_OBSERVATION_ANCHOR_CHANGED', owner='browser', unsafe=True)
            except (TimeoutError, RuntimeError) as error:
                evidence['capture_gaps'].append({'surface': surface, 'code': getattr(error, 'code', type(error).__name__)})
                continue
            expected = evidence.get('approved_value')
            for node in tree.get('nodes', ())[:20]:
                if node.get('ignored'):
                    continue
                role = node.get('role', {}).get('value')
                if role not in {'combobox', 'listbox', 'option', 'searchbox', 'textbox', 'radio', 'button'} and not (
                        field == 'custom_domain' and role in {'StaticText', 'generic', 'img', 'link'}):
                    continue
                name = node.get('name', {}).get('value')
                props = {item['name']: item.get('value', {}).get('value') for item in node.get('properties', ())
                         if item.get('name') in {'selected', 'expanded', 'checked', 'disabled'}
                         and type(item.get('value', {}).get('value')) is bool}
                summary = {'surface': surface, 'role': role, 'state': props,
                           'approved_name_match': bool(expected and name == expected), 'name_present': bool(name)}
                if field == 'custom_domain':
                    if isinstance(name, str) and self.safe_structure_label(name):
                        summary['ui_name'] = name
                    vals = {'accessible_value': node.get('value', {}).get('value')}
                    if 'ui_name' not in summary:
                        vals['accessible_name'] = name
                    summary['representations'] = self.option_representation(field, vals)
                evidence['accessibility'].append(summary)
        if await self.protect(settling_setup=True) != document:
            raise V2Stop('SMS_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
        self.browser.trace.agent_event('shared_browser_observation', role='observer',
                                       stage=self.stage, basis='dom', **{key: evidence[key] for key in
                                                                        ('stage_visible', 'controls', 'picker_evidence', 'field_state',
                                                                         'earliest_unresolved', 'discovery')})
        return evidence, anchors.get('popup') or anchors.get('control') or anchors.get('stage')

    async def shared_readback(self):
        from modules.sms.workflow import record_campaign_readback

        return await record_campaign_readback(self)

    async def shared_screenshot(self, reference=None):
        from modules.sms.vision import retain_teacher_crop, sms_screenshot, terminal_paint_isolated_crop

        facts, _ = await self.snapshot()
        current = self.unresolved_field(facts) or {}
        field = current.get('field')
        state = facts['fields'].get(field, {})
        stage_view = not reference and self.stage in {'content', 'schedule'}
        focus = None
        if stage_view:
            picker = await current_picker(self, await self.protect()) if self.stage == 'content' else None
            focus = picker['selector'] if picker else facts.get('discovery_anchor')
        if not stage_view and facts['stage_visible']:
            focus = (state.get('popup') or state.get('selector') if self.stage == 'content'
                     else facts['fields'].get('include_audience', {}).get('popup'))
            fallback = 'discovery_anchor' if field == 'template' else 'observation_anchor'
            focus = focus or facts[fallback]
        if reference:
            entry, _ = await self.shared_browser.resolve(reference)
            focus = entry['selector']
        focus = focus or facts.get('discovery_anchor')
        if not focus:
            return None
        try:
            async with asyncio.timeout(8):
                capture = await sms_screenshot(self, popup=focus, prove_hidden_hosts=self.stage in {'content', 'schedule'},
                                               stage_view=stage_view)
        except TimeoutError:
            self.browser.trace.agent_event('sms_doer_crop_unavailable', role='doer', code='SMS_CROP_CAPTURE_TIMEOUT')
            return None
        isolated = False
        if not capture and self.stage in {'content', 'schedule'}:
            denial = next((event.get('code') for row in reversed(self.browser.trace.events)
                           if (event := row.get('agent_execution', {})).get('kind')
                           == 'sms_teacher_screenshot_unavailable'), None)
            if denial in {'SMS_CROP_PRIVACY_UNVERIFIED', 'SMS_CROP_CONTEXT_CHANGED'}:
                try:
                    async with asyncio.timeout(8):
                        capture = await terminal_paint_isolated_crop(self, focus, stage_view=stage_view)
                except TimeoutError:
                    self.browser.trace.agent_event('sms_doer_crop_unavailable', role='doer', code='SMS_CROP_CAPTURE_TIMEOUT')
                    return None
                isolated = bool(capture)
        checkpoint = f'doer-{self.stage}'
        if capture and stage_view and self.teacher_crop_directory and checkpoint not in self.teacher_crops:
            try:
                retain_teacher_crop(self.browser.trace, self.teacher_crop_directory, self.teacher_crops,
                                    checkpoint, capture[0], isolated=isolated)
            except OSError as error:
                self.browser.trace.agent_event('sms_teacher_screenshot_unavailable', role='teacher', phase=checkpoint,
                                               code='SMS_CROP_RETENTION_FAILED', error_type=type(error).__name__)
        if capture and (reference or isolated):
            return capture[0], {**capture[1], 'diagnostic_only': True}
        return capture

    async def visual_gallery_click(self, facts, document, target, point, dispatch):
        await self.authorize_shared_write()
        current, bound = await self.snapshot()
        expected = current['fields'].get('template', {})
        prior = facts['fields'].get('template', {})
        prerequisites = ('channel', 'sender_id', 'custom_domain')
        if (bound != document or target not in expected.get('pagination', ()) or
                prior.get('gallery_ids') != expected.get('gallery_ids') or not all(
                    current['fields'].get(name, {}).get('matched') is True
                    and self.last_readbacks.get('content', {}).get('fields', {}).get(name) is True
                    for name in prerequisites)):
            raise V2Stop('SMS_VISUAL_GALLERY_TARGET_UNVERIFIED', owner='recognition')
        identity = await observed_node(self.browser, target)
        if await self.protect() != document or await observed_node(self.browser, target) != identity:
            raise V2Stop('SMS_VISUAL_GALLERY_TARGET_UNVERIFIED', owner='recognition')
        hit = await self.browser.page.evaluate(r'''(s=>{
            const n=document.querySelector(s.target),h=document.elementFromPoint(s.x,s.y);
            return !!n && n.contains(h);
        })(''' + json.dumps({'target': target, 'x': point[0], 'y': point[1]}) + ')')
        if not hit:
            raise V2Stop('SMS_VISUAL_GALLERY_TARGET_UNVERIFIED', owner='recognition')
        await dispatch(lambda: self.browser.page.click(*point))
        prior_ids = set(prior.get('gallery_ids', ()))
        for _ in range(10):
            fresh, current_document = await self.snapshot()
            ids = fresh['fields'].get('template', {}).get('gallery_ids')
            if current_document == document and ids and set(ids) != prior_ids:
                self.terminal = False
                self.last_blocker = None
                return {'gallery_changed': True, 'gallery_digest': sha256(json.dumps(sorted(set(ids))).encode()).hexdigest()}
            await asyncio.sleep(.25)
        raise V2Stop('SMS_VISUAL_GALLERY_OUTCOME_UNVERIFIED', owner='observer', unsafe=True)

    async def locator(self, entry, document, *, recover_visibility=False):
        if not entry or not entry.get('selector') or entry.get('enabled') is not True:
            raise V2Stop('SMS_TARGET_NOT_UNIQUE_OR_ACTIONABLE', owner='recognition')
        if await self.protect() != document:
            raise V2Stop('SMS_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
        identity = await observed_node(self.browser, entry['selector'])
        locator = await stagehand_locator(self.browser, entry['selector'], identity)
        if await self.protect() != document:
            raise V2Stop('SMS_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
        if not await locator.is_visible(timeout=2000):
            if recover_visibility:
                raise V2Stop('SMS_AUDIENCE_TARGET_NOT_VISIBLE_BEFORE_DISPATCH', owner='recognition')
            if await self.protect() != document:
                raise V2Stop('SMS_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
            raise V2Stop('SMS_TARGET_NOT_CURRENTLY_VISIBLE', owner='recognition')
        return locator, identity

    def blocked_field(self, action, field, code, checks, *, retry_safe=True):
        self.last_blocker = code
        self.browser.trace.agent_event('sms_task_action_blocked', role='doer', stage=self.stage,
                                       action=action, field=field, code=code, retry_safe=retry_safe,
                                       binding_checks=checks.get('binding_checks'),
                                       **({'approach': self.tag_approach or 'dom'} if field == 'tag' else {}))
        engineering = retry_safe and field == 'tag' and getattr(self, 'engineering_recovery_seconds', 0)
        if engineering and self.engineering_deadline is None:
            self.engineering_deadline = monotonic() + engineering
            self.browser.trace.agent_event('sms_engineering_recovery_opened', role='controller', stage='setup',
                                           seconds=engineering, code=code)
        if retry_safe and self.continuous and field == 'tag' and len(self.tag_attempts) >= (3 if engineering else 2):
            if engineering:
                raise V2Stop('SMS_TAG_SELECTION_METHODS_EXHAUSTED', owner='recognition')
            raise V2Stop('SMS_STUCK_AFTER_TWO_VALID_APPROACHES', owner='recognition')
        if retry_safe and field == 'audience_type' and len(self.audience_mode_attempts) >= 2:
            raise V2Stop('SMS_STUCK_AFTER_TWO_VALID_APPROACHES', owner='recognition')
        return {'ok': False, 'code': code, 'field': field, 'stage': self.stage,
                'retry_safe': retry_safe, 'dispatch_uncertain': self.terminal,
                'supported_operations': self.stage_operations(), **checks}

    async def mutate(self, action, field):
        if (self.stage, action, field) not in CAPABILITIES or self.terminal:
            raise V2Stop('SMS_ACTION_OUTSIDE_SCOPE', owner='authorization', unsafe=self.terminal)
        if self.continuous and not self.early_progression_approved:
            raise V2Stop('SMS_PAYLOAD_APPROVAL_REQUIRED', owner='authorization')
        shortcut = self.continuous and action in {'use_sms_template', 'apply_sms_schedule'}
        progress = (self.mutation_count, len(self.discovery_states))
        # A failed pre-dispatch binding does not blacklist a fresh read of the
        # same operation. The middleware bounds unchanged calls independently.
        facts, document = await self.snapshot()
        entry = facts['fields'].get(field)
        owned_template_view = field == 'template' and facts.get('owned_template_picker') is True
        if (not facts['stage_visible'] and not owned_template_view) or not entry:
            if shortcut:
                self.shortcut_failures[(action, field)] = progress
            return self.blocked_field(action, field, 'SMS_STAGE_FIELD_UNVERIFIED', {
                'stage_visible': facts['stage_visible'], 'scope_available': facts['scope_available']})
        if self.stage == 'content' and FIELD_PREREQUISITES.get(field):
            verified = self.last_readbacks.get(self.stage, {}).get('fields', {})
            current = {name: state.get('matched') is True for name, state in facts['fields'].items()}
            current_missing = () if owned_template_view and not facts['stage_visible'] else unresolved_prerequisites(field, current)
            missing = sorted(set(unresolved_prerequisites(field, verified) + current_missing))
            if missing:
                return self.blocked_field(action, field, 'SMS_CONTENT_PREREQUISITE_UNVERIFIED',
                                          {'unverified_prerequisites': missing})
        if self.stage == 'schedule':
            from modules.sms.schedule import require_schedule_ready

            await require_schedule_ready(self)
            facts, document = await self.snapshot()
            entry = facts['fields'].get(field)
        if entry['matched']:
            if not self.continuous:
                return {'ok': True, 'field': field, 'already_matching': True}
            proof = await self.shared_readback()
            if not proof['fields'].get(field):
                return self.blocked_field(action, field, 'SMS_FIELD_READBACK_MISMATCH', {})
            return {'ok': True, 'field': field, 'already_matching': True, 'independently_verified': True,
                    'fields': proof['fields']}
        if field == 'include_audience' and not entry.get('selector'):
            self.audience_picker_misses.add(self.audience_picker_approach)
        if field == 'audience_type':
            if action in self.audience_mode_attempts:
                return {'ok': False, 'code': 'SMS_AUDIENCE_USE_DISTINCT_TARGET', 'field': field,
                        'supported_operations': self.stage_operations()}
            self.audience_mode_attempts.add(action)
        if self.continuous and field == 'tag':
            self.tag_approach = 'owned_option'
            if self.tag_approach in self.tag_attempts:
                return {'ok': False, 'field': field, 'stage': self.stage,
                        'code': 'SMS_TAG_USE_DISTINCT_SELECTION_METHOD',
                        'supported_operations': self.stage_operations()}
            self.tag_attempts.add(self.tag_approach)
        try:
            if entry.get('widget') == 'content_combobox':
                if not self.continuous or not getattr(self, 'shared_browser', None):
                    raise V2Stop('SMS_CONTENT_USE_SHARED_PICKER', owner='recognition')
                return await self.select_bound_picker(field)
            if field == 'audience_type':
                await self.select_audience_mode(action, entry, document)
            elif field == 'include_audience' and entry.get('widget') == 'audience_combobox':
                if self.continuous and getattr(self, 'shared_browser', None):
                    return await self.select_bound_picker(field)
                await self.select_audience_list(entry, document)
            elif action == 'use_sms_template':
                if not entry.get('enabled') and self.continuous:
                    entry = await self.find_template(facts, document)
                await self.use_template(entry, document)
            elif action == 'apply_sms_schedule':
                await self.apply_schedule(entry, facts, document)
            else:
                await self.set_field(field, entry, document)
        except V2Stop as error:
            unsafe = error.unsafe or self.terminal
            checks = {}
            if field == 'tag':
                checks = {'binding_checks': getattr(error, 'binding_checks', facts.get('tag_checks', {}))}
                if not unsafe:
                    current, _ = await self.snapshot()
                    checks.update(dispatch_status='NOT_DISPATCHED', failed_predicate=error.code,
                                  field_state=self.stage_field_state(current).get(field))
                    tag = current['fields'].get('tag', {})
                    self.tag_recovery_operation = None
                    if (error.code == 'SMS_TAG_OWNED_EXISTING_OPTION_UNVERIFIED'
                            and tag.get('popup') and tag.get('query_matches_payload') is True
                            and tag.get('selected_count') == 0 and 'dom' not in self.tag_attempts):
                        self.tag_recovery_operation = 'select_sms_tag_dom'
                        checks.update(next_operation=self.tag_recovery_operation,
                                      recovery_kind='DISTINCT_PREDISPATCH_BINDING_ATTEMPT',
                                      selection_requires='current exact visible label and distinct owned plus')
                    rebinds = getattr(self, 'tag_safe_rebinds', 0)
                    if (error.code in {'SMS_TARGET_NOT_CURRENTLY_VISIBLE', 'SMS_STAGE_FIELD_BINDING_CHANGED',
                                       'SMS_TAG_WIDGET_BINDING_CHANGED', 'SMS_TAG_EXISTING_OPTION_BINDING_CHANGED',
                                       'SMS_TAG_DIAGNOSTIC_TARGET_UNBOUND'} and rebinds < 1):
                        self.tag_safe_rebinds = rebinds + 1
                        self.tag_attempts.discard('owned_option')
                        checks['supported_recovery'] = ['observe_sms_stage', 'inspect_sms_tag', 'set_sms_field']
            elif shortcut and not unsafe:
                self.shortcut_failures[(action, field)] = progress
                checks = {'binding_checks': self.stage_field_state(facts).get(field),
                          'next': ['browser_dom', 'browser_observe', 'browser_scroll', 'browser_screenshot']}
            result = self.blocked_field(action, field, error.code, checks,
                                        retry_safe=not unsafe)
            if unsafe:
                if field == 'tag' and self.tag_preparation_dispatched:
                    self.ensure_persistence_claim('PICKER_PREPARATION_OUTCOME_UNCERTAIN')
                self.terminal = True
                raise
            return result
        return await self.finish_mutation(action, field)

    async def finish_mutation(self, action, field):
        event = self.browser.trace.agent_event('sms_task_action', role='doer', stage=self.stage,
                                               action=action, field=field, status='EXECUTED')
        self.actions.append((self.stage, action, field, event))
        self.last_blocker = None
        if self.continuous:
            from modules.sms.workflow import record_campaign_readback

            self.terminal = True
            target = getattr(self, 'content_readback_target', None)
            try:
                proof = (await self.observe_audience_selection() if field == 'include_audience'
                         else await record_campaign_readback(self, settle_field=field) if target
                         else await record_campaign_readback(self))
            finally:
                if target:
                    self.content_readback_target = None
            if proof['fields'].get(field) is not True:
                raise V2Stop('SMS_WRITE_READBACK_MISMATCH', owner='observer', unsafe=True)
            self.terminal = False
            if field == 'tag' and getattr(self, 'engineering_deadline', None) is not None:
                self.engineering_deadline = None
                self.browser.trace.agent_event('sms_engineering_recovery_verified', role='observer', stage='setup',
                                               action=action, field=field)
            return {'ok': True, 'stage': self.stage, 'field': field, 'independently_verified': True}
        return {'ok': True, 'field': field, 'needs_independent_readback': True}

    def ensure_persistence_claim(self, dispatch_kind):
        if self.continuous and not self.possible_persistence:
            if self.before_first_write is None:
                raise V2Stop('SMS_PERSISTENCE_GUARD_UNBOUND', owner='authorization', unsafe=True)
            self.persistence_claim_basis = dispatch_kind
            self.before_first_write()
            self.possible_persistence = True

    def check_engineering_deadline(self):
        if getattr(self, 'engineering_deadline', None) is not None and monotonic() >= self.engineering_deadline:
            raise V2Stop('SMS_ENGINEERING_RECOVERY_WINDOW_EXPIRED', owner='recognition', unsafe=self.terminal)

    async def engineering_event(self, action, operation, **details):
        marker = getattr(self, 'engineering_mark', None)
        if not marker:
            return await operation()
        marker('FIELD_DISPATCH_BEGIN', stage=self.stage, interaction=action, **details)
        done = False
        try:
            result = await operation()
            done = True
            return result
        finally:
            marker('FIELD_DISPATCH_RETURNED', stage=self.stage, interaction=action, returned=done, **details)
            if done:
                await asyncio.sleep(1.25)
                marker('FIELD_NETWORK_WINDOW_END', stage=self.stage, interaction=action, **details)

    async def write(self, operation, *, dispatch_kind='FIELD_EVENT_PERSISTENCE_UNVERIFIED', interaction=None):
        self.check_engineering_deadline()
        self.ensure_persistence_claim(dispatch_kind)
        self.terminal = True
        self.mutation_count += 1
        if interaction in {'tag_owned_option', 'tag_dom', 'tag_visual'}:
            action = {'tag_owned_option': 'set_sms_field', 'tag_dom': 'select_sms_tag_dom',
                      'tag_visual': 'click_sms_tag_add'}[interaction]
            self.tag_dispatch = {'field': 'tag', 'action': action, 'sub_operation': interaction,
                                 'dispatch_status': 'DISPATCHED'}
        self.browser.trace.agent_event('sms_campaign_mutation_dispatched',
                                       role='doer' if self.continuous else 'controller', stage=self.stage,
                                       mutation_count=self.mutation_count, dispatch_kind=dispatch_kind,
                                       **(self.tag_dispatch if interaction in {'tag_owned_option', 'tag_dom', 'tag_visual'} else {}))
        try:
            await self.engineering_event(interaction or dispatch_kind, operation, dispatch_kind=dispatch_kind)
        except Exception:
            raise V2Stop('SMS_WRITE_OUTCOME_UNCERTAIN', owner='uncertain_write', unsafe=True) from None

    async def set_field(self, field, entry, document):
        loc, identity = await self.locator(entry, document)
        kind = FIELDS[field].kind
        custom_tag = field == 'tag' and entry.get('widget') == 'chip_combobox'
        if kind == 'select' and not custom_tag and entry['option_value'] is None:
            raise V2Stop('SMS_EXACT_ENABLED_OPTION_NOT_UNIQUE', owner='recognition')
        fresh, bound = await self.snapshot()
        if (bound != document or fresh['fields'].get(field) != entry
                or await observed_node(self.browser, entry['selector']) != identity):
            raise V2Stop('SMS_STAGE_FIELD_BINDING_CHANGED', owner='recognition')
        if custom_tag:
            await self.select_tag(loc, identity, entry, document)
        elif kind == 'select':
            await self.write(lambda: loc.select_option(entry['option_value'], timeout=3000), interaction=field)
        elif kind == 'text':
            await self.write(lambda: loc.fill(self.values[field], timeout=3000), interaction=field)
        else:
            await self.write(lambda: loc.click(timeout=3000), interaction=field)
        await self.confirm_write(field)

    async def select_audience_mode(self, action, entry, document):
        target = entry['label_target'] if action == 'select_sms_audience_label' else entry
        loc, target_id = await self.locator(target, document, recover_visibility=True)
        control_id = await observed_node(self.browser, entry['selector'])
        if action == 'select_sms_audience_label':
            await self.browser.guard.send('DOM.scrollIntoViewIfNeeded', {'backendNodeId': target_id[-1]}, target_id[1])
        fresh, bound = await self.snapshot()
        if (bound != document or not fresh['stage_visible'] or fresh['fields'].get('audience_type') != entry
                or await observed_node(self.browser, entry['selector']) != control_id
                or await observed_node(self.browser, target['selector']) != target_id):
            raise V2Stop('SMS_AUDIENCE_RADIO_BINDING_CHANGED', owner='browser', unsafe=True)
        await self.write(lambda: loc.click(timeout=3000), interaction=action)
        await self.confirm_write('audience_type')

    async def select_bound_picker(self, field):
        """Compose the shared operations while preserving their individual checks and traces."""
        browser = self.shared_browser

        async def step(action, reference=None):
            arguments = {'action': action}
            if reference:
                arguments.update(reference=reference, field=field)
            result, _ = await browser.action(arguments)
            if not result.get('ok'):
                raise V2Stop(result.get('error', 'CODE_FIX_REQUIRED'), owner=result.get('owner', 'executor'),
                             unsafe=self.terminal or result.get('terminal', False))
            return result

        def reference(observation, part):
            matches = [row for row in observation['controls'] if row.get('field') == field
                       and row['part'] == part and row['enabled']]
            return matches[0] if len(matches) == 1 else {}

        before = await step('dom')
        control = reference(before, 'control')
        if not control:
            raise V2Stop('SMS_PROCEDURE_PICKER_NOT_BOUND', owner='recognition')
        if not control['expanded']:
            opened = await step('click', control['reference'])
            if not opened.get('dropdown_open_verified'):
                raise V2Stop('SMS_PROCEDURE_PICKER_REQUIRES_FRESH_OBSERVATION', owner='recognition')
            current = opened['observation']
        else:
            current = before
        search = reference(current, 'search')
        if search:
            await step('search', search['reference'])
        control = reference(current, 'control')
        if not control:
            raise V2Stop('SMS_PROCEDURE_PICKER_NOT_BOUND', owner='recognition')
        options = await step('options', control['reference'])
        exact = [option['reference'] for option in options['options'] if option['exact'] and option['existing']]
        if len(exact) != 1:
            raise V2Stop('SMS_PROCEDURE_EXACT_EXISTING_OPTION_UNVERIFIED', owner='recognition')
        proof = await step('select', exact[0])
        dismissed = {}
        if field == 'include_audience':
            current = await step('dom')
            control = reference(current, 'control')
            if control.get('expanded'):
                dismissed = await step('click', control['reference'])
        self.browser.trace.agent_event('sms_owned_picker_procedure', role='doer', stage=self.stage,
                                       field=field, searched=bool(search), independently_verified=proof['fields'][field])
        return {'ok': True, 'field': field, 'stage': self.stage, 'independently_verified': proof['fields'][field],
                'fields': proof['fields'], **{key: dismissed[key] for key in ('picker_closed',) if key in dismissed}}

    async def audience_semantic_target(self, entry, document):
        if not entry.get('enabled') or not entry.get('selector'):
            return False
        identity = await observed_node(self.browser, entry['selector'])
        tree = await self.browser.guard.send('Accessibility.queryAXTree', {'backendNodeId': identity[-1]}, identity[1])
        if await self.protect() != document or await observed_node(self.browser, entry['selector']) != identity:
            raise V2Stop('SMS_AUDIENCE_AX_IDENTITY_CHANGED', owner='browser', unsafe=True)
        return any(not node.get('ignored') and node.get('backendDOMNodeId') == identity[-1]
                   and node.get('role', {}).get('value') in {'combobox', 'button', 'popUpButton', 'listbox'}
                   and str(node.get('name', {}).get('value', '')).strip(' :*').casefold() in AUDIENCE_PICKER_NAMES
                   for node in tree.get('nodes', ()))

    async def inspect_audience_picker(self, approach='dom', *, role='doer'):
        facts, document = await self.snapshot(audience_picker_approach=approach)
        entry = facts['fields'].get('include_audience', {})
        checks = {**facts.get('audience_picker', {}), 'mode_verified': facts['fields'].get('audience_type', {}).get('matched') is True}
        if approach == 'semantic':
            checks['ax_target_bound'] = await self.audience_semantic_target(entry, document)
        self.browser.trace.agent_event('sms_audience_picker_observation', role=role, stage='audience',
                                       approach=approach, binding_checks=checks)
        return {'ok': True, 'approach': approach, 'binding_checks': checks}

    async def audience_picker_step(self, operation, *, approach=None):
        from modules.sms.workflow import record_campaign_readback

        basis = approach or self.audience_picker_approach
        proof = await record_campaign_readback(self)
        facts, document = await self.snapshot(audience_picker_approach=basis)
        entry = facts['fields'].get('include_audience', {})
        if not proof['fields'].get('audience_type') or not facts['stage_visible'] or not facts['fields']['audience_type']['matched']:
            raise V2Stop('SMS_AUDIENCE_INCLUDE_PREREQUISITE_UNVERIFIED', owner='recognition')
        if entry.get('matched'):
            self.audience_picker_approach = basis
            if not (await record_campaign_readback(self))['fields'].get('include_audience'):
                raise V2Stop('SMS_AUDIENCE_SELECTION_READBACK_UNVERIFIED', owner='observer')
            return {'ok': True, 'already_matching': True, 'independently_verified': True}
        if operation == 'open' and basis in self.audience_picker_misses and not entry.get('selector'):
            raise V2Stop('SMS_AUDIENCE_USE_DISTINCT_PICKER_BINDING', owner='recognition')
        if (not entry.get('selector') or not entry.get('enabled')
                or operation == 'open' and basis == 'semantic' and not await self.audience_semantic_target(entry, document)):
            if operation == 'open':
                self.audience_picker_misses.add(basis)
            raise V2Stop('SMS_AUDIENCE_PICKER_NOT_BOUND', owner='recognition')
        self.audience_picker_approach = basis
        trigger_id = await observed_node(self.browser, entry['selector'])
        native = entry.get('widget') != 'audience_combobox'
        if native and operation != 'select':
            return {'ok': True, 'native': True, 'next_operation': 'select_sms_audience_option'}
        if not native and entry['selected_count'] != 0:
            raise V2Stop('SMS_AUDIENCE_EXISTING_SELECTION_UNVERIFIED', owner='recognition')
        popup = entry.get('popup')
        if not native and operation != 'open' and not popup:
            raise V2Stop('SMS_AUDIENCE_OWNED_POPUP_REQUIRED', owner='recognition')
        popup_id = await observed_node(self.browser, popup) if popup else None

        async def current():
            now, bound = await self.snapshot(audience_picker_approach=basis)
            fresh = now['fields'].get('include_audience', {})
            if (bound != document or not now['stage_visible'] or not now['fields']['audience_type']['matched']
                    or fresh.get('selector') != entry['selector']
                    or await observed_node(self.browser, entry['selector']) != trigger_id
                    or popup and (fresh.get('popup') != popup or await observed_node(self.browser, popup) != popup_id)):
                raise V2Stop('SMS_AUDIENCE_PICKER_IDENTITY_CHANGED', owner='browser', unsafe=True)
            return fresh

        if operation == 'open' and popup:
            return {'ok': True, 'popup_owned': True}
        if operation == 'open' and entry['expanded']:
            raise V2Stop('SMS_AUDIENCE_OPEN_POPUP_UNOWNED', owner='recognition')
        if operation == 'search' and (entry['search_exact'] or not entry['search']['enabled']):
            return {'ok': True, 'search_verified': entry['search_exact'], 'search_bound': entry['search']['enabled']}
        if operation == 'select' and (native and entry['option_value'] is None or not native and
                                     (not entry['option']['enabled'] or entry['search']['enabled'] and not entry['search_exact'])):
            raise V2Stop('SMS_AUDIENCE_EXACT_EXISTING_LIST_UNVERIFIED', owner='recognition')
        if operation == 'open':
            await self.capture_audience_crop('before-open', facts)
        target = entry if operation == 'open' or native else entry['search' if operation == 'search' else 'option']
        locator, target_id = await self.locator(target, document, recover_visibility=True)
        if await current() != entry or await observed_node(self.browser, target['selector']) != target_id:
            raise V2Stop('SMS_AUDIENCE_PICKER_BINDING_CHANGED', owner='browser', unsafe=True)
        if operation == 'select':
            self.audience_readback_target = (entry['selector'], document, trigger_id)
        if operation == 'search':
            await self.write(lambda: locator.fill(self.payload.include_audience, timeout=3000), interaction='audience_search')
        elif native:
            await self.write(lambda: locator.select_option(entry['option_value'], timeout=3000),
                             interaction='audience_exact_existing_list')
        else:
            await self.write(lambda: locator.click(timeout=3000), interaction='audience_picker_' + operation)
        if operation == 'select':
            return {'ok': True}
        predicate = 'popup' if operation == 'open' else 'search_exact'
        for _ in range(10):
            fresh = await current()
            if fresh[predicate]:
                self.terminal = False
                await self.capture_audience_crop('after-open' if operation == 'open' else 'after-search')
                return {'ok': True, 'popup_owned': True, 'search_verified': fresh['search_exact']}
            await asyncio.sleep(.25)
        raise V2Stop('SMS_AUDIENCE_PICKER_PREPARATION_OUTCOME_UNVERIFIED', owner='uncertain_write', unsafe=True)

    async def audience_picker_tool(self, action, operation, approach=None):
        try:
            result = await self.audience_picker_step(operation, approach=approach)
        except V2Stop as error:
            if error.unsafe or self.terminal:
                raise
            checks, _ = await self.snapshot(audience_picker_approach=approach)
            result = self.blocked_field(action, 'include_audience', error.code,
                                        {'binding_checks': checks.get('audience_picker', {})})
            if len(self.audience_picker_misses) >= 2:
                raise V2Stop('SMS_STUCK_AFTER_TWO_VALID_APPROACHES', owner='recognition') from None
        if operation == 'select' and result['ok'] and not result.get('already_matching'):
            return await self.finish_mutation(action, 'include_audience')
        if operation == 'open':
            self.browser.trace.agent_event('sms_audience_picker_binding_attempt', role='doer', stage='audience',
                                           approach=approach, action=action, status='BOUND' if result['ok'] else 'BLOCKED')
        return result

    async def select_audience_list(self, entry, document):
        # Preserve existing callers, using the same independent picker operations.
        for operation in ('open', 'search', 'select'):
            await self.audience_picker_step(operation)

    async def view_audience(self):
        from modules.sms.vision import sms_screenshot

        facts, _ = await self.snapshot()
        focus = facts['fields'].get('include_audience', {}).get('popup') or facts['observation_anchor']
        capture = await sms_screenshot(self, popup=focus) if facts['stage_visible'] and focus else None
        if not capture:
            return [{'type': 'text', 'text': json.dumps({'ok': False, 'code': 'SMS_AUDIENCE_SAFE_CROP_UNAVAILABLE'})}], {}
        image, _ = capture
        return [{'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,' +
                                                          base64.b64encode(image).decode('ascii')}}], {}

    async def select_tag(self, locator, identity, entry, document):
        group = await observed_node(self.browser, entry['group'])
        grid = await observed_node(self.browser, entry['grid'])
        prepared = (document, identity, group, grid)
        # Current independently bound state can establish the approved query
        # after an input rerender. A historical native-node tuple cannot veto
        # fresh ownership/readback evidence before any selection dispatch.
        searched = bool(self.continuous and entry.get('query_matches_payload'))
        if entry['selected_count'] or not (entry['query_empty'] or searched):
            raise V2Stop('SMS_TAG_WIDGET_INITIAL_STATE_UNVERIFIED', owner='recognition')
        opened_here = not entry['expanded']
        if opened_here:
            if await self.protect() != document:
                raise V2Stop('SMS_TAG_WIDGET_BINDING_CHANGED', owner='browser', unsafe=True)
            if await observed_node(self.browser, entry['selector']) != identity:
                raise V2Stop('SMS_TAG_WIDGET_BINDING_CHANGED', owner='recognition', unsafe=self.terminal)
            await self.prepare_tag_picker('open', lambda: locator.click(timeout=3000))
        for attempt in range(6):
            facts, current = await self.snapshot()
            tag = facts['fields'].get('tag', {})
            if (current != document or any(tag.get(key) != entry[key] for key in ('selector', 'group', 'grid', 'widget'))
                    or tag.get('selected_count') != 0
                    or tag.get('query_matches_payload' if searched else 'query_empty') is not True
                    or await observed_node(self.browser, entry['selector']) != identity
                    or await observed_node(self.browser, entry['group']) != group
                    or await observed_node(self.browser, entry['grid']) != grid):
                unsafe = current != document or tag.get('selected_count') != 0 or self.terminal
                raise V2Stop('SMS_TAG_WIDGET_BINDING_CHANGED', owner='browser' if unsafe else 'recognition', unsafe=unsafe)
            if tag['option']['enabled'] or attempt == 5:
                self.browser.trace.agent_event('sms_tag_action_checks', role='doer', stage='setup',
                    binding_checks={**facts['tag_checks'], 'target_fresh': True})
            if tag['option']['enabled'] and (searched or not self.continuous):
                break
            if (self.continuous and opened_here and not searched and attempt == 2
                    and tag['enabled'] is True and tag['expanded'] is False and not facts['tag_checks']['popup_owned']):
                if await self.protect() != document or await observed_node(self.browser, entry['selector']) != identity:
                    raise V2Stop('SMS_TAG_WIDGET_BINDING_CHANGED', owner='browser', unsafe=True)
                await self.prepare_tag_picker('reopen', lambda: locator.click(timeout=3000))
            if self.continuous and not searched and attempt >= 2 and facts['tag_checks']['popup_owned']:
                if await self.protect() != document or await observed_node(self.browser, entry['selector']) != identity:
                    raise V2Stop('SMS_TAG_WIDGET_BINDING_CHANGED', owner='browser', unsafe=True)
                await self.prepare_tag_picker('search', lambda: locator.fill(self.payload.tag, timeout=3000))
                self.tag_preparation = prepared
                searched = True
            if attempt < 5:
                await asyncio.sleep(.2)
        else:
            stop = V2Stop('SMS_TAG_OWNED_EXISTING_OPTION_UNVERIFIED', owner='recognition', unsafe=self.terminal)
            stop.binding_checks = facts['tag_checks']
            raise stop
        popup_identity = await observed_node(self.browser, tag['popup'])
        option, option_identity = await self.locator(tag['option'], document)
        fresh, current = await self.snapshot()
        if (current != document or fresh['fields'].get('tag') != tag
                or await observed_node(self.browser, entry['selector']) != identity
                or await observed_node(self.browser, entry['group']) != group
                or await observed_node(self.browser, entry['grid']) != grid
                or await observed_node(self.browser, tag['popup']) != popup_identity
                or await observed_node(self.browser, tag['option']['selector']) != option_identity):
            unsafe = current != document or fresh['fields'].get('tag', {}).get('selected_count') != 0 or self.terminal
            raise V2Stop('SMS_TAG_EXISTING_OPTION_BINDING_CHANGED', owner='browser' if unsafe else 'recognition', unsafe=unsafe)
        await self.begin_tag_diagnostics(fresh, document, tag['option']['selector'])
        await self.write(lambda: option.click(timeout=3000), dispatch_kind='TAG_SELECTION_PERSISTENCE_UNVERIFIED',
                         interaction='tag_owned_option')
        self.tag_preparation = None

    async def view_tag_popup(self):
        from modules.sms.vision import sms_screenshot
        from uuid import uuid4

        self.tag_screenshot = None
        facts, document = await self.snapshot()
        entry = facts['fields'].get('tag', {})
        if not entry.get('popup') or not entry.get('query_matches_payload') or entry.get('selected_count') != 0:
            return [{'type': 'text', 'text': json.dumps({'ok': False, 'code': 'SMS_TAG_SEARCH_POPUP_REQUIRED'})}], {}
        capture = await sms_screenshot(self, popup=entry['popup'])
        current, bound = await self.snapshot()
        if (not capture or document != bound or
                any(entry[key] != current['fields'].get('tag', {}).get(key) for key in
                    ('selector', 'group', 'grid', 'popup', 'query_matches_payload', 'selected_count'))):
            return [{'type': 'text', 'text': json.dumps({'ok': False, 'code': 'SMS_TAG_VISUAL_EVIDENCE_UNAVAILABLE'})}], {}
        image, shot = capture
        controls = {entry[key]: await observed_node(self.browser, entry[key]) for key in ('selector', 'grid', 'group')}
        popup_ax = await self.browser.guard.send('Accessibility.queryAXTree',
            {'backendNodeId': shot['identity'][-1]}, document[1])
        exact_ax_option = any(not node.get('ignored') and node.get('role', {}).get('value') == 'option'
                              and str(node.get('name', {}).get('value', '')).strip() == self.payload.tag
                              for node in popup_ax.get('nodes', ()))
        if await self.protect() != document or await observed_node(self.browser, entry['popup']) != shot['identity']:
            return [{'type': 'text', 'text': json.dumps({'ok': False, 'code': 'SMS_TAG_SCREENSHOT_STALE'})}], {}
        shot.update(id=uuid4().hex, captured=monotonic(), entry=entry, controls=controls)
        self.tag_screenshot = shot
        self.browser.trace.agent_event('sms_tag_visual_evidence', role='doer', stage='setup',
                                       status='CAPTURED', owned_popup=True, exact_search=True,
                                       exact_ax_option=exact_ax_option)
        return [{'type': 'text', 'text': json.dumps({'ok': True, 'screenshot_id': shot['id'],
                                                   'width': shot['size'][0], 'height': shot['size'][1]})},
                {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,' +
                                                          base64.b64encode(image).decode('ascii')}}], {}

    async def click_tag_add(self, screenshot_id, x, y):
        from modules.sms.tags import tag_popup_target

        if 'visual' in self.tag_attempts:
            return {'ok': False, 'code': 'SMS_TAG_USE_DISTINCT_SELECTION_METHOD'}
        shot, self.tag_screenshot = self.tag_screenshot, None
        if not shot or shot['id'] != screenshot_id or monotonic() - shot['captured'] > 20:
            return {'ok': False, 'code': 'SMS_TAG_SCREENSHOT_STALE'}
        width, height = shot['size']
        if not all(math.isfinite(v) for v in (x, y)) or not (0 <= x < width and 0 <= y < height):
            return {'ok': False, 'code': 'SMS_TAG_COORDINATES_OUT_OF_BOUNDS'}
        left, top, css_width, css_height, _ = shot['region']
        x, y = left + x * css_width / width, top + y * css_height / height
        facts, document = await self.snapshot()
        entry = facts['fields'].get('tag', {})
        same_keys = ('selector', 'group', 'grid', 'popup', 'query_matches_payload', 'selected_count')
        if (document != shot['document'] or any(entry.get(key) != shot['entry'].get(key) for key in same_keys)
                or await observed_node(self.browser, shot['popup']) != shot['identity']):
            return {'ok': False, 'code': 'SMS_TAG_SCREENSHOT_STALE'}
        expression = tag_popup_target(shot['popup'], self.payload.tag, point=(x, y))
        if tuple(await self.browser.page.evaluate('[scrollX,scrollY]')) != shot['scroll']:
            return {'ok': False, 'code': 'SMS_TAG_SCREENSHOT_STALE'}
        hit = await self.browser.page.evaluate(expression)
        if hit['status'] in {'OUTSIDE_POPUP', 'CASE_MISMATCH'}:
            return {'ok': False, 'code': 'SMS_TAG_VISUAL_' + hit['status']}
        self.tag_approach = 'visual'
        self.tag_attempts.add(self.tag_approach)
        if hit['status'] != 'EXACT_ADD':
            return self.blocked_field('click_sms_tag_add', 'tag', 'SMS_TAG_VISUAL_ADD_TARGET_UNVERIFIED', {})
        identities = {**shot['controls'], entry['popup']: shot['identity']}
        for selector in (hit['row'], hit['target']):
            identities[selector] = await observed_node(self.browser, selector)
        for selector, identity in identities.items():
            if await observed_node(self.browser, selector) != identity:
                return {'ok': False, 'code': 'SMS_TAG_SCREENSHOT_STALE'}
        if (await self.protect() != document
                or tuple(await self.browser.page.evaluate('[scrollX,scrollY]')) != shot['scroll']
                or await self.browser.page.evaluate(expression) != hit or monotonic() - shot['captured'] > 20):
            return {'ok': False, 'code': 'SMS_TAG_SCREENSHOT_STALE'}
        await self.begin_tag_diagnostics(facts, document, hit['target'])
        if (await self.browser.page.evaluate(expression) != hit
                or tuple(await self.browser.page.evaluate('[scrollX,scrollY]')) != shot['scroll']
                or monotonic() - shot['captured'] > 20):
            return {'ok': False, 'code': 'SMS_TAG_SCREENSHOT_STALE'}
        await self.write(lambda: self.browser.page.click(x, y), dispatch_kind='TAG_SELECTION_PERSISTENCE_UNVERIFIED',
                         interaction='tag_visual')
        self.tag_preparation = None
        await self.confirm_write('tag')
        return await self.finish_mutation('click_sms_tag_add', 'tag')

    async def select_tag_dom(self):
        from modules.sms.tags import tag_popup_target

        self.tag_screenshot = None
        self.tag_recovery_operation = None
        facts, document = await self.snapshot()
        entry = facts['fields'].get('tag', {})
        if entry.get('matched'):
            return {'ok': True, 'field': 'tag', 'already_matching': True}
        if not entry.get('popup') or not entry.get('query_matches_payload') or entry.get('selected_count') != 0:
            return {'ok': False, 'code': 'SMS_TAG_SEARCH_POPUP_REQUIRED'}
        if 'dom' in self.tag_attempts:
            return {'ok': False, 'code': 'SMS_TAG_USE_DISTINCT_SELECTION_METHOD'}
        self.tag_approach = 'dom'
        self.tag_attempts.add(self.tag_approach)
        expression = tag_popup_target(entry['popup'], self.payload.tag)
        hit = await self.browser.page.evaluate(expression)
        if hit['status'] != 'EXACT_ADD':
            return self.blocked_field('select_sms_tag_dom', 'tag', 'SMS_TAG_DOM_ADD_TARGET_UNVERIFIED',
                                      {'dispatch_status': 'NOT_DISPATCHED',
                                       'failed_predicate': hit.get('status'),
                                       'binding_checks': facts.get('tag_checks', {})})
        nodes = (entry['selector'], entry['grid'], entry['group'], entry['popup'], hit['row'], hit['target'])
        identities = {selector: await observed_node(self.browser, selector) for selector in nodes}
        target, identity = await self.locator({'enabled': True, 'selector': hit['target']}, document)
        current, bound = await self.snapshot()
        if (bound != document or identity != identities[hit['target']] or
                current['fields'].get('tag') != entry or await self.browser.page.evaluate(expression) != hit):
            raise V2Stop('SMS_TAG_EXISTING_OPTION_BINDING_CHANGED', owner='browser', unsafe=True)
        for selector, prior in identities.items():
            if await observed_node(self.browser, selector) != prior:
                raise V2Stop('SMS_TAG_EXISTING_OPTION_BINDING_CHANGED', owner='browser', unsafe=True)
        await self.begin_tag_diagnostics(current, document, hit['target'])
        await self.write(lambda: target.click(timeout=3000), dispatch_kind='TAG_SELECTION_PERSISTENCE_UNVERIFIED',
                         interaction='tag_dom')
        self.tag_preparation = None
        await self.confirm_write('tag')
        return await self.finish_mutation('select_sms_tag_dom', 'tag')

    async def prepare_tag_picker(self, action, operation):
        if not self.continuous:
            return await self.write(operation)
        self.check_engineering_deadline()
        self.tag_preparation_dispatched = True
        try:
            await self.engineering_event('tag_picker_' + action, operation)
        except Exception:
            raise V2Stop('SMS_TAG_PICKER_PREPARATION_UNVERIFIED', owner='browser', unsafe=True) from None
        self.browser.trace.agent_event('sms_tag_picker_preparation', role='doer', stage='setup', action=action)

    async def confirm_write(self, field):
        if field == 'tag':
            # Poll the independently observed selected state, with an elapsed
            # deadline rather than a fixed number of transport round trips.
            deadline = monotonic() + 5
            matched = 0
            sample = 0
            try:
                while True:
                    facts, _ = await self.snapshot()
                    sample += 1
                    selected = facts['fields'].get(field, {}).get('matched') is True
                    self.browser.trace.agent_event('sms_tag_selection_evidence', role='observer', stage=self.stage,
                        field='tag', checkpoint='readback', dispatch_status='DISPATCHED', sample=sample,
                        predicate='EXACT_OWNED_SELECTED_CHIP', matched=selected,
                        binding_checks=facts.get('tag_checks', {}))
                    matched = matched + 1 if selected else 0
                    if matched >= 2:
                        break
                    if monotonic() >= deadline:
                        break
                    await asyncio.sleep(min(.2, max(0, deadline - monotonic())))
            finally:
                await self.finish_tag_diagnostics()
            if matched >= 2:
                self.terminal = False
                return
            raise V2Stop('SMS_WRITE_READBACK_MISMATCH', owner='observer', unsafe=True)
        for attempt in range(6):
            facts, _ = await self.snapshot()
            if facts['fields'].get(field, {}).get('matched') is True:
                self.terminal = False
                return
            if attempt < 5:
                await asyncio.sleep(.2)
        raise V2Stop('SMS_WRITE_READBACK_MISMATCH', owner='observer', unsafe=True)

    async def begin_tag_diagnostics(self, facts, document, target):
        from modules.sms.tags import begin_tag_diagnostics

        await begin_tag_diagnostics(self, facts, document, target)

    async def finish_tag_diagnostics(self):
        from modules.sms.tags import finish_tag_diagnostics

        await finish_tag_diagnostics(self)

    async def find_template(self, facts, document):
        """Open and search the owned gallery before binding the exact Template card."""
        template = facts['fields']['template']
        scope = facts.get('discovery_anchor')
        picker = await current_picker(self, document)
        search = picker or template.get('gallery_search', {})

        async def prepare(action, target, owner):
            if not owner or not target:
                raise V2Stop('SMS_TEMPLATE_GALLERY_SEARCH_UNBOUND', owner='recognition')
            identity = await observed_node(self.browser, target)
            if action == 'click':
                await self.browser.guard.send('DOM.scrollIntoViewIfNeeded', {'backendNodeId': identity[-1]}, identity[1])
            entry = {'selector': target, 'scope': owner, 'document': document, 'identity': identity,
                     'scope_id': await observed_node(self.browser, owner)}
            await self.prepare_picker(action, entry, lambda operation: self.write(
                operation, interaction='template_gallery_' + action))
            self.browser.trace.agent_event('sms_template_procedure_step', role='doer', stage='content',
                                           field='template', action=action, status='VERIFIED')

        if not search.get('search') and not picker and not self.template_opener_dispatched:
            await prepare('click', template.get('gallery_search_toggle'), scope)
            facts, current = await self.snapshot()
            if current != document:
                raise V2Stop('SMS_PICKER_DOCUMENT_CHANGED', owner='browser', unsafe=True)
            picker = await current_picker(self, document)
            search = picker or facts['fields'].get('template', {}).get('gallery_search', {})
        if search.get('search') and not search.get('search_exact') and not self.template_search_dispatched:
            await prepare('search', search['search'], picker['selector'] if picker else scope)
        elif not search.get('search_exact'):
            raise V2Stop('SMS_TEMPLATE_GALLERY_SEARCH_UNBOUND', owner='recognition')

        previous = None
        for attempt in range(10):
            facts, current = await self.snapshot()
            if current != document:
                raise V2Stop('SMS_PICKER_DOCUMENT_CHANGED', owner='browser', unsafe=True)
            template = facts['fields'].get('template', {})
            if template.get('selector') and template.get('enabled'):
                identity = await observed_node(self.browser, template['selector'])
                signature = (identity, tuple(template.get('gallery_ids', [])))
                if signature == previous:
                    return template
                previous = signature
            else:
                previous = None
            if attempt < 9:
                await asyncio.sleep(.25)
        raise V2Stop('SMS_TEMPLATE_EXACT_SEARCH_RESULT_UNBOUND', owner='recognition')

    async def use_template(self, entry, document):
        _, identity = await self.locator(entry, document)
        hover = entry.get('hover') or entry
        _, hover_id = await self.locator(hover, document)
        await self.browser.guard.send('DOM.scrollIntoViewIfNeeded', {'backendNodeId': hover_id[-1]}, hover_id[1])
        point = await self.browser.page.evaluate(r'''(q=>{
          const card=document.querySelector(q), r=card?.getBoundingClientRect();
          if(!r) return null;
          const left=Math.max(0,r.left), right=Math.min(innerWidth,r.right);
          const top=Math.max(0,r.top), bottom=Math.min(innerHeight,r.bottom);
          if(right<=left || bottom<=top) return null;
          const x=(left+right)/2, y=(top+bottom)/2, hit=document.elementFromPoint(x,y);
          return hit && card.contains(hit) ? [x,y] : null;
        })(SELECTOR)'''.replace('SELECTOR', json.dumps(hover['selector'])))
        if (not point or await self.protect() != document
                or await observed_node(self.browser, entry['selector']) != identity
                or await observed_node(self.browser, hover['selector']) != hover_id):
            raise V2Stop('SMS_TEMPLATE_HOVER_TARGET_UNVERIFIED', owner='recognition')
        await self.browser.guard.send('Input.dispatchMouseEvent',
            {'type': 'mouseMoved', 'x': point[0], 'y': point[1], 'button': 'none', 'buttons': 0}, identity[1])
        # Rebind after scrolling/hover: Angular can replace nodes while exposing
        # the card actions. No Use dispatch has occurred in this readiness window.
        bound, identity = await self.wait_template_action('menu', document)
        self.template_menu_context = {'trigger': bound['menu']['selector'],
                                      'prior': bound.get('visible_menus', [])}
        await self.click_template_action('menu', bound, document, identity)
        bound, identity = await self.wait_template_action('use', document,
                                                        card_selector=bound['selector'], card_id=identity)
        await self.click_template_action('use', bound, document, identity)
        await self.confirm_write('template')

    async def wait_template_action(self, action, document, *, card_selector=None, card_id=None):
        for attempt in range(12):
            facts, current = await self.snapshot()
            bound = facts['fields'].get('template', {})
            if current != document:
                raise V2Stop('SMS_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
            selector = bound.get('selector')
            if card_selector and (selector != card_selector or
                    await observed_node(self.browser, selector) != card_id):
                raise V2Stop('SMS_TEMPLATE_MENU_OWNERSHIP_UNVERIFIED', owner='recognition')
            target = bound.get(action, {})
            if selector and target.get('enabled') and await self.template_hit(target['selector']):
                return bound, await observed_node(self.browser, selector)
            if attempt < 11:
                await asyncio.sleep(.25)
        raise V2Stop('SMS_TEMPLATE_' + action.upper() + '_NOT_READY', owner='recognition')

    async def template_hit(self, selector):
        return await self.browser.page.evaluate(r'''(q=>{
          const n=document.querySelector(q),r=n?.getBoundingClientRect();
          if(!r||r.width<=0||r.height<=0)return false;
          const x=(Math.max(0,r.left)+Math.min(innerWidth,r.right))/2;
          const y=(Math.max(0,r.top)+Math.min(innerHeight,r.bottom))/2;
          return x>=0&&y>=0&&x<innerWidth&&y<innerHeight&&n.contains(document.elementFromPoint(x,y));
        })(''' + json.dumps(selector) + ')')

    async def click_template_action(self, action, bound, document, card_id):
        target = bound.get(action)
        control, identity = await self.locator(target, document)
        facts, current = await self.snapshot()
        fresh = facts['fields'].get('template', {})
        if (current != document or fresh.get(action) != target or fresh.get('selector') != bound['selector']
                or await observed_node(self.browser, bound['selector']) != card_id
                or await observed_node(self.browser, target['selector']) != identity
                or not await self.template_hit(target['selector'])):
            raise V2Stop('SMS_TEMPLATE_MENU_BINDING_CHANGED', owner='recognition', unsafe=self.terminal)
        if action == 'use':
            await self.write(lambda: control.click(timeout=3000), interaction='template_use')
            return
        # Preserve the durable claim for unproven server effects, while treating
        # a verified menu opening as preparation rather than template selection.
        before = {key: facts['fields'].get(key, {}).get('matched')
                  for key in ('channel', 'sender_id', 'custom_domain', 'template')}
        await self.write(lambda: control.click(timeout=3000),
                         dispatch_kind='TEMPLATE_MENU_PREPARATION_PERSISTENCE_UNVERIFIED', interaction='template_menu')
        after, current = await self.snapshot()
        if current != document or any(after['fields'].get(key, {}).get('matched') != value
                                      for key, value in before.items()):
            raise V2Stop('SMS_TEMPLATE_PREPARATION_STATE_CHANGED', owner='uncertain_write', unsafe=True)
        self.terminal = False
        self.browser.trace.agent_event('sms_template_procedure_step', role='doer', stage='content',
                                       field='template', action='menu', status='PREPARATION_VERIFIED',
                                       selection_dispatched=False, persistence_claim_retained=self.possible_persistence)

    async def apply_schedule(self, entry, facts, document):
        if not facts['fields']['send_type']['matched']:
            raise V2Stop('SMS_SEND_LATER_READBACK_UNVERIFIED', owner='recognition')
        if not entry['zone_matches']:
            code = 'SMS_SCHEDULING_TIMEZONE_MISMATCH' if entry.get('zone_name') else 'SMS_SCHEDULING_TIMEZONE_UNVERIFIED'
            raise V2Stop(code, owner='recognition')
        if self.schedule_timezone_document != document:
            raise V2Stop('SMS_SCHEDULE_MODE_OR_TIMEZONE_UNVERIFIED', owner='recognition')
        if datetime.fromisoformat(self.payload.schedule_datetime) <= self.clock():
            raise V2Stop('SMS_SCHEDULE_NOT_IN_FUTURE', owner='authorization')
        if not entry.get('date', {}).get('selector') or not entry.get('time', {}).get('selector'):
            from modules.sms.schedule import SMSCalendar

            await SMSCalendar(self, document).apply()
            return
        date, date_identity = await self.locator(entry['date'], document)
        _, time_identity = await self.locator(entry['time'], document)
        fresh, current = await self.snapshot()
        if (current != document or fresh['fields'].get('schedule_datetime') != entry
                or await observed_node(self.browser, entry['date']['selector']) != date_identity):
            raise V2Stop('SMS_SCHEDULE_INPUT_BINDING_CHANGED', owner='recognition')
        await self.write(lambda: date.fill(self.date, timeout=3000), interaction='schedule_date')
        fresh, bound = await self.snapshot()
        if bound != document:
            raise V2Stop('SMS_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
        time, current_time = await self.locator(fresh['fields'].get('schedule_datetime', {}).get('time'), document)
        if current_time != time_identity:
            raise V2Stop('SMS_SCHEDULE_INPUT_BINDING_CHANGED', owner='browser', unsafe=True)
        await self.write(lambda: time.fill(self.time, timeout=3000), interaction='schedule_time')
        fresh, current = await self.snapshot()
        state = fresh['fields'].get('schedule_datetime', {})
        if current != document or not all(state.get(key) is True for key in ('date_matches', 'time_matches', 'zone_matches')):
            raise V2Stop('SMS_SCHEDULE_INPUT_READBACK_MISMATCH', owner='observer', unsafe=True)
        apply, _ = await self.locator(state['apply'], document)
        if datetime.fromisoformat(self.payload.schedule_datetime) <= self.clock():
            raise V2Stop('SMS_SCHEDULE_NOT_IN_FUTURE', owner='authorization', unsafe=True)
        await self.write(lambda: apply.click(timeout=3000), interaction='schedule_apply')
        await self.confirm_write('schedule_datetime')

    def content_diagnostic_ready(self):
        proof = self.last_readbacks.get('content', {})
        return (self.content_diagnostic and self.stage == 'content' and not self.terminal and not self.stop
                and proof.get('stage_visible') is True
                and all(proof.get('fields', {}).get(field) is True for field in ('channel', 'sender_id', 'custom_domain'))
                and proof.get('fields', {}).get('template') is False)

    # ----- shared generic browser capability adapter (browser/capabilities.py) -----------------

    def capability_code(self, code):
        return 'SMS_' + code

    async def capability_document(self):
        return await self.protect(settling_setup=True)

    def capability_read_only(self):
        return self.stage in {'entry', 'preview'} or self.content_diagnostic

    def capability_stage_fields(self):
        return tuple(STAGES.get(self.stage, {}))

    def capability_stage_names(self):
        return tuple(STAGES)

    def capability_approved_texts(self):
        texts = [(name, str(value)) for name, value in self.values.items()
                 if name not in {'create_url', 'tenant', 'final_action', 'schedule_datetime'} and value not in (None, '')]
        when = datetime.fromisoformat(self.payload.schedule_datetime)
        hour12 = when.strftime('%I:%M %p')
        for rendering in {when.strftime(fmt) for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y', '%d-%m-%Y', '%d %b %Y',
                                                          '%b %d, %Y', '%d %B %Y', '%B %d, %Y', '%H:%M')} | {
                              hour12, hour12.lstrip('0'), when.strftime('%B %Y'), when.strftime('%b %Y')}:
            texts.append(('schedule_datetime', rendering))
        texts.extend(('schedule_datetime', rendering) for rendering in {
            str(when.hour), when.strftime('%H'), str(when.minute), when.strftime('%M')})
        texts.append(('template', str(self.payload.template_id)))
        return texts

    def capability_public_labels(self):
        return frozenset(DISCOVERY_LABELS) | {
            'form', 'page', 'control', 'overlay', 'app_chrome', 'button', 'clickable', 'focusable', 'editable',
            'message', 'icon', 'label', 'text', 'search', 'radio', 'checkbox', 'listbox', 'menu', 'dialog', 'grid',
            'password', 'number', 'date', 'time', 'on', 'off', 'list', 'both', 'inline', '+', 'add',
            'expand_more', 'search tags', 'search audience', 'choose channel', 'more_horiz', 'more_vert',
            'change template', 'load more', 'show more templates', 'next page', 'previous page',
            'publish', 'reports', 'settings', 'finish later', 'save & publish', 'activate', 'send',
            'previous month', 'next month', 'hour', 'minute', 'setup', 'audience', 'content', 'schedule',
            # Generic Preview/summary vocabulary, so an unrecognized destination is diagnosable (live a84c4bf8).
            'preview', 'summary', 'campaign summary', 'campaign details', 'details', 'back', 'edit', 'send test',
            'test', 'message', 'sender id', 'channel', 'template', 'audience', 'tags', 'campaign name',
            'scheduled', 'timezone', 'custom domain', 'segments/lists',
            *(name.lower() for name in (*calendar.month_abbr[1:], *calendar.month_name[1:])),
            *(str(value) for value in range(1, 32)),
            *(f'{value:02d}' for value in range(60)),
            str(datetime.fromisoformat(self.payload.schedule_datetime).year),
        }

    async def capability_action_targets(self, field, document):
        return (await self.capability_field_targets(field, document))['targets']

    async def capability_field_targets(self, field, document):
        """Permit only channel-bound controls, owned search and exact approved options.

        ``pending`` names the observable conditions that keep a field's remaining parts
        (for example its exact option) out of the accepted target set right now.
        """
        from browser.capabilities import Recoverable

        facts, current = await self.snapshot()
        if current != document:
            raise V2Stop('SMS_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
        if not facts.get('stage_visible'):
            raise Recoverable('SMS_BROWSER_FIELD_SCOPE_UNVERIFIED', field=field)
        states = facts['fields']
        if unresolved_prerequisites(field, {name: value.get('matched') is True for name, value in states.items()}):
            raise Recoverable('SMS_BROWSER_FIELD_PREREQUISITE_UNVERIFIED', field=field)
        state = states.get(field, {})
        widget = state.get('widget')
        targets = {}
        pending = []
        # The Observer-bound control behind this write; see capability_dispatch.
        self.capability_bound_controls = {**getattr(self, 'capability_bound_controls', {}), field: state.get('selector')}

        def add(binding, part='widget', values=None, purpose=None):
            selector = binding.get('selector') if isinstance(binding, dict) else binding
            if selector:
                targets[selector] = {'part': part, 'values': values, **({'purpose': purpose} if purpose else {})}

        if (not state.get('selector') and not (state.get('label_target') or {}).get('selector')
                and field != 'template' and self.stage != 'schedule'):
            pending.append('FIELD_CONTROL_NOT_RECOGNIZED')
        add(state, 'search' if widget == 'chip_combobox' else
            'widget' if widget in {'audience_combobox', 'content_combobox'} else 'commit')
        add(state.get('label_target'), 'commit')
        add(state.get('search'), 'search')
        option = (state.get('option') or {}).get('selector')
        if widget in {'chip_combobox', 'audience_combobox', 'content_combobox'}:
            if not state.get('popup'):
                pending.append('OPTION_AWAITS_OWNED_OPEN_POPUP')
            elif widget == 'chip_combobox' and state.get('query_matches_payload') is not True:
                pending.append('OPTION_AWAITS_SEARCH_EQUAL_TO_APPROVED_VALUE')
            elif not option:
                pending.append('EXACT_APPROVED_OPTION_NOT_VISIBLE')
        if widget != 'chip_combobox' or state.get('query_matches_payload') is True:
            add(state.get('option'), 'commit')
        if field == 'template':
            targets.clear()
            pending.clear()
            # Live c5e9faee: the exact card's menu button was an owned target from the first result, but it
            # was an unnamed widget beside the unnamed Category span, and the Doer never clicked it. Each
            # owned target now says what it is.
            add(state.get('gallery_search_toggle'), purpose='gallery search toggle')
            add(state.get('gallery_category'), purpose='category filter (not needed to find the approved template)')
            # Live eb174a55: "hover it first" led the Doer to hover the already visible button, see no change
            # and return to exploring. A visible button needs only the click.
            add(state.get('menu'), purpose='three-dot menu of the exact approved card: click it with field=template to '
                                           'open the menu (hover first only when it is listed concealed)')
            for selector in state.get('pagination', ()):
                add(selector, purpose='gallery page')
            add(state.get('gallery_search', {}).get('search'), 'search', purpose='gallery search input')
            add(state.get('use'), 'commit', purpose='Use in the exact card menu: selects the approved template')
            region = state.get('gallery_region')
            others = [row.get('selector') for name, row in states.items() if name != 'template' and row.get('selector')]
            if region:
                # Pages, filters, search and card menus; never a commit. When the gallery's common container
                # also holds another field's control (live 5b28d3a1/d81978dd: the heading row and the card list
                # are siblings inside the Content column that holds Channel and Sender ID), the region is the
                # set of largest sub-containers from the gallery heading onward that hold no other field's control.
                parts = await self.browser.page.evaluate(BROWSE_PARTS + '(' + json.dumps(
                    {'region': region, 'anchor': state.get('gallery_heading'), 'others': others}) + ')') or []
                for selector in parts:
                    add(selector, 'browse', purpose='template gallery region: browse, search and hover inside it')
                # Live 9e7ddaaa: clicking the search glyph revealed a text input beside Category, but the input
                # was never an owned target, so the Doer (observing with a text query) never saw it and clicked
                # the glyph again, closing it. A visible text input inside the browse region is the gallery's
                # owned search: typing there is limited to approved template text.
                searches = await self.browser.page.evaluate(GALLERY_SEARCH_INPUTS + '(' + json.dumps(parts) + ')') or []
                for found in searches:
                    add(found['selector'], 'search', purpose='gallery search input')
            else:
                searches = []
            # The observed gallery state and the next action it makes available (not a success claim).
            checks = state.get('binding_checks') or {}
            if (state.get('use') or {}).get('selector'):
                pending.append('USE_AVAILABLE_CLICK_USE_TARGET')
            elif checks.get('exact_name_and_id_count'):
                pending.append('EXACT_CARD_FOUND_CLICK_ITS_THREE_DOT_MENU_TARGET' if (state.get('menu') or {}).get('selector')
                               else 'EXACT_CARD_FOUND_HOVER_ITS_TOP_RIGHT_TO_REVEAL_MENU')
            elif searches:
                pending.append('TEMPLATE_SEARCH_OPEN_TYPE_APPROVED_NAME'
                               if not any(row['value'] == self.payload.template for row in searches)
                               else 'APPROVED_NAME_ENTERED_PRESS_ENTER_THEN_OBSERVE_RESULTS')
            else:
                pending.append('EXACT_APPROVED_TEMPLATE_CARD_NOT_VISIBLE')
            self.capability_template_state = state
        if self.stage == 'schedule':
            when = datetime.fromisoformat(self.payload.schedule_datetime)
            view = await self.browser.page.evaluate(schedule_calendar_view(when))
            if field == 'send_type':
                add((view or {}).get('send_later_label'), 'commit', purpose='Send later option')
                pending.append('SEND_LATER_NOT_SELECTED_CLICK_SEND_LATER_TARGET')
            else:
                # Live 9a86e946: no timezone control is required to offer the controls; the readback verifies it.
                # Live 46495247: the shared calendar view bound this picker (month/year selects, a day grid,
                # native hour and minute selects, Apply), but the day was ambiguous with adjacent-month cells, so
                # neither the day nor Apply was ever offered, the trigger stayed offered while the picker was open,
                # and the only condition was SET_APPROVED_DATE_AND_TIME. Each part now carries its current state.
                form = await self.browser.page.evaluate(SMS_SCHEDULE_FORM) or {}
                date, clock = when.strftime('%Y-%m-%d'), when.strftime('%H:%M')
                calendar_view = (view or {}).get('widget') or {}
                add(state.get('date'), values=[date], purpose=f'schedule date input (type {date})')
                add(state.get('time'), values=[clock], purpose=f'schedule time input (type {clock})')
                if not calendar_view and not form.get('picker'):  # never offer the trigger of an open picker
                    add((view or {}).get('date'), purpose='calendar date field: click once to open the calendar')
                    if not (view or {}).get('date'):
                        add((form.get('date') or {}).get('selector'),
                            purpose='date and time field: click once to open the date/time picker')
                if form.get('picker') and not calendar_view:
                    add(form['picker'], 'browse', purpose='open date/time picker: choose the approved day, hour and '
                                                          'minute inside it (navigate months if needed)')
                    add(form.get('commit'), 'commit', purpose='confirm the picked date and time; click once, only after '
                                                              'the approved day, hour and minute show in the picker')
                ready = False
                if calendar_view:
                    from browser.calendar_targets import calendar_targets

                    ready = calendar_targets(calendar_view, when, add, pending, record=lambda **state: (
                        self.browser.trace.agent_event('sms_schedule_picker_state', role='observer',
                                                       stage='schedule', field=field, **state)))
                if state.get('date_matches') and state.get('time_matches'):
                    add(state.get('apply'), 'commit', purpose='Apply the approved date and time')
                    ready = True
                if ready:
                    pending.append('APPROVED_DATE_TIME_SET_CLICK_APPLY')
                elif not calendar_view:
                    pending.append('PICKER_OPEN_SET_APPROVED_DAY_HOUR_MINUTE_THEN_CONFIRM' if form.get('picker') else
                                   'SET_APPROVED_DATE_AND_TIME' if (state.get('date') or {}).get('selector') else
                                   'OPEN_THE_SCHEDULE_DATE_FIELD')
        if await self.protect() != document:
            raise V2Stop('SMS_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=True)
        return {'targets': targets, 'pending': pending}

    def capability_same_document(self, before, after):
        """The same protected document whose URL changed only in its fragment (for example the create
        route settling to #setup). Both identities were already route-validated by protect()."""
        return (self.stage != 'entry' and before[:-1] == after[:-1]
                and urlsplit(before[-1])._replace(fragment='') == urlsplit(after[-1])._replace(fragment=''))

    def capability_verified_fields(self):
        return {name: ok is True for name, ok in self.last_readbacks.get(self.stage, {}).get('fields', {}).items()}

    def capability_field_status(self):
        """Independent Observer outcome per field: verified, recognized-but-unverified, or unrecognized.

        An uncertain dispatched mutation is never a status here; it stops the attempt.
        """
        proof = self.last_readbacks.get(self.stage)
        if not proof or proof.get('stage_visible') is not True:
            return None
        bound = set(proof.get('bound_controls') or ())
        return {name: ('VERIFIED' if ok is True else 'VALUE_NOT_VERIFIED' if name in bound else 'CONTROL_UNRECOGNIZED')
                for name, ok in proof.get('fields', {}).items()}

    async def capability_authorize_write(self):
        # Generic writes need the payload grant and protected document. Schedule keeps its
        # five-second settle, measured on the rendered page rather than on field recognition.
        if (not self.early_progression_approved or not self.payload_approval_ref or not self.approved_session
                or self.terminal or self.stop):
            raise V2Stop('SMS_SHARED_WRITE_NOT_AUTHORIZED', owner='authorization')
        document = await self.protect()
        if self.stage == 'schedule' and getattr(self, 'schedule_settled_document', None) != document[:-1]:
            if not await self.capabilities.settle(5, 12):
                from browser.capabilities import Recoverable

                raise Recoverable('SMS_SCHEDULE_PAGE_NOT_SETTLED')
            self.schedule_settled_document = document[:-1]
            self.browser.trace.agent_event('sms_schedule_ready', role='observer', stage='schedule',
                                           basis='RENDERED_PAGE_STABLE_5S')

    async def capability_dispatch(self, prepare, *, field, tool, interaction):
        """Claim-guarded generic dispatch; the protected document and route are rechecked afterwards."""
        document = await self.protect()
        operation = await prepare()
        template = getattr(self, 'capability_template_state', None) if field == 'template' else None
        menu = ((template or {}).get('menu') or {}).get('selector')
        if menu and (self.template_menu_context or {}).get('trigger') != menu:
            # As in the composed path: remember the exact card menu and the menus already open, so the
            # Observer can bind the Use action of the menu this write may open.
            self.template_menu_context = {'trigger': menu, 'prior': template.get('visible_menus', [])}
        trigger = getattr(self, 'capability_bound_controls', {}).get(field) if field == 'include_audience' else None
        if trigger:
            # A selection replaces the picker's placeholder cue with the chosen value. Retain the exact
            # Observer-bound trigger (selector, document, node identity) so independent readback still
            # binds it afterwards, exactly as the composed audience selection does.
            self.audience_readback_target = (trigger, document, await observed_node(self.browser, trigger))
        self.generic_dispatch = {'field': field, 'action': tool, 'sub_operation': interaction,
                                 'dispatch_status': 'OUTCOME_UNVERIFIED'}
        await self.write(operation, interaction=interaction)
        await asyncio.sleep(.3)
        current = await self.protect(settling_setup=True)
        if current != document:
            raise V2Stop('SMS_STAGE_DOCUMENT_CHANGED', owner='browser', unsafe=True)

    def capability_finish_write(self):
        # Keep the latch set until the capability completes effect and field readback.
        self.terminal = False
        self.generic_dispatch = None
        self.last_blocker = None

    async def capability_readback(self, *, settle_field=None):
        from modules.sms.workflow import record_campaign_readback

        proof = await record_campaign_readback(self, settle_field=settle_field)
        return ({name: ok is True for name, ok in proof['fields'].items()}
                if proof['stage'] == self.stage and proof.get('stage_visible') is True else {})

    async def capability_visual_anchor(self):
        facts, _ = await self.snapshot()
        return facts.get('discovery_anchor') or facts.get('observation_anchor')

    async def capability_screenshot(self, selector, *, stage_view):
        from modules.sms.vision import sms_screenshot

        from modules.sms.vision import terminal_paint_isolated_crop

        stage_view = stage_view and self.stage in {'content', 'schedule'}
        try:
            async with asyncio.timeout(8):
                capture = await sms_screenshot(self, popup=selector, prove_hidden_hosts=True, stage_view=stage_view)
            # Live 5b28d3a1/d81978dd/eb1b5fe4: every Doer screenshot was refused for running animations and
            # generated icon content. Use the temporary paint isolation of the Teacher's terminal crop: first
            # pause animations only (icons stay visible), then also hide generated content. Every mask,
            # inventory and stability check still applies to the isolated capture.
            for hide_generated in (False, True):
                if capture or self.capability_last_capture_gap() not in {'SMS_CROP_PRIVACY_UNVERIFIED',
                                                                          'SMS_CROP_CONTEXT_CHANGED'}:
                    break
                async with asyncio.timeout(10):
                    capture = await terminal_paint_isolated_crop(self, selector, stage_view=stage_view,
                                                                 hide_generated=hide_generated)
                if capture:
                    self.browser.trace.agent_event('sms_doer_crop_isolated', role='doer',
                                                   generated_content_hidden=hide_generated)
            return capture
        except TimeoutError:
            self.browser.trace.agent_event('sms_doer_crop_unavailable', role='doer', code='SMS_CROP_CAPTURE_TIMEOUT')
            return None

    def capability_last_capture_gap(self):
        return next((event.get('code') for row in reversed(self.browser.trace.events)
                     if (event := row.get('agent_execution', {})).get('kind')
                     in {'sms_teacher_screenshot_unavailable', 'sms_doer_crop_unavailable'}), None)

    def stage_operations(self):
        operations = {'observe_sms_stage'}
        if self.stage == 'entry':
            operations.add('open_sms_campaign')
        if getattr(self, 'capabilities', None) is not None:
            from browser.capabilities import READ_TOOLS, WRITE_TOOLS

            operations.update({'browser_observe', 'browser_wait'} if self.stage == 'entry' else READ_TOOLS)
            if not self.capability_read_only():
                operations.update(WRITE_TOOLS)
            if getattr(self, 'generic_only', False):
                if self.stage not in {'entry', 'preview'} and not self.capability_read_only():
                    operations.add('advance_sms_stage')
                return sorted(operations)
        elif getattr(self, 'shared_browser', None) is not None:
            operations.update({'browser_observe', 'browser_dom', 'browser_wait'} if self.stage == 'entry'
                              else {name for name in SHARED_BROWSER_ACTIONS
                                    if name not in {'browser_click', 'browser_type', 'browser_search', 'browser_options',
                                                    'browser_select', 'browser_verify'}
                                    or self.shared_action_fields(name.removeprefix('browser_'))}
                              if self.stage != 'preview'
                              else SHARED_BROWSER_ACTIONS - {'browser_click', 'browser_type', 'browser_search', 'browser_select',
                                                            'browser_options', 'browser_verify'})
            if self.stage not in {'content', 'schedule'}:
                operations.difference_update({'browser_pointer', 'browser_key'})
        generic = getattr(self, 'capabilities', None) is not None
        if self.stage == 'setup':
            operations.add('inspect_sms_tag')
            if self.continuous:
                # Step-wise visual tag tools are covered by the generic capabilities.
                operations.update({'select_sms_tag_dom'} if generic else
                                  {'select_sms_tag_dom', 'view_sms_tag_popup', 'click_sms_tag_add'})
        if self.stage == 'audience' and self.continuous and not generic:
            operations.update(AUDIENCE_PICKER_ACTIONS | {'inspect_sms_audience_picker', 'view_sms_audience'})
        if self.stage not in {'entry', 'preview'}:
            operations.add('advance_sms_stage')
        operations.update(action for stage, action, _ in CAPABILITIES if stage == self.stage)
        if self.content_diagnostic and self.stage == 'content':
            operations.difference_update({'use_sms_template', 'advance_sms_stage'})
        return sorted(operations)

    def validate_mcp_operation(self, name, arguments):
        self.check_engineering_deadline()
        if name in ACTION_FIELDS and (self.stage, name, arguments.get('field')) not in CAPABILITIES:
            raise V2Stop('SMS_ACTION_OUTSIDE_SCOPE', owner='authorization')
        if name not in self.stage_operations():
            raise V2Stop('SMS_ACTION_OUTSIDE_SCOPE', owner='authorization')
        if self.stage == 'schedule' and (name == 'browser_pointer' and arguments.get('gesture') == 'click'
                or name == 'browser_key' and arguments.get('key') == 'Escape'):
            raise V2Stop('SMS_VISUAL_ACTION_UNAVAILABLE_IN_STAGE', owner='recognition')
        capabilities = getattr(self, 'capabilities', None)
        if capabilities is not None and name.startswith('browser_'):
            from browser.capabilities import WRITE_TOOLS

            if arguments.get('field') is not None and arguments['field'] not in STAGES.get(self.stage, {}):
                raise V2Stop('SMS_FIELD_NOT_IN_CURRENT_STAGE', owner='recognition')
            generic_write = name in WRITE_TOOLS
        else:
            generic_write = False
            if name.startswith('browser_') and arguments.get('field') is not None:
                if arguments['field'] not in self.shared_action_fields(name.removeprefix('browser_')):
                    raise V2Stop('SMS_SHARED_FIELD_ACTION_UNSUPPORTED', owner='recognition')
        if self.terminal or self.stop:
            raise self.stop or V2Stop('SMS_WRITE_OUTCOME_UNCERTAIN', owner='uncertain_write', unsafe=True)
        if (generic_write or name in ACTION_FIELDS
                or name in AUDIENCE_PICKER_ACTIONS | {'advance_sms_stage', 'select_sms_tag_dom', 'click_sms_tag_add'}):
            if not self.early_progression_approved or not self.payload_approval_ref or not self.approved_session:
                raise V2Stop('SMS_PAYLOAD_APPROVAL_REQUIRED', owner='authorization')

    async def open_campaign(self):
        await self.browser.navigate(self.route)
        self.stage = 'setup'
        self.browser.trace.agent_stage = self.stage
        if self.engineering_mark:
            self.engineering_mark('FIELD_BASELINE_BEGIN', stage='setup')
            await asyncio.sleep(1.25)
            self.engineering_mark('FIELD_BASELINE_END', stage='setup')
        return await self.observe_stage('dom', opening_setup=True)

    def registered_tools(self):
        if self.stage == 'preview' and not self.continuous:
            return []
        observation_args = create_model('ObserveSMSStage', __base__=EmptyArguments,
                                        approach=(Literal['semantic', 'dom'], ...))
        handlers = {
            'observe_sms_stage': (self.observe_stage, observation_args,
                'Read scoped accessibility or DOM evidence. Returns the current stage and permitted operations.'),
            'inspect_sms_tag': (self.inspect_tag, EmptyArguments,
                'In Setup, read the Add tags binding, popup ownership and exact existing-option checks.'),
        }
        if self.continuous:
            advance_args = create_model('AdvanceSMSStage', __base__=EmptyArguments,
                                        approach=(Literal['dom', 'semantic'], 'dom'))
            handlers.update(
                open_sms_campaign=(self.open_campaign, EmptyArguments,
                    'At entry, open the fixed approved SMS campaign route once.'),
                advance_sms_stage=(self.advance_campaign, advance_args,
                    'Advance after independent field readback. Use DOM by default or semantic accessibility binding '
                    'after a DOM binding miss. In Audience, dismiss a verified selection’s owned popup before advancing. '
                    'If it stays open, preserve the selection and report the blocker. Stops at verified Preview.'),
            )
        elif self.stage != 'setup':
            del handlers['inspect_sms_tag']
        if self.continuous and getattr(self, 'generic_only', False):
            del handlers['inspect_sms_tag']
            return [StructuredTool.from_function(coroutine=handler, name=name, description=description,
                                                args_schema=schema)
                    for name, (handler, schema, description) in handlers.items()
                    ] + self.capabilities.registered_tools(fields=tuple(FIELDS))
        for action, allowed in ACTION_FIELDS.items():
            fields = tuple(name for name in FIELDS if name in allowed and (
                self.continuous or (self.stage, action, name) in CAPABILITIES))
            if not fields:
                continue

            async def invoke(field, operation=action):
                return await self.mutate(operation, field)

            args = create_model(f'SMS_{action}', __base__=EmptyArguments,
                                field=(Literal.__getitem__(fields), ...))
            handlers[action] = (invoke, args, 'Apply the fixed approved value to this field in its current stage. '
                                'No custom value or selector is accepted.' + {
                                    'set_sms_field': ' For a bound Include Audience picker, composes open, approved-value search, selection and readback.',
                                    'use_sms_template': ' Open and search the owned gallery when needed. Hover over the exact approved name-and-ID card, open its dots menu, choose Use and verify the selected summary.',
                                }.get(action, ''))
        tools = [StructuredTool.from_function(coroutine=handler, name=name, description=description, args_schema=schema)
                 for name, (handler, schema, description) in handlers.items()]
        if self.continuous and getattr(self, 'capabilities', None) is not None:
            tools.append(StructuredTool.from_function(
                coroutine=self.select_tag_dom, name='select_sms_tag_dom', args_schema=EmptyArguments,
                description='Optional proven Setup shortcut: select the approved existing tag via its exact visible label '
                            'and separate + inside the owned searched popup, with independent chip readback.'))
            return tools + self.capabilities.registered_tools(fields=tuple(FIELDS))
        if self.continuous:
            picker_args = create_model('SMSAudiencePickerBinding', __base__=EmptyArguments,
                                       approach=(Literal['dom', 'semantic'], 'dom'))

            async def open_audience(approach='dom'):
                return await self.audience_picker_tool('open_sms_audience_picker', 'open', approach)

            async def search_audience():
                return await self.audience_picker_tool('search_sms_audience_picker', 'search')

            async def select_audience():
                return await self.audience_picker_tool('select_sms_audience_option', 'select')

            point = create_model('ClickSMSTagAdd', __base__=EmptyArguments,
                                 screenshot_id=(StrictStr, ...), x=(StrictFloat, ...), y=(StrictFloat, ...))
            tools.extend([
                StructuredTool.from_function(coroutine=self.inspect_audience_picker, name='inspect_sms_audience_picker',
                    args_schema=picker_args,
                    description='Read sanitized Audience picker ownership, exact AX target, owned search and approved option predicates.'),
                StructuredTool.from_function(coroutine=open_audience, name='open_sms_audience_picker',
                    args_schema=picker_args, description='Open the authorized include picker using DOM ownership or a unique exact accessibility binding.'),
                StructuredTool.from_function(coroutine=search_audience, name='search_sms_audience_picker',
                    args_schema=EmptyArguments, description='Enter the fixed approved audience name into the verified owned popup search.'),
                StructuredTool.from_function(coroutine=select_audience, name='select_sms_audience_option',
                    args_schema=EmptyArguments, description='Select the unique exact existing audience choice and verify inclusion independently.'),
                StructuredTool.from_function(coroutine=self.view_audience, name='view_sms_audience',
                    args_schema=EmptyArguments, response_format='content_and_artifact',
                    description='Read a privacy-filtered screenshot of the currently verified Audience scope.'),
                StructuredTool.from_function(coroutine=self.select_tag_dom, name='select_sms_tag_dom',
                    args_schema=EmptyArguments,
                    description='Select the approved tag using the exact visible DOM label and separate + inside the owned searched popup. Does not use option roles or require a browser reference. After a retry-safe owned-option miss, attempt this distinct binding once. If the exact label and plus cannot be proven it performs no selection and reports the failed predicate.'),
                StructuredTool.from_function(coroutine=self.view_tag_popup, name='view_sms_tag_popup',
                    args_schema=EmptyArguments, response_format='content_and_artifact',
                    description='Read a privacy-filtered crop of the owned, searched Add tags popup in Setup.'),
                StructuredTool.from_function(coroutine=self.click_tag_add, name='click_sms_tag_add', args_schema=point,
                    description='Click the separate + for the exact approved tag using a fresh view_sms_tag_popup screenshot ID and crop-pixel x and y. The live hit target must be verified.'),
            ])
        return tools

    async def advance_campaign(self, approach='dom'):
        from modules.sms.workflow import record_campaign_readback, verified_stage

        if self.content_diagnostic and self.stage == 'content':
            raise V2Stop('SMS_DIAGNOSTIC_STOPS_AT_CONTENT', owner='authorization')
        if self.stage == 'schedule':
            from modules.sms.schedule import require_schedule_ready

            await require_schedule_ready(self)
        proof = await record_campaign_readback(self)
        if not verified_stage(proof):
            capabilities = getattr(self, 'capabilities', None)
            if capabilities is not None:
                for field in STAGES[self.stage]:
                    if not proof['fields'].get(field) and capabilities.exhausted(field):
                        capabilities.declare_stuck(field)
            return {'ok': False, 'stage': self.stage, 'code': 'SMS_ADVANCE_REQUIRES_INDEPENDENT_READBACK',
                    'stage_visible': proof['stage_visible'],
                    'unverified_fields': sorted(field for field in STAGES[self.stage] if not proof['fields'].get(field)),
                    'supported_operations': self.stage_operations()}
        self.last_verified_stage = self.stage
        if approach in self.transition_misses:
            return {'ok': False, 'stage': self.stage, 'code': 'SMS_TRANSITION_USE_DISTINCT_BINDING',
                    'remaining_approaches': sorted({'dom', 'semantic'} - self.transition_misses),
                    'supported_operations': self.stage_operations()}
        try:
            if self.stage == 'audience':
                current, _ = await self.snapshot()
                picker = current['fields'].get('include_audience', {})
                if picker.get('popup') and picker.get('selector'):
                    trigger = await observed_node(self.browser, picker['selector'])
                    await self.dismiss_audience_popup(
                        trigger, lambda operation: self.write(operation, interaction='audience_popup_dismissal'))
                    proof = await record_campaign_readback(self)
            await self.advance(proof, before_preview=self.before_preview, approach=approach)
        except V2Stop as stop:
            if stop.unsafe or self.terminal:
                raise
            self.last_blocker = stop.code
            if hasattr(stop, 'transition_binding'):
                self.transition_misses.add(approach)
                if len(self.transition_misses) == 2:
                    raise V2Stop('SMS_STUCK_AFTER_TWO_VALID_APPROACHES', owner='recognition') from None
            return {'ok': False, 'stage': self.stage, 'code': stop.code,
                    **({'transition_binding': stop.transition_binding} if hasattr(stop, 'transition_binding') else {}),
                    'remaining_approaches': sorted({'dom', 'semantic'} - self.transition_misses),
                    'supported_operations': self.stage_operations()}
        arrived = await record_campaign_readback(self, settle=True)
        # Navigation recognition, apart from the rendered page and its values. protect() admitted this document
        # only on the owned tab, tenant and policy-permitted URL with a coherent document; the destination route is
        # the approved stage fragment of the create route, or (after the Save and Preview dispatch) the observed
        # Preview path away from the dispatch source.
        moved = arrived.get('route') or {}
        sample = self.preview_route_sample or {}
        route_reached = (bool(sample.get('route_matches')) and sample.get('document_coherent') is True
                         and sample.get('still_at_source') is False if self.stage == 'preview'
                         else moved.get('destination_fragment') == self.stage and moved.get('same_as_source') is False)
        self.browser.trace.agent_event('sms_destination_route', role='observer', stage=self.stage,
                                       route_reached=route_reached, page_ready=arrived['stage_visible'] is True,
                                       source_fragment=moved.get('source_fragment'),
                                       fragment=moved.get('destination_fragment'),
                                       preview_path=bool(sample.get('observed_preview_path')))
        if not arrived['stage_visible']:
            await self.capture_unrecognized_destination()
            if self.stage == 'preview' and route_reached:
                # Save and Preview reached the protected Preview route; the page itself was not recognized. Kept
                # apart from an unknown destination: route arrival is recorded, nothing is verified, the claim
                # stays unsettled and no retry follows.
                self.browser.trace.agent_event('sms_preview_outcome', role='observer', stage='preview',
                    preview_reached=True, route_reached=True, page_ready=False, campaign_identity_verified=False,
                    preview_fields_verified=False, persistence='UNCERTAIN_UNTIL_RECONCILED',
                    human_acceptance='NOT_REQUESTED', unmatched_displayed=[], not_displayed=[],
                    pair_diagnostics=arrived.get('shape', {}).get('pair_diagnostics'))
                raise V2Stop('SMS_PREVIEW_PAGE_UNVERIFIED', owner='observer', unsafe=True)
            raise V2Stop('SMS_DESTINATION_STAGE_UNVERIFIED', owner='observer', unsafe=True)
        if self.stage == 'preview':
            if not verified_stage(arrived):
                # Shared distinction: Preview reached (identified by the Observer) is not Preview fields verified,
                # and neither proves what persisted. The claim stays unsettled for reconciliation.
                preview = arrived.get('preview', {})
                name = preview.get('campaign_name') if isinstance(preview.get('campaign_name'), dict) else {}
                self.browser.trace.agent_event('sms_preview_outcome', role='observer', stage='preview',
                    preview_reached=True, route_reached=route_reached, page_ready=True,
                    campaign_identity_verified=name.get('matched') is True, human_acceptance='NOT_REQUESTED',
                    preview_fields_verified=False, persistence='UNCERTAIN_UNTIL_RECONCILED',
                    unmatched_displayed=sorted(key for key, state in preview.items()
                                               if isinstance(state, dict) and state.get('displayed') and not state.get('matched')),
                    mismatched_displayed=sorted(key for key, state in preview.items()
                                                if isinstance(state, dict) and state.get('mismatched')),
                    not_displayed=sorted(key for key, state in preview.items()
                                         if isinstance(state, dict) and not state.get('displayed')),
                    pair_diagnostics=arrived.get('shape', {}).get('pair_diagnostics'))
                await self.capture_unrecognized_destination()
                raise V2Stop('SMS_PREVIEW_READBACK_UNVERIFIED', owner='observer', unsafe=True)
            preview = arrived.get('preview', {})
            rows = {key: state for key, state in preview.items() if isinstance(state, dict)}
            self.browser.trace.agent_event('sms_preview_outcome', role='observer', stage='preview',
                preview_reached=True, route_reached=route_reached, page_ready=True, campaign_identity_verified=True,
                preview_fields_verified=True, persistence='DRAFT_SAVED_UNRECONCILED',
                human_acceptance='PENDING_HUMAN_REVIEW',
                confirmed_at_preview=sorted(key for key, state in rows.items() if state.get('matched')),
                stage_readback_only=sorted(key for key, state in rows.items() if not state.get('matched')),
                unmatched_displayed=[], mismatched_displayed=[],
                not_displayed=sorted(key for key, state in rows.items() if not state.get('displayed')),
                pair_diagnostics=arrived.get('shape', {}).get('pair_diagnostics'))
            self.last_verified_stage = self.stage
        else:
            self.transition_source_document = None
        self.terminal = False
        return {'ok': True, 'stage': self.stage, 'stage_visible': True, 'fields': arrived['fields'],
                'preview_verified': self.stage == 'preview', 'supported_operations': self.stage_operations()}

    async def bind_transition(self, facts, document, approach):
        if approach == 'dom':
            return facts['next']
        candidates = facts['semanticCandidates']
        binding = {'source': 'SCOPED_ACCESSIBILITY', 'eligible_dom_count': len(candidates)}
        missing = {'selector': None, 'enabled': False, 'binding': binding}
        if not 0 < len(candidates) <= 32:
            return missing
        anchor = facts['observation_anchor']
        root = await observed_node(self.browser, anchor)
        expected = ('Preview', 'Save and Preview', 'Save & Preview') if self.stage == 'schedule' else ('Next Step',)
        trees = [await self.browser.guard.send('Accessibility.queryAXTree',
            {'backendNodeId': root[-1], 'accessibleName': name, 'role': 'button'}, root[1]) for name in expected]
        if await self.protect() != document or await observed_node(self.browser, anchor) != root:
            raise V2Stop('SMS_OBSERVATION_ANCHOR_CHANGED', owner='browser', unsafe=True)
        ids = {node['backendDOMNodeId'] for tree in trees for node in tree.get('nodes', []) if not node.get('ignored')
               and type(node.get('backendDOMNodeId')) is int and node.get('role', {}).get('value') == 'button'
               and str(node.get('name', {}).get('value', '')).strip().casefold() in {name.casefold() for name in expected}}
        binding['exact_accessible_buttons'] = len(ids)
        if len(ids) != 1:
            return missing
        for candidate in candidates:
            identity = await observed_node(self.browser, candidate['selector'])
            if identity[-1] in ids:
                return {**candidate, 'binding': binding}
        return missing

    async def advance(self, verified, *, before_preview, approach='dom'):
        facts, document = await self.snapshot(semantic_transition=approach == 'semantic')
        expected = set(STAGES[self.stage])
        if (self.terminal or verified['stage'] != self.stage or not verified['stage_visible'] or
                {key for key, ok in verified['fields'].items() if ok} != expected or not facts['stage_visible'] or
                {key for key, observed in facts['fields'].items() if observed.get('matched')} != expected):
            raise V2Stop('SMS_ADVANCE_REQUIRES_INDEPENDENT_READBACK', owner='observer')
        if self.stage == 'audience':
            picker = facts['fields']['include_audience']
            if picker.get('popup') or picker.get('expanded'):
                raise V2Stop('SMS_AUDIENCE_CLOSE_VERIFIED_PICKER_FIRST', owner='recognition')
        transition = await self.bind_transition(facts, document, approach)
        self.browser.trace.agent_event('sms_transition_binding', role='doer', stage=self.stage,
                                       approach=approach, transition_binding=transition['binding'])
        if not transition['selector'] or not transition['enabled']:
            stop = V2Stop('SMS_TRANSITION_CONTROL_NOT_BOUND', owner='recognition')
            stop.transition_binding = transition['binding']
            raise stop
        loc, identity = await self.locator(transition, document)
        if self.stage != 'setup':
            await self.browser.guard.send('DOM.scrollIntoViewIfNeeded', {'backendNodeId': identity[-1]}, identity[1])
            clear = await self.browser.page.evaluate(r'''(s=>{
                const nodes=document.querySelectorAll(s), el=nodes.length===1?nodes[0]:null;
                if(!el)return false;
                const r=el.getBoundingClientRect();
                const l=Math.max(0,r.left),t=Math.max(0,r.top),right=Math.min(innerWidth,r.right),bottom=Math.min(innerHeight,r.bottom);
                if(right<=l||bottom<=t)return false;
                const top=document.elementFromPoint((l+right)/2,(t+bottom)/2);
                return !!top&&el.contains(top);
            })(''' + json.dumps(transition['selector']) + ')')
            self.browser.trace.agent_event('sms_transition_pre_dispatch', role='doer', stage=self.stage,
                                           approach=approach, unobstructed=clear is True)
            if clear is not True:
                raise V2Stop('SMS_TRANSITION_OBSTRUCTED_BEFORE_DISPATCH', owner='recognition')
        destination = tuple(STAGES)[tuple(STAGES).index(self.stage) + 1]
        if destination != 'preview':
            self.browser.trace.agent_event('sms_next_step_persistence_scope', role='controller', stage=self.stage,
                control='NEXT_STEP', destination=destination, server_persistence='POSSIBLE_UNDETERMINED',
                native_form_submission=transition['native_form_submission'], form_method=transition['form_method'],
                operator_approved=self.early_progression_approved, approval_ref=self.payload_approval_ref)
            if not self.early_progression_approved:
                raise V2Stop('SMS_POSSIBLY_PERSISTING_PROGRESSION_NOT_APPROVED', owner='authorization')
        if destination == 'preview':
            if self.preview_dispatched:
                raise V2Stop('SMS_PREVIEW_ALREADY_DISPATCHED', owner='authorization', unsafe=True)
            before_preview()
        fresh, current = await self.snapshot(semantic_transition=approach == 'semantic')
        if (current != document or not fresh['stage_visible']
                or {key for key, observed in fresh['fields'].items() if observed.get('matched')} != expected
                or await self.bind_transition(fresh, current, approach) != transition
                or await observed_node(self.browser, transition['selector']) != identity):
            raise V2Stop('SMS_TRANSITION_CONTROL_CHANGED', owner='browser', unsafe=True)
        if self.continuous:
            self.before_transition(destination)
        if destination == 'preview':
            self.preview_dispatched = True
        await self.write(lambda: loc.click(timeout=3000), dispatch_kind=(
            'PREVIEW_PERSISTENCE_UNVERIFIED' if destination == 'preview' else 'PERSISTENCE_CAPABLE_NEXT_STEP'))
        self.transition_source_document = document
        self.stage = destination
        self.transition_misses.clear()
        self.last_blocker = None
        if self.continuous:
            self.browser.trace.agent_stage = destination


class SMSObserver:
    def __init__(self, executor, *, tag_investigation=False):
        self.executor = executor
        self.browser = executor.browser
        self.stage = executor.stage
        self.tag_investigation = tag_investigation
        self.tag_region = None

    async def protect(self):
        return await self.executor.protect(settling_setup=True)

    def registered_tools(self):
        tools = [StructuredTool.from_function(coroutine=self.executor.readback, name='read_sms_stage',
                description='Independently read the visible stage and compare actual UI state to the fixed payload.',
                args_schema=EmptyArguments)]
        if self.tag_investigation and self.stage == 'setup':
            tools.append(StructuredTool.from_function(coroutine=self.inspect_tag, name='inspect_sms_tag',
                description='Read bounded, sanitized DOM and accessibility shape for the current Add tags region.',
                args_schema=EmptyArguments))
        return tools

    async def inspect_tag(self):
        from modules.sms.tags import inspect_tag_region

        facts, self.tag_region = await inspect_tag_region(self.executor)
        return facts
