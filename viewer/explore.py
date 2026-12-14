"""Manual exploratory browser with sanitized evidence capture (Phase 2C).

For developing new deterministic modules (first: segment creation by CSV upload) from the actual
manual workflow. A person drives the browser through the viewer; this program records:

  navigation.jsonl  every main-frame navigation (URL without query values)
  network.jsonl     XHR/fetch/document responses: method, URL without query values, status,
                    content types and sizes; never headers, cookies or bodies
  NNN-<label>/      on request (type a label + Enter in the terminal):
      dom.json        interactive elements per frame with suggested selectors (no field values)
      screenshot.png  the viewport, with form fields, table cells, iframes and any text that
                      looks like an email address or phone number masked

Sanitizing rules (also in docs/BROWSER_VIEWER.md): field values are never read (only whether a
field has one); table-cell text is never recorded, except interface wording in OUTLINE_WORDING
(other plain text only as a position and a shape such as "digits(8)"); UI text is kept only for buttons, links,
labels, headings, options, tabs and similar controls, truncated, with email addresses, 6+ digit
numbers and long tokens replaced. Dialog messages and downloads are not recorded (downloads are
refused unless --allow-downloads). Treat the output as private evidence all the same.

With --login the script engine's own login signs in first (authenticated.py). Recording starts only
after the tenant is verified, and the credential values are removed from everything recorded.

Browser: Playwright's Chromium launched as the script engine launches it (headed, fresh temporary
profile, removed on exit).
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import queue
import re
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))   # python -I leaves it out
import authenticated  # noqa: E402

DEFAULT_OUT = "/run/netcore-explore/captures"
MAX_ELEMENTS = 1500
LOGGED_RESOURCES = ("document", "xhr", "fetch")

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
TOKEN = re.compile(r"(?<![A-Za-z0-9+_=-])(?=[A-Za-z0-9+_=-]*\d)(?=[A-Za-z0-9+_=-]*[A-Za-z])[A-Za-z0-9+_=-]{24,}")
DIGITS = re.compile(r"\d(?:[\s-]?\d){5,}")
SAFE_NAME = re.compile(r"[A-Za-z_][\w:.-]{0,79}")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def clean(text, limit: int = 80):
    """UI text with personal-looking values replaced; None when empty."""
    if text is None:
        return None
    value = " ".join(str(text).split())
    if not value:
        return None
    value = DIGITS.sub("<digits>", TOKEN.sub("<token>", EMAIL.sub("<email>", value)))
    return value if len(value) <= limit else value[:limit] + "…"


def safe_name(value):
    if not value:
        return None
    return value if SAFE_NAME.fullmatch(value) and not re.search(r"\d{6,}", value) else "<redacted>"


def clean_path(path: str) -> str:
    return clean(unquote(path), 200) or ""


def query_keys(query: str) -> list:
    return sorted({safe_name(key) or "" for key in parse_qs(query, keep_blank_values=True)})


def sanitize_url(url) -> dict:
    """Scheme, host, path and fragment route; query and fragment-query values are dropped."""
    if not url:
        return {"url": None}
    if url == "about:blank":
        return {"url": url}
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return {"url": f"{parts.scheme}:" if parts.scheme else None}
    host = parts.hostname or ""
    if parts.port:
        host += f":{parts.port}"
    fragment, _, fragment_query = parts.fragment.partition("?")
    result = {"url": f"{parts.scheme}://{host}{clean_path(parts.path)}"
                     + (f"#{clean_path(fragment)}" if fragment else "")}
    if parts.query:
        result["query_keys"] = query_keys(parts.query)
    if fragment_query:
        result["fragment_query_keys"] = query_keys(fragment_query)
    return result


# Runs in each frame. Reads structure, attributes and control labels; never field values.
DOM_JS = r"""
({max}) => {
  const EMAIL = /[\w.+-]+@[\w-]+(?:\.[\w-]+)+/g;
  const TOKEN = /(?<![A-Za-z0-9+_=-])(?=[A-Za-z0-9+_=-]*\d)(?=[A-Za-z0-9+_=-]*[A-Za-z])[A-Za-z0-9+_=-]{24,}/g;
  const DIGITS = /\d(?:[\s-]?\d){5,}/g;
  const norm = s => String(s ?? '').replace(/\s+/g, ' ').trim();
  const clean = (s, limit = 80) => {
    const t = norm(s);
    if (!t) return null;
    const r = t.replace(EMAIL, '<email>').replace(TOKEN, '<token>').replace(DIGITS, '<digits>');
    return r.length > limit ? r.slice(0, limit) + '…' : r;
  };
  const changed = s => { const t = norm(s); return !!t && clean(t, 1e9) !== t; };
  const SAFE = /^[A-Za-z_][\w:.-]{0,79}$/;
  const safe = v => !v ? null : (SAFE.test(v) && !/\d{6,}/.test(v) ? v : '<redacted>');
  const cleanPath = p => clean(decodeURIComponentSafe(p), 200) || '';
  function decodeURIComponentSafe(p) { try { return decodeURIComponent(p); } catch (e) { return p; } }
  const sanitizeHref = href => {
    if (!href) return null;
    try {
      const u = new URL(href, location.href);
      if (!/^https?:$/.test(u.protocol)) return u.protocol;
      const frag = u.hash ? u.hash.slice(1).split('?')[0] : '';
      return u.origin + cleanPath(u.pathname) + (frag ? '#' + cleanPath(frag) : '');
    } catch (e) { return null; }
  };
  const CONTROL_TAGS = new Set(['a', 'button', 'label', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'th', 'legend',
                                'summary', 'caption', 'dt']);
  const CONTROL_ROLES = new Set(['button', 'link', 'tab', 'menuitem', 'menuitemcheckbox', 'menuitemradio',
    'option', 'heading', 'checkbox', 'radio', 'switch', 'columnheader', 'treeitem', 'dialog', 'alert',
    'tooltip', 'combobox', 'listbox', 'menu', 'tablist', 'navigation', 'progressbar', 'status']);
  const FIELDS = new Set(['input', 'select', 'textarea']);
  const STRUCTURE = new Set(['form', 'table', 'iframe', 'frame', 'dialog', 'nav']);
  const implicitRole = (el, tag) => {
    const type = (el.getAttribute('type') || 'text').toLowerCase();
    if (tag === 'button') return 'button';
    if (tag === 'a' && el.hasAttribute('href')) return 'link';
    if (/^h[1-6]$/.test(tag)) return 'heading';
    if (tag === 'select') return el.multiple ? 'listbox' : 'combobox';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'dialog') return 'dialog';
    if (tag === 'th') return 'columnheader';
    if (tag === 'input') return ({checkbox: 'checkbox', radio: 'radio', button: 'button', submit: 'button',
      reset: 'button', search: 'searchbox', range: 'slider', number: 'spinbutton', file: null,
      hidden: null, password: null})[type] ?? (type === 'file' || type === 'hidden' || type === 'password'
      ? null : 'textbox');
    return null;
  };
  const visible = el => {
    if (el.checkVisibility) return el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true});
    const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0;
  };
  const quote = v => JSON.stringify(v);
  const cssPart = el => {
    const tag = el.localName;
    if (el.id && safe(el.id) === el.id) return `${tag}#${CSS.escape(el.id)}`;
    for (const a of ['formcontrolname', 'name', 'data-sa-bind', 'data-testid', 'data-test', 'data-qa',
                     'aria-label', 'placeholder', 'type']) {
      const v = el.getAttribute(a);
      if (v && !changed(v) && v.length <= 60) return `${tag}[${a}=${quote(v)}]`;
    }
    const classes = (el.getAttribute('class') || '').split(/\s+/)
      .filter(c => c && !c.startsWith('ng-') && safe(c) === c).slice(0, 2);
    return tag + classes.map(c => '.' + CSS.escape(c)).join('');
  };
  const cssPath = (el, root) => {
    const parts = []; let cur = el, sel = '', count = -1;
    for (let depth = 0; cur && depth < 4; depth++) {
      parts.unshift(cssPart(cur)); sel = parts.join(' > ');
      try { count = root.querySelectorAll(sel).length; } catch (e) { count = -1; }
      if (count === 1) break;
      cur = cur.parentElement;
    }
    return {css: sel, matches: count};
  };
  const labelText = el => {
    const ids = (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean);
    const byId = ids.map(id => el.getRootNode().getElementById?.(id)?.innerText || '').join(' ');
    const labels = el.labels ? [...el.labels].map(l => l.innerText).join(' ') : '';
    return norm(byId) || norm(labels) || null;
  };
  const records = []; let total = 0, truncated = false;
  const walk = (root, host) => {
    for (const el of root.querySelectorAll('*')) {
      total++;
      if (el.shadowRoot) walk(el.shadowRoot, cssPath(el, root).css);
      const tag = el.localName;
      if (tag === 'option' || tag === 'script' || tag === 'style') continue;
      const role = el.getAttribute('role');
      const style = getComputedStyle(el);
      const parentPointer = el.parentElement && getComputedStyle(el.parentElement).cursor === 'pointer';
      const pointer = style.cursor === 'pointer' && !parentPointer;
      const isField = FIELDS.has(tag);
      const interesting = CONTROL_TAGS.has(tag) || isField || STRUCTURE.has(tag) || role ||
        el.hasAttribute('tabindex') || el.hasAttribute('contenteditable') || tag.includes('-') ||
        el.hasAttribute('formcontrolname') || [...el.attributes].some(a => a.name.startsWith('data-sa')) || pointer;
      if (!interesting) continue;
      const isVisible = visible(el);
      const fileInput = tag === 'input' && (el.getAttribute('type') || '').toLowerCase() === 'file';
      if (!isVisible && !fileInput && !isField && tag !== 'dialog') continue;
      if (records.length >= max) { truncated = true; continue; }
      const r = el.getBoundingClientRect();
      const rec = {tag, visible: isVisible, rect: [r.x, r.y, r.width, r.height].map(Math.round)};
      const implicit = implicitRole(el, tag);
      if (role || implicit) rec.role = role || implicit;
      if (host) rec.shadow_host = host;
      for (const a of ['id', 'name', 'type', 'formcontrolname']) {
        const v = el.getAttribute(a); if (v) rec[a] = safe(v);
      }
      const classes = (el.getAttribute('class') || '').split(/\s+/).filter(Boolean).slice(0, 8).map(safe);
      if (classes.length) rec.classes = classes;
      const data = {}, aria = {};
      for (const a of el.attributes) {
        if (a.name.startsWith('data-') && a.name !== 'data-netcore-explore-mask') data[a.name] = safe(a.value) ?? '';
        if (['aria-expanded', 'aria-selected', 'aria-checked', 'aria-disabled', 'aria-haspopup',
             'aria-controls', 'aria-modal', 'aria-hidden'].includes(a.name)) aria[a.name] = safe(a.value);
      }
      if (Object.keys(data).length) rec.data = data;
      if (Object.keys(aria).length) rec.aria = aria;
      if (el.disabled || el.getAttribute('aria-disabled') === 'true') rec.disabled = true;
      if (tag === 'a') rec.href = sanitizeHref(el.getAttribute('href'));
      if (tag === 'iframe' || tag === 'frame') rec.src = sanitizeHref(el.getAttribute('src'));
      const raw = norm(el.innerText);
      const inCell = !!el.closest('td');
      const control = CONTROL_TAGS.has(tag) || CONTROL_ROLES.has(role) || pointer;
      const textAllowed = control && !el.querySelector('td') && !['tr', 'tbody', 'table'].includes(tag)
        && raw.length <= (inCell ? 40 : 120);
      if (textAllowed && raw) { rec.text = clean(raw); if (changed(raw)) rec.text_redacted = true; }
      else if (raw) rec.text_length = raw.length;
      const aria_label = el.getAttribute('aria-label');
      const name = norm(aria_label) || labelText(el) || (textAllowed ? raw : '') || norm(el.getAttribute('title'));
      if (name) { rec.name = clean(name); if (changed(name)) rec.name_redacted = true; }
      if (isField) {
        const field = {};
        if (tag === 'input' && fileInput) {
          field.accept = clean(el.getAttribute('accept'));
          field.multiple = el.multiple; field.files = el.files ? el.files.length : 0;
        } else if (tag === 'input' && ['checkbox', 'radio'].includes((el.type || '').toLowerCase())) {
          field.checked = el.checked;
        } else if (tag === 'select') {
          field.option_count = el.options.length; field.selected_index = el.selectedIndex;
          field.options = [...el.options].slice(0, 25).map(o => clean(o.text));
        } else {
          field.has_value = !!el.value;
        }
        const placeholder = el.getAttribute('placeholder');
        if (placeholder) field.placeholder = clean(placeholder);
        for (const a of ['required', 'readonly', 'multiple']) if (el.hasAttribute(a)) field[a] = true;
        rec.field = field;
      }
      if (tag === 'table') rec.table = {rows: el.rows.length, columns: el.rows[0]?.cells.length ?? 0};
      const path = cssPath(el, root);
      const suggestions = [];
      const role2 = rec.role;
      if (role2 && rec.name && !rec.name_redacted && rec.name.length <= 60)
        suggestions.push(`get_by_role(${quote(role2)}, name=${quote(rec.name)}, exact=True)`);
      const label = labelText(el);
      if (isField && label && !changed(label)) suggestions.push(`get_by_label(${quote(clean(label))}, exact=True)`);
      if (isField && rec.field.placeholder && !changed(el.getAttribute('placeholder')))
        suggestions.push(`get_by_placeholder(${quote(rec.field.placeholder)}, exact=True)`);
      if (!isField && rec.text && !rec.text_redacted && rec.text.length <= 60)
        suggestions.push(`get_by_text(${quote(rec.text)}, exact=True)`);
      suggestions.push(`locator(${quote(path.css)})`);
      rec.selectors = {css: path.css, css_matches: path.matches, playwright: suggestions};
      records.push(rec);
    }
  };
  walk(document, null);
  return {
    title: clean(document.title),
    ready_state: document.readyState,
    viewport: [window.innerWidth, window.innerHeight],
    total_elements: total,
    truncated,
    open_dialogs: document.querySelectorAll('dialog[open], [role=dialog], [aria-modal=true]').length,
    elements: records,
  };
}
"""

# Interface wording that may be recorded from plain (non-control) text. Anything else is recorded
# only as a shape, so table cells and confirmations can be located without keeping their content.
OUTLINE_WORDING = ("custid", "email", "mobile", "firstname", "list id", "upload request id", "request id",
                   "list name", "default value", "default values", "attribute", "attributes", "column",
                   "csv column", "mapping", "map attributes", "attribute mapping", "upload contacts", "add contacts",
                   "single contact", "upload file", "file name", "browse", "preview", "select list", "sample",
                   "do not map", "skip", "primary key", "upload request", "request submitted", "identified", "anonymous", "bulk upload", "fix typos", "done",
                   "status", "processed", "processing", "completed", "failed", "pending", "queued", "in progress",
                   "success", "successful", "uploaded", "invalid", "duplicate", "total", "requested on",
                   "upload started on", "selected lists", "failure report", "contact logs", "users", "user count")
MAX_OUTLINE = 400

# Plain text elements (cells, spans, paragraphs) that DOM_JS leaves out: where they are, not what
# they say. Attribute values that can hold content (aria-label, title, placeholder) are not used.
OUTLINE_JS = r"""
({wording, max}) => {
  const SAFE = /^[A-Za-z_][\w:.-]{0,79}$/;
  const safe = v => !!v && SAFE.test(v) && !/\d{6,}/.test(v);
  const norm = s => String(s ?? '').replace(/\s+/g, ' ').trim();
  const words = [...wording].sort((a, b) => b.length - a.length);
  const shape = t => !t ? 'empty' : /@/.test(t) ? 'email' : /^\+?[\d\s-]+$/.test(t) ? `digits(${t.replace(/\D/g, '').length})`
    : /^[\w-]+$/.test(t) ? (/\d/.test(t) ? `id_like(${t.length})` : `word(${t.length})`) : `text(${t.length})`;
  const part = el => {
    if (safe(el.id)) return `${el.localName}#${CSS.escape(el.id)}`;
    for (const a of ['formcontrolname', 'data-testid']) {
      const v = el.getAttribute(a); if (safe(v)) return `${el.localName}[${a}="${v}"]`;
    }
    const role = el.getAttribute('role');
    const classes = (el.getAttribute('class') || '').split(/\s+/).filter(c => safe(c) && !c.startsWith('ng-')).slice(0, 3);
    return el.localName + (safe(role) ? `[role="${role}"]` : '') + classes.map(c => '.' + CSS.escape(c)).join('');
  };
  const items = []; let truncated = false;
  const walk = root => {
    for (const el of root.querySelectorAll('*')) {
      if (el.shadowRoot) walk(el.shadowRoot);
      if (['body', 'script', 'style', 'option', 'noscript', 'template'].includes(el.localName)) continue;
      const own = norm([...el.childNodes].filter(n => n.nodeType === 3).map(n => n.nodeValue).join(' '));
      if (!own || !(el.checkVisibility ? el.checkVisibility() : el.getClientRects().length)) continue;
      if (items.length >= max) { truncated = true; return; }
      const path = []; let cur = el;
      for (let i = 0; cur && i < 6 && cur.localName !== 'body'; i++) { path.unshift(part(cur)); cur = cur.parentElement; }
      const css = path.join(' > '), lower = own.toLowerCase();
      const word = words.find(w => lower === w || (lower.startsWith(w) && /^\s*[:#*\u2013-]/.test(lower.slice(w.length))));
      const rest = word ? norm(own.slice(word.length).replace(/^\s*[:#*\u2013-]+/, '')) : own;
      const item = {css, matches: root.querySelectorAll(css).length};
      if (word) { item.wording = word; if (rest) item.rest = shape(rest); } else item.shape = shape(own);
      const cell = el.closest('td, th, [role=cell], [role=gridcell], [role=columnheader]');
      const row = el.closest('tr, [role=row]');
      if (cell) item.cell_index = cell.cellIndex ?? [...cell.parentElement.children].indexOf(cell);
      if (row) item.row_index = row.rowIndex ?? [...row.parentElement.children].indexOf(row);
      items.push(item);
    }
  };
  walk(document);
  return {truncated, items};
}
"""

# Marks elements whose own text looks like an email address or phone number, for masking.
MARK_JS = r"""
() => {
  const rx = [/[\w.+-]+@[\w-]+(?:\.[\w-]+)+/, /\d(?:[\s-]?\d){5,}/];
  const root = document.body || document.documentElement;
  if (!root) return 0;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let n = 0;
  while (walker.nextNode()) {
    const node = walker.currentNode;
    if (node.parentElement && rx.some(r => r.test(node.nodeValue))) {
      node.parentElement.setAttribute('data-netcore-explore-mask', ''); n++;
    }
  }
  return n;
}
"""
UNMARK_JS = "() => document.querySelectorAll('[data-netcore-explore-mask]')" \
            ".forEach(e => e.removeAttribute('data-netcore-explore-mask'))"
MASK_SELECTOR = ("input:not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit])"
                 ":not([type=reset]):not([type=file]), textarea, select, [contenteditable]:not([contenteditable=false]),"
                 " td, iframe, frame, [data-netcore-explore-mask]")


NETCORE_URL = re.compile(r"^https://(?:[^/?#]+\.)?netcoresmartech\.com(?:[:/]|$)", re.IGNORECASE)
# Last path segment of an API call that changes something (the four known segment writes, and any
# other call named as one). Reads such as get_list, get_contacts and upload_logs do not match.
WRITE_NAME = re.compile(r"auto[_-]?save|draft$|(?:create|save|update|delete|remove|edit|add|insert|import|submit|merge|move|copy|clone"
                        r"|duplicate|archive|publish|activate|send|export|download|set)(?-i:(?![a-z]))"
                        r"|upload(?:_?contacts?|_?files?)?$", re.IGNORECASE)


def is_write(method: str, url: str, resource: str) -> bool:
    """Whether --read-only blocks this Netcore request."""
    if resource == "document":        # page navigation, e.g. the upload_file page
        return method not in ("GET", "HEAD")
    if method in ("PUT", "PATCH", "DELETE"):
        return True
    if resource in ("stylesheet", "image", "media", "font", "script"):
        return False
    name = unquote(urlsplit(url).path).rstrip("/").rpartition("/")[2]
    return "." not in name and bool(WRITE_NAME.match(name))


class Guard:
    """--read-only. Always: refuse Netcore requests named as writes, and never let a file be chosen.
    While locked: also refuse every request that is not GET or HEAD, whatever its name or host, so
    an autosave cannot get out. Refused requests appear as failed in network.jsonl."""

    def __init__(self, context) -> None:
        self.locked = False
        self.reported: set = set()
        context.route("**/*", self.handle)
        context.on("page", self.attach)
        for page in context.pages:
            self.attach(page)

    def handle(self, route) -> None:
        request = route.request
        netcore = bool(NETCORE_URL.match(request.url))
        locked_out = self.locked and request.method not in ("GET", "HEAD")
        if not locked_out and not (netcore and is_write(request.method, request.url, request.resource_type)):
            route.fallback()
            return
        line = f"{request.method} {sanitize_url(request.url)['url']}"
        if netcore and line not in self.reported:     # third-party telemetry is refused silently
            self.reported.add(line)
            print(f"BLOCKED (read-only session): {line}", flush=True)
        route.abort("blockedbyclient")

    def attach(self, page) -> None:
        # Listening stops the file dialog from opening; leaving the chooser unanswered selects nothing.
        page.on("filechooser", lambda _: print("BLOCKED (read-only session): file choice.", flush=True))
        page.on("websocket", lambda ws: print(f"NOTE: websocket opened to {sanitize_url(ws.url)['url']} "
                                              "(not covered by the lock).", flush=True))


# Setup routes of the script engine (campaign.ROUTES), below its TENANT_ROOT.
SETUP_ROUTES = {"wa": "/campaign/whatsapp_campaign/create/whatsapp/regular",
                "rcs": "/campaign/campaign/create/rcs/regular#setup",
                "sms": "/campaign/sms_campaign/create/sms/regular"}
SETTLE_MS = 10_000


def open_setup(context, guard: Guard, url: str, settle: int = SETTLE_MS):
    """Open one campaign form in a new tab. Other tabs are closed first, under the lock, so nothing
    can leave them while the new form loads (its reads are POSTs too). Then lock again."""
    guard.locked = True
    page = context.new_page()
    for other in context.pages:
        if other is not page:
            other.close()
    page.wait_for_timeout(min(settle, 1000))
    guard.locked = False
    try:
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_timeout(settle)
    finally:
        guard.locked = True
    return page


def parse_label(line: str) -> tuple[int, str]:
    """(delay in seconds, label): "+8 hover" captures after 8 seconds, so a hover can be shown."""
    match = re.fullmatch(r"\+(\d{1,2})\s+(.+)", line.strip())
    return (min(int(match[1]), 30), match[2]) if match else (0, line.strip())


def slug(label: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:40]
    return value or "capture"


class Recorder:
    """Writes the evidence of one exploratory session into its own directory."""

    def __init__(self, session_dir: Path, secrets=()) -> None:
        self.dir = session_dir
        self.secrets = list(secrets)      # removed from every record (--login)
        self.contacts = None              # pattern of contact values, also removed (--segment-csv)
        self.mask_texts: list = []        # page texts also masked in screenshots (never the password)
        self.dir.mkdir(parents=True, exist_ok=False)
        self.known: list = []             # values kept readable in the outline (--known)
        self.captures = 0
        self.pages: dict = {}
        self._navigation = (self.dir / "navigation.jsonl").open("a", encoding="utf-8")
        self._network = (self.dir / "network.jsonl").open("a", encoding="utf-8")

    def _redact(self, record):
        record = authenticated.redact(record, self.secrets)
        return authenticated.redact_contacts(record, self.contacts) if self.contacts else record

    def _write(self, handle, record: dict) -> None:
        # Playwright can deliver events (page "close", late responses) after the session is closed.
        # They are dropped: an exception here would be raised inside Playwright's event dispatcher and
        # break the driver connection for the next API call.
        if handle.closed:
            return
        record = self._redact(record)
        handle.write(json.dumps({"ts": now(), **record}, ensure_ascii=False) + "\n")
        handle.flush()

    def page_id(self, page) -> int:
        return self.pages.setdefault(id(page), len(self.pages) + 1)

    def attach(self, context, allow_downloads: bool = False) -> None:
        context.on("page", lambda page: self.attach_page(page, allow_downloads))
        context.on("response", self.on_response)
        context.on("requestfailed", self.on_failed)
        for page in context.pages:
            self.attach_page(page, allow_downloads)

    def attach_page(self, page, allow_downloads: bool) -> None:
        number = self.page_id(page)
        self._write(self._navigation, {"event": "page_opened", "page": number})
        page.on("framenavigated", lambda frame: frame == page.main_frame and self._write(
            self._navigation, {"event": "navigated", "page": number, **sanitize_url(frame.url)}))
        page.on("close", lambda _: self._write(self._navigation, {"event": "page_closed", "page": number}))
        page.on("dialog", lambda dialog: self.on_dialog(number, dialog))
        if allow_downloads:
            page.on("download", lambda download: self.on_download(number, download))

    def on_dialog(self, number: int, dialog) -> None:
        # Never accepted: a confirm could approve an action. The message is not recorded.
        self._write(self._navigation, {"event": "dialog_dismissed", "page": number, "type": dialog.type})
        dialog.dismiss()

    def on_download(self, number: int, download) -> None:
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", download.suggested_filename)[:80] or "download"
        target = self.dir / "downloads" / name
        target.parent.mkdir(exist_ok=True)
        download.save_as(target)
        self._write(self._navigation, {"event": "download_saved", "page": number, "file": f"downloads/{name}",
                                       **sanitize_url(download.url)})

    def on_response(self, response) -> None:
        request = response.request
        if request.resource_type not in LOGGED_RESOURCES:
            return
        headers = request.headers
        self._write(self._network, {
            "method": request.method, "resource": request.resource_type, **sanitize_url(request.url),
            "status": response.status,
            "request_content_type": (headers.get("content-type") or "").split(";")[0] or None,
            "request_bytes": int(headers["content-length"]) if headers.get("content-length", "").isdigit() else None,
            "response_content_type": (response.headers.get("content-type") or "").split(";")[0] or None,
        })

    def on_failed(self, request) -> None:
        if request.resource_type in LOGGED_RESOURCES:
            self._write(self._network, {"method": request.method, "resource": request.resource_type,
                                        **sanitize_url(request.url), "failed": clean(request.failure, 60)})

    def capture(self, page, label: str, screenshot: bool = True) -> Path:
        self.captures += 1
        target = self.dir / f"{self.captures:03d}-{slug(label)}"
        target.mkdir()
        document = capture_dom(page, self.known)
        document["label"] = clean(label, 60)
        document = self._redact(document)
        (target / "dom.json").write_text(json.dumps(document, indent=1, ensure_ascii=False), encoding="utf-8")
        if screenshot:
            masked_screenshot(page, target / "screenshot.png", self.mask_texts)
        count = sum(len(frame.get("elements", [])) for frame in document["frames"])
        self._write(self._navigation, {"event": "captured", "page": self.page_id(page), "capture": target.name,
                                       "elements": count, "screenshot": screenshot, **sanitize_url(page.url)})
        return target

    def close(self) -> None:
        self._navigation.close()
        self._network.close()


def capture_dom(page, known=()) -> dict:
    from playwright.sync_api import Error
    frames = []
    for index, frame in enumerate(page.frames):
        entry = {"index": index, "name": safe_name(frame.name), **sanitize_url(frame.url)}
        try:
            entry.update(frame.evaluate(DOM_JS, {"max": MAX_ELEMENTS}))
            entry["outline"] = frame.evaluate(OUTLINE_JS, {"wording": [*OUTLINE_WORDING, *known], "max": MAX_OUTLINE})
        except Error:
            entry["error"] = "frame could not be read"
        frames.append(entry)
    return {"schema": "netcore.explore.dom", "schema_version": 1, "captured_at": now(),
            **sanitize_url(page.url), "frames": frames}


def masked_screenshot(page, path: Path, texts=()) -> None:
    from playwright.sync_api import Error
    try:
        page.evaluate(MARK_JS)
        page.screenshot(path=str(path), mask=[page.locator(MASK_SELECTOR), *(page.get_by_text(s) for s in texts)],
                        mask_color="#7f7f7f",
                        animations="disabled", caret="hide")
    finally:
        try:
            page.evaluate(UNMARK_JS)
        except Error:
            pass


def read_lines(lines: queue.Queue) -> None:
    for line in sys.stdin:
        lines.put(line)
    lines.put(None)


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Manual exploratory browser with sanitized evidence capture.")
    parser.add_argument("--url", default="about:blank", help="page to open first")
    parser.add_argument("--out", type=Path, default=Path(DEFAULT_OUT), help="captures directory")
    parser.add_argument("--no-screenshots", action="store_true", help="capture the DOM only")
    parser.add_argument("--allow-downloads", action="store_true",
                        help="save downloads (for example a sample CSV template) into the session folder")
    parser.add_argument("--login", action="store_true",
                        help="sign in with the script engine's login and the private runtime settings "
                             "(compose.explore-login.yaml), open the lists page, then hand over")
    parser.add_argument("--segment-csv", type=Path, default=None,
                        help="contact CSV supplied to every file chooser the page opens; its values are kept out "
                             "of the evidence and no screenshots are taken (needs --login)")
    parser.add_argument("--read-only", action="store_true",
                        help="block Netcore requests that change something, and every file choice (needs --login)")
    parser.add_argument("--known", action="append", default=[], type=str.lower, metavar="VALUE",
                        help="an ID or name that is not contact data, kept readable in dom.json's outline; repeatable")
    args = parser.parse_args(argv)
    if args.read_only and (not args.login or args.segment_csv or args.allow_downloads):
        parser.error("--read-only needs --login and excludes --segment-csv and --allow-downloads")
    if args.segment_csv and (not args.login or args.allow_downloads):
        parser.error("--segment-csv needs --login and excludes --allow-downloads")
    if args.segment_csv:
        args.no_screenshots = True
    if args.login and args.url != "about:blank":
        parser.error("--login opens the configured login address; do not combine it with --url")
    return args


def supply_csv(context, path: Path) -> None:
    """Answer file choosers with the CSV, so no file dialog opens and no other file can be picked."""
    def attach(page):
        def chosen(chooser):
            # An exception here would break the driver connection in the middle of a live session.
            try:
                chooser.set_files(str(path))
            except Exception as exc:
                print(f"The segment CSV was NOT selected ({type(exc).__name__}). Click the file control again.", flush=True)
                return
            print(f"Selected the segment CSV ({path.name}) in the page.", flush=True)
        page.on("filechooser", chosen)
    context.on("page", attach)
    for page in context.pages:
        attach(page)


def shows_password_field(page) -> bool:
    return any(frame.locator("input[type=password]").filter(visible=True).count() for frame in page.frames)


def main(argv=None) -> int:
    args = parse_args(argv)
    os.umask(0o007)   # files 0660, folders 0770: the host user reads them through the folder's ACL
    for name in ("DEBUG", "PWDEBUG", "DEBUG_FILE"):
        os.environ.pop(name, None)
    if not args.out.is_dir() or not os.access(args.out, os.W_OK | os.X_OK):
        print(f"explore: {args.out} is not a writable folder (tools/netcore-viewer setup)", file=sys.stderr)
        return 2
    settings = netcore = None
    contacts, rows = [], 0
    if args.segment_csv:
        try:
            contacts, rows = authenticated.csv_values(args.segment_csv)
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            print(f"explore: the segment CSV cannot be read ({type(exc).__name__})", file=sys.stderr)
            return 2
        if not rows:
            print("explore: the segment CSV has no data rows", file=sys.stderr)
            return 2
    if args.login:
        try:
            netcore, run = authenticated.load_engine()
            settings = run.load_settings(run.ENV_FILE)
        except ImportError as exc:
            print(f"explore: the script engine could not be loaded ({type(exc).__name__})", file=sys.stderr)
            return 2
        except run.InputError as exc:     # names settings, never their values
            print(f"explore: login settings: {exc}\nexplore: --login needs compose.explore-login.yaml", file=sys.stderr)
            return 2
    secrets = authenticated.secrets_of(settings, netcore.TENANT_URL.pattern) if settings else ()
    session = args.out / datetime.now().strftime("%Y%m%d-%H%M%S")
    recorder = Recorder(session, secrets)
    recorder.contacts = authenticated.contact_pattern(contacts)
    recorder.known = args.known
    if settings:
        recorder.mask_texts = [s for s in secrets if s != settings.password.strip()]
    (session / "session.json").write_text(json.dumps({
        "schema": "netcore.explore.session", "schema_version": 1, "started_at": now(),
        "start": sanitize_url(args.url), "login": args.login, "read_only": args.read_only, "viewer": os.environ.get("NETCORE_VIEWER_ACTIVE"),
        "screenshots": not args.no_screenshots, "downloads": args.allow_downloads}, indent=1), encoding="utf-8")

    from playwright.sync_api import Error, sync_playwright
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False,
                                             args=["--window-position=0,0", "--window-size=1920,1080"])
        context = browser.new_context(no_viewport=True, accept_downloads=args.allow_downloads,
                                      service_workers="block" if args.read_only else "allow")
        if not args.login:
            recorder.attach(context, args.allow_downloads)
        page, guard = context.new_page(), None
        if args.login:
            print("Signing in automatically. Do not use the browser until it is ready.", flush=True)
            code = 1
            try:
                authenticated.sign_in(page, settings, netcore, sanitize_url, clean)
                code = 0
                print("Signed in; approved tenant verified. Opening the lists page.", flush=True)
                recorder.attach(context, args.allow_downloads)
                if args.read_only:
                    guard = Guard(context)
                if args.segment_csv:
                    supply_csv(context, args.segment_csv)
                reason = authenticated.open_lists(page, netcore)
                if reason:
                    print(f"The lists page was not opened automatically ({reason}). Please open it yourself.", flush=True)
                else:
                    print(f"Opened {sanitize_url(page.url)['url']}. Please check that it is the Audience lists page.",
                          flush=True)
            except authenticated.LoginFailed as exc:
                print(f"LOGIN FAILED: {exc}", file=sys.stderr, flush=True)
            except Error as exc:          # after sign-in: the page or browser went away
                print(f"explore: browser error after sign-in ({type(exc).__name__})", file=sys.stderr, flush=True)
            except KeyboardInterrupt:
                print("explore: interrupted during the automatic start", file=sys.stderr, flush=True)
                code = 130
            if code:
                try:
                    context.close()
                    browser.close()
                except Error:
                    pass
                recorder.close()
                return code
        if args.url != "about:blank":
            try:
                page.goto(args.url, wait_until="domcontentloaded")
            except Error as exc:
                print(f"explore: could not open the start page ({type(exc).__name__}); type a URL in the browser")
        print(f"\nExploratory browser ready (viewer: {os.environ.get('NETCORE_VIEWER_ACTIVE')}).\n"
              f"Evidence: {session}\n"
              "  Type a short label and press Enter to capture the current page (DOM + masked screenshot).\n"
              "  For a hover or menu, type +8 and the label: the capture is taken 8 seconds later.\n"
              "  Type q and Enter (or press Ctrl+D) to finish.\n"
              "Navigation and XHR/fetch requests are logged automatically, without values or bodies.\n"
              "Reminder: stop at Preview. Never publish, activate or send."
              + (f"\nLIVE SEGMENT SESSION ({rows} contacts): at most one list and one upload request, as approved. "
                 "Never repeat a save or submit click." if args.segment_csv else
                 " Do not create lists or upload files in this session." if args.login else "")
              + ("\nREAD-ONLY: known Netcore writes and file choices are blocked."
                 "\n  open wa | open rcs | open sms   opens that Setup form, captures it, then LOCKS all writes." if args.read_only else "")
              + "\n", flush=True)
        lines: queue.Queue = queue.Queue()
        threading.Thread(target=read_lines, args=(lines,), daemon=True).start()
        try:
            while browser.is_connected():
                pages = [p for p in context.pages if not p.is_closed()]
                if not pages:
                    break
                try:
                    line = lines.get_nowait()
                except queue.Empty:
                    try:
                        pages[-1].wait_for_timeout(200)   # lets Playwright deliver page events
                    except Error:
                        pass
                    continue
                if line is None or line.strip().lower() in ("q", "quit", "exit"):
                    break
                try:
                    delay, label = parse_label(line)
                    if delay:
                        print(f"Capturing in {delay} seconds...", flush=True)
                        pages[-1].wait_for_timeout(delay * 1000)
                    if args.login and shows_password_field(pages[-1]):
                        print("Not captured: a password field is on the page (signed out?).", flush=True)
                        continue
                    if guard and label.startswith("open ") and label[5:] in SETUP_ROUTES:
                        print("Opening. Do not touch the browser until it says LOCKED.", flush=True)
                        pages = [open_setup(context, guard, netcore.TENANT_ROOT + SETUP_ROUTES[label[5:]])]
                        print("LOCKED: every request that could save is now refused.", flush=True)
                    target = recorder.capture(pages[-1], label, screenshot=not args.no_screenshots)
                    print(f"Captured {target.name}", flush=True)
                except Error as exc:
                    print(f"Capture failed ({type(exc).__name__}); the page may be navigating. Try again.",
                          flush=True)
        except KeyboardInterrupt:
            pass
        finally:
            try:
                context.close()
                browser.close()
            except Error:
                pass
            recorder.close()
    print(f"Session saved: {session} ({recorder.captures} captures)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
