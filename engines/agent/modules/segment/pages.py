"""Netcore's list and upload pages: selectors from captured evidence, and one read-only probe per read.

The evidence is the same as the verified script's (segment/ui.py), plus exploratory session 20261210-111613 for
the actions menu, the drawer of an existing list and Contact logs. The probe compares inside the page and
returns booleans, counts, IDs and generated element paths: never a contact value, a default value, an email
address or the text of another list.
"""
import json
import re
from urllib.parse import parse_qs, urlsplit

SELECTORS = {
    # Lists page
    'lists': 'nxt-lists-listing',
    'lists_title': 'nxt-lists-listing .nxt-listing-title',
    'search_open': 'nxt-lists-listing [data-sit="contact-lists-search-open"]',
    'search_input': 'nxt-lists-listing input[data-sit="contact-lists-search"]',
    'rows': 'nxt-lists-listing nxt-data-table tbody tr',
    'row_name': '.nxt-list-split-title > span#name',
    'row_menu': 'button[id^="more_vert_"]',
    'empty': 'nxt-lists-listing nxt-data-table .nxt-no-data',
    'menu_items': '.cdk-overlay-container button[role="menuitem"].mat-mdc-menu-item',
    # Create form
    'create': 'nxt-create-list',
    'create_name': 'nxt-create-list input[data-sit="lname"]',
    'create_description': 'nxt-create-list input[data-sit="description"]',
    'create_submit': 'nxt-create-list button#save_filter',
    # Add contacts drawer
    'drawer': 'nxt-add-contacts',
    'identified': 'nxt-add-contacts mat-radio-button[data-sit="add-contacts-radio-identified"]',
    'bulk': 'nxt-add-contacts mat-radio-button[data-sit="add-contacts-radio-upload-bulk"]',
    'drawer_next': 'nxt-add-contacts button[data-sit="add-contacts-proceed"]',
    # Upload page
    'upload': 'nxt-upload-file',
    'file_input': 'nxt-upload-file nxt-file-upload input[type="file"]',
    'file_ready': 'nxt-upload-file span.nxt-semi-bold.word-break',
    'list_chips': 'nxt-upload-file mat-select#nxt-select_lists_dropdown mat-chip-option button[role="option"]',
    'next_step': 'button[data-sit="contact-next-step"]',
    'mapping_tab': 'a[data-sit="contact-header-tab-map-attributes"].active',
    'mapping': 'nxt-map-attributes',
    'mapping_rows': 'nxt-map-attributes table tbody tr',
    'mapping_attribute': 'ngn-attribute-dropdown[formcontrolname="mapped_attribute"] input',
    'mapping_default': 'input[formcontrolname="default_value"]',
    'status_tab': 'a[data-sit="contact-header-tab-status"].active',
    'status': 'nxt-status',
    'status_ids': 'nxt-status .nxt-card p.nxt-small',
    'done': 'button[data-sit="contact-done"]',
    # Contact logs
    'logs': 'nxt-view-logs',
    'logs_search_open': 'nxt-view-logs [data-sit="contact-view-logs-search-open"]',
    'logs_search_input': 'nxt-view-logs input[data-sit="contact-view-logs-search"]',
    'logs_rows': 'nxt-view-logs nxt-data-table table.nxt-table tbody tr',
    'logs_file': 'td.nxt-vl-file-name a span',
    'logs_lists': 'td.nxt-vl-selected-lists a',
    'logs_status': 'div.nxt-square-pill',
}
MENU_ITEM = 'Add contacts'

# The server requests behind each action (path suffix, always POST).
WRITE_API = {'create': '/alldata/lists/create_list', 'upload': '/contacts/upload_contacts',
             'options': '/contacts/save_contacts_attributes', 'submit': '/contacts/save_attribute_map'}
READ_API = {'list_table': '/alldata/lists/get_list', 'log_table': '/alldata/logs/fetch_jobs'}

PROBE = r'''(cfg => {
 const S = cfg.selectors;
 const norm = v => String(v ?? '').replace(/\s+/g, ' ').trim();
 const low = v => norm(v).toLowerCase();
 const visible = n => { if (!n || !n.getClientRects().length) return false; const s = getComputedStyle(n);
   const r = n.getBoundingClientRect(); return s.visibility === 'visible' && r.width > 0 && r.height > 0; };
 const path = n => { const parts = []; for (let el = n; el && el !== document.body; el = el.parentElement) {
     if (!el.parentElement) return null;
     const sib = [...el.parentElement.children].filter(x => x.localName === el.localName);
     parts.unshift(CSS.escape(el.localName) + ':nth-of-type(' + (sib.indexOf(el) + 1) + ')'); }
   return 'body > ' + parts.join(' > '); };
 const all = (key, root) => [...(root || document).querySelectorAll(S[key])];
 const shown = (key, root) => all(key, root).filter(visible);
 const one = key => { const found = shown(key); return found.length === 1 ? found[0] : null; };
 const off = n => !!(n.disabled || n.getAttribute('aria-disabled') === 'true');
 const controls = {}, count = {};
 const control = (name, n) => { if (n) controls[name] = path(n); return n; };
 const wanted = low(cfg.list_name);
 const nameMatch = text => { const t = low(text); if (t === wanted) return 'exact';
   const stem = t.replace(/\s*(\.\.\.|…)$/, ''); return stem !== t && wanted.startsWith(stem) ? 'short' : 'no'; };
 const out = {url: location.href, ready: document.readyState === 'complete', controls};

 const listing = one('lists');
 if (listing) {
   const title = norm(one('lists_title')?.innerText), m = /^lists\s*\(([\d,]+)\)$/i.exec(title);
   const rows = all('rows').filter(visible).filter(r => r.querySelector(S.row_name) || r.querySelector(S.row_menu));
   const lists = {total: m ? Number(m[1].replace(/,/g, '')) : null, rows: rows.length, empty: shown('empty').length > 0,
     exact: 0, short: 0, found: [], search: null};
   for (const r of rows) {
     const match = nameMatch(r.querySelector(S.row_name)?.innerText);
     if (match !== 'no') lists[match]++;
     const menu = r.querySelector(S.row_menu), id = /^more_vert_(\d{1,20})$/.exec(menu?.id || '')?.[1] || null;
     const own = cfg.list_id ? id === cfg.list_id : match !== 'no';
     if (own) { const cell = norm(r.querySelectorAll('td')[3]?.innerText);
       lists.found.push({id, name: match, users: /^[\d,]+$/.test(cell) ? Number(cell.replace(/,/g, '')) : null});
       if (cfg.list_id && menu) control('row_menu', menu); } }
   const input = one('search_input');
   if (input) { control('search_input', input); const v = low(input.value);
     lists.search = v === '' ? 'empty' : v === wanted ? 'name' : cfg.list_id && v === cfg.list_id ? 'id' : 'other'; }
   else control('search_open', one('search_open'));
   const create = [...listing.querySelectorAll('button')].filter(b => visible(b) && low(b.innerText) === 'create new');
   if (create.length === 1) control('create_new', create[0]);
   out.lists = lists;
 }
 const items = shown('menu_items'), add = items.filter(n => norm(n.innerText) === cfg.menu_item);
 if (add.length === 1) control('menu_add_contacts', add[0]);
 out.menu_open = items.length > 0;

 if (one('create')) {
   const name = control('create_name', one('create_name')), about = control('create_description', one('create_description'));
   const save = one('create_submit');
   out.create = {name: !!name && norm(name.value) === cfg.list_name, description: !!about && norm(about.value) === (cfg.description || ''),
     submit: !!save && !off(save)};
   if (out.create.submit) control('create_submit', save);
 }
 if (one('drawer')) {
   const choice = key => { const n = one(key), radio = n && n.querySelector('input[type=radio]'); if (!radio) return null;
     control(key, n.querySelector('label') || n); return radio.checked; };
   const next = one('drawer_next');
   out.drawer = {identified: choice('identified'), bulk: choice('bulk'), next: !!next && !off(next)};
   if (out.drawer.next) control('drawer_next', next);
 }
 const step = one('next_step');
 const stepReady = !!step && !off(step) && low(step.innerText) === 'next step';
 if (stepReady) control('next_step', step);
 const upload = one('upload');
 if (upload) {
   const inputs = all('file_input'), ready = shown('file_ready'), chips = shown('list_chips');
   const heading = [...upload.querySelectorAll('h3')].find(h => low(h.innerText) === 'fix typos');
   const toggle = heading && [...upload.querySelectorAll('button[role=switch]')]
     .find(b => heading.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
   if (inputs.length === 1) control('file_input', inputs[0]);
   if (toggle && visible(toggle)) control('fix_typos', toggle);
   out.upload = {inputs: inputs.length, file: ready.length === 1 && !!cfg.file_name && norm(ready[0].innerText) === cfg.file_name,
     any_file: ready.length > 0, next: stepReady, fix_typos: toggle ? toggle.getAttribute('aria-checked') : null,
     chips: chips.length, list: chips.length === 1 && norm(chips[0].innerText) === cfg.list_name};
 }
 if (one('mapping') && one('mapping_tab')) {
   const rows = shown('mapping_rows'), problems = [], columns = [];
   let complete = true;
   for (const r of rows) {
     const column = norm(r.querySelector('td:first-child')?.innerText);
     columns.push(column);
     const field = r.querySelectorAll(S.mapping_attribute);
     if (field.length !== 1) { complete = false; continue; }
     const shownName = norm(field[0].value), want = cfg.mapping[column];
     if (want === undefined) { complete = false; continue; }
     if (shownName.toLowerCase() !== want.toLowerCase()) problems.push([column, shownName ? 'different' : 'unmapped']);
     const extra = r.querySelector(S.mapping_default);
     if ((extra ? norm(extra.value) : '') !== norm(cfg.defaults[column] || '')) problems.push([column, 'default']);
   }
   out.mapping = {rows: rows.length, complete: complete && JSON.stringify(columns) === JSON.stringify(cfg.columns),
     problems, next: stepReady};
 }
 if (one('status') && one('status_tab')) {
   const text = shown('status_ids').map(n => norm(n.innerText)).join(' ');
   const ids = [...text.matchAll(/upload request id\b[\s:#(\-]*([A-Za-z0-9_-]{1,80})/gi)].map(m => m[1]).filter(v => /\d/.test(v));
   const unique = [...new Set(ids)];
   const done = one('done');
   out.status = {accepted: shown('status').some(n => [...n.querySelectorAll('h3')].some(h => visible(h) && low(h.innerText).includes('upload request successful'))),
     request_id: unique.length === 1 ? unique[0] : null};
   if (done && !off(done)) control('done', done);
 }
 if (one('logs')) {
   const rows = shown('logs_rows'), found = [];
   for (const r of rows) {
     const cells = r.querySelectorAll('td'), id = norm(cells[0]?.querySelector('span.mb-0')?.innerText);
     const file = norm(r.querySelector(S.logs_file)?.innerText) === cfg.file_name && !!cfg.file_name;
     if (!file && !(cfg.request_id && id === cfg.request_id)) continue;
     const status = norm(r.querySelector(S.logs_status)?.innerText), lists = norm(r.querySelector(S.logs_lists)?.innerText);
     found.push({request_id: /^[A-Za-z0-9_-]{1,80}$/.test(id) ? id : null, file, request: !!cfg.request_id && id === cfg.request_id,
       status: /^[A-Za-z ]{1,30}$/.test(status) ? status : null, lists: /^\d{1,6}$/.test(lists) ? Number(lists) : null});
   }
   const input = control('logs_search_input', one('logs_search_input'));
   if (!input) control('logs_search_open', one('logs_search_open'));
   out.logs = {rows: rows.length, found, search: input ? (low(input.value) === low(cfg.log_query || '') ? 'set' : 'other') : null};
 }
 return out;
})'''

# The centre of a control, only if a click there would reach that control and nothing over it.
CLICK_POINT = r'''(selector => {
 const n = document.querySelector(selector); if (!n) return null;
 n.scrollIntoView({block: 'center', inline: 'nearest'});
 const r = n.getBoundingClientRect(); if (!r.width || !r.height) return null;
 const x = r.left + r.width / 2, y = r.top + r.height / 2, hit = document.elementFromPoint(x, y);
 return hit && n.contains(hit) ? [x, y] : null;
})'''


def probe(config):
    return PROBE + '(' + json.dumps({'selectors': SELECTORS, 'menu_item': MENU_ITEM, **config}) + ')'


def click_point(selector):
    return CLICK_POINT + '(' + json.dumps(selector) + ')'


def upload_page_list_id(url):
    """The list the upload page is for, from its address; None unless there is exactly one."""
    values = parse_qs(urlsplit(url).query).get('list_id', [])
    return values[0] if len(values) == 1 and re.fullmatch(r'\d{1,20}', values[0]) else None


def lists_settled(lists):
    """The title count and the table agree (the page has finished loading)."""
    return bool(lists) and lists['total'] is not None and lists['empty'] == (lists['total'] == 0) and (
        (lists['rows'] > 0) == (lists['total'] > 0)) and lists['rows'] <= lists['total']


def name_verdict(lists):
    """absent | exists | possible | inconclusive, for a settled result of searching the list name.

    The rule of the verified script (segment/lists.py): only "absent" allows a create."""
    if lists['exact']:
        return 'exists'
    if lists['short']:
        return 'possible'
    return 'absent' if lists['rows'] == lists['total'] else 'inconclusive'


def own_row(lists, list_id):
    """The job's list: exactly one row with this ID, whose (possibly shortened) name also matches."""
    rows = [row for row in lists['found'] if row['id'] == list_id]
    return rows[0] if len(rows) == 1 and rows[0]['name'] in ('exact', 'short') else None
