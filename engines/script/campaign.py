"""Deterministic Netcore regular-campaign workflow for WhatsApp and RCS (one shared shell).

Operation order and targets come from the agent's successful live runs:
  * WhatsApp d7961fc8 (Setup -> Schedule -> Preview reached, 2026-12-03)
  * RCS 7e614c61 (RCS_PREVIEW_VERIFIED, 2026-12-04) and fa0a8f92: same Audience/Content/
    Schedule shell; RCS differs in Setup (Bot name instead of WABA / Business number),
    a read-only default Time to live on Schedule, no delivery controls, and its Preview route
Field labels and prerequisites come from Netcore_agent/modules/whatsapp/campaign_contract.py,
calendar parsing from modules/whatsapp/schedule_draft.py.

Every operation reads the current value first, changes it only when it
differs, and reads it back afterwards. Each stage is read back again as a
whole before Next Step. After Schedule the workflow presses Save and Preview
once (unless stopped after Schedule) and compares the Preview page with the
payload. It never clicks Save and Publish, Publish or Send, and never creates
tags or templates.
"""
import re
from dataclasses import dataclass
from datetime import datetime
from time import monotonic
from typing import Callable, TypeVar
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from playwright.sync_api import Locator, Page, TimeoutError, expect

from netcore import (
    NAVIGATION_TIMEOUT,
    TENANT_ROOT,
    UI_TIMEOUT,
    Progress,
    close_important_update_banner,
    open_channel_picker,
    open_whatsapp_tile,
    pointer_blocker,
    verify_whatsapp_setup_form,
)

STAGES = ("setup", "audience", "content", "schedule")
ROUTES = {
    "whatsapp": f"{TENANT_ROOT}/campaign/whatsapp_campaign/create/whatsapp/regular",
    "rcs": f"{TENANT_ROOT}/campaign/campaign/create/rcs/regular#setup",  # rcs/contract.ROUTE
    "sms": f"{TENANT_ROOT}/campaign/sms_campaign/create/sms/regular",  # sms/contract.CREATE_URL
}

# Labels from campaign_contract.FIELDS and rcs/surface.py (agent evidence).
INCLUDE_LABELS = ("Include list/segment", "Include list/segments", "Include audience")
# Agent sms/executor.py AUDIENCE_PICKER_NAMES not already above; tried only after the WhatsApp bindings fail.
SMS_INCLUDE_LABELS = ("Target audience", "Included audience", "Include lists", "Include segments",
                      "Include lists/segments")
EXCLUDE_LABELS = ("Exclude list/segment", "Exclude list/segments", "Exclude audience")
GA_LABELS = ("Google Analytics tracking", "GA tracking", "Enable Google Analytics tracking")
FREQUENCY_CAP_LABELS = ("Frequency cap",)
CONTACT_LIMIT_LABELS = ("Contact limit",)
TIMEZONE_LABELS = ("Time zone", "Timezone")
# Accessible names used with get_by_role / get_by_label. Two live findings (run 20261207-115500):
#  * Playwright writes a regex into the selector as /source/flags, so a bare "/" in the
#    source makes the selector invalid and expect() fails at once. Escape it as "\/".
#  * Netcore labels carry info icons whose CSS ::before glyph (e.g. "\eaac", Private Use
#    Area) becomes part of the accessible name: "Lists/Segments ". END tolerates it.
END = r"[\s*-]*$"
# SMS names the same radio "Segments/Lists" (agent sms/executor.py STAGES).
LISTS_SEGMENTS = re.compile(r"^\s*(?:Lists\s*\/\s*Segments|Segments\s*\/\s*Lists)" + END, re.IGNORECASE)
SEND_LATER = re.compile(r"^\s*Send later" + END, re.IGNORECASE)
TEMPLATE = re.compile(r"^\s*(?:Select )?Template" + END, re.IGNORECASE)
TAGS = re.compile(r"^\s*Add tags" + END, re.IGNORECASE)
DATE_TIME = re.compile(r"^\s*Select date and time" + END, re.IGNORECASE)
NEXT_STEP = re.compile(r"^\s*Next Step" + END, re.IGNORECASE)
SAVE_AND_PREVIEW = re.compile(r"^\s*Save (?:and|&) Preview" + END, re.IGNORECASE)
# Trace 20261207-133851 and agent sms/executor.py previewActions: SMS Schedule's header action is
# button#preview_publish labelled " Preview" (beside FINISH LATER), not "Save and Preview".
PREVIEW_ACTIONS = {"sms": re.compile(r"^\s*Preview" + END, re.IGNORECASE)}


def preview_action(payload: dict) -> re.Pattern:
    return PREVIEW_ACTIONS.get(payload["channel"], SAVE_AND_PREVIEW)
APPLY = re.compile(r"^\s*Apply" + END, re.IGNORECASE)
DRAFT_SAVED = re.compile(r"Campaign successfully saved", re.IGNORECASE)
BOT_NAME = re.compile(r"^\s*Bot name" + END, re.IGNORECASE)  # RCS live 7e614c61: combobox "Bot name"
# SMS Content (agent sms/executor.py contentPicker, a3d65904): the Channel combobox's name contains
# "channel" but is not exactly "Channel"; Sender ID and Custom domain match their labels.
SMS_CHANNEL = re.compile(r"^(?!.*\b(?:sender|domain|type|category|group)\b).*\bchannel\b", re.IGNORECASE)
SENDER_ID = re.compile(r"^\s*(?:Select )?Sender ID" + END, re.IGNORECASE)
CUSTOM_DOMAIN = re.compile(r"^\s*(?:Select )?Custom domain" + END, re.IGNORECASE)
# Live 20261207-115500 Audience DOM: the exclusion switch and picker have stable form names.
EXCLUDE_SWITCH = 'mat-slide-toggle[formcontrolname="suppression_enable"] [role=switch]'
EXCLUDE_PICKER = 'nxt-select[formcontrolname="suppression_list_array"] mat-select'
EXCLUDE_HEADING = ("Exclude list/segment", "Exclude list/segments")  # RCS 7e614c61: heading beside the switch

SWITCH = "input[type=checkbox],[role=switch],[role=checkbox]"
PICKER = "mat-select,[role=combobox],select"
OVERLAY = ".cdk-overlay-container"
LOADING = "mat-spinner, mat-progress-spinner[mode=indeterminate], [role=progressbar]:not([aria-valuenow])"
POLL_MS = 200
COVER_PROBE_MS = 1_000
COVER_WAIT_MS = 15_000
# Where a click on the control would land: inside the Smartech web message (netcore.WEB_MESSAGE_HOST)?
COVERED_BY_WEB_MESSAGE = """el => {
  const r = el.getBoundingClientRect();
  const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return !!hit && !el.contains(hit) && !!hit.closest('#st_notification_sticky');
}"""
T = TypeVar("T")


class StageError(Exception):
    """A step failed before or without an uncertain side effect."""


class UncertainOutcome(StageError):
    """An action was dispatched but its result could not be verified. Never retried."""


class ActionUncertain(StageError):
    """A form action raised while being dispatched, so the field state is unknown. Never retried.
    Form state is unsaved until the next Next Step or Save and Preview, so this is a stage failure
    (exit 1), recorded with dispatch "uncertain" rather than as an undispatched failure."""


def act(progress: Progress, action: str, persistence: str, dispatch: Callable[[], T]) -> T:
    """Dispatch one mutating action inside its action boundary (Progress.action).

    An exception from the call means the input may or may not have reached the page. A server
    write (persistence "server": Next Step, Save and Preview) then becomes UncertainOutcome
    (exit 3, never retried); a form write becomes ActionUncertain. KeyboardInterrupt passes
    through after the uncertain outcome is recorded."""
    try:
        with progress.action(action, persistence):
            return dispatch()
    except Exception:
        if persistence == "server":
            raise UncertainOutcome(f"{action} raised while being dispatched; whether it reached Netcore is "
                                   "unknown (a draft may exist)") from None
        raise ActionUncertain(f"{action} raised while being dispatched; the field state is unknown "
                              "(not retried)") from None


# --------------------------------------------------------------------------- campaign identity

def route_ids(url: str) -> tuple[list[str], list[str]]:
    """The "id" query values of a URL and the names of all its query keys (names only)."""
    query = parse_qs(urlsplit(url).query, keep_blank_values=True)
    return query.get("id", []), sorted(query)


def observe_route_identity(progress: Progress, source: str, url: str) -> dict:
    values, keys = route_ids(url)
    entry = progress.campaign.observe(source, values, query_keys=keys)
    progress.record("campaign_identity_observed", source=source, status=entry["status"], query_keys=keys,
                    campaign_id=entry["id"])
    return entry


def preview_row_ids(pairs: list[dict]) -> list[str]:
    """Values of "Campaign ID:" rows on Preview (agent sms/executor.py and whatsapp/reconciliation.py
    read the same label). Displayed only on some Netcore Preview pages; absent means not exposed."""
    values = []
    for pair in pairs:
        if pair["key"] in PREVIEW_ID_LABELS:
            values.extend(norm(v) for v in pair["values"])
    return [v for v in values if v]


# --------------------------------------------------------------------------- page readers

# Bind the single control nearest to an exact label (the agent's label-anchor
# pattern from rcs/surface.py). Marks it with data-sa-bind so Playwright can
# address it; returns how many distinct controls matched.
BIND_NEAR = r"""([labels, selector, avoid, mark]) => {
  const norm = s => String(s ?? '').replace(/\s+/g, ' ').trim().replace(/[\s:*]+$/, '').toLowerCase();
  const vis = e => !!e && e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
  const leaves = list => list.filter(e => !list.some(o => o !== e && e.contains(o)));
  const texts = () => [...document.querySelectorAll(
      'label,mat-label,legend,span,div,p,strong,a,h1,h2,h3,h4,h5,h6,[role=heading]')]
    .filter(e => vis(e) && !e.closest('header,nav,.cdk-overlay-container'));
  const want = new Set(labels.map(norm)), stop = new Set(avoid.map(norm));
  const all = texts();
  const anchors = leaves(all.filter(e => want.has(norm(e.innerText))));
  const opposite = stop.size ? leaves(all.filter(e => stop.has(norm(e.innerText)))) : [];
  const found = new Set();
  for (const a of anchors) {
    if (a.control && a.control.matches(selector)) { found.add(a.control); continue; }
    for (let p = a.parentElement, d = 0; p && p !== document.body && d < 8; p = p.parentElement, d++) {
      if (opposite.some(o => p.contains(o))) break;
      const c = leaves([...p.querySelectorAll(selector)]
        .filter(e => vis(e) || [...(e.labels || [])].some(vis)));
      if (c.length > 1) break;
      if (c.length === 1) { found.add(c[0]); break; }
    }
  }
  document.querySelectorAll(`[data-sa-bind="${mark}"]`).forEach(e => e.removeAttribute('data-sa-bind'));
  if (found.size === 1) [...found][0].setAttribute('data-sa-bind', mark);
  return found.size;
}"""

# Live d7961fc8: the include picker has no accessible name. Agent fallback
# (observation.py campaignPickerOwners): the only mat-select in the checked
# Lists/Segments radio's form.
BIND_INCLUDE_BY_FORM = r"""(mark) => {
  const vis = e => !!e && e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
  const radios = [...document.querySelectorAll('input[type=radio]:checked')].filter(r =>
    [...(r.labels || [])].some(l => /^(?:lists\s*\/\s*segments|segments\s*\/\s*lists)$/i.test(l.innerText.trim())));
  if (radios.length !== 1 || !radios[0].form) return 0;
  const pickers = [...radios[0].form.querySelectorAll('mat-select')].filter(vis);
  document.querySelectorAll(`[data-sa-bind="${mark}"]`).forEach(e => e.removeAttribute('data-sa-bind'));
  if (pickers.length === 1) pickers[0].setAttribute('data-sa-bind', mark);
  return pickers.length;
}"""

# Selected labels of a mat-select / native select (chips for multi-select).
# Live 20261207-115500 (exclude picker): the chip label sits inside
# button[matchipaction] > .mat-mdc-chip-action-label, and the remove control is
# a mat-icon[matchipremove]. Read the label element; otherwise a detached clone
# without the remove icon (never strip buttons: they hold the label).
READ_SELECTION = r"""(e) => {
  const norm = s => String(s ?? '').replace(/\s+/g, ' ').trim();
  const vis = n => !!n && n.getClientRects().length > 0 && getComputedStyle(n).visibility !== 'hidden';
  const text = n => {
    const label = n.querySelectorAll('.mat-mdc-chip-action-label,.mdc-evolution-chip__text-label');
    const c = (label.length === 1 ? label[0] : n).cloneNode(true);
    c.querySelectorAll('mat-icon,svg,[matchipremove],.mat-chip-remove,.mat-mdc-chip-remove,.mat-focus-indicator')
      .forEach(x => x.remove());
    return norm(c.textContent); };
  if (e.tagName === 'SELECT') return [norm(e.selectedOptions[0]?.textContent)].filter(Boolean);
  const chips = [...e.querySelectorAll('mat-chip,mat-chip-row,mat-chip-option')].filter(vis);
  const tight = chips.filter(c => !chips.some(o => o !== c && c.contains(o)));
  if (tight.length) return tight.map(text).filter(Boolean);
  const v = [...e.querySelectorAll('.mat-mdc-select-value-text,.mat-select-value-text')].filter(vis);
  if (!v.length) return [];
  // Agent whatsapp/observation.py campaignSelection (run 20261207-131121, SMS Custom domain): a
  // projected <mat-select-trigger> shows the value as direct text plus one owned
  // <span><a>Clear</a></span>. Exclude exactly that link subtree, never a text suffix, and only
  // when nothing else is in the trigger.
  const projected = e.tagName === 'MAT-SELECT' ? [...v[0].querySelectorAll('mat-select-trigger')].filter(vis) : [];
  if (projected.length === 1) {
    const t = projected[0];
    const links = [...t.querySelectorAll(':scope > span > a')].filter(vis);
    if (links.length === 1 && /^clear$/i.test(norm(links[0].textContent)) &&
        (!links[0].hasAttribute('role') || links[0].getAttribute('role') === 'link')) {
      const direct = norm([...t.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join(''));
      const rest = norm([...t.childNodes].filter(n => n !== links[0].parentElement).map(n => n.textContent).join(''));
      if (direct && rest === direct) return [direct];
    }
  }
  return [text(v[0])].filter(Boolean);
}"""

# Tag chips live in the tag input's form field (agent: tagsRoot).
READ_TAG_CHIPS = r"""(e) => {
  const norm = s => String(s ?? '').replace(/\s+/g, ' ').trim();
  const vis = n => !!n && n.getClientRects().length > 0 && getComputedStyle(n).visibility !== 'hidden';
  const root = e.closest('mat-form-field,[role=group]') || e.parentElement;
  const chips = [...root.querySelectorAll('mat-chip,mat-chip-row,mat-chip-option')].filter(vis);
  return chips.filter(c => !chips.some(o => o !== c && c.contains(o))).map(c => {
    const k = c.cloneNode(true);
    k.querySelectorAll('mat-icon,button,svg,[matchipremove]').forEach(x => x.remove());
    return norm(k.textContent); }).filter(Boolean);
}"""

# Bind the "+" add action of the one existing tag whose label equals the value
# (case-sensitive) inside the autocomplete panel the tag input owns
# (aria-controls). Port of the agent's TAG_CHIP_HELPERS chipParts /
# collectChipLabel (whatsapp/observation.py) as used by sms/tags.py.
# Run 20261207-114034: each tag is a chip button[role=option] wrapping a
# mat-option[role=option] that holds a mat-icon "add" and the label, so one tag
# is two nested role=option nodes with the same name. The tag row is the
# innermost option that owns both the label and exactly one "+" glyph.
BIND_TAG_ADD = r"""(input, [value, mark]) => {
  const text = s => String(s ?? '').replace(/\s+/g, ' ').trim();
  const painted = e => !!e && e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
  const forbidden = 'a[href],input,[formaction],[data-create],[aria-disabled=true],[inert],[disabled]';
  const label = (root, exclude) => {
    const walk = n => {
      if (n === exclude) return '';
      if (n.nodeType === 3) return n.textContent || '';
      if (n.nodeType !== 1) return '';
      const cs = getComputedStyle(n);
      if (cs.visibility === 'hidden' || cs.display === 'none') return '';
      return [...n.childNodes].map(walk).join('');
    };
    return text(walk(root));
  };
  const addCue = n => text(n.innerText ?? n.textContent) === '+' ||
    ['fonticon', 'data-mat-icon-name', 'aria-label', 'title'].some(a =>
      ['add', 'add_circle', 'add_circle_outline', 'plus'].includes(text(n.getAttribute(a)).toLowerCase())) ||
    (n.matches('mat-icon,svg,i') && ['add', 'add_circle', 'add_circle_outline', 'plus']
      .includes(text(n.textContent).toLowerCase()));
  document.querySelectorAll(`[data-sa-bind="${mark}"]`).forEach(e => e.removeAttribute('data-sa-bind'));
  const ids = (input.getAttribute('aria-controls') || '').split(/\s+/).filter(Boolean);
  const panels = ids.map(id => document.getElementById(id)).filter(painted);
  if (panels.length !== 1) return {panel: panels.length, exact: 0, case_only: 0, rows: 0};
  const rows = [], exact = [];
  let caseOnly = 0;
  for (const row of panels[0].querySelectorAll('[role=option]')) {
    if (!painted(row) || row.closest(forbidden)) continue;
    // An outer wrapper whose nested option owns the label is not the tag row.
    if ([...row.querySelectorAll('[role=option]')].some(painted)) continue;
    const glyphs = [...row.querySelectorAll('*')].filter(n => painted(n) && !n.closest(forbidden) && addCue(n));
    const leaves = glyphs.filter(n => !glyphs.some(o => o !== n && n.contains(o)));
    if (leaves.length !== 1) continue;
    const name = label(row, leaves[0]);
    if (!name || /^create\s+new\b/i.test(name)) continue;
    rows.push(name);
    if (name === value) exact.push(leaves[0]);
    else if (name.toLowerCase() === value.toLowerCase()) caseOnly++;
  }
  if (exact.length === 1) exact[0].setAttribute('data-sa-bind', mark);
  return {panel: 1, exact: exact.length, case_only: caseOnly, rows: rows.length};
}"""

READ_CHECKED = r"""(e) => {
  if (e.matches('input')) return e.checked;
  const v = e.getAttribute('aria-checked');
  return v === 'true' ? true : v === 'false' ? false : null;
}"""

# Month/year shown by the ngx-daterangepicker (.md-drppicker) calendar.
CALENDAR_MONTH = r"""(root) => {
  const norm = s => String(s ?? '').replace(/\s+/g, ' ').trim().toLowerCase();
  const vis = n => !!n && n.getClientRects().length > 0 && getComputedStyle(n).visibility !== 'hidden';
  const names = ['jan','feb','mar','apr','may','jun','jul','aug','sep','oct','nov','dec'];
  const month = t => { const i = names.indexOf(norm(t).slice(0, 3)); return i < 0 ? null : i + 1; };
  const ms = root.querySelector('select.monthselect'), ys = root.querySelector('select.yearselect');
  if (ms && ys) return {month: month(ms.selectedOptions[0]?.textContent),
                        year: Number(norm(ys.selectedOptions[0]?.textContent)), selects: true};
  const heads = [...root.querySelectorAll('th.month')].filter(vis);
  if (heads.length === 1) {
    const m = norm(heads[0].textContent).match(/^([a-z]+)\.?\s+(\d{4})$/);
    if (m) return {month: month(m[1]), year: Number(m[2]), selects: false};
  }
  const nodes = [...root.querySelectorAll('select,span,div,button,th')].filter(vis);
  const leaf = list => list.filter(e => !list.some(o => o !== e && e.contains(o)));
  const cap = e => e.tagName === 'SELECT' ? e.selectedOptions[0]?.textContent : e.textContent;
  const mm = leaf(nodes.filter(e => names.some(n => norm(cap(e)) === n || norm(cap(e)).startsWith(n) &&
                                   /^[a-z]+$/.test(norm(cap(e))))));
  const yy = leaf(nodes.filter(e => /^\d{4}$/.test(norm(cap(e)))));
  if (mm.length === 1 && yy.length === 1) return {month: month(cap(mm[0])), year: Number(norm(cap(yy[0]))), selects: false};
  return {month: null, year: null, selects: false};
}"""

# Label/value rows of the Preview page. Port of the agent's PREVIEW_PAIR_HELPERS
# (whatsapp/observation.py previewPairsIn): visible text nodes in document order;
# a node ending in ":" (<= 60 chars) is a label, and the non-label nodes that follow
# it, up to the next label and inside the smallest container holding the label and
# its first value, are its values (several chips, or "Send later" + date). Live
# d7961fc8 Preview: "Campaign name:", "WABA ID:", "Business number:", "Tags:" (chip
# list), "Exclude list/segment:" (chip list), "Frequency cap:" "On", template name,
# "Send later". Header buttons (SAVE & PUBLISH) and icon ligatures are skipped.
READ_PREVIEW_PAIRS = r"""() => {
  const squash = s => String(s ?? '').replace(/\s+/g, ' ').trim();
  const vis = e => !!e && e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
  const outside = 'header,nav,aside,iframe,[inert],[aria-hidden=true],[role=dialog],.cdk-overlay-container,' +
                  'mat-icon,.material-icons,script,style,button[mat-flat-button],button[mat-raised-button]';
  const nodes = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let t = walker.nextNode(); t; t = walker.nextNode()) {
    const value = squash(t.textContent), owner = t.parentElement;
    if (value && owner && vis(owner) && !owner.closest(outside)) nodes.push({owner, value});
  }
  const isLabel = v => /[:\uFF1A]$/.test(v) && v.length <= 60;
  const pairs = [];
  nodes.forEach((n, i) => {
    if (!isLabel(n.value)) return;
    const key = n.value.toLowerCase().replace(/[\s:\uFF1A*]+$/g, '').trim();
    const next = nodes[i + 1];
    if (!next || isLabel(next.value)) { pairs.push({key, values: []}); return; }
    let row = n.owner;
    while (row && !row.contains(next.owner)) row = row.parentElement;
    const values = [];
    for (let j = i + 1; j < nodes.length && !isLabel(nodes[j].value) && row.contains(nodes[j].owner); j++)
      values.push(nodes[j].value);
    pairs.push({key, values});
  });
  return pairs;
}"""

# RCS default Time to live, read only (never edited). Port of the agent's TTL reading
# (rcs/surface.py ownedRows, observer.ttl_check). Live 7e614c61: the TTL section shows the
# "Specific date and time" mode with no editable control, and the "When to send" summary
# region shows two date leaves, the schedule ("Dec 05, 2026 04:00 PM") and, in the row of a
# "Time to live" title, the default expiry ("Jan 03, 2027 06:26 PM"). For each title, climb
# to the first ancestor holding a date (stopping where a second title joins): its only date,
# else the first date after the title. Returns the distinct values found.
READ_TTL = r"""() => {
  const text = n => String(n?.innerText ?? n?.textContent ?? '').replace(/\s+/g, ' ').trim();
  const painted = n => !!n && n.getClientRects().length > 0 && getComputedStyle(n).visibility !== 'hidden' &&
    !n.closest('header,nav,[role=dialog],.md-drppicker,.cdk-overlay-container');
  const leaves = list => list.filter(n => !list.some(o => o !== n && n.contains(o)));
  const dated = v => v.length <= 72 && /\b20\d{2}\b/.test(v) && /^(?:[\d\s:\/.,+TZ-]|Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?|AM|PM)+$/i.test(v);
  const titles = leaves([...document.querySelectorAll('h1,h2,h3,h4,h5,h6,[role=heading],legend,label,strong,span,div,p,dt,th')]
    .filter(n => painted(n) && /^(?:time to live|ttl)$/i.test(text(n).replace(/[\s:*]+$/, ''))));
  const dates = leaves([...document.querySelectorAll('output,time,dd,td,span,div,p,strong')]
    .filter(n => painted(n) && dated(text(n))));
  const found = new Set();
  for (const t of titles) {
    for (let n = t.parentElement; n && n !== document.body; n = n.parentElement) {
      if (titles.some(o => o !== t && n.contains(o))) break;
      const own = dates.filter(d => n.contains(d));
      if (!own.length) continue;
      const after = own.filter(d => t.compareDocumentPosition(d) & Node.DOCUMENT_POSITION_FOLLOWING);
      const pick = own.length === 1 ? own[0] : after[0];
      if (pick) found.add(text(pick));
      break;
    }
  }
  return {titles: titles.length, dates: dates.length, values: [...found]};
}"""

NUMBER_OPTION = r"""(s, n) => [...s.options].filter(o => !o.disabled &&
  /^\d{1,2}$/.test(o.textContent.trim()) && Number(o.textContent.trim()) === n).map(o => o.value)"""


def norm(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def poll(page: Page, check: Callable[[], T], timeout: int = UI_TIMEOUT) -> T:
    """Re-read until check() is truthy or the timeout passes; returns the last value."""
    waited = 0
    while True:
        value = check()
        if value or waited >= timeout:
            return value
        page.wait_for_timeout(POLL_MS)
        waited += POLL_MS


def bind_near(page: Page, mark: str, labels: tuple, selector: str, avoid: tuple = ()) -> Locator:
    count = page.evaluate(BIND_NEAR, [list(labels), selector, list(avoid), mark])
    if count != 1:
        raise StageError(f"{mark}: expected one control beside its label, found {count}")
    return page.locator(f'[data-sa-bind="{mark}"]')


def bind_include(page: Page) -> Locator:
    count = page.evaluate(BIND_NEAR, [list(INCLUDE_LABELS), PICKER, list(EXCLUDE_LABELS), "include"])
    if count != 1:
        count = page.evaluate(BIND_INCLUDE_BY_FORM, "include")
    if count != 1:
        count = page.evaluate(BIND_NEAR, [list(SMS_INCLUDE_LABELS), PICKER, list(EXCLUDE_LABELS), "include"])
    if count != 1:
        raise StageError(f"include: expected one Lists/Segments include picker, found {count}")
    return page.locator('[data-sa-bind="include"]')


def selection(trigger: Locator) -> list[str]:
    return trigger.evaluate(READ_SELECTION)


def same_values(current: list[str], wanted: list[str]) -> bool:
    current = [norm(v) for v in current]
    wanted = [norm(v) for v in wanted]
    return sorted(current) == sorted(wanted) or (len(wanted) > 1 and current == [", ".join(wanted)])


def wait_for_loading(page: Page, timeout: int = NAVIGATION_TIMEOUT) -> bool:
    """Wait for spinners to clear. Not fatal: Playwright's actionability checks
    still wait for anything that intercepts the next click."""
    try:
        expect(page.locator(LOADING).filter(visible=True)).to_have_count(0, timeout=timeout)
        return True
    except AssertionError:
        return False


# --------------------------------------------------------------------------- operations

def fill_text(page: Page, progress: Progress, op: str, label: str, box: Locator, wanted: str) -> Callable:
    with progress.step(f"set {label}", op=op) as facts:
        expect(box).to_be_editable()
        if box.input_value() == wanted:
            facts["action"] = "already_set"
        else:
            act(progress, "fill", "form", lambda: box.fill(wanted))
            facts["action"] = "changed"
        if not poll(page, lambda: box.input_value() == wanted):
            raise StageError(f"{label} readback did not match")
    return lambda: box.input_value() == wanted


def ensure_radio(page: Page, progress: Progress, op: str, label: str, name: re.Pattern) -> Callable:
    radio = page.get_by_role("radio", name=name)
    with progress.step(f"select {label}", op=op) as facts:
        expect(radio).to_have_count(1)
        if radio.is_checked():
            facts["action"] = "already_set"
        else:
            # Live d7961fc8 / 7e614c61 clicked the visible label.
            text = page.locator("label").filter(has_text=name).filter(visible=True)
            target = text if text.count() == 1 else radio
            act(progress, "radio_click", "form", target.click)
            facts["action"] = "changed"
        if not poll(page, radio.is_checked):
            raise StageError(f"{label} did not read back as selected")
    return radio.is_checked


def read_switch(switch: Locator) -> bool | None:
    return switch.evaluate(READ_CHECKED)


def ensure_switch(page: Page, progress: Progress, op: str, label: str,
                  locate: Callable[[], Locator], wanted: bool) -> Callable:
    with progress.step(f"set {label} {'on' if wanted else 'off'}", op=op) as facts:
        switch = locate()
        state = read_switch(switch)
        if state is None:
            raise StageError(f"{label} state is unreadable")
        if state == wanted:
            facts["action"] = "already_set"
        else:
            if switch.evaluate("e => e.matches('input')"):
                act(progress, "switch_set", "form", lambda: switch.set_checked(wanted))
            else:
                act(progress, "switch_click", "form", switch.click)
            facts["action"] = "changed"
        if not poll(page, lambda: read_switch(locate()) == wanted):
            raise StageError(f"{label} did not read back as {'on' if wanted else 'off'}")
    return lambda: read_switch(locate()) == wanted


def listbox(page: Page) -> Locator:
    return page.locator(f"{OVERLAY} [role=listbox]").filter(visible=True)


def open_panel(page: Page, trigger: Locator) -> None:
    if trigger.get_attribute("aria-expanded") == "true" and listbox(page).count():
        return
    trigger.click()
    if not poll(page, lambda: listbox(page).count(), timeout=3_000):
        # Strategy recovery: a picker that stays closed opens with ArrowDown.
        trigger.focus()
        page.keyboard.press("ArrowDown")
        if not poll(page, lambda: listbox(page).count()):
            raise StageError("the dropdown panel did not open")


def clear_cover(page: Page, progress: Progress, button: Locator, label: str, facts: dict) -> None:
    """Before a transition click, confirm the control would receive it, without clicking.

    A trial click runs Playwright's actionability and hit-target checks and dispatches nothing.
    Live 20261207-123359: the Important Update web message lay over the header Next Step and the
    click timed out undispatched. If that banner is the cover it is closed by its own X and its
    closure verified; any other cover (toast, loading layer) is waited out for up to 15 s, and
    the control is used as soon as it is clear. Still covered: stop, nothing was clicked."""
    try:
        button.click(trial=True, timeout=COVER_PROBE_MS)
        return
    except TimeoutError as exc:
        blocker = pointer_blocker(exc)
    facts["covered"] = True
    if button.evaluate(COVERED_BY_WEB_MESSAGE):
        facts["banner_closed"] = close_important_update_banner(page, progress)
    started = monotonic()
    try:
        button.click(trial=True, timeout=COVER_WAIT_MS)
    except TimeoutError as exc:
        blocker = pointer_blocker(exc) or blocker
        raise StageError(f"{label} stayed covered{f' by {blocker}' if blocker else ''} for "
                         f"{COVER_WAIT_MS // 1000} s; it was not clicked") from None
    facts["cover_wait_ms"] = int((monotonic() - started) * 1000)


def close_panels(page: Page) -> int:
    """Close open dropdown panels owned by mat-select / autocomplete. Escape keeps the selection."""
    closed = 0
    for _ in range(3):
        if not listbox(page).count():
            break
        page.keyboard.press("Escape")
        poll(page, lambda: not listbox(page).count(), timeout=3_000)
        closed += 1
    if listbox(page).count():
        raise StageError("a dropdown panel stayed open")
    return closed


def exact_option(page: Page, value: str, also: tuple = ()) -> Locator:
    """The single enabled option whose name (or a text leaf) equals the value. Never a create action.
    also: equivalent spellings tried when the value itself is not offered (SMS custom domain slash)."""
    container = page.locator(OVERLAY)

    def find() -> Locator | None:
        for spelling in (value, *also):
            if (option := find_spelling(spelling)) is not None:
                return option
        return None

    def find_spelling(value: str) -> Locator | None:
        named = container.get_by_role("option", name=value, exact=True).filter(visible=True)
        if named.count() > 1:
            raise StageError("more than one option matches the value exactly")
        if named.count() == 1:
            return named
        texted = container.locator("[role=option],mat-option").filter(visible=True).filter(
            has=page.get_by_text(value, exact=True))
        if texted.count() > 1:
            raise StageError("more than one option contains the value exactly")
        return texted if texted.count() == 1 else None

    option = poll(page, find)
    if option is None:
        raise StageError("the exact option was not offered")
    if option.get_attribute("aria-disabled") == "true":
        raise StageError("the exact option is disabled")
    return option


def choose(page: Page, progress: Progress, op: str, label: str, locate: Callable[[], Locator],
           wanted: list[str], *, multiple: bool = False,
           read: Callable[[Locator], list[str]] = selection, also: tuple = ()) -> Callable:
    """Pick exact existing options in a mat-select / autocomplete. Readback first."""
    with progress.step(f"choose {label}", op=op) as facts:
        trigger = locate()
        expect(trigger).to_be_visible()
        current = read(trigger)
        if same_values(current, wanted):
            facts["action"] = "already_set"
            return lambda: same_values(read(locate()), wanted)
        missing = [v for v in wanted if v not in current]
        if multiple and any(v not in wanted for v in current):
            raise StageError(f"{label} already holds selections outside the payload; not removing them")
        for value in (missing if multiple else wanted[:1]):
            open_panel(page, trigger)
            search = page.locator(OVERLAY).get_by_role("textbox", name="Search").filter(visible=True)
            if search.count() != 1:  # agent contentPicker: a type=search input has role searchbox
                search = page.locator(OVERLAY).get_by_role("searchbox").filter(visible=True)
            if search.count() == 1:
                search.fill(min((value, *also), key=len))  # the shortest spelling filters to all of them
            option = exact_option(page, value, also)
            if multiple and option.get_attribute("aria-selected") == "true":
                # Clicking would deselect it; the field reader missed an existing selection.
                close_panels(page)
                raise StageError(f"{label}: the option is already selected but was not read from the field")
            act(progress, "option_click", "form", option.click)
        facts["panels_closed"] = close_panels(page)
        if not poll(page, lambda: same_values(read(locate()), wanted)):
            raise StageError(f"{label} readback did not match")
        facts["action"] = "changed"
        facts["values"] = len(wanted)
    return lambda: same_values(read(locate()), wanted)


def read_tags(trigger: Locator) -> list[str]:
    return trigger.evaluate(READ_TAG_CHIPS)


def choose_tags(page: Page, progress: Progress, op: str, locate: Callable[[], Locator],
                wanted: list[str]) -> Callable:
    """Add exact existing tags through the chip input's autocomplete. Never creates a tag.

    Shared by any channel whose Setup uses the same Netcore tag widget
    (agent procedure setup-tag-owned-option: WhatsApp, RCS, SMS)."""
    with progress.step("choose tags", op=op) as facts:
        trigger = locate()
        expect(trigger).to_be_visible()
        current = read_tags(trigger)
        if same_values(current, wanted):
            facts["action"] = "already_set"
            return lambda: same_values(read_tags(locate()), wanted)
        if any(v not in wanted for v in current):
            raise StageError("tags already holds tags outside the payload; not removing them")
        for value in [v for v in wanted if v not in current]:
            trigger.click()
            trigger.fill(value)  # filters the panel; never Enter, which would create a tag

            def bind(value: str = value) -> dict:
                return trigger.evaluate(BIND_TAG_ADD, [value, "tag-add"])

            # The panel re-filters after typing; wait until exactly one exact tag is bound.
            if not poll(page, lambda: bind()["exact"] == 1):
                found = bind()
                facts.update(panel=found["panel"], tag_rows=found["rows"], exact=found["exact"],
                             case_only=found["case_only"])
                if found["panel"] != 1:
                    raise StageError("the tag input's own autocomplete panel is not open")
                if found["exact"] > 1:
                    raise StageError("more than one existing tag has exactly this label")
                raise StageError("no existing tag has exactly this label (case-sensitive)"
                                 + ("; only a different-case tag is offered" if found["case_only"] else ""))
            add = page.locator('[data-sa-bind="tag-add"]')
            expect(add).to_have_count(1)
            act(progress, "tag_add_click", "form", add.click)
            if not poll(page, lambda: value in read_tags(locate())):
                raise StageError("the selected tag chip did not appear")
        facts["panels_closed"] = close_panels(page)
        if not poll(page, lambda: same_values(read_tags(locate()), wanted)):
            raise StageError("tags readback did not match")
        facts["action"] = "changed"
        facts["values"] = len(wanted)
    return lambda: same_values(read_tags(locate()), wanted)


def stage_readback(progress: Progress, stage: str, checks: dict[str, Callable]) -> None:
    """Independent re-read of every field of the stage after all its actions."""
    with progress.step(f"read back every {stage} field", op=f"{stage}.readback") as facts:
        failed = [name for name, check in checks.items() if not check()]
        facts["fields"] = len(checks)
        if failed:
            raise StageError(f"{stage} readback failed for: {', '.join(failed)}")


def stage_anchor(page: Page, stage: str) -> Locator:
    return {
        "setup": page.get_by_role("textbox", name="Campaign name", exact=True),
        "audience": page.get_by_role("radio", name=LISTS_SEGMENTS),
        # SMS Content has no Template combobox; its Sender ID picker anchors the stage.
        "content": page.get_by_role("combobox", name=TEMPLATE).or_(page.get_by_role("combobox", name=SENDER_ID)),
        "schedule": page.get_by_role("radio", name=SEND_LATER),
    }[stage]


def next_step(page: Page, progress: Progress, source: str, destination: str) -> None:
    """Press the header Next Step once and verify the destination stage. Never retried."""
    if destination not in STAGES[1:]:
        raise StageError("Next Step may only lead to Audience, Content or Schedule")
    with progress.step(f"Next Step to {destination.title()} and verify it", op=f"{source}.next_step") as facts:
        facts["panels_closed"] = close_panels(page)
        button = page.get_by_role("button", name=NEXT_STEP).filter(visible=True)
        expect(button).to_have_count(1)
        expect(button).to_be_enabled()
        clear_cover(page, progress, button, "Next Step", facts)
        act(progress, "next_step_click", "server", button.click)  # Netcore saves the draft on Next Step
        facts["dispatched"] = True
        try:
            # Live 20261207-115500: the fragment changes in ~150 ms and Netcore saves the
            # draft ("Campaign successfully saved." toast) on every Next Step.
            page.wait_for_url(lambda url: urlsplit(url).fragment == destination, timeout=NAVIGATION_TIMEOUT)
            facts["route_reached"] = True
            expect(stage_anchor(page, destination)).to_have_count(1, timeout=NAVIGATION_TIMEOUT)
            if source == "setup":  # the first Next Step is the first draft save
                facts["campaign_id_exposed"] = observe_route_identity(
                    progress, "after_first_save", page.url)["status"] == "observed"
        except (TimeoutError, AssertionError):
            facts.setdefault("route_reached", False)
            raise UncertainOutcome(
                f"Next Step was clicked but {destination.title()} was not verified "
                f"(route {'reached' if facts['route_reached'] else 'not reached'}; a draft may exist)") from None
        finally:
            facts["draft_saved_toast"] = page.get_by_role("alert").filter(has_text=DRAFT_SAVED).count() > 0


# --------------------------------------------------------------------------- schedule

def parse_display(text: str) -> datetime | None:
    """Port of schedule_draft._parse_display: the formats Netcore may show after Apply."""
    text = norm(text)
    for pattern in ("%b %d, %Y %I:%M %p", "%B %d, %Y %I:%M %p", "%b %d, %Y %H:%M", "%Y-%m-%d %H:%M",
                    "%Y-%m-%dT%H:%M", "%B %d, %Y %H:%M", "%d %B %Y %I:%M %p", "%d %b %Y %I:%M %p",
                    "%d %B %Y %H:%M", "%d %b %Y %H:%M", "%d-%m-%Y %H:%M", "%d/%m/%Y %H:%M"):
        try:
            return datetime.strptime(text, pattern)
        except ValueError:
            continue
    return None


def zone_matches(text: str, zone: str) -> bool:
    aliases = {zone} | ({"Asia/Kolkata", "Asia/Calcutta"} if zone in ("Asia/Kolkata", "Asia/Calcutta") else set())
    return any(re.search(rf"(?<![\w/]){re.escape(name)}(?![\w/])", text) for name in aliases)


def calendar_root(page: Page) -> Locator:
    picker = page.locator(".md-drppicker").filter(visible=True)
    if picker.count() == 1:
        return picker
    apply = page.get_by_role("button", name=APPLY).filter(visible=True)
    return page.locator("div").filter(has=apply).filter(has=page.locator("td")).last


def select_number(page: Page, progress: Progress, select: Locator, number: int, label: str) -> None:
    caption = lambda: norm(select.evaluate("s => s.selectedOptions[0]?.textContent"))
    if caption().isdigit() and int(caption()) == number:
        return
    values = select.evaluate(NUMBER_OPTION, number)
    if len(values) != 1:
        raise StageError(f"the calendar {label} {number:02d} is not offered")
    act(progress, f"calendar_{label}_select", "form", lambda: select.select_option(value=values[0]))
    if not poll(page, lambda: caption().isdigit() and int(caption()) == number):
        raise StageError(f"the calendar {label} did not read back")


def time_selects(root: Locator) -> tuple[Locator, Locator]:
    if root.locator("select.ampmselect").filter(visible=True).count():
        raise StageError("the calendar uses a 12-hour clock; not supported yet")
    hour, minute = root.locator("select.hourselect"), root.locator("select.minuteselect")
    if hour.count() == 1 and minute.count() == 1:
        return hour, minute
    numeric = [s for s in root.locator("select").filter(visible=True).all()
               if re.fullmatch(r"\d{1,2}", norm(s.evaluate("s => s.selectedOptions[0]?.textContent")))]
    if len(numeric) != 2:
        raise StageError(f"expected hour and minute selects in the calendar, found {len(numeric)}")
    return numeric[0], numeric[1]


def show_month(page: Page, root: Locator, year: int, month: int) -> None:
    for _ in range(24):
        state = root.evaluate(CALENDAR_MONTH)
        if not state["month"] or not state["year"]:
            raise StageError("the calendar month and year are unreadable")
        current = (state["year"], state["month"])
        if current == (year, month):
            return
        if state["selects"]:
            names = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
            root.locator("select.yearselect").select_option(label=str(year))
            months = root.locator("select.monthselect")
            values = months.evaluate(
                "(s, n) => [...s.options].filter(o => o.textContent.trim().toLowerCase().startsWith(n))"
                ".map(o => o.value)", names[month - 1])
            if len(values) != 1:
                raise StageError("the target month is not offered in the calendar")
            months.select_option(value=values[0])
        else:
            direction = "next" if current < (year, month) else "prev"
            arrow = root.locator(f"th.{direction}.available, th.{direction}").filter(visible=True)
            if arrow.count() == 0:
                arrow = root.get_by_role("button", name=re.compile(
                    r"^next( month)?$" if direction == "next" else r"^previous( month)?$", re.I))
            if arrow.count() == 0:
                raise StageError("the calendar month navigation control was not found")
            arrow.first.click()
        if not poll(page, lambda: (lambda s: (s["year"], s["month"]))(root.evaluate(CALENDAR_MONTH)) != current,
                    timeout=5_000):
            raise StageError("the calendar month did not change")
    raise StageError("the calendar could not reach the scheduled month")


def set_schedule(page: Page, progress: Progress, schedule: dict) -> Callable:
    expected = datetime.fromisoformat(f"{schedule['date']}T{schedule['time']}")
    zone = ZoneInfo(schedule["timezone"])
    box = page.get_by_role("textbox", name=DATE_TIME).filter(visible=True)
    with progress.step("set the send date and time", op="schedule.datetime") as facts:
        if expected.replace(tzinfo=zone) <= datetime.now(zone):
            raise StageError("the scheduled time is no longer in the future; update the payload")
        expect(box).to_have_count(1)
        if parse_display(box.input_value()) == expected:
            facts["action"] = "already_set"
        else:
            box.click()
            root = calendar_root(page)
            expect(root).to_be_visible()
            show_month(page, root, expected.year, expected.month)
            day = root.locator("td:not(.off):not(.disabled)").filter(
                has_text=re.compile(rf"^\s*{expected.day}\s*$")).filter(visible=True)
            if day.count() != 1:
                raise StageError(f"expected one enabled calendar day, found {day.count()}")
            if not re.search(r"\b(active|selected)\b", day.get_attribute("class") or ""):
                act(progress, "calendar_day_click", "form", day.click)
            hour, minute = time_selects(root)
            select_number(page, progress, hour, expected.hour, "hour")
            minute = time_selects(root)[1]  # Angular may re-render after the hour change
            select_number(page, progress, minute, expected.minute, "minute")
            act(progress, "calendar_apply_click", "form", root.get_by_role("button", name=APPLY).click)
            expect(root).to_be_hidden()
            facts["action"] = "changed"
        if not poll(page, lambda: parse_display(box.input_value()) == expected):
            facts["display_recognized"] = parse_display(box.input_value()) is not None
            raise StageError("the date and time field did not read back the scheduled value")
    return lambda: parse_display(box.input_value()) == expected


def verify_timezone(page: Page, progress: Progress, zone: str) -> Callable | None:
    """Agent evidence (d7961fc8, campaign_channel.py): WhatsApp Schedule has no time zone
    control; the time applies in the tenant time zone. Verify one only if it is shown."""
    count = page.evaluate(BIND_NEAR, [list(TIMEZONE_LABELS), "select,mat-select,[role=combobox]", [], "timezone"])

    def check() -> bool:
        control = page.locator('[data-sa-bind="timezone"]')
        return any(zone_matches(value, zone) for value in selection(control))

    with progress.step("verify the schedule time zone", op="schedule.timezone") as facts:
        facts["control_shown"] = count == 1
        if count != 1:
            facts["action"] = "tenant_time_zone"  # nothing to verify on this page
            return None
        if not check():
            raise StageError("the displayed time zone differs from the payload (changing it is not automated)")
        facts["action"] = "already_set"
    return check


# --------------------------------------------------------------------------- WhatsApp stages

def whatsapp_setup(page: Page, progress: Progress, payload: dict) -> dict[str, Callable]:
    checks = {}
    checks["campaign_name"] = fill_text(page, progress, "setup.campaign_name", "Campaign name",
                                        page.get_by_role("textbox", name="Campaign name", exact=True),
                                        payload["campaign_name"])
    # Live d7961fc8: a single-account tenant preselects the WABA; readback-first leaves it alone.
    checks["waba"] = choose(page, progress, "setup.waba", "WhatsApp business account",
                            lambda: page.locator('mat-select[id^="nxt-select_waba_id_"]'), [payload["waba"]])
    checks["business_number"] = choose(
        page, progress, "setup.business_number", "Business number",
        lambda: page.locator("nxt-whatsapp-number-select-and-detail").get_by_role(
            "combobox", name="Business number", exact=True),
        [payload["business_number"]])
    checks["tags"] = choose_tags(page, progress, "setup.tags",
                                 lambda: page.get_by_role("combobox", name=TAGS).filter(visible=True),
                                 payload["tags"])
    checks.update(analytics(page, progress, payload))
    stage_readback(progress, "setup", checks)
    return checks


def ga_switch(page: Page) -> Locator:
    if page.evaluate(BIND_NEAR, [list(GA_LABELS), SWITCH, [], "ga"]) != 1:
        # Strategy note: GA may sit in a collapsed Advanced section.
        advanced = page.locator("mat-expansion-panel-header[aria-expanded=false]").filter(
            has_text=re.compile(r"^\s*Advanced", re.I)).filter(visible=True)
        if advanced.count() == 1:
            advanced.click()
    return bind_near(page, "ga", GA_LABELS, SWITCH)


# Google Analytics block of Setup, the same on all three channels (exploration 20261211-093414).
UTM_INPUT = 'nxt-ga-analytics input[formcontrolname="{}"]'
UTM_MEDIUM = UTM_INPUT.format("utm_medium")
DEFAULT_UTM_SOURCE = "INT_CAMP"
DEFAULT_USE_CASE_NAME = "usecase01"
CHANNEL_MEDIUM = {"rcs": "RCS", "whatsapp": "WhatsApp", "sms": "SMS"}


def utm_values(payload: dict) -> dict[str, str]:
    """The UTM fields to set when Google Analytics tracking is enabled.

    Uses DEFAULT_UTM_SOURCE / DEFAULT_USE_CASE_NAME when omitted from the payload.
    Medium is absent: it keeps Netcore's own value (or fills the channel name if blank).
    """
    if payload.get("google_analytics_tracking") is not True:
        return {}
    return {
        "utm_source": payload.get("utm_source", DEFAULT_UTM_SOURCE),
        "utm_campaign": payload["campaign_name"],
        "utm_content": "",
        "utm_term": payload.get("use_case_name", DEFAULT_USE_CASE_NAME),
    }


def analytics(page: Page, progress: Progress, payload: dict) -> dict[str, Callable]:
    """Tracking switch and UTM fields. Runs last in Setup: Netcore copies the campaign name into
    Campaign (utm_campaign), and the RCS Medium may depend on the bot, selected before this."""
    if "google_analytics_tracking" not in payload:
        return {}
    checks = {"google_analytics_tracking": ensure_switch(
        page, progress, "setup.ga_tracking", "Google Analytics tracking",
        lambda: ga_switch(page), payload["google_analytics_tracking"])}
    if not (values := utm_values(payload)):
        return checks
    box = page.locator(UTM_MEDIUM)
    with progress.step("read the Medium Netcore set", op="setup.utm_medium") as facts:
        expect(box).to_have_count(1)
        medium = poll(page, box.input_value)
        facts["action"] = "read"
        blank = not medium.strip()   # seen on RCS, where Netcore requires it all the same
        if blank and not box.is_editable():
            raise StageError("Medium (utm_medium) is still blank and cannot be edited")
    if blank:
        medium = CHANNEL_MEDIUM.get(payload["channel"], payload["channel"])
        fill_text(page, progress, "setup.utm_medium_fill", "Medium (utm_medium)", box, medium)
    for field, value in values.items():
        checks[field] = fill_text(page, progress, f"setup.{field}", field, page.locator(UTM_INPUT.format(field)), value)
    checks["utm_medium"] = lambda: box.input_value() == medium
    return checks


def medium_at_preview(page: Page, payload: dict) -> dict[str, Callable]:
    """Preview check for the Medium that Setup shows now; the payload does not hold it."""
    if not utm_values(payload):
        return {}
    medium = norm(page.locator(UTM_MEDIUM).input_value())
    return {"utm_medium": lambda values: norm(" ".join(values)) == medium}


def exclude_control(page: Page, form_selector: str, kind: str, mark: str) -> Locator:
    """The exclusion switch / picker by its form name (live WhatsApp DOM); if a channel's
    markup lacks it, the single control beside the "Exclude list/segment" heading (RCS 7e614c61)."""
    control = page.locator(form_selector)
    if control.count():
        return control
    return bind_near(page, mark, EXCLUDE_HEADING, kind)


def whatsapp_audience(page: Page, progress: Progress, payload: dict) -> None:
    """Audience stage; RCS uses it unchanged (same shell, live 7e614c61)."""
    audience = payload["audience"]
    checks = {"audience_type": ensure_radio(page, progress, "audience.type", "Lists/Segments", LISTS_SEGMENTS)}
    checks["include"] = choose(page, progress, "audience.include", "include lists/segments",
                               lambda: bind_include(page), audience["include"], multiple=True)
    # Live d7961fc8 and 20261207-115500: exclusion is preset (switch on, a default
    # suppression list selected); readback-first leaves a matching preset untouched.
    # SMS payloads may omit it (the agent never changed SMS exclusion): then it is not touched.
    if "exclude_enabled" in audience:
        checks["exclude_enabled"] = ensure_switch(page, progress, "audience.exclude_enabled", "exclusion",
                                                  lambda: exclude_control(page, EXCLUDE_SWITCH, SWITCH, "exclude_switch"),
                                                  audience["exclude_enabled"])
    if audience.get("exclude_enabled"):
        checks["exclude"] = choose(page, progress, "audience.exclude", "exclude lists/segments",
                                   lambda: exclude_control(page, EXCLUDE_PICKER, PICKER, "exclude_picker"),
                                   audience["exclude"],
                                   multiple=True)
    stage_readback(progress, "audience", checks)


def whatsapp_content(page: Page, progress: Progress, payload: dict) -> None:
    """Content stage; RCS uses it unchanged (Template combobox with Search, live 7e614c61)."""
    template = lambda: page.get_by_role("combobox", name=TEMPLATE).filter(visible=True)
    checks = {"template_name": choose(page, progress, "content.template", "template", template,
                                      [payload["content"]["template_name"]])}
    stage_readback(progress, "content", checks)


def send_later_schedule(page: Page, progress: Progress, schedule: dict,
                        before: Callable[[], None] | None = None) -> dict[str, Callable]:
    """Schedule operations shared by WhatsApp and RCS. before() runs once the page has settled
    and before anything is changed (RCS reads its default Time to live there)."""
    with progress.step("wait for the Schedule controls to settle", op="schedule.ready") as facts:
        # Live d7961fc8: the first Send later click was obstructed while Schedule loaded;
        # RCS 7e614c61 took ~29 s to settle.
        facts["loading_cleared"] = wait_for_loading(page)
        expect(stage_anchor(page, "schedule")).to_be_enabled(timeout=NAVIGATION_TIMEOUT)
    if before:
        before()
    checks = {"send_later": ensure_radio(page, progress, "schedule.send_later", "Send later", SEND_LATER)}
    checks["schedule"] = set_schedule(page, progress, schedule)
    if zone_check := verify_timezone(page, progress, schedule["timezone"]):
        checks["timezone"] = zone_check
    return checks


def whatsapp_schedule(page: Page, progress: Progress, payload: dict) -> None:
    checks = send_later_schedule(page, progress, payload["schedule"])
    controls = payload.get("delivery_controls", {})
    for key, labels, label in (("frequency_cap_enabled", FREQUENCY_CAP_LABELS, "Frequency cap"),
                               ("contact_limit_enabled", CONTACT_LIMIT_LABELS, "Contact limit")):
        if key in controls:
            mark = key.removesuffix("_enabled")
            checks[mark] = ensure_switch(page, progress, f"schedule.{mark}", label,
                                         lambda labels=labels, mark=mark: bind_near(page, mark, labels, SWITCH),
                                         controls[key])
    stage_readback(progress, "schedule", checks)


# --------------------------------------------------------------------------- preview

# Preview row labels per payload field (agent: campaign_contract.FIELDS / SUMMARY_LABELS and the
# live d7961fc8 Preview capture). Keys are lower-case, without the trailing colon.
PREVIEW_LABELS = {
    "campaign_name": ("campaign name",),
    "bot_name": ("bot name", "bot"),
    "waba": ("waba id", "waba", "whatsapp business account", "whatsapp business account id"),
    "business_number": ("business number",),
    "tags": ("tags", "tag"),
    "google_analytics_tracking": ("google analytics tracking", "ga tracking", "enable google analytics tracking",
                                  "google analytics"),
    "audience_type": ("audience type", "send to"),
    "include": ("include list/segment", "include list/segments", "include audience", "list/segment",
                "lists/segments", "include"),
    "exclude_enabled": ("exclusion", "exclude"),
    "exclude": ("exclude list/segment", "exclude list/segments", "exclude audience"),
    "template_name": ("template", "template name", "select template"),
    # SMS Preview (agent a3d65904 readback): Sender ID, Custom domain and Template ID rows matched.
    "sms_channel": ("channel", "sms channel", "channel name"),
    "sender_id": ("sender id",),
    "custom_domain": ("custom domain",),
    "template_id": ("template id",),
    "send_later": ("when to send", "schedule type", "send"),
    "schedule": ("when to send", "schedule", "scheduled on", "scheduled at", "scheduled for",
                 "date and time", "send time", "scheduled date"),
    "timezone": ("time zone", "timezone"),
    # Wording of Setup's Summary panel; whether Preview shows these rows is not confirmed yet.
    "utm_source": ("source", "source (utm_source)"),
    "utm_medium": ("medium", "medium (utm_medium)"),
    "utm_campaign": ("campaign tracking", "campaign (utm_campaign)"),
    "utm_content": ("content tracking", "content (utm_content)"),
    "utm_term": ("term", "term (utm_term)"),
    "ttl": ("time to live", "ttl"),
    "frequency_cap": ("frequency cap",),
    "contact_limit": ("contact limit",),
}
# WhatsApp d7961fc8: whatsapp_campaign/preview; RCS 7e614c61/36ddb6c2: campaign/campaign/preview;
# SMS 37642105: email_campaign/preview. All with query channel and id, no fragment.
PREVIEW_PATHS = ("/campaign/whatsapp_campaign/preview", "/campaign/campaign/preview",
                 "/campaign/email_campaign/preview")
SAVE_AND_PUBLISH = re.compile(r"^\s*Save (?:and|&) Publish" + END, re.IGNORECASE)
# The agent's Preview readiness (rcs/surface.py stopAction): a final action is rendered and
# Save and Preview is gone. Only read, never clicked.
FINAL_ACTION = re.compile(r"^\s*(?:Save (?:and|&) Publish|Publish|Activate|Send|Launch)" + END, re.IGNORECASE)


def on_off(text: str) -> bool | None:
    return {"on": True, "yes": True, "enabled": True, "true": True,
            "off": False, "no": False, "disabled": False, "false": False}.get(norm(text).lower())


def preview_expected(payload: dict) -> dict[str, Callable[[list[str]], bool | None]]:
    """Per field: values shown in its Preview row -> True (match), False (mismatch), None (unreadable)."""
    audience, schedule = payload["audience"], payload["schedule"]
    controls = payload.get("delivery_controls", {})
    when = datetime.fromisoformat(f"{schedule['date']}T{schedule['time']}")

    def text(wanted: str):
        return lambda values: norm(" ".join(values)) == norm(wanted) or (bool(values) and norm(values[0]) == norm(wanted))

    def items(wanted: list[str]):
        return lambda values: same_values(values, wanted)

    def switch(wanted: bool):
        return lambda values: None if not values or on_off(values[0]) is None else on_off(values[0]) == wanted

    def send_later(values):
        shown = {norm(v).lower() for v in values}
        return True if "send later" in shown else False if shown & {"send now", "send immediately"} else None

    def zone(values):
        if any(zone_matches(v, schedule["timezone"]) for v in values):
            return True
        return False if any(re.search(r"\b[A-Z][a-z]+/[A-Z]|\b(?:GMT|UTC)\b", v) for v in values) else None

    def scheduled(values):
        shown = [d for d in (parse_display(v) for v in values + [" ".join(values)]) if d]
        return (when in shown) if shown else None  # no recognisable date: unreadable, not a match

    checks: dict[str, Callable[[list[str]], bool | None]] = {"campaign_name": text(payload["campaign_name"])}
    for field in ("bot_name", "waba", "business_number"):  # RCS: bot; WhatsApp: account and number
        if field in payload:
            checks[field] = text(payload[field])
    content = payload["content"]
    checks.update({
        "tags": items(payload["tags"]),
        "audience_type": lambda values: True if norm(" ".join(values)).lower() in (
            "lists/segments", "segments/lists") else text(audience["type"])(values),
        "include": items(audience["include"]),
        "template_name": text(content["template_name"]),
        "send_later": send_later,
        "schedule": scheduled,
        "timezone": zone,
    })
    for field in ("sms_channel", "sender_id"):  # SMS Content
        if field in content:
            checks[field] = text(content[field])
    if "custom_domain" in content:
        checks["custom_domain"] = lambda values: bool(values) and same_domain(values[0], content["custom_domain"])
    if "template_id" in content:
        checks["template_id"] = lambda values: None if not values or not re.search(r"\d", values[0]) else \
            re.sub(r"\D", "", values[0]) == str(content["template_id"])
    if "google_analytics_tracking" in payload:
        checks["google_analytics_tracking"] = switch(payload["google_analytics_tracking"])
    for field, value in utm_values(payload).items():
        checks[field] = text(value)
    if "exclude_enabled" in audience:
        checks["exclude_enabled"] = switch(audience["exclude_enabled"])
    if audience.get("exclude_enabled"):
        checks["exclude"] = items(audience["exclude"])
    for key, mark in (("frequency_cap_enabled", "frequency_cap"), ("contact_limit_enabled", "contact_limit")):
        if key in controls:
            checks[mark] = switch(controls[key])
    return checks


def compare_preview(pairs: list[dict], payload: dict, extra: dict | None = None) -> dict[str, list[str]]:
    """Sort every payload field into matched / mismatched / unreadable / not_displayed.
    extra: channel checks known only at run time (RCS: the TTL default read at Schedule)."""
    result = {"matched": [], "mismatched": [], "unreadable": [], "not_displayed": []}
    for field, check in {**preview_expected(payload), **(extra or {})}.items():
        rows = [p["values"] for p in pairs if p["key"] in PREVIEW_LABELS[field]
                and (p["values"] or field == "utm_content")]   # blank is what Content must be
        if not rows:
            result["not_displayed"].append(field)
            continue
        outcomes = [check(values) for values in rows]
        if False in outcomes:
            result["mismatched"].append(field)
        elif True in outcomes:
            result["matched"].append(field)
        else:
            result["unreadable"].append(field)
    return result


PREVIEW_ID_LABELS = ("campaign id",)


def verify_preview_identity(progress: Progress, pairs: list[dict], result: dict) -> str:
    """Independent identity check at Preview: the campaign name must match the payload, and the
    campaign id is compared across every source that exposed one (CampaignIdentity)."""
    identity = progress.campaign
    identity.observe("preview_row", preview_row_ids(pairs))
    identity.name_matched = "campaign_name" in result["matched"]
    summary = identity.summary()
    progress.record("campaign_identity", verification=summary["verification"], campaign_id=summary["id"],
                    observed_id=summary["observed_id"], name_matched=identity.name_matched,
                    sources={name: entry["status"] for name, entry in summary["sources"].items()})
    return summary["verification"]


def is_preview_url(url: str) -> bool:
    parts = urlsplit(url)
    return (url.startswith(TENANT_ROOT) and parts.path.endswith(PREVIEW_PATHS) and not parts.fragment
            and {"channel", "id"} <= set(parse_qs(parts.query)))


def save_and_preview(page: Page, progress: Progress, payload: dict, extra: dict | None = None) -> None:
    """Press Save and Preview once, verify the Preview page, compare its rows with the payload.

    Never retried: the click saves the draft. Save and Publish is only read, never clicked.
    Fields Preview does not display keep their earlier independent stage readback and are
    reported as not displayed, not as verified on Preview."""
    with progress.step("Save and Preview, then verify the Preview page", op="preview.open") as facts:
        facts["panels_closed"] = close_panels(page)
        button = page.get_by_role("button", name=preview_action(payload)).filter(visible=True)
        expect(button).to_have_count(1)
        expect(button).to_be_enabled()
        clear_cover(page, progress, button, "Save and Preview", facts)
        act(progress, "save_and_preview_click", "server", button.click)  # saves the draft
        facts["dispatched"] = True
        try:
            # Agent d7961fc8: Preview is campaign/whatsapp_campaign/preview?channel=..&id=.. (no fragment).
            page.wait_for_url(is_preview_url, timeout=NAVIGATION_TIMEOUT)
            facts["route_reached"] = True
            facts["campaign_id_in_route"] = observe_route_identity(
                progress, "preview_route", page.url)["status"] == "observed"
            # Identity: a final action (WhatsApp: SAVE & PUBLISH; never clicked), no Save and
            # Preview, and a Campaign name row. RCS Preview has no heading (agent 36ddb6c2).
            expect(page.get_by_role("button", name=FINAL_ACTION).filter(visible=True)).not_to_have_count(
                0, timeout=NAVIGATION_TIMEOUT)
            facts["publish_button_shown"] = True
            expect(page.get_by_role("button", name=preview_action(payload)).filter(visible=True)).to_have_count(0)
            wait_for_loading(page)
            facts["campaign_name_rows"] = len(poll(page, lambda: [p for p in page.evaluate(READ_PREVIEW_PAIRS)
                                                   if p["key"] in PREVIEW_LABELS["campaign_name"] and p["values"]],
                                     timeout=NAVIGATION_TIMEOUT))
            if not facts["campaign_name_rows"]:
                raise AssertionError("no Campaign name row")
        except (TimeoutError, AssertionError):
            facts.setdefault("route_reached", False)
            raise UncertainOutcome(
                "Save and Preview was clicked but the Preview page was not verified "
                f"(route {'reached' if facts['route_reached'] else 'not reached'}; a draft exists)") from None
        finally:
            facts["draft_saved_toast"] = page.get_by_role("alert").filter(has_text=DRAFT_SAVED).count() > 0

    with progress.step("compare the Preview details with the payload", op="preview.verify") as facts:
        pairs = page.evaluate(READ_PREVIEW_PAIRS)
        result = compare_preview(pairs, payload, extra)
        facts.update(result)  # field names only, never values
        facts["labels_read"] = len(pairs)
        progress.preview = {key: list(value) for key, value in result.items()}
        for category in ("matched", "mismatched", "unreadable", "not_displayed"):
            print(f"  Preview {category.replace('_', ' ')}: {', '.join(result[category]) or 'none'}", flush=True)
        facts["campaign_identity"] = verify_preview_identity(progress, pairs, result)
        if progress.campaign.conflict_at_preview():
            raise UncertainOutcome("the campaign id differs between Netcore sources at Preview; "
                                   "the saved draft's identity is uncertain")
        if "campaign_name" not in result["matched"]:
            raise StageError("the Preview campaign name is missing or differs from the payload")
        if result["mismatched"]:
            raise StageError(f"Preview differs from the payload for: {', '.join(result['mismatched'])}")
        progress.record("preview_verified")


# --------------------------------------------------------------------------- RCS stages

def rcs_setup(page: Page, progress: Progress, payload: dict) -> dict[str, Callable]:
    """Live 7e614c61: Campaign name, "Bot name" combobox (panel with Search, mat-option), "Add tags*"
    (both "Test" and "test" exist), Google Analytics switch on by default."""
    checks = {}
    checks["campaign_name"] = fill_text(page, progress, "setup.campaign_name", "Campaign name",
                                        page.get_by_role("textbox", name="Campaign name", exact=True),
                                        payload["campaign_name"])
    checks["bot_name"] = choose(page, progress, "setup.bot_name", "Bot name",
                                lambda: page.get_by_role("combobox", name=BOT_NAME).filter(visible=True),
                                [payload["bot_name"]])
    checks["tags"] = choose_tags(page, progress, "setup.tags",
                                 lambda: page.get_by_role("combobox", name=TAGS).filter(visible=True),
                                 payload["tags"])
    checks.update(analytics(page, progress, payload))
    stage_readback(progress, "setup", checks)
    return checks


def read_ttl(page: Page) -> datetime | None:
    """The one displayed default TTL expiry, or None when absent, ambiguous or unparsable."""
    values = page.evaluate(READ_TTL)["values"]
    return parse_display(values[0]) if len(values) == 1 else None


def rcs_schedule(page: Page, progress: Progress, payload: dict) -> dict:
    """WhatsApp's Schedule operations plus the RCS Time to live, which is read and never edited
    (agent contract: TTL read-only; observer.ttl_check: the expiry stays the default read at
    Schedule and lies after the send time). Returns the TTL Preview check."""
    schedule = payload["schedule"]
    expected = datetime.fromisoformat(f"{schedule['date']}T{schedule['time']}")
    first: dict = {}

    def read_default() -> None:
        with progress.step("read the default Time to live", op="schedule.ttl_default") as facts:
            first["ttl"] = read_ttl(page)
            facts["read_before_schedule"] = first["ttl"] is not None

    checks = send_later_schedule(page, progress, schedule, before=read_default)
    default = first["ttl"]
    with progress.step("verify the default Time to live is kept", op="schedule.ttl") as facts:
        ttl = poll(page, lambda: read_ttl(page))
        facts["ttl_readable"] = ttl is not None
        if ttl is None:
            raise StageError("the Time to live expiry could not be read (it is never edited)")
        facts["unchanged"] = default is None or ttl == default
        if not facts["unchanged"]:
            raise StageError("the Time to live changed from its default; it must not be edited")
        if ttl <= expected:
            raise StageError("the default Time to live ends before the scheduled send time")
        facts["action"] = "already_set"
    checks["ttl"] = lambda: read_ttl(page) == ttl
    stage_readback(progress, "schedule", checks)

    def shown(values: list[str]) -> bool | None:
        dates = [d for d in (parse_display(v) for v in values) if d]
        return (ttl in dates) if dates else None
    return {"ttl": shown}


def configure_rcs(page: Page, payload: dict, progress: Progress, stop_after: str) -> None:
    run_stages(page, payload, progress, stop_after, rcs_setup, rcs_schedule)


def verify_rcs_setup_page(page: Page, progress: Progress) -> None:
    """Agent RCS setup anchor (channel_profile setup_anchor): Campaign name and Bot name controls."""
    with progress.step("verify the RCS Setup form (Campaign name and Bot name)", op="entry.form"):
        name = page.get_by_role("textbox", name="Campaign name", exact=True)
        expect(name).to_be_visible(timeout=NAVIGATION_TIMEOUT)
        expect(name).to_be_editable()
        expect(page.get_by_role("combobox", name=BOT_NAME).filter(visible=True)).to_have_count(1)


def open_rcs_via_menu(page: Page, progress: Progress) -> None:
    raise StageError("menu entry is implemented for WhatsApp only; use --entry direct for RCS")


def stop_before_save_and_preview(page: Page, progress: Progress, payload: dict) -> None:
    with progress.step("stop before Save and Preview (not clicked)", op="schedule.stop"):
        close_panels(page)
        expect(page.get_by_role("button", name=preview_action(payload)).filter(visible=True)).to_have_count(1)
        progress.record("stopped_before_save_and_preview", url_fragment=urlsplit(page.url).fragment or None)


def run_stages(page: Page, payload: dict, progress: Progress, stop_after: str,
               setup: Callable, schedule: Callable, content: Callable | None = None) -> None:
    """Setup -> Audience -> Content -> Schedule -> Preview. Audience is shared by all channels and
    Content by WhatsApp and RCS; the channel supplies Setup and Schedule (SMS also Content).
    Schedule may return extra Preview checks (RCS: the TTL)."""
    setup(page, progress, payload)
    medium = medium_at_preview(page, payload)
    extra = None
    for source, destination, stage in (("setup", "audience", whatsapp_audience),
                                       ("audience", "content", content or whatsapp_content),
                                       ("content", "schedule", schedule)):
        if stop_after == source:
            progress.record("stopped_after", stage=source)
            return
        next_step(page, progress, source, destination)
        extra = stage(page, progress, payload)
    progress.record("schedule_verified")
    if stop_after == "schedule":
        stop_before_save_and_preview(page, progress, payload)
        return
    save_and_preview(page, progress, payload, {**(extra or {}), **medium})


def configure_whatsapp(page: Page, payload: dict, progress: Progress, stop_after: str) -> None:
    run_stages(page, payload, progress, stop_after, whatsapp_setup, whatsapp_schedule)


def verify_whatsapp_setup_page(page: Page, progress: Progress) -> None:
    with progress.step("verify the WhatsApp campaign header", op="entry.header"):
        header = page.locator("header.nxt-campaign-header")
        expect(header.get_by_text("WhatsApp", exact=True)).to_be_visible(timeout=NAVIGATION_TIMEOUT)
    verify_whatsapp_setup_form(page, progress)


def open_whatsapp_via_menu(page: Page, progress: Progress) -> None:
    open_whatsapp_tile(page, open_channel_picker(page, progress), progress)


# --------------------------------------------------------------------------- SMS stages

# Template gallery as captured in trace 20261207-131121 (Content snapshot) and the agent procedure
# content-template-gallery-search (live a3d65904): under the "Select from existing templates" heading,
# nxt-sms-template-filters holds nxt-search-bar[sit=sms-template-search] whose input ("Search by Name
# or ID") stays hidden until its mat-icon.mat-search-icon-search is clicked; each card is
# .sms-template-thumbnail with the name in p[id^=preview_template_button_] (clicking it opens a preview:
# never clicked), an "ID: <id>" span, and the three-dot button .nxt-hover-action-btn
# button[aria-haspopup=menu], revealed on hover. Marks: sms-template-search, sms-template-search-toggle,
# sms-card, sms-card-menu. `filtered`: every listed card name contains the searched name.
SMS_TEMPLATE_GALLERY = r"""([name, id]) => {
  const visible = n => !!n && n.getClientRects().length > 0 && getComputedStyle(n).visibility !== 'hidden';
  const norm = s => String(s ?? '').replace(/\s+/g, ' ').trim();
  for (const n of document.querySelectorAll('[data-sa-bind^="sms-"]')) n.removeAttribute('data-sa-bind');
  const result = {heading: 0, search: 0, in_form: false, toggle: 0, listed: 0, filtered: false, cards: 0, menus: 0};
  const headings = [...document.querySelectorAll('h1,h2,h3,h4,h5,h6,strong')]
    .filter(n => visible(n) && /^select from existing templates$/i.test(norm(n.textContent)));
  result.heading = headings.length;
  if (headings.length !== 1) return result;
  const bars = [...document.querySelectorAll('nxt-search-bar[sit="sms-template-search"]')];
  if (bars.length === 1) {
    const inputs = [...bars[0].querySelectorAll('input')].filter(n => !n.disabled && !n.readOnly);
    if (inputs.length === 1 && visible(inputs[0])) {
      inputs[0].setAttribute('data-sa-bind', 'sms-template-search'); result.search = 1;
      result.in_form = !!inputs[0].form; }
    const icons = [...bars[0].querySelectorAll('mat-icon.mat-search-icon-search')].filter(visible);
    result.toggle = icons.length;
    if (icons.length === 1) icons[0].setAttribute('data-sa-bind', 'sms-template-search-toggle');
  }
  const cards = [...document.querySelectorAll('nxt-sms-saved-template .sms-template-thumbnail')].filter(visible);
  const nameOf = c => { const n = c.querySelectorAll('[id^="preview_template_button_"]');
    return n.length === 1 ? norm(n[0].textContent) : null; };
  const idOf = c => { const ids = [...c.querySelectorAll('span')].map(s => /^ID:\s*(\d+)$/i.exec(norm(s.textContent))?.[1])
    .filter(Boolean); return ids.length === 1 ? ids[0] : null; };
  result.listed = cards.length;
  result.filtered = cards.length > 0 && cards.every(c => (nameOf(c) ?? '').toLowerCase().includes(name.toLowerCase()));
  const exact = cards.filter(c => nameOf(c) === name && idOf(c) === String(id));
  result.cards = exact.length;
  if (exact.length === 1) {
    exact[0].setAttribute('data-sa-bind', 'sms-card');
    const menus = [...exact[0].querySelectorAll('.nxt-hover-action-btn button[aria-haspopup="menu"]')];
    result.menus = menus.length;
    if (menus.length === 1) menus[0].setAttribute('data-sa-bind', 'sms-card-menu');
  }
  return result;
}"""

# Agent sms/executor.py: after Use, Netcore replaces the gallery with a summary holding a
# "Change Template" action, the template name and "Template ID: <id>" in the smallest block around it.
READ_SMS_TEMPLATE = r"""([name, id]) => {
  const visible = n => !!n && n.getClientRects().length > 0 && getComputedStyle(n).visibility !== 'hidden';
  const norm = s => String(s ?? '').replace(/\s+/g, ' ').trim();
  const own = n => norm([...n.childNodes].filter(c => c.nodeType === 3).map(c => c.textContent).join(' '));
  const all = [...document.querySelectorAll('body *')].filter(visible);
  const changes = all.filter(n => n.matches('button,[role=button],a') &&
    /^change template$/i.test(norm(n.innerText) || norm(n.getAttribute('aria-label'))));
  const result = {change: changes.length, id: null, name: false};
  if (changes.length !== 1) return result;
  const idOf = n => /^Template ID\s*:{1,2}\s*(\d+)$/i.exec(norm(n.innerText))?.[1] ?? null;
  const tids = all.filter(n => idOf(n) && ![...n.children].some(c => idOf(c) === idOf(n)));
  for (let owner = changes[0].parentElement; owner && owner !== document.body; owner = owner.parentElement) {
    const found = tids.filter(n => owner.contains(n));
    if (found.length > 1) break;
    if (!found.length) continue;
    result.id = idOf(found[0]);
    result.name = all.filter(n => owner.contains(n) && own(n) === name).length === 1;
    if (result.name) break;
  }
  return result;
}"""


def sms_setup(page: Page, progress: Progress, payload: dict) -> dict[str, Callable]:
    """Campaign name and the tag picker (agent a3d65904), then Google Analytics when requested."""
    checks = {}
    checks["campaign_name"] = fill_text(page, progress, "setup.campaign_name", "Campaign name",
                                        page.get_by_role("textbox", name="Campaign name", exact=True),
                                        payload["campaign_name"])
    checks["tags"] = choose_tags(page, progress, "setup.tags",
                                 lambda: page.get_by_role("combobox", name=TAGS).filter(visible=True),
                                 payload["tags"])
    checks.update(analytics(page, progress, payload))
    stage_readback(progress, "setup", checks)
    return checks


ROOT_URL = re.compile(r"(https?)://([a-z0-9.-]+)/?", re.IGNORECASE)


def same_domain(a: str, b: str) -> bool:
    """Agent executor rootURL: both must be a full absolute root URL (scheme and host only); the
    trailing slash may be shown or not. Anything else (extra text, paths, bare hosts) never matches."""
    ma, mb = ROOT_URL.fullmatch(norm(a)), ROOT_URL.fullmatch(norm(b))
    return bool(ma and mb) and (ma[1].lower(), ma[2].lower()) == (mb[1].lower(), mb[2].lower())


def read_sms_template(page: Page, content: dict) -> dict:
    return page.evaluate(READ_SMS_TEMPLATE, [content["template_name"], content["template_id"]])


def sms_template_selected(page: Page, content: dict) -> bool:
    found = read_sms_template(page, content)
    return found["change"] == 1 and found["id"] == str(content["template_id"]) and found["name"]


def sms_template(page: Page, progress: Progress, content: dict) -> Callable:
    """Agent procedure content-template-gallery-search (verified live a3d65904, as demonstrated):
    click the gallery's search icon once, fill the complete approved name, Enter, wait for the filtered
    results, bind the one card with the exact name AND Template ID, scroll it into view, hover it, click
    its three-dot menu, click Use from that card's menu once, then read the Change Template summary."""
    name, template_id = content["template_name"], content["template_id"]
    check = lambda: sms_template_selected(page, content)
    gallery = lambda: page.evaluate(SMS_TEMPLATE_GALLERY, [name, template_id])
    with progress.step("choose the SMS template (exact name and ID) with Use", op="content.template") as facts:
        current = read_sms_template(page, content)
        if current["change"]:
            if check():
                facts["action"] = "already_set"
                return check
            raise StageError("a different template is already selected; changing it is not automated")
        found = poll(page, lambda: (g := gallery())["heading"] == 1 and (g["search"] or g["toggle"]) and g,
                     timeout=NAVIGATION_TIMEOUT) or gallery()
        facts.update(heading=found["heading"], search_shown=found["search"], toggle=found["toggle"])
        if found["heading"] != 1:
            raise StageError("the template gallery (Select from existing templates) was not shown")
        if not found["search"]:
            if found["toggle"] != 1:
                raise StageError(f"expected the gallery's one search icon, found {found['toggle']}; "
                                 "the gallery is not scanned without search")
            page.locator('[data-sa-bind="sms-template-search-toggle"]').click()  # toggles: clicked once
            found = poll(page, lambda: (g := gallery())["search"] == 1 and g) or gallery()
            if found["search"] != 1:
                raise StageError("the gallery search input did not open after its search icon was clicked")
        if found.get("in_form"):  # trace 131121: the search bar is outside any form; Enter must not submit one
            raise StageError("the gallery search input belongs to a form; Enter is not pressed")
        search = page.locator('[data-sa-bind="sms-template-search"]')
        search.fill(name)
        search.press("Enter")
        wait_for_loading(page)
        found = poll(page, lambda: (g := gallery())["filtered"] and g["cards"] == 1 and g,
                     timeout=NAVIGATION_TIMEOUT) or gallery()
        facts.update(listed=found["listed"], filtered=found["filtered"], cards=found["cards"], menus=found["menus"])
        if not found["filtered"] or found["cards"] != 1:
            raise StageError("after searching the approved name, expected filtered results with one card "
                             f"of the exact name and Template ID, found {found['cards']} of {found['listed']}")
        if found["menus"] != 1:
            raise StageError(f"the template card's three-dot menu could not be identified ({found['menus']})")
        card = page.locator('[data-sa-bind="sms-card"]')
        card.scroll_into_view_if_needed()
        card.hover()
        menu_button = card.locator('[data-sa-bind="sms-card-menu"]')
        expect(menu_button).to_be_visible()
        menu_button.click()
        expect(menu_button).to_have_attribute("aria-expanded", "true")
        owned = menu_button.get_attribute("aria-controls")
        menu = (page.locator(f'[id="{owned}"]') if owned else
                page.locator(".cdk-overlay-container [role=menu]").filter(visible=True))
        expect(menu).to_have_count(1)
        # Trace 20261207-133000: button#use_template_button_N[role=menuitem] holds "Use" plus
        # <i class=nxticon-send>, whose ::before glyph "\ea7b" joins the accessible name; END tolerates it.
        use = menu.get_by_role("menuitem", name=re.compile(r"^\s*Use" + END, re.IGNORECASE))
        expect(use).to_have_count(1)
        act(progress, "template_use_click", "form", use.click)  # once; never repeated
        facts["action"] = "changed"
        if not poll(page, check, timeout=NAVIGATION_TIMEOUT):
            facts.update({f"summary_{k}": v is not None and v is not False
                          for k, v in read_sms_template(page, content).items()})
            raise StageError("Use was clicked but the selected template summary does not show the "
                             "approved name and Template ID (not retried)")
    return check


def sms_content(page: Page, progress: Progress, payload: dict) -> None:
    """Agent content dependency chain (a3d65904): Channel, then Sender ID and Custom domain (each
    may already show the approved value once Channel is applied: readback first), then the template."""
    content = payload["content"]
    checks = {"sms_channel": choose(page, progress, "content.sms_channel", "SMS channel",
                                    lambda: page.get_by_role("combobox", name=SMS_CHANNEL).filter(visible=True),
                                    [content["sms_channel"]])}
    checks["sender_id"] = choose(page, progress, "content.sender_id", "Sender ID",
                                 lambda: page.get_by_role("combobox", name=SENDER_ID).filter(visible=True),
                                 [content["sender_id"]])
    domain = content["custom_domain"]
    read_domain = lambda trigger: [domain if same_domain(v, domain) else v for v in selection(trigger)]
    checks["custom_domain"] = choose(page, progress, "content.custom_domain", "Custom domain",
                                     lambda: page.get_by_role("combobox", name=CUSTOM_DOMAIN).filter(visible=True),
                                     [domain], read=read_domain,
                                     also=(domain.rstrip("/"),) if domain.endswith("/") else (domain + "/",))
    checks["template"] = sms_template(page, progress, content)
    stage_readback(progress, "content", checks)


def read_timezone_label(page: Page) -> list[str]:
    """Agent sms strategy: SMS Schedule shows a "Timezone:" text label (Asia/Calcutta), not a control."""
    labels = page.get_by_text(re.compile(r"^\s*Time\s?zone\s*:", re.IGNORECASE)).filter(visible=True)
    return [norm(labels.nth(i).locator("xpath=..").inner_text()) for i in range(labels.count())]


def sms_schedule(page: Page, progress: Progress, payload: dict) -> None:
    schedule = payload["schedule"]
    checks = send_later_schedule(page, progress, schedule)
    if "timezone" not in checks:
        with progress.step("read the Schedule time zone label", op="schedule.timezone_label") as facts:
            shown = read_timezone_label(page)
            facts["label_shown"] = bool(shown)
            if shown and not any(zone_matches(v, schedule["timezone"]) for v in shown):
                raise StageError("the Schedule time zone label differs from the payload")
            facts["action"] = "already_set" if shown else "verified_at_preview"
        if shown:
            checks["timezone"] = lambda: any(zone_matches(v, schedule["timezone"]) for v in read_timezone_label(page))
    stage_readback(progress, "schedule", checks)


def configure_sms(page: Page, payload: dict, progress: Progress, stop_after: str) -> None:
    run_stages(page, payload, progress, stop_after, sms_setup, sms_schedule, content=sms_content)


def verify_sms_setup_page(page: Page, progress: Progress) -> None:
    """Agent SMS Setup controls (a3d65904): Campaign name and the tag picker."""
    with progress.step("verify the SMS Setup form (Campaign name and tags)", op="entry.form"):
        name = page.get_by_role("textbox", name="Campaign name", exact=True)
        expect(name).to_be_visible(timeout=NAVIGATION_TIMEOUT)
        expect(name).to_be_editable()
        expect(page.get_by_role("combobox", name=TAGS).filter(visible=True)).to_have_count(1)
        expect(page.get_by_role("combobox", name=BOT_NAME).filter(visible=True)).to_have_count(0)


def open_sms_via_menu(page: Page, progress: Progress) -> None:
    raise StageError("menu entry is implemented for WhatsApp only; use --entry direct for SMS")


# --------------------------------------------------------------------------- channel map

@dataclass(frozen=True)
class Channel:
    name: str
    route: str
    open_via_menu: Callable[[Page, Progress], None]
    verify_setup_form: Callable[[Page, Progress], None]
    workflow: Callable[[Page, dict, Progress, str], None]


# run.py rejects any other channel before the browser starts.
CHANNELS = {
    "whatsapp": Channel("WhatsApp", ROUTES["whatsapp"], open_whatsapp_via_menu,
                        verify_whatsapp_setup_page, configure_whatsapp),
    "rcs": Channel("RCS", ROUTES["rcs"], open_rcs_via_menu, verify_rcs_setup_page, configure_rcs),
    "sms": Channel("SMS", ROUTES["sms"], open_sms_via_menu, verify_sms_setup_page, configure_sms),
}
