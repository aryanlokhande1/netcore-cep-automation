"""Read-only lookup of one campaign by its exact name in Netcore's Campaigns list, for reconciling a test job.

One sign-in with the script engine's own login (NETCORE_MAX_CREDENTIAL_SUBMISSIONS applies) onto the Campaigns list it
verifies. Then only: dismiss the known application popups (the script's own handler), read the list's first page;
if the name is not there, type it into the list's labelled search filter (revealing it with its search icon if
needed); without one, open the Drafts tab and read its pages with the list's own next-page control. It never opens a row, clicks a row
action, or changes a campaign. Known application popups are dismissed as in every script run.

Run by tools/fallback-test/live-test CHANNEL lookup "NAME", in the worker image. Prints one JSON object: the rows whose
cell equals NAME exactly (each column's header and text) and, when no search was possible, the list page's shape
(UI labels and counts only) so that the next attempt can be corrected without another blind sign-in.
inspect_list() needs only a Playwright page; tests run it against local pages."""
import json
import sys
from time import monotonic, sleep

READ = r"""(name) => {
  const norm = t => String(t ?? '').replace(/\s+/g, ' ').trim();
  const visible = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const tables = [...document.querySelectorAll('table,[role=table],[role=grid],mat-table')].filter(visible);
  const out = {tables: tables.length, rows: 0, matches: [], no_results: false, busy: false};
  for (const table of tables) {
    const headers = [...table.querySelectorAll('thead th,[role=columnheader],mat-header-cell')].map(h => norm(h.innerText));
    const rows = [...table.querySelectorAll('tbody tr,[role=row],mat-row')].filter(r => visible(r) &&
      !r.querySelector('th,[role=columnheader],mat-header-cell'));
    out.rows += rows.length;
    for (const row of rows) {
      const cells = [...row.querySelectorAll('td,[role=cell],[role=gridcell],mat-cell')].filter(visible);
      const exact = cells.some(c => norm(c.innerText) === name ||
        [...c.querySelectorAll('a,span,div,p')].some(n => norm(n.innerText) === name));
      if (exact) out.matches.push({headers, cells: cells.map(c => norm(c.innerText).slice(0, 200))});
    }
  }
  out.no_results = [...document.querySelectorAll('td,p,span,div,[role=status]')].some(e => visible(e) &&
    /^(no (campaigns?|records?|results?|data)( found| available)?|nothing found)[.!]?$/i.test(norm(e.innerText)));
  out.busy = [...document.querySelectorAll('[aria-busy=true],mat-spinner,mat-progress-spinner,[role=progressbar]')]
    .some(visible);
  return out;
}"""

# Inputs that can be the list's filter: visible text-like inputs outside table rows and dialogs. Marked so that
# Playwright can address the chosen one without a guessed selector.
FIELDS = r"""() => {
  const norm = t => String(t ?? '').replace(/\s+/g, ' ').trim();
  const visible = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  document.querySelectorAll('[data-netcore-lookup]').forEach(e => e.removeAttribute('data-netcore-lookup'));
  const inputs = [...document.querySelectorAll('input,[role=searchbox],[role=combobox]')].filter(e => visible(e) &&
    !e.disabled && !e.readOnly && !e.closest('tr,[role=row],mat-row,[role=dialog],mat-dialog-container') &&
    (!e.type || ['text', 'search'].includes(e.type)));
  const label = e => norm(e.getAttribute('placeholder') || e.getAttribute('aria-label') || e.getAttribute('title') ||
    (e.labels && e.labels[0] && e.labels[0].innerText) || '').slice(0, 60);
  const searchy = inputs.filter(e => e.type === 'search' || e.getAttribute('role') === 'searchbox' ||
    /search|campaign name/i.test(label(e)));
  const chosen = searchy.length === 1 ? searchy[0] : (searchy.length === 0 && inputs.length === 1 ? inputs[0] : null);
  if (chosen) chosen.setAttribute('data-netcore-lookup', 'field');
  return {inputs: inputs.map(label), searchy: searchy.length, chosen: !!chosen,
          basis: !chosen ? null : searchy.length === 1 ? 'search_label' : 'only_input'};
}"""

TRIGGERS = r"""() => {
  const norm = t => String(t ?? '').replace(/\s+/g, ' ').trim();
  const visible = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const name = e => norm(e.getAttribute('aria-label') || e.getAttribute('title') || e.innerText);
  const icon = e => [...e.querySelectorAll('mat-icon,.material-icons,i,svg,use,[data-icon]')].some(i =>
    /^search$/i.test(norm(i.getAttribute('data-icon') || i.innerText)) || i.matches('.fa-search,.icon-search,.search-icon') ||
    /#search$/.test(i.getAttribute('href') || ''));
  document.querySelectorAll('[data-netcore-lookup=trigger]').forEach(e => e.removeAttribute('data-netcore-lookup'));
  const triggers = [...document.querySelectorAll('button,[role=button]')].filter(e => visible(e) &&
    !e.closest('tr,[role=row],mat-row,[role=dialog]') && (/^search\b/i.test(name(e)) || icon(e)));
  if (triggers.length === 1) triggers[0].setAttribute('data-netcore-lookup', 'trigger');
  return triggers.length;
}"""

# The list's Drafts tab and next-page control: filters and paging of the list only.
DRAFTS_TAB = r"""() => {
  const norm = t => String(t ?? '').replace(/\s+/g, ' ').trim();
  document.querySelectorAll('[data-netcore-lookup=tab]').forEach(e => e.removeAttribute('data-netcore-lookup'));
  const tabs = [...document.querySelectorAll('[role=tab]')].filter(e => /^drafts\b/i.test(norm(e.innerText)));
  if (tabs.length === 1) tabs[0].setAttribute('data-netcore-lookup', 'tab');
  const on = e => !!e && (e.getAttribute('aria-selected') === 'true' || /(^|[\s-])(active|selected)\b/i.test(e.className || '')
    || !!e.closest('[aria-selected=true],.active,.selected,.mat-mdc-tab-label-active,.mat-tab-label-active'));
  return {count: tabs.length, selected: tabs.length === 1 && on(tabs[0])};
}"""

NEXT_PAGE = r"""() => {
  const norm = t => String(t ?? '').replace(/\s+/g, ' ').trim();
  const visible = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  document.querySelectorAll('[data-netcore-lookup=next]').forEach(e => e.removeAttribute('data-netcore-lookup'));
  const name = e => norm(e.getAttribute('aria-label') || e.getAttribute('title') || e.innerText);
  const next = [...document.querySelectorAll('button,[role=button],a')].filter(e => visible(e) &&
    !e.closest('tbody,tr,[role=row],mat-row,[role=dialog]') &&
    (/^next( page)?$/i.test(name(e)) || e.matches('.mat-paginator-navigation-next,.mat-mdc-paginator-navigation-next')));
  if (next.length !== 1) return {count: next.length, enabled: false};
  const e = next[0];
  const enabled = !e.disabled && e.getAttribute('aria-disabled') !== 'true' && !e.classList.contains('disabled');
  if (enabled) e.setAttribute('data-netcore-lookup', 'next');
  return {count: 1, enabled};
}"""

# A hash of the list's rows: shows that the list changed, without returning any of its text.
ROWS_HASH = r"""() => { let h = 0; const t = [...document.querySelectorAll('tbody,[role=rowgroup],mat-table')]
  .map(e => e.innerText).join('|'); for (let i = 0; i < t.length; i++) h = (h * 31 + t.charCodeAt(i)) | 0; return h; }"""

# The first row's shape without its content: how many cells, and what each holds, so that a later
# correction knows where the ID and status columns are.
ROW_SHAPE = r"""() => {
  const norm = t => String(t ?? '').replace(/\s+/g, ' ').trim();
  const row = [...document.querySelectorAll('tbody tr,[role=row],mat-row')].find(r =>
    r.querySelector('td,[role=cell],[role=gridcell],mat-cell'));
  if (!row) return null;
  const kind = t => !t ? 'empty' : /^\d{3,}$/.test(t) ? 'number' : /^\d|\d{4}|am|pm/i.test(t) && /\d/.test(t) ? 'date_or_mixed'
    : /^(draft|sent|scheduled|suspended|running|failed|active|completed|paused)$/i.test(t) ? 'status:' + t.toLowerCase()
    : /^(whatsapp|sms|rcs|email|push)$/i.test(t) ? 'channel:' + t.toLowerCase() : 'text';
  return [...row.querySelectorAll('td,[role=cell],[role=gridcell],mat-cell')].map(c => kind(norm(c.innerText)));
}"""

# The page's shape, UI labels only (no row content), for correcting the tool if it still cannot search.
SHAPE = r"""() => {
  const norm = t => String(t ?? '').replace(/\s+/g, ' ').trim();
  const visible = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const outside = e => !e.closest('tbody,tr,[role=row],mat-row,[role=dialog]');
  const labels = sel => [...new Set([...document.querySelectorAll(sel)].filter(e => visible(e) && outside(e))
    .map(e => norm(e.getAttribute('aria-label') || e.getAttribute('title') || e.innerText).slice(0, 40))
    .filter(Boolean))].slice(0, 40);
  return {url_path: location.pathname.replace(/\d+/g, '#'),
          headings: labels('h1,h2,h3,[role=heading]'), tabs: labels('[role=tab]'),
          buttons: labels('button,[role=button]'),
          headers: labels('thead th,[role=columnheader],mat-header-cell'),
          inputs: [...document.querySelectorAll('input')].filter(visible).length,
          frames: [...document.querySelectorAll('iframe')].filter(visible).length};
}"""


def wait_rows(page, name, seconds):
    found, deadline = None, monotonic() + seconds
    while monotonic() < deadline:
        found = page.evaluate(READ, name)
        if found["matches"] or found["no_results"] or (found["rows"] and not found["busy"]):
            break
        sleep(1)
    return found


def blocked_reason(error):
    """Playwright's reason a click did not land, and what lay over the control (tag, id, classes only)."""
    import re

    text = str(error)
    for words, name in (("intercepts pointer events", "intercepted"), ("not visible", "not_visible"),
                        ("not stable", "not_stable"), ("outside of the viewport", "outside_viewport"),
                        ("not enabled", "not_enabled")):
        if words in text:
            break
    else:
        name = "other"
    over = re.findall(r"(?m)^\s*(?:-\s*)?<([a-z][\w-]*)([^>\r\n]*)>[^\r\n]*intercepts pointer events", text)
    if not over:
        return name
    tag, attributes = over[-1]
    ident = re.search(r'\sid="([A-Za-z_][A-Za-z0-9_-]{0,59})"', attributes)
    classes = re.search(r'\sclass="([^"]*)"', attributes)
    safe = [c for c in (classes[1].split() if classes else ()) if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,59}", c)][:4]
    return name + ":" + tag + (f"#{ident[1]}" if ident else "") + "".join(f".{c}" for c in safe)


def dismiss_known(page):
    """The 'Dropped events detected' notice, closed with its own DISMISS button (as the script does)."""
    import re

    title = page.get_by_text(re.compile(r"^Action required: Dropped events detected$", re.I)).filter(visible=True)
    button = page.get_by_role("button", name=re.compile(r"^DISMISS$", re.I)).filter(visible=True)
    if title.count() and button.count() == 1:
        button.click(timeout=5000)
        page.wait_for_timeout(800)
        return True
    return False


def click(page, selector, dismiss, report):
    """A list control (tab or next page): clicked; if something lies over it, the known popups are dismissed and it
    is tried again; if it is still covered, the click event goes to that control itself. Used only for the list's
    own tab and paging controls, which filter and page the list and change nothing."""
    from playwright.sync_api import TimeoutError as Blocked

    reasons = report.setdefault("blocked", [])
    try:
        page.locator(selector).click(timeout=5000)
        return
    except Blocked as error:
        reasons.append(blocked_reason(error))
    if dismiss:
        dismiss()
    try:
        page.locator(selector).click(timeout=5000)
        return
    except Blocked as error:
        reasons.append(blocked_reason(error))
    page.locator(selector).dispatch_event("click")
    report["dispatched_clicks"] = report.get("dispatched_clicks", 0) + 1


def inspect_list(page, name, *, settle=20, search_wait=30, max_pages=15, report=None, dismiss=None):
    """Fills report as it goes, so that a failure still shows how far it got (report["step"])."""
    report = {} if report is None else report
    report.update(name=name, first_page=None, search=None, matches=[], exact_matches=0)
    report["step"] = "read_first_page"
    if dismiss:
        dismiss()
    first = wait_rows(page, name, settle)
    report["first_page"] = {k: first[k] for k in ("tables", "rows", "no_results", "busy")}
    if first["matches"]:
        report.update(search="not_needed", matches=first["matches"], exact_matches=len(first["matches"]),
                      found_on="first_page", step="done")
        return report
    fields = page.evaluate(FIELDS)
    if not fields["chosen"]:
        triggers = page.evaluate(TRIGGERS)
        report["search_triggers"] = triggers
        if triggers == 1:
            report["step"] = "reveal_search"
            click(page, "[data-netcore-lookup=trigger]", dismiss, report)   # reveals the filter; changes nothing
            page.wait_for_timeout(800)
            fields = page.evaluate(FIELDS)
    report["search_fields"] = fields
    if not fields["chosen"]:
        report["search"] = "no_unique_field"
        report["row_shape"] = page.evaluate(ROW_SHAPE)
        return drafts_pages(page, name, report, max_pages=max_pages, settle=settle, dismiss=dismiss)
    report["step"] = "search"
    box = page.locator("[data-netcore-lookup=field]")
    box.fill(name)
    box.press("Enter")
    report["search"] = "typed"
    sleep(1.5)
    found = wait_rows(page, name, search_wait)
    report.update(matches=found["matches"], exact_matches=len(found["matches"]),
                  after_search={k: found[k] for k in ("tables", "rows", "no_results", "busy")},
                  search_value_kept=box.input_value() == name, found_on="search" if found["matches"] else None)
    if not found["matches"]:
        report["shape"] = page.evaluate(SHAPE)
    report["step"] = "done"
    return report


def drafts_pages(page, name, report, *, max_pages, settle, dismiss=None):
    """Without a search field: the Drafts tab, page by page, with the list's own controls."""
    tab = page.evaluate(DRAFTS_TAB)
    report["drafts_tab"] = tab["count"]
    if tab["count"] != 1:
        report["shape"] = page.evaluate(SHAPE)
        return report
    if not tab["selected"]:
        report["step"] = "open_drafts_tab"
        before = page.evaluate(ROWS_HASH)
        click(page, "[data-netcore-lookup=tab]", dismiss, report)
        sleep(2.5)
        report["drafts_rows_changed"] = page.evaluate(ROWS_HASH) != before
        if not (page.evaluate(DRAFTS_TAB)["selected"] or report["drafts_rows_changed"]):
            report["drafts_tab_selected"] = False
            report["shape"] = page.evaluate(SHAPE)
            return report
        report["drafts_tab_selected"] = True
    pages = []
    report["drafts_pages_read"], report["drafts_rows_read"] = 0, 0
    for number in range(1, max_pages + 1):
        report["step"] = f"read_drafts_page_{number}"
        found = wait_rows(page, name, settle)
        pages.append(found["rows"])
        report["drafts_pages_read"], report["drafts_rows_read"] = len(pages), sum(pages)
        if found["matches"]:
            report.update(matches=found["matches"], exact_matches=len(found["matches"]),
                          found_on=f"drafts_page_{number}")
            break
        pager = page.evaluate(NEXT_PAGE)
        if not pager["enabled"]:
            report["pager"] = pager
            break
        report["step"] = f"next_page_{number}"
        click(page, "[data-netcore-lookup=next]", dismiss, report)
        sleep(1.5)
    if not report["exact_matches"]:
        report["shape"] = page.evaluate(SHAPE)
    report["step"] = "done"
    return report


def main(name: str) -> int:
    sys.path.insert(0, "/opt/netcore/script")
    from playwright.sync_api import Error, TimeoutError, sync_playwright

    import netcore
    import run

    settings = run.load_settings(run.ENV_FILE)
    progress = netcore.Progress()
    report = {"name": name, "signed_in": False}
    code = 0
    try:
        with sync_playwright() as playwright, netcore.signed_in_campaigns(playwright, settings, progress) as (_, page):
            report["signed_in"] = True
            netcore.install_overlay_handlers(page, progress)
            dismissals = []

            def dismiss():
                found, blocker = netcore.dismiss_campaign_overlay(page, progress, monotonic() + 10)
                if blocker:
                    report.setdefault("overlay_blockers", []).append(blocker)
                dismissals.append((bool(found) and not blocker) or dismiss_known(page))

            sleep(3)
            try:
                inspect_list(page, name, report=report, dismiss=dismiss)
            finally:
                report["overlays_dismissed"] = sum(dismissals)
            if not report["exact_matches"]:
                code = 3
    except Exception as exc:  # noqa: BLE001 - reported by type and operation only
        report["error"] = type(exc).__name__
        report["op"] = progress.op
        code = 1
    report["login_submissions"] = progress.login_submissions
    print(json.dumps(report, indent=1))
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
