"""Authenticated start of the exploratory browser (explore.py --login).

Signs in with the script engine's own code: run.load_settings (the private runtime settings) and
netcore.login, both unchanged. Credentials are submitted once and never retried. Nothing here
prints or stores a credential, a page's full text or a raw Playwright error.
"""
from __future__ import annotations

import csv
import os
import re
import sys
from pathlib import Path

ENGINE_DIR = Path(os.environ.get("NETCORE_SCRIPT_DIR", "/opt/netcore/script"))

NETWORK_ERROR = re.compile(r"net::(ERR_[A-Z_]+)")
# Visible messages worth quoting when the sign-in fails; anything else on the page is not reported.
MESSAGE_JS = r"""
() => {
  const rx = /\b(invalid|incorrect|wrong|locked|blocked|disabled|denied|expired|unauthori[sz]ed|captcha|otp|verification|verify|attempts?|failed|failure|try again|does not (match|exist)|not found)\b/i;
  const found = [];
  for (const el of document.querySelectorAll('body *')) {
    if (['SCRIPT', 'STYLE', 'NOSCRIPT', 'OPTION'].includes(el.tagName)) continue;
    const own = [...el.childNodes].filter(n => n.nodeType === 3).map(n => n.nodeValue).join(' ').replace(/\s+/g, ' ').trim();
    if (own && own.length <= 200 && rx.test(own) && el.getClientRects().length
        && getComputedStyle(el).visibility !== 'hidden') found.push(own);
  }
  return [...new Set(found)].slice(0, 3);
}
"""
# Captured evidence: exploratory session 20261210-053344, capture 002.
LISTS_ROUTE = "/data/lists"
LISTS_PAGE = "nxt-lists-listing"


class LoginFailed(Exception):
    """The message is safe to print."""


def load_engine(directory: Path = ENGINE_DIR):
    """(netcore, run) modules of the script engine."""
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
    import netcore
    import run
    return netcore, run


def secrets_of(settings, tenant_pattern: str = "") -> list:
    """Values that must never reach the evidence. The account name is left out when it is part of
    the approved tenant address: it is then in every URL and not secret."""
    values = [settings.password, settings.username]
    if settings.account_name.lower() not in tenant_pattern.lower():
        values.append(settings.account_name)
    return [v.strip() for v in values if len(v.strip()) >= 3]


def redact(value, secrets):
    """Replace every secret in the strings of a JSON-like value."""
    if isinstance(value, str):
        for secret in secrets:
            value = re.sub(re.escape(secret), "<credential>", value, flags=re.IGNORECASE)
        return value
    if isinstance(value, dict):
        return {k: redact(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, secrets) for v in value]
    return value


def on_tenant(page, netcore) -> bool:
    return bool(netcore.TENANT_URL.search(page.url))


def sign_in(page, settings, netcore, describe_url, clean) -> None:
    """One sign-in. Returns when the approved tenant is verified; raises LoginFailed otherwise."""
    page.set_default_timeout(netcore.UI_TIMEOUT)
    page.set_default_navigation_timeout(netcore.NAVIGATION_TIMEOUT)
    progress = netcore.Progress()
    try:
        netcore.login(page, settings, progress)
    except Exception as exc:   # KeyboardInterrupt passes through
        try:
            verified = progress.last_verified_op == "login.submit" and on_tenant(page, netcore)
        except Exception:
            verified = False
        if verified:
            print("Signed in and tenant verified, but the Campaigns landing page was not recognised; continuing.",
                  flush=True)
            return
        raise LoginFailed(failure_reason(page, progress, exc, settings, netcore, describe_url, clean)) from None
    if not on_tenant(page, netcore):
        raise LoginFailed("the sign-in finished outside the approved tenant")


def failure_reason(page, progress, exc, settings, netcore, describe_url, clean) -> str:
    """Why the sign-in failed, from fixed wording, error codes and redacted page messages."""
    parts = [f"step: {progress.current}"]
    network = NETWORK_ERROR.search(str(exc))
    blocker = netcore.pointer_blocker(exc)
    if network:
        parts.append(f"network error {network[1]}")
    elif blocker:
        parts.append(f"control covered by {blocker}")
    elif isinstance(exc, AssertionError):
        parts.append("the page did not reach the expected state in time")
    else:
        parts.append(f"browser error {type(exc).__name__}")
    parts.append("credentials may have been submitted once; not retried" if progress.op == "login.submit"
                 else "credentials were not submitted")
    try:
        if page.is_closed():
            parts.append("the browser page was closed")
        else:
            secrets = secrets_of(settings)
            parts.append("page: " + str(redact(describe_url(page.url).get("url"), secrets)))
            if progress.op == "login.submit":
                shown = page.locator("form#loginForm").is_visible()
                parts.append("login form still shown" if shown else "login form no longer shown (another sign-in step?)")
            messages = [clean(redact(m, secrets), 160) for m in page.evaluate(MESSAGE_JS)]
            if messages:
                parts.append("page message: " + " | ".join(messages))
    except Exception as detail:   # the report must not fail because the page is unreadable
        parts.append(f"page state unreadable ({type(detail).__name__})")
    return "; ".join(parts)


def open_lists(page, netcore) -> str | None:
    """Open the lists page by its route. None when it is shown, otherwise why not."""
    from playwright.sync_api import Error

    try:
        page.goto(netcore.TENANT_ROOT + LISTS_ROUTE, wait_until="domcontentloaded")
        page.locator(LISTS_PAGE).wait_for(state="visible")
        return None if on_tenant(page, netcore) else "the lists route left the approved tenant"
    except Error as exc:
        return f"the lists page did not appear ({type(exc).__name__})"


def csv_values(path: Path) -> tuple[list, int]:
    """(cell values to keep out of the evidence, data rows). Values shorter than 3 characters are
    left out: replacing them would damage the capture and they identify nobody."""
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = [row for row in csv.reader(handle)][1:]
    rows = [row for row in rows if any(cell.strip() for cell in row)]
    return sorted({cell.strip() for row in rows for cell in row if len(cell.strip()) >= 3}, key=len, reverse=True), len(rows)


def redact_contacts(value, pattern):
    """Replace contact values standing on their own (not inside a longer word)."""
    if isinstance(value, str):
        return pattern.sub("<contact>", value)
    if isinstance(value, dict):
        return {k: redact_contacts(v, pattern) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_contacts(v, pattern) for v in value]
    return value


def contact_pattern(values):
    return re.compile("(?<![A-Za-z0-9])(?:" + "|".join(map(re.escape, values)) + ")(?![A-Za-z0-9])",
                      re.IGNORECASE) if values else None
