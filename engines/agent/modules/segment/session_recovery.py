"""One Teacher round inside an open session: the segment agent's bounded exception to closing the browser first.

Allowed only when the Doer got stuck finding or using a control, nothing that saves is unresolved, the page is still
this run's, and enough time is left. Only a strategy the Teacher produced and the engine validated continues.
"""
from datetime import datetime, timezone
from time import monotonic

from browser.stagehand_client import BrowserBudgetExceeded
from browser.protected_tabs import TabProtectionError
from modules.whatsapp.contract import V2Stop

MIN_SECONDS = 360
TEACHER_SECONDS = 135


def stuck(stop):
    return bool(stop) and stop.get('owner') == 'recognition' and stop.get('retry_safe') is True and (
        'STUCK' in str(stop.get('code')))


def seconds_left(browser, grant):
    session = browser.config.timeout_seconds - (monotonic() - browser.started)
    return min(session, (grant.expires_at - datetime.now(timezone.utc)).total_seconds())


def refusal(tools, *, used):
    """None when the round may run, otherwise the reason it may not."""
    if used:
        return 'ALREADY_USED_IN_THIS_ATTEMPT'
    if tools.goal_reached or not stuck(tools.stop):
        return 'STOP_NOT_RECOVERABLE_IN_SESSION'
    # A write that is verified is not repeated; one that is not, or one left claimed, always ends the session.
    if tools.pending or tools.interacting or any(
            write.outcome in ('claimed', 'dispatched', 'uncertain') for write in tools.job.state().writes.values()):
        return 'SAVING_ACTION_UNRESOLVED'
    if not tools.observer.owned_tab_current():
        return 'PAGE_NO_LONGER_OWNED'
    if seconds_left(tools.browser, tools.launch_grant) < MIN_SECONDS:
        return 'NOT_ENOUGH_TIME_LEFT'
    return None


def new_strategy(review, loaded, load):
    """The validated Teacher strategy that replaces exactly the one this Doer used, or None."""
    from modules.sms.workflow import teacher_guidance

    update = (review or {}).get('working_strategy') or {}
    if not teacher_guidance(review or {}) or update.get('parent_sha256') != loaded.digest:
        return None
    if review.get('classification') == 'CODE_FIX_REQUIRED':
        return None
    strategy = load()
    return strategy if strategy.digest == update.get('content_sha256') else None


async def reopen(tools):
    """Hand the same page to a fresh Doer. False if the page is no longer the one that was left."""
    from browser.capabilities import BrowserCapabilities

    if seconds_left(tools.browser, tools.launch_grant) < MIN_SECONDS - TEACHER_SECONDS:
        return False
    try:
        await tools.protect()
        await tools.refuse_unclaimed_writes()
    except (V2Stop, TabProtectionError, BrowserBudgetExceeded):
        return False
    tools.stop = None
    tools.capabilities = BrowserCapabilities(tools.browser, tools)
    return True
