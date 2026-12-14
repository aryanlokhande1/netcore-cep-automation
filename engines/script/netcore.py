import json
import os
import re
import sys
import zipfile
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from playwright.sync_api import Error, Locator, Page, TimeoutError, expect, sync_playwright

if TYPE_CHECKING:
    from run import Settings


TENANT_URL = re.compile(r"^https://tprappin2r\.netcoresmartech\.com/bajajfinservmarket/")
START_TITLE = "How would you like to start?"
ENGAGE_TITLE = "How do you want to engage with your users?"
UI_TIMEOUT = 15_000
NAVIGATION_TIMEOUT = 30_000
CREATE_CLICK_ATTEMPT = 750
CAMPAIGN_OVERLAYS = (
    ("Dropped events detected", r"^Action required: Dropped events detected$", r"^DISMISS$"),
    ("ZENO walkthrough", r"^(?!Ask ZENO$).*\bZENO\b", r"^Okay, Got it$"),
)
# Known application popups that may appear at any point of campaign creation
# (agent evidence: rcs/surface.py "Important Update" banner close).
WORKFLOW_OVERLAYS = CAMPAIGN_OVERLAYS + (
    ("Important Update", r"^Important Update$",
     r"^(?:(?:close|dismiss)(?: banner| notification| important update)?|x|×|✕)$"),
)
# Live 20261207-123359 (RCS Setup): the "Important Update" notice is a Smartech sticky web
# message, not page markup: div#st_notification_sticky > iframe.st_preview_frame_sticky (same
# origin, fixed, full width, 100 px high), lying over the header Next Step. Its text is inside the
# iframe and its only close control is <a id="smt-close-icon">X</a> (no href, so not a button),
# which is why the main-frame Important Update handler above never matches it.
WEB_MESSAGE_HOST = "#st_notification_sticky"
WEB_MESSAGE_FRAME = f"{WEB_MESSAGE_HOST} iframe.st_preview_frame_sticky"
WEB_MESSAGE_TITLE = re.compile(r"^\W*Important Update$", re.IGNORECASE)
WEB_MESSAGE_CLOSE = re.compile(r"^\s*(?:x|×|✕)\s*$", re.IGNORECASE)
TENANT_ROOT = "https://tprappin2r.netcoresmartech.com/bajajfinservmarket/admin/index.php"
SECRET_HEADERS = {"cookie", "set-cookie", "authorization", "proxy-authorization", "x-csrf-token", "x-xsrf-token"}


class CreateBlocked(Exception):
    pass


class LandingUnavailable(Exception):
    """Signed in, but the Campaigns page was not shown. reason: the landing check that failed."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"the Campaigns page was not verified after sign-in: {reason}")


class AuthenticationNotVerified(Exception):
    """The credentials were submitted, but nothing proves a signed-in session. Never retried."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"the signed-in session was not verified, not retried: {reason}")


# Campaign stages whose whole-stage verification ("<stage>.readback", "preview.verify") marks the
# stage as verified in the execution result.
CAMPAIGN_STAGES = ("setup", "audience", "content", "schedule", "preview")
# A campaign id as Netcore shows it in a URL query or a Preview row. The format is not assumed
# (numeric in agent evidence); anything else is recorded as invalid, never used.
CAMPAIGN_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")


class CampaignIdentity:
    """Campaign id observations from application evidence only; nothing is inferred.

    Sources:
      after_first_save  the page URL once the first Next Step (which saves the draft) is verified.
                        Live evidence of whether Netcore exposes the id there is not available:
                        only an "id" query value is accepted, and the query key names are recorded.
      preview_route     the "id" query value of the verified Preview URL (?channel=..&id=..; live
                        verified for WhatsApp, RCS and SMS).
      preview_row       a "Campaign ID:" row on the Preview page, when Netcore displays one.
    Verification:
      verified     at least two independent sources agree and the Preview campaign name matched;
      observed     exactly one source and the Preview campaign name matched (single source);
      unverified   an id was seen but the Preview identity checks did not pass or did not run;
      conflict     sources disagree, or one source shows several ids;
      unavailable  no id was observed.
    Only "verified" sets "id"; otherwise the seen value (if any) is "observed_id"."""

    def __init__(self) -> None:
        self.sources: dict[str, dict] = {}
        self.name_matched: bool | None = None

    def observe(self, source: str, values: list[str] | None, **facts: object) -> dict:
        """Record one observation: values are the raw candidates read for this source."""
        values = list(dict.fromkeys(values or []))
        valid = [v for v in values if CAMPAIGN_ID.fullmatch(v)]
        if not values:
            entry = {"status": "not_exposed", "id": None}
        elif len(values) > 1:
            entry = {"status": "ambiguous", "id": None, "count": len(values)}
        elif not valid:
            entry = {"status": "invalid", "id": None}
        else:
            entry = {"status": "observed", "id": valid[0]}
        entry.update(facts)
        self.sources[source] = entry
        return entry

    def ids(self) -> set[str]:
        return {s["id"] for s in self.sources.values() if s["status"] == "observed"}

    def verification(self) -> str:
        if any(s["status"] == "ambiguous" for s in self.sources.values()) or len(self.ids()) > 1:
            return "conflict"
        observed = [s for s in self.sources.values() if s["status"] == "observed"]
        if not observed:
            return "unavailable"
        if self.name_matched is not True:
            return "unverified"
        return "verified" if len(observed) >= 2 else "observed"

    def conflict_at_preview(self) -> bool:
        """Both Preview-page sources disagree, or one is ambiguous. Only this stops the run: the
        meaning of an "id" on the earlier create URL has no live evidence, so a disagreement
        involving after_first_save is reported (verification "conflict") without failing the run."""
        preview = [self.sources[name] for name in ("preview_route", "preview_row") if name in self.sources]
        ids = {s["id"] for s in preview if s["status"] == "observed"}
        return any(s["status"] == "ambiguous" for s in preview) or len(ids) > 1

    def summary(self) -> dict:
        status = self.verification()
        seen = next(iter(self.ids())) if len(self.ids()) == 1 else None
        return {"id": seen if status == "verified" else None, "verification": status,
                "observed_id": seen if status in ("observed", "unverified") else None,
                "name_matched_at_preview": self.name_matched,
                "sources": {name: dict(entry) for name, entry in self.sources.items()}}


class Progress:
    """Console progress plus an optional JSONL operation trace.

    Trace lines hold operation ids, timings and sanitized facts (booleans,
    counts, action taken). Callers must never put payload values,
    credentials or raw Playwright errors into facts.

    Execution tracing: every line carries a monotonic "seq"; operations named "<stage>.<field>"
    carry their stage; verified operation ids are kept in completed_ops and last_verified_op.
    action() brackets each mutating dispatch with action_boundary / action_outcome events so a
    failure can be classified as before dispatch, after dispatch, or dispatch uncertain.
    """

    current = "validate inputs"
    last_verified = "validate inputs"

    def __init__(self, events_path: Path | None = None, run_id: str | None = None,
                 run_dir: Path | None = None) -> None:
        self.run_id = run_id
        self.run_dir = run_dir
        self._events = events_path.open("a", encoding="utf-8") if events_path else None
        self._started = monotonic()
        self.seq = 0
        self.stage: str | None = None
        self.op: str | None = None            # operation in progress (None between operations)
        self.op_actions: list[dict] = []      # actions dispatched by that operation
        self.actions: list[dict] = []         # every action of the run, in order
        self.completed_ops: list[str] = []
        self.last_verified_op: str | None = None
        self.verified_stages: list[str] = []
        self.campaign = CampaignIdentity()
        self.preview: dict | None = None      # Preview field verdicts (field names only)
        self.failure: dict | None = None
        self.login_submissions = 0
        self.browser_attempts: list[dict] = []   # one entry per browser started for the sign-in

    @property
    def last_verified_stage(self) -> str | None:
        return self.verified_stages[-1] if self.verified_stages else None

    def record(self, event: str, **facts: object) -> int:
        self.seq += 1
        if not self._events:
            return self.seq
        line = {
            "seq": self.seq,
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "run": self.run_id,
            "elapsed_ms": int((monotonic() - self._started) * 1000),
            "event": event,
            **facts,
        }
        self._events.write(json.dumps(line, default=str) + "\n")
        self._events.flush()
        return self.seq

    @contextmanager
    def step(self, name: str, op: str | None = None) -> Iterator[dict]:
        """Run one verified step; the body may add sanitized facts to the yielded dict."""
        self.current = name
        facts: dict = {}
        start = monotonic()
        operation = op or name
        stage = {"stage": op.split(".")[0]} if op and "." in op else {}
        if stage:
            self.stage = stage["stage"]
        self.op, self.op_actions = operation, []
        self.record("op_start", op=operation, **stage)
        try:
            yield facts
        except BaseException as exc:
            for action in self.op_actions:
                if action["dispatch"] != "not_dispatched":
                    action["verified"] = False
            self.record("op_failed", op=operation, **stage, error=type(exc).__name__,
                        ms=int((monotonic() - start) * 1000), last_verified_op=self.last_verified_op, **facts)
            raise
        for action in self.op_actions:
            action["verified"] = True
        self.last_verified = name
        if op:
            self.last_verified_op = op
            self.completed_ops.append(op)
            stage_name = op.split(".")[0]
            if stage_name in CAMPAIGN_STAGES and op in (f"{stage_name}.readback", "preview.verify"):
                self.verified_stages.append(stage_name)
        self.op, self.op_actions = None, []
        self.record("op_verified", op=operation, **stage, ms=int((monotonic() - start) * 1000), **facts)
        print(f"Verified: {name}" + (f" [{facts['action']}]" if "action" in facts else ""), flush=True)

    @contextmanager
    def action(self, action: str, persistence: str) -> Iterator[dict]:
        """Bracket one mutating dispatch (a click, fill or select that changes state).

        persistence: "server" (saves the Netcore draft: Next Step, Save and Preview), "form"
        (changes unsaved form state) or "navigation" (opens the create route).
        The boundary is recorded before the call. If the call raises, the dispatch is
        "uncertain": Playwright may have delivered the input before the error (for example a
        click that times out waiting for the navigation it started), so it is never treated as
        not dispatched. The operation's verification later sets "verified"."""
        entry = {"op": self.op, "stage": self.stage, "action": action, "persistence": persistence,
                 "dispatch": "pending", "verified": None, "outcome_seq": None, "error": None}
        entry["boundary_seq"] = self.record("action_boundary", op=self.op, stage=self.stage, action=action,
                                            persistence=persistence)
        self.actions.append(entry)
        self.op_actions.append(entry)
        try:
            yield entry
        except BaseException as exc:
            entry["dispatch"], entry["error"] = "uncertain", type(exc).__name__
            entry["outcome_seq"] = self.record("action_outcome", op=self.op, action=action, dispatch="uncertain",
                                               error=type(exc).__name__)
            raise
        entry["dispatch"] = "dispatched"
        entry["outcome_seq"] = self.record("action_outcome", op=self.op, action=action, dispatch="dispatched")

    def classify(self, kind: str) -> str:
        """kind: "uncertain" (UncertainOutcome), "interrupted" or "failed"."""
        if kind in ("uncertain", "interrupted"):
            return "outcome_uncertain" if kind == "uncertain" else "interrupted"
        if any(a["dispatch"] == "uncertain" for a in self.op_actions):
            return "dispatch_uncertain"
        return "after_dispatch" if self.op_actions else "before_dispatch"

    def report_failure(self, reason: str, kind: str = "failed", error: str | None = None) -> None:
        classification = self.classify(kind)
        self.failure = {"classification": classification, "reason": reason, "error_type": error,
                        "stage": self.stage, "op": self.op, "step": self.current}
        self.record("run_failed", step=self.current, reason=reason, last_verified=self.last_verified,
                    stage=self.stage, op=self.op, last_verified_op=self.last_verified_op,
                    classification=classification)
        print(
            f"Failed step: {self.current} ({reason}). Last verified step: {self.last_verified}.",
            file=sys.stderr,
        )

    def close(self) -> None:
        if self._events:
            self._events.close()
            self._events = None


class InducedFailure(Exception):
    """A test failure the operator asked for. It is named as such in the result, never a natural failure."""


def induced_failure(progress: Progress, payload: dict) -> None:
    """Acceptance test of the agent fallback: NETCORE_INDUCED_FAILURE, set to one exact campaign name, fails that
    campaign's run on the open Setup form, before anything is entered or saved. Any other campaign is unaffected."""
    wanted = os.environ.get("NETCORE_INDUCED_FAILURE")
    if wanted and payload.get("campaign_name") == wanted:
        with progress.step("induced test failure, before any input", op="setup.induced_failure"):
            raise InducedFailure("induced by NETCORE_INDUCED_FAILURE for this campaign name")


def header_create(page: Page) -> Locator:
    return page.locator(".nxt-ia-header-sticky").get_by_role("button", name="CREATE", exact=True)


def overlay_scope(page: Page, title: Locator, action: Locator) -> Locator | None:
    dialogs = page.locator("dialog, [role=dialog], [role=alertdialog]").filter(
        has=title, visible=True
    ).filter(has=action)
    if dialogs.count() == 1:
        return dialogs

    # A walkthrough can use custom markup without a dialog role.
    scopes = []
    for button in action.all():
        ancestors = button.locator(
            "xpath=ancestor::*[position() <= 8]"
            "[not(self::html or self::body or self::main or self::header or self::nav)]"
        ).filter(has=title, visible=True)
        if ancestors.count():
            scopes.append(ancestors.last)
    if len(scopes) > 1:
        raise CreateBlocked("more than one visible overlay matches the known title and button")
    return scopes[0] if scopes else None


def milliseconds_left(deadline: float) -> int:
    return max(0, int((deadline - monotonic()) * 1000))


def pointer_blocker(error: TimeoutError) -> str | None:
    # Keep raw Playwright errors and page text out of operator logs.
    matches = re.findall(
        r"(?m)^\s*(?:-\s*)?<([a-z][\w-]*)([^>\r\n]*)>[^\r\n]*intercepts pointer events",
        str(error),
    )
    if not matches:
        return None
    tag, attributes = matches[-1]
    identifier = re.search(r'\sid="([A-Za-z_][A-Za-z0-9_-]{0,59})"', attributes)
    classes = re.search(r'\sclass="([^"]*)"', attributes)
    safe_classes = [
        name for name in (classes[1].split() if classes else ())
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,59}", name)
    ][:4]
    return tag + (f"#{identifier[1]}" if identifier else "") + "".join(
        f".{name}" for name in safe_classes
    )


def dismiss_campaign_overlay(
    page: Page, progress: Progress, deadline: float
) -> tuple[bool, str | None]:
    pending = None
    for name, title_pattern, action_pattern in CAMPAIGN_OVERLAYS:
        title = page.get_by_text(re.compile(title_pattern, re.IGNORECASE)).filter(visible=True)
        action_name = re.compile(action_pattern, re.IGNORECASE)
        action = page.get_by_role("button", name=action_name).filter(visible=True)
        if not title.count() or not action.count():
            continue
        scope = overlay_scope(page, title, action)
        if scope is None:
            continue
        button = scope.get_by_role("button", name=action_name).filter(visible=True)
        try:
            # Check both known controls when one overlay sits in front of the other.
            button.click(trial=True, timeout=max(1, min(250, milliseconds_left(deadline))))
        except TimeoutError as exc:
            pending = pointer_blocker(exc) or f"the {name} overlay"
            continue
        with progress.step(f"dismiss the {name} overlay and verify it closes"):
            # Keep a reference to this container so removing just its button
            # cannot satisfy the close check.
            container = scope.element_handle(timeout=max(1, milliseconds_left(deadline)))
            button.click(timeout=max(1, milliseconds_left(deadline)))
            try:
                container.wait_for_element_state(
                    "hidden", timeout=max(1, milliseconds_left(deadline))
                )
            except TimeoutError:
                raise CreateBlocked(
                    f"the {name} overlay remained visible after its button was clicked"
                ) from None
        return True, None
    return pending is not None, pending


def click_campaign_create(
    page: Page, drawer_title: Locator, progress: Progress, timeout: int = UI_TIMEOUT
) -> None:
    deadline = monotonic() + timeout / 1000
    blocker = None
    while milliseconds_left(deadline):
        progress.current = "click the Campaigns header CREATE button"
        overlay_found, overlay_blocker = dismiss_campaign_overlay(page, progress, deadline)
        if overlay_found:
            blocker = overlay_blocker
            continue
        remaining = milliseconds_left(deadline)
        if not remaining:
            break
        try:
            header_create(page).click(timeout=min(CREATE_CLICK_ATTEMPT, remaining))
        except TimeoutError as exc:
            if drawer_title.is_visible():
                return
            blocker = pointer_blocker(exc) or blocker
        else:
            return
    progress.current = "click the Campaigns header CREATE button"
    reason = f"last observed blocker was {blocker}" if blocker else (
        "CREATE did not become actionable and Playwright did not identify a pointer blocker"
    )
    raise CreateBlocked(reason)


def authenticate(page: Page, settings: "Settings", progress: Progress) -> None:
    """Submit the credentials once and verify the approved tenant URL."""
    form = page.locator("form#loginForm")
    account = form.locator("#accountName")
    username = form.locator("#userName")
    password = form.locator("#password")
    submit = form.get_by_role("button", name="Login", exact=True).and_(
        form.locator("button#btnLogin")
    )

    with progress.step("open the Netcore password login form", op="login.form"):
        page.goto(settings.login_url, wait_until="domcontentloaded")
        for control in (account, username, password, submit):
            expect(control).to_be_visible(timeout=UI_TIMEOUT)

    with progress.step("sign in and verify the approved tenant URL", op="login.submit"):
        account.fill(settings.account_name)
        username.fill(settings.username)
        password.fill(settings.password)
        progress.login_submissions += 1
        progress.record("credentials_submitted", count=progress.login_submissions)
        submit.click()
        expect(page).to_have_url(TENANT_URL, timeout=NAVIGATION_TIMEOUT)


def verify_campaigns_heading(page: Page) -> None:
    title = page.locator("nxt-list .nxt-listing-title")
    expect(title).to_have_text("Campaigns", timeout=UI_TIMEOUT)
    expect(title).to_be_visible(timeout=UI_TIMEOUT)


def verify_campaigns_create(page: Page) -> None:
    expect(header_create(page)).to_be_visible(timeout=UI_TIMEOUT)


def login(page: Page, settings: "Settings", progress: Progress) -> None:
    """Sign in once, without recovery (the segment module, the exploration browser and verify-setup)."""
    authenticate(page, settings, progress)
    with progress.step("verify the Campaigns page and header CREATE button", op="login.campaigns"):
        verify_campaigns_heading(page)
        verify_campaigns_create(page)


# --- Campaign sign-in with recovery. Netcore sometimes shows another page than Campaigns after sign-in
# (live 20261211-055542). A campaign run then opens Campaigns by its URL and, if that fails and the limits
# below allow it, signs in again in a fresh browser.
BROWSERS_SETTING = "NETCORE_MAX_BROWSER_ATTEMPTS"
SUBMISSIONS_SETTING = "NETCORE_MAX_CREDENTIAL_SUBMISSIONS"
CAMPAIGNS_PAGE = TENANT_ROOT + "/campaign/unified"
CAMPAIGNS_URL = re.compile("^" + re.escape(CAMPAIGNS_PAGE) + r"/?(?:[?#]|$)")


def recovery_limits() -> tuple[int, int]:
    """(browsers, credential submissions) one run may use. A fresh browser needs one of each."""
    def limit(name: str, default: str) -> int:
        value = os.environ.get(name, default)
        return min(max(int(value), 1), 3) if re.fullmatch(r"[0-9]{1,4}", value) else 1   # bad value: no repeat
    return limit(BROWSERS_SETTING, "3"), limit(SUBMISSIONS_SETTING, "1")


LANDING_CHECKS = (
    ("unexpected_landing_page", lambda page: expect(page).to_have_url(CAMPAIGNS_URL, timeout=UI_TIMEOUT)),
    ("campaigns_heading_missing", verify_campaigns_heading),
    ("create_button_missing", verify_campaigns_create),
)
# Only fixed flags and counts leave the page, never its text. Without the application header any
# sign-in message counts; with it, only alerts do (campaign names may mention OTP, for example).
LANDING_EVIDENCE_JS = r"""
() => {
  const all = s => [...document.querySelectorAll(s)];
  const visible = e => e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
  const seen = s => all(s).some(visible);
  const refusal = /captcha|one[- ]time (password|code|pin)|\botp\b|verification code|verify (your|you|it)|two[- ](factor|step)|multi[- ]factor|\bmfa\b|session (has |is |was )?(expired|timed out|invalid)|(account|user).{0,30}(locked|disabled|suspended|restricted|blocked)|access denied|permission denied|not authori[sz]ed|unauthori[sz]ed|forbidden|too many|(invalid|incorrect|wrong) (credentials|password|user)|(login|sign[- ]?in|authentication) failed|already (logged|signed) in/i;
  const header = seen('.nxt-ia-header-sticky');
  const text = header ? all('[role=alert], .alert, .error').filter(visible).map(e => e.textContent).join('\n')
                      : (document.body ? document.body.innerText : '');
  const titles = all('nxt-list .nxt-listing-title');
  const creates = all('.nxt-ia-header-sticky button').filter(b => b.textContent.trim().toUpperCase() === 'CREATE');
  return {
    ready_state: document.readyState, app_header: header,
    signed_in: seen('.nxt-ia-header-sticky button, .nxt-ia-header-sticky a'),
    heading_count: titles.length, heading_is_campaigns: titles.some(t => t.textContent.trim() === 'Campaigns'),
    create_count: creates.length, create_visible: creates.some(visible),
    create_hidden_from_roles: creates.some(b => b.closest('[aria-hidden=true], [inert]') !== null),
    dialog_count: all('dialog, [role=dialog], [role=alertdialog], .cdk-overlay-pane').filter(visible).length,
    login_form: seen('#loginForm, input[type=password]'),
    challenge: seen('iframe[src*=captcha i], iframe[title*=captcha i], input[autocomplete=one-time-code], input[name=otp i], input[id=otp i]'),
    refusal_text: refusal.test(text.slice(0, 65536)),
  };
}
"""


def sanitized_url(url: str) -> str | None:
    """Host and path only. The path is kept only inside the approved tenant, without identifiers."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme != "https" or not host:
        return None
    if not TENANT_URL.match(url):
        return host
    return host + "/".join(segment if re.fullmatch(r"[A-Za-z_.-]{0,40}", segment) else "[id]"
                           for segment in parts.path.split("/"))


def landing_evidence(page: Page) -> dict | None:
    """Sanitized facts about the page shown, or None when it cannot be read."""
    try:
        # Unlike evaluate(), this cannot wait forever on a page that does not respond.
        return page.wait_for_function(LANDING_EVIDENCE_JS, timeout=UI_TIMEOUT, polling=100).json_value()
    except Error:
        return None


def require_authenticated(page: Page, progress: Progress, landing: str) -> None:
    """Positive proof of a signed-in session: the application's own header with its controls, in the approved
    tenant, and no sign-in form or challenge. Anything less raises AuthenticationNotVerified."""
    with progress.step("verify the signed-in session", op="login.session"):
        evidence = landing_evidence(page)
        if not TENANT_URL.match(page.url):
            problem = "left_approved_tenant"
        elif evidence is None:
            problem = "page_unreadable"
        elif evidence["login_form"]:
            problem = "login_page_shown"
        elif evidence["challenge"] or evidence["refusal_text"]:
            problem = "security_challenge"
        elif not evidence["signed_in"]:
            problem = "no_authenticated_session_shown"
        else:
            problem = None
        progress.record("landing_evidence", reason=landing, authentication_problem=problem,
                        landing_url=sanitized_url(page.url), **(evidence or {"unreadable": True}))
        if problem:
            raise AuthenticationNotVerified(problem)


def failed_landing_check(page: Page, progress: Progress) -> str | None:
    """Check the Campaigns page by its URL, heading and CREATE button. None when all hold.

    A known popup hides the page from role lookups, so it is dismissed and the checks repeated."""
    for popups_left in range(len(CAMPAIGN_OVERLAYS), -1, -1):
        reason = None
        try:
            with progress.step("verify the Campaigns page and header CREATE button", op="login.campaigns") as facts:
                for reason, check in LANDING_CHECKS:
                    facts["check"] = reason
                    check(page)
                del facts["check"]
                return None
        except (AssertionError, Error):
            pass
        if reason == "unexpected_landing_page" or not popups_left:
            break                                # a popup does not change the URL
        try:
            found, blocker = dismiss_campaign_overlay(page, progress, monotonic() + UI_TIMEOUT / 1000)
        except (CreateBlocked, Error):
            break
        if not found or blocker:
            break
    return reason


def verify_campaigns_landing(page: Page, progress: Progress, attempt: dict) -> None:
    """Verify the Campaigns page; from another page of a proven session, open it by its URL once.

    Raises LandingUnavailable, or AuthenticationNotVerified when the session itself is in doubt."""
    reason = failed_landing_check(page, progress)
    if reason is None:
        return
    attempt["landing_url"], attempt["reason"] = sanitized_url(page.url), reason
    require_authenticated(page, progress, reason)
    progress.record("direct_navigation")
    try:                                         # a read: it changes nothing in Netcore
        page.goto(CAMPAIGNS_PAGE, wait_until="domcontentloaded")
    except Error:
        pass                                     # the checks decide
    still = failed_landing_check(page, progress)
    attempt["direct_navigation"] = "failed" if still else "succeeded"
    if still:
        require_authenticated(page, progress, still)
        with progress.step("verify the Campaigns page and header CREATE button", op="login.campaigns"):
            raise LandingUnavailable(reason)


@contextmanager
def browser_attempt(progress: Progress, number: int) -> Iterator[dict]:
    """Record one browser's sign-in: where it ended, why, and how long it took."""
    entry = {"attempt": number, "outcome": "started", "reason": None, "landing_url": None,
             "direct_navigation": None, "duration_ms": None}
    progress.browser_attempts.append(entry)
    progress.record("browser_attempt_started", attempt=number)
    start = monotonic()
    try:
        yield entry
        entry["outcome"] = "landing_verified"
    except LandingUnavailable as exc:
        entry["outcome"], entry["reason"] = "landing_unavailable", exc.reason
        raise
    except AuthenticationNotVerified as exc:
        entry["outcome"], entry["reason"] = "authentication_not_verified", exc.reason
        raise
    except BaseException as exc:
        entry["outcome"] = "interrupted" if isinstance(exc, KeyboardInterrupt) else "failed"
        entry["reason"] = progress.op
        raise
    finally:
        entry["duration_ms"] = int((monotonic() - start) * 1000)
        progress.record("browser_attempt_finished", **entry)


@contextmanager
def signed_in_campaigns(playwright, settings: "Settings", progress: Progress) -> Iterator[tuple]:
    """(context, page) signed in, with the Campaigns page verified.

    When only the landing page is wrong, the browser is closed and a fresh one signs in, within
    recovery_limits(). Nothing else is retried: not a failed sign-in, an unproven session or another tenant,
    and nothing once the run has recorded any action. The caller's own failures pass through untouched."""
    browsers, submissions = recovery_limits()
    for number in range(1, browsers + 1):
        progress.current = "launch headed Chromium with a fresh context"
        with ExitStack() as stack:
            try:
                with browser_attempt(progress, number) as attempt:
                    browser = stack.enter_context(
                        playwright.chromium.launch(headless=False, executable_path=settings.chromium_path))
                    context = stack.enter_context(browser.new_context(no_viewport=True))
                    with progress.step("launch headed Chromium with a fresh context", op="browser.launch"):
                        page = context.new_page()
                        page.set_default_timeout(UI_TIMEOUT)
                        page.set_default_navigation_timeout(NAVIGATION_TIMEOUT)
                    try:
                        authenticate(page, settings, progress)
                        verify_campaigns_landing(page, progress, attempt)
                    finally:
                        attempt["landing_url"] = attempt["landing_url"] or sanitized_url(page.url)
            except LandingUnavailable as exc:
                if progress.actions:
                    raise
                if number == browsers or progress.login_submissions >= submissions:
                    limit = "browser" if number == browsers else "credential submission"
                    exc.args = (f"{exc}; stopped at the {limit} limit ({number} browser sessions)",)
                    raise
                print(f"Campaigns page not reached ({exc.reason}); starting a fresh browser "
                      f"({number + 1} of {browsers}).", file=sys.stderr)
                continue                         # leaving the block closes the browser
            yield context, page
            return


def open_channel_picker(page: Page, progress: Progress) -> Locator:
    start = page.locator("div.nxt-side-drawer-main")
    start_title = start.get_by_role("heading", name=START_TITLE, exact=True)
    click_campaign_create(page, start_title, progress)
    with progress.step("open the How would you like to start? drawer"):
        expect(start_title).to_be_visible(timeout=UI_TIMEOUT)

    picker = page.locator("div.nxt-side-drawer-secondary")
    with progress.step("open the How do you want to engage with your users? drawer"):
        engage_heading = page.get_by_role("heading", name="Engage with users", exact=True)
        start.locator("div.nxt-ia-card").filter(has=engage_heading).click()
        expect(picker.get_by_role("heading", name=ENGAGE_TITLE, exact=True)).to_be_visible(
            timeout=UI_TIMEOUT
        )

    with progress.step("verify the Campaigns section of the channel picker"):
        expect(picker.get_by_role("heading", name="Campaigns", exact=True)).to_be_visible(
            timeout=UI_TIMEOUT
        )
        section = picker.locator('.nxt-sidedrawer-body h3.nxt-secondary-title:text-is("Campaigns") + ul')
        expect(section).to_be_visible(timeout=UI_TIMEOUT)
    return section


def verify_whatsapp_setup(page: Page, campaigns: Locator, progress: Progress) -> None:
    open_whatsapp_tile(page, campaigns, progress)
    verify_whatsapp_setup_form(page, progress)


def open_whatsapp_tile(page: Page, campaigns: Locator, progress: Progress) -> None:
    with progress.step("open WhatsApp and verify its setup header in the same tab"):
        whatsapp_tile = campaigns.locator('a.nxt-ia-card.whatsapp-bg:text-is("WhatsApp")')
        whatsapp_tile.click()
        header = page.locator("header.nxt-campaign-header")
        expect(header.get_by_text("WhatsApp", exact=True)).to_be_visible(timeout=NAVIGATION_TIMEOUT)


def verify_whatsapp_setup_form(page: Page, progress: Progress) -> None:
    with progress.step("verify the Campaign details heading"):
        expect(page.get_by_role("heading", name="Campaign details", exact=True)).to_be_visible(
            timeout=UI_TIMEOUT
        )

    with progress.step("verify the required Campaign name field"):
        name = page.get_by_role("textbox", name="Campaign name", exact=True)
        form = page.locator("form.nxt-node-form").filter(has=name)
        name_in_form = form.get_by_role("textbox", name="Campaign name", exact=True)
        expect(name_in_form).to_be_visible(timeout=UI_TIMEOUT)
        expect(name_in_form).to_be_editable(timeout=UI_TIMEOUT)
        expect(name_in_form).to_have_attribute("aria-required", "true", timeout=UI_TIMEOUT)

    with progress.step("verify the required WhatsApp business account control"):
        # Angular adds a numeric suffix to the business-account control's ID.
        business_account = form.get_by_role("combobox").and_(
            page.locator('mat-select[id^="nxt-select_waba_id_"]')
        )
        expect(business_account).to_be_visible(timeout=UI_TIMEOUT)
        expect(business_account).to_have_attribute("aria-required", "true", timeout=UI_TIMEOUT)

    with progress.step("verify the required Business number control"):
        business_number = form.locator("nxt-whatsapp-number-select-and-detail").get_by_role(
            "combobox", name="Business number", exact=True
        )
        expect(business_number).to_be_visible(timeout=UI_TIMEOUT)
        expect(business_number).to_have_attribute("aria-required", "true", timeout=UI_TIMEOUT)


def install_overlay_handlers(page: Page, progress: Progress) -> None:
    """Dismiss known application popups whenever they block a Playwright action.

    Each handler is triggered by a part only the popup shows (its dismiss button,
    or its exact title when the button is generic), confirms the popup's title
    and button in the same container (existing overlay_scope), clicks the
    proper control and verifies the container closes. Unknown dialogs,
    dropdown panels and the calendar are never touched.
    """
    for name, title_pattern, action_pattern in WORKFLOW_OVERLAYS:
        title = page.get_by_text(re.compile(title_pattern, re.IGNORECASE)).filter(visible=True)
        action_name = re.compile(action_pattern, re.IGNORECASE)
        action = page.get_by_role("button", name=action_name).filter(visible=True)

        def handler(name=name, title=title, action=action, action_name=action_name) -> None:
            try:
                scope = overlay_scope(page, title, action) if title.count() else None
            except CreateBlocked:
                progress.record("overlay_ambiguous", overlay=name)
                return
            if scope is None:
                return  # the same button text without the known title: not ours
            container = scope.element_handle(timeout=UI_TIMEOUT)
            scope.get_by_role("button", name=action_name).filter(visible=True).first.click(timeout=UI_TIMEOUT)
            try:
                container.wait_for_element_state("hidden", timeout=UI_TIMEOUT)
            except TimeoutError:
                raise CreateBlocked(f"the {name} popup remained visible after its button was clicked") from None
            progress.record("overlay_dismissed", overlay=name)
            print(f"Dismissed: {name} popup", flush=True)

        # Trigger on something only the popup shows. Live 20261207-115500: the generic
        # close/x pattern matched a permanently visible button, so the handler ran before
        # every action and assertion. "DISMISS" / "Okay, Got it" never matched outside
        # their popups; for Important Update the exact title is the specific part.
        trigger = title if name == "Important Update" else action
        page.add_locator_handler(trigger.first, handler, no_wait_after=True)


def close_important_update_banner(page: Page, progress: Progress) -> bool:
    """Close the Important Update web message by its own X and verify its frame is gone.

    Acts only when exactly one visible web-message frame shows the Important Update title and
    one X control; any other web message is left alone (returns False)."""
    frame = page.locator(WEB_MESSAGE_FRAME).filter(visible=True)
    if frame.count() != 1:
        return False
    body = frame.content_frame.locator("#webmessagemodalbody")
    close = body.locator("#smt-close-icon").filter(has_text=WEB_MESSAGE_CLOSE)
    if not body.get_by_text(WEB_MESSAGE_TITLE).count() or close.count() != 1:
        return False
    close.click(timeout=UI_TIMEOUT)
    try:
        expect(frame).to_have_count(0, timeout=UI_TIMEOUT)
    except AssertionError:
        raise CreateBlocked("the Important Update banner remained visible after its X was clicked") from None
    progress.record("overlay_dismissed", overlay="Important Update banner")
    print("Dismissed: Important Update banner", flush=True)
    return True


def open_campaign_direct(page: Page, route: str, progress: Progress) -> None:
    """Open the fixed create route once. Never repeated automatically: a
    second entry could open a second campaign."""
    with progress.step("open the campaign create route directly", op="entry.navigate") as facts:
        with progress.action("open_create_route", "navigation"):
            page.goto(route, wait_until="domcontentloaded")
        expect(page).to_have_url(TENANT_URL, timeout=NAVIGATION_TIMEOUT)
        actual, expected = urlsplit(page.url), urlsplit(route)
        if actual.path != expected.path:
            raise CreateBlocked("the create route redirected away from the campaign form (session or tenant?)")
        facts["fragment"] = actual.fragment or None


def scrub_browser_trace(path: Path) -> None:
    """Remove cookie and authorization header values from a Playwright trace.

    Tracing starts after Login, so the password never enters it, but later
    requests still carry session cookies."""
    if not path.is_file():
        return
    scrubbed = path.with_suffix(".tmp")
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(scrubbed, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            data = source.read(item)
            if item.filename.endswith(".network"):
                lines = []
                for raw in data.decode("utf-8").splitlines():
                    try:
                        entry = json.loads(raw)
                    except ValueError:
                        lines.append(raw)
                        continue
                    snapshot = entry.get("snapshot", {})
                    for part in (snapshot.get("request"), snapshot.get("response")):
                        if not isinstance(part, dict):
                            continue
                        part.pop("cookies", None)
                        for header in part.get("headers", []):
                            if str(header.get("name", "")).lower() in SECRET_HEADERS:
                                header["value"] = "REDACTED"
                    lines.append(json.dumps(entry))
                data = "\n".join(lines).encode("utf-8")
            target.writestr(item, data)
    scrubbed.replace(path)


def finish_browser_trace(context, trace_path: Path, options: dict) -> None:
    try:
        context.tracing.stop(path=trace_path)
    except Error:
        pass  # the browser already went away; keep the original failure
    if options.get("hold"):
        input("Browser held open for inspection. Press Enter to close it...")


def run_campaign(settings: "Settings", payload: dict, options: dict, report: dict | None = None) -> int:
    """Login, open the campaign and run the payload's channel workflow.

    report (optional): receives report["progress"], the run's execution trace, for run.py
    --result-file. Behaviour is otherwise identical with or without it."""
    from campaign import CHANNELS, StageError, UncertainOutcome

    for name in ("DEBUG", "PWDEBUG", "DEBUG_FILE"):
        os.environ.pop(name, None)

    channel = CHANNELS[payload["channel"]]
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = Path(__file__).resolve().parent / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    progress = Progress(run_dir / "events.jsonl", run_id, run_dir)
    if report is not None:
        report["progress"] = progress
    progress.record("run_started", channel=payload["channel"], entry=options["entry"],
                    stop_after=options["stop_after"])
    trace_path = run_dir / "trace.zip"
    code = 1
    try:
        with sync_playwright() as playwright:
            with signed_in_campaigns(playwright, settings, progress) as (context, page):
                # Browser tracing begins only after the password was submitted.
                context.tracing.start(screenshots=True, snapshots=True, sources=False)
                try:
                    install_overlay_handlers(page, progress)
                    if options["entry"] == "menu":
                        channel.open_via_menu(page, progress)
                    else:
                        open_campaign_direct(page, channel.route, progress)
                    channel.verify_setup_form(page, progress)
                    induced_failure(progress, payload)
                    channel.workflow(page, payload, progress, options["stop_after"])
                except KeyboardInterrupt:
                    raise
                except BaseException:
                    finish_browser_trace(context, trace_path, options)
                    raise
                finish_browser_trace(context, trace_path, options)
                code = 0
                progress.current = "close Chromium"
    except UncertainOutcome as exc:
        progress.report_failure(f"outcome uncertain, not retried: {exc}", "uncertain", type(exc).__name__)
        code = 3
    except (StageError, CreateBlocked, LandingUnavailable, AuthenticationNotVerified, InducedFailure) as exc:
        progress.report_failure(str(exc), error=type(exc).__name__)
    except TimeoutError as exc:
        blocker = pointer_blocker(exc)
        progress.report_failure("browser operation timed out" + (f"; blocked by {blocker}" if blocker else ""),
                                error="TimeoutError")
    except AssertionError:
        progress.report_failure("expected UI state did not match", error="AssertionError")
    except Error:
        progress.report_failure("Playwright browser operation failed", error="Error")
    except KeyboardInterrupt as exc:
        progress.report_failure("interrupted", "interrupted", type(exc).__name__)
        code = 130
    finally:
        try:
            scrub_browser_trace(trace_path)
        except (OSError, zipfile.BadZipFile, UnicodeDecodeError):
            trace_path.unlink(missing_ok=True)
            print("Browser trace removed: it could not be scrubbed of session headers.", file=sys.stderr)
        if code == 0 and not options.get("keep_trace"):
            trace_path.unlink(missing_ok=True)
        progress.record("run_finished", exit_code=code, campaign_identity=progress.campaign.verification(),
                        last_verified_op=progress.last_verified_op)
        progress.close()

    print(f"Run artifacts: {run_dir}")
    if code == 0:
        clicked = "Save and Preview was clicked once" if options["stop_after"] == "preview" else             "Save and Preview was not clicked"
        print(f"Result: {channel.name} campaign configured and verified through "
              f"{options['stop_after'].title()}. {clicked}; Save and Publish was not clicked.")
    return code


def run_verification(settings: "Settings", report: dict | None = None) -> int:
    # Playwright API debug logs can contain arguments supplied to fill().
    for name in ("DEBUG", "PWDEBUG", "DEBUG_FILE"):
        os.environ.pop(name, None)

    progress = Progress()
    if report is not None:
        report["progress"] = progress
    try:
        progress.current = "launch headed Chromium with a fresh context"
        with sync_playwright() as playwright:
            with playwright.chromium.launch(
                headless=False, executable_path=settings.chromium_path
            ) as browser:
                with browser.new_context(no_viewport=True) as context:
                    with progress.step("launch headed Chromium with a fresh context", op="browser.launch"):
                        page = context.new_page()
                        page.set_default_timeout(UI_TIMEOUT)
                        page.set_default_navigation_timeout(NAVIGATION_TIMEOUT)
                    login(page, settings, progress)
                    campaigns = open_channel_picker(page, progress)
                    verify_whatsapp_setup(page, campaigns, progress)
                    progress.current = "close Chromium"
    except CreateBlocked as exc:
        progress.report_failure(str(exc), error="CreateBlocked")
        return 1
    except TimeoutError:
        progress.report_failure("browser operation timed out", error="TimeoutError")
        return 1
    except AssertionError:
        progress.report_failure("expected UI state did not match", error="AssertionError")
        return 1
    except Error:
        progress.report_failure("Playwright browser operation failed", error="Error")
        return 1
    except KeyboardInterrupt as exc:
        progress.report_failure("interrupted", "interrupted", type(exc).__name__)
        return 130

    print("Result: WhatsApp setup form verified.")
    return 0
