import json
import os
import re
import sys
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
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


class Progress:
    """Console progress plus an optional JSONL operation trace.

    Trace lines hold operation ids, timings and sanitized facts (booleans,
    counts, action taken). Callers must never put payload values,
    credentials or raw Playwright errors into facts.
    """

    current = "validate inputs"
    last_verified = "validate inputs"

    def __init__(self, events_path: Path | None = None, run_id: str | None = None) -> None:
        self.run_id = run_id
        self._events = events_path.open("a", encoding="utf-8") if events_path else None
        self._started = monotonic()

    def record(self, event: str, **facts: object) -> None:
        if not self._events:
            return
        line = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "run": self.run_id,
            "elapsed_ms": int((monotonic() - self._started) * 1000),
            "event": event,
            **facts,
        }
        self._events.write(json.dumps(line, default=str) + "\n")
        self._events.flush()

    @contextmanager
    def step(self, name: str, op: str | None = None) -> Iterator[dict]:
        """Run one verified step; the body may add sanitized facts to the yielded dict."""
        self.current = name
        facts: dict = {}
        start = monotonic()
        self.record("op_start", op=op or name)
        try:
            yield facts
        except BaseException as exc:
            self.record("op_failed", op=op or name, error=type(exc).__name__,
                        ms=int((monotonic() - start) * 1000), **facts)
            raise
        self.last_verified = name
        self.record("op_verified", op=op or name, ms=int((monotonic() - start) * 1000), **facts)
        print(f"Verified: {name}" + (f" [{facts['action']}]" if "action" in facts else ""), flush=True)

    def report_failure(self, reason: str) -> None:
        self.record("run_failed", step=self.current, reason=reason, last_verified=self.last_verified)
        print(
            f"Failed step: {self.current} ({reason}). Last verified step: {self.last_verified}.",
            file=sys.stderr,
        )

    def close(self) -> None:
        if self._events:
            self._events.close()
            self._events = None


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


def login(page: Page, settings: "Settings", progress: Progress) -> None:
    form = page.locator("form#loginForm")
    account = form.locator("#accountName")
    username = form.locator("#userName")
    password = form.locator("#password")
    submit = form.get_by_role("button", name="Login", exact=True).and_(
        form.locator("button#btnLogin")
    )

    with progress.step("open the Netcore password login form"):
        page.goto(settings.login_url, wait_until="domcontentloaded")
        for control in (account, username, password, submit):
            expect(control).to_be_visible(timeout=UI_TIMEOUT)

    with progress.step("sign in and verify the approved tenant URL"):
        account.fill(settings.account_name)
        username.fill(settings.username)
        password.fill(settings.password)
        submit.click()
        expect(page).to_have_url(TENANT_URL, timeout=NAVIGATION_TIMEOUT)

    with progress.step("verify the Campaigns page and header CREATE button"):
        title = page.locator("nxt-list .nxt-listing-title")
        expect(title).to_have_text("Campaigns", timeout=UI_TIMEOUT)
        expect(title).to_be_visible(timeout=UI_TIMEOUT)
        expect(header_create(page)).to_be_visible(timeout=UI_TIMEOUT)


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


def run_campaign(settings: "Settings", payload: dict, options: dict) -> int:
    """Login, open the campaign and run the payload's channel workflow."""
    from campaign import CHANNELS, StageError, UncertainOutcome

    for name in ("DEBUG", "PWDEBUG", "DEBUG_FILE"):
        os.environ.pop(name, None)

    channel = CHANNELS[payload["channel"]]
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = Path(__file__).resolve().parent / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    progress = Progress(run_dir / "events.jsonl", run_id)
    progress.record("run_started", channel=payload["channel"], entry=options["entry"],
                    stop_after=options["stop_after"])
    trace_path = run_dir / "trace.zip"
    code = 1
    try:
        progress.current = "launch headed Chromium with a fresh context"
        with sync_playwright() as playwright:
            with playwright.chromium.launch(headless=False, executable_path=settings.chromium_path) as browser:
                with browser.new_context(no_viewport=True) as context:
                    with progress.step("launch headed Chromium with a fresh context"):
                        page = context.new_page()
                        page.set_default_timeout(UI_TIMEOUT)
                        page.set_default_navigation_timeout(NAVIGATION_TIMEOUT)
                    login(page, settings, progress)
                    # Browser tracing begins only after the password was submitted.
                    context.tracing.start(screenshots=True, snapshots=True, sources=False)
                    try:
                        install_overlay_handlers(page, progress)
                        if options["entry"] == "menu":
                            channel.open_via_menu(page, progress)
                        else:
                            open_campaign_direct(page, channel.route, progress)
                        channel.verify_setup_form(page, progress)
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
        progress.report_failure(f"outcome uncertain, not retried: {exc}")
        code = 3
    except (StageError, CreateBlocked) as exc:
        progress.report_failure(str(exc))
    except TimeoutError as exc:
        blocker = pointer_blocker(exc)
        progress.report_failure("browser operation timed out" + (f"; blocked by {blocker}" if blocker else ""))
    except AssertionError:
        progress.report_failure("expected UI state did not match")
    except Error:
        progress.report_failure("Playwright browser operation failed")
    except KeyboardInterrupt:
        progress.report_failure("interrupted")
        code = 130
    finally:
        try:
            scrub_browser_trace(trace_path)
        except (OSError, zipfile.BadZipFile, UnicodeDecodeError):
            trace_path.unlink(missing_ok=True)
            print("Browser trace removed: it could not be scrubbed of session headers.", file=sys.stderr)
        if code == 0 and not options.get("keep_trace"):
            trace_path.unlink(missing_ok=True)
        progress.record("run_finished", exit_code=code)
        progress.close()

    print(f"Run artifacts: {run_dir}")
    if code == 0:
        clicked = "Save and Preview was clicked once" if options["stop_after"] == "preview" else             "Save and Preview was not clicked"
        print(f"Result: {channel.name} campaign configured and verified through "
              f"{options['stop_after'].title()}. {clicked}; Save and Publish was not clicked.")
    return code


def run_verification(settings: "Settings") -> int:
    # Playwright API debug logs can contain arguments supplied to fill().
    for name in ("DEBUG", "PWDEBUG", "DEBUG_FILE"):
        os.environ.pop(name, None)

    progress = Progress()
    try:
        progress.current = "launch headed Chromium with a fresh context"
        with sync_playwright() as playwright:
            with playwright.chromium.launch(
                headless=False, executable_path=settings.chromium_path
            ) as browser:
                with browser.new_context(no_viewport=True) as context:
                    with progress.step("launch headed Chromium with a fresh context"):
                        page = context.new_page()
                        page.set_default_timeout(UI_TIMEOUT)
                        page.set_default_navigation_timeout(NAVIGATION_TIMEOUT)
                    login(page, settings, progress)
                    campaigns = open_channel_picker(page, progress)
                    verify_whatsapp_setup(page, campaigns, progress)
                    progress.current = "close Chromium"
    except CreateBlocked as exc:
        progress.report_failure(str(exc))
        return 1
    except TimeoutError:
        progress.report_failure("browser operation timed out")
        return 1
    except AssertionError:
        progress.report_failure("expected UI state did not match")
        return 1
    except Error:
        progress.report_failure("Playwright browser operation failed")
        return 1
    except KeyboardInterrupt:
        progress.report_failure("interrupted")
        return 130

    print("Result: WhatsApp setup form verified.")
    return 0
