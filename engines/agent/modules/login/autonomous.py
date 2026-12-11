"""Exact, expiring Preview launch grants; independent of operator checkpoints."""
import asyncio
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
import re
from urllib.parse import urlsplit
from uuid import UUID, uuid4
from modules.whatsapp.contract import V2Stop

PREVIEW_SCOPE = 'THROUGH_VERIFIED_PREVIEW'
LOGIN_ONLY_SCOPE = 'AUTHENTICATED_DASHBOARD_ONLY'
SEGMENT_UPLOAD_SCOPE = 'THROUGH_VERIFIED_UPLOAD_REQUEST'
SEGMENT_READ_ONLY_SCOPE = 'SEGMENT_READ_ONLY'
# Scopes bound to an exact payload digest; any other scope is refused when one is presented.
DIGEST_SCOPES = frozenset({PREVIEW_SCOPE, SEGMENT_UPLOAD_SCOPE, SEGMENT_READ_ONLY_SCOPE})


@dataclass
class CampaignLaunchGrant:
    channel: str
    digest: str
    attempt_id: str
    tenant: str
    expires_at: datetime
    scope: str = PREVIEW_SCOPE
    _browser: object = field(default=None, init=False, repr=False)
    _binding: object = field(default=None, init=False, repr=False)

    @classmethod
    def from_args(cls, args, *, channel, digest, attempt_id):
        try:
            expiry = datetime.fromisoformat(args.launch_expires_at)
            ident = str(UUID(str(attempt_id)))
            scope = args.segment_scope if channel == 'segment' else PREVIEW_SCOPE
            # A segment run accepts an upload, not a draft; a read-only one has nothing to accept.
            accepted = (scope == SEGMENT_READ_ONLY_SCOPE
                        or scope == SEGMENT_UPLOAD_SCOPE and args.accept_segment_upload is True
                        ) if channel == 'segment' else args.accept_test_drafts is True
            valid = (channel in {'sms','rcs','whatsapp','segment'} and args.autonomous_campaign is True
                and args.authorized_live is True and args.authorized_inference is True
                and accepted and args.launch_tenant == 'bajajfinservmarket'
                and isinstance(digest,str) and re.fullmatch('[a-f0-9]{64}',digest)
                and args.approve_payload_sha256 == digest and expiry.utcoffset() is not None)
        except (AttributeError, TypeError, ValueError):
            valid = False
        if not valid:
            raise V2Stop('AUTONOMOUS_EXACT_LAUNCH_GRANT_REQUIRED', owner='authorization')
        result = cls(channel,digest,ident,args.launch_tenant,expiry,scope)
        # Created before any browser exists: an expired ceiling is a clean stop.
        result.require_unexpired(unsafe=False)
        return result

    @classmethod
    def login_only(cls, args):
        """Dashboard-only grant: no payload, attempt claim or campaign authority."""
        try:
            expiry = datetime.fromisoformat(args.launch_expires_at)
            valid = (args.autonomous_campaign is True and args.authorized_live is True
                     and args.authorized_inference is True and args.launch_tenant == 'bajajfinservmarket'
                     and expiry.utcoffset() is not None)
        except (AttributeError, TypeError, ValueError):
            valid = False
        if not valid:
            raise V2Stop('AUTONOMOUS_LOGIN_ONLY_GRANT_REQUIRED', owner='authorization')
        result = cls('login', None, str(uuid4()), args.launch_tenant, expiry, LOGIN_ONLY_SCOPE)
        result.require_unexpired(unsafe=False)
        return result

    def require_unexpired(self, *, unsafe=True):
        if datetime.now(timezone.utc) >= self.expires_at:
            raise V2Stop('AUTONOMOUS_LAUNCH_GRANT_EXPIRED', owner='authorization', unsafe=unsafe)

    async def bind(self, browser, binding):
        self.require_unexpired()
        if self._browser is not None:
            raise V2Stop('AUTONOMOUS_LAUNCH_GRANT_ALREADY_BOUND',owner='authorization',unsafe=True)
        await binding.require_current(browser)
        self._browser,self._binding = browser,binding

    async def require(self,browser,binding,digest,attempt_id):
        self.require_unexpired()
        if self.scope not in DIGEST_SCOPES and digest is not None:
            raise V2Stop('AUTONOMOUS_LAUNCH_GRANT_SCOPE_EXCEEDED',owner='authorization',unsafe=True)
        if (self._browser is not browser or self._binding is not binding or self._browser is None
                or digest != self.digest or str(attempt_id) != self.attempt_id):
            raise V2Stop('AUTONOMOUS_LAUNCH_GRANT_BINDING_CHANGED',owner='authorization',unsafe=True)
        await binding.require_current(browser)

LANDMARK_PREDICATES = ('document_rendered', 'application_navigation')

def authentication_stop(code, predicates, **observed):
    """Stop with sanitized booleans only."""
    error = V2Stop(code, owner='authentication', unsafe=True)
    error.diagnostic = {
        'failed_predicates': [key for key, value in predicates.items() if value is not True],
        'predicates': {key: value is True for key, value in predicates.items()}, **observed,
    }
    return error


async def observe_autonomous_landmarks(browser):
    """Reobserve the rendered application navigation on the current document."""
    sample = await browser.readiness_sample()
    current = sample.get('context') is not None
    return {
        'document_rendered': current and sample.get('ready_state') == 'complete',
        'application_navigation': current and 'NAVIGATION_LANDMARK' in sample.get('shell_landmarks', ()),
    }


async def observe_protected_route(browser, binding, grant, dashboard_path, login_paths):
    from browser.discovery import login_page_context
    from modules.whatsapp.browser_baseline import reject_security_negatives

    grant.require_unexpired()
    await binding.require_current(browser)
    await reject_security_negatives(browser)
    before = await login_page_context(browser)
    url = await browser.page.url()
    parsed = urlsplit(url)
    document = {
        'origin_policy_permits': browser.policy.permits(url),
        'protected_host': parsed.hostname == browser.config.expected_host,
        'https': parsed.scheme == 'https',
        'no_url_credentials': not parsed.username and not parsed.password,
        'tenant_login_route_allowed': parsed.path in login_paths,
        'tenant_dashboard_route': parsed.path == dashboard_path,
        'primary_document_coherent': before.get('primary_document_coherent') is True,
        'sdk_page_active': before.get('sdk_page_active') is True,
    }
    return (before, url), parsed.path, document


async def capture_dashboard_pixels(browser, grant, require_current):
    """Use the existing privacy gate on the exact protected dashboard."""
    from browser.diagnostics import ScreenshotDiagnostics

    grant.require_unexpired()
    remaining = (grant.expires_at - datetime.now(timezone.utc)).total_seconds()
    try:
        async with asyncio.timeout(min(15, remaining)):
            return await ScreenshotDiagnostics(browser).compare(
                {}, {}, enabled=True, require_current=require_current)
    except TimeoutError:
        return {'screenshot_status': 'NOT_CAPTURED_TIMEOUT'}


def write_dashboard_diagnostic(browser, directory, progression, facts, sample, stable, timed_out, pixel_evidence):
    result = {
        'route': progression[-1]['route'], 'route_progression': progression,
        'sample': sample, 'readiness_timeout': timed_out,
        'landmarks_observed': bool(facts), 'landmarks_stable': stable,
        'landmarks': {key: facts.get(key) is True for key in LANDMARK_PREDICATES},
        'screenshot': {key: pixel_evidence[key] for key in
                       ('screenshot_status', 'screenshot_reference', 'screenshot_sha256', 'privacy_coverage')
                       if key in pixel_evidence},
    }
    try:
        (directory / 'login-dashboard-diagnostic.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    except OSError as error:
        browser.trace.agent_event('autonomous_login_diagnostic_unavailable', role='observer',
                                  error_class=type(error).__name__)


async def verify_autonomous_login(browser, binding, grant, *, diagnostic_dir=None):
    """Wait for rendered application navigation in the same owned, exact dashboard."""
    admin_path = '/' + grant.tenant + '/admin/index.php'
    dashboard_path = admin_path + '/campaign/unified'
    login_paths = {admin_path, admin_path + '/', dashboard_path}
    timer = asyncio.get_running_loop()
    grant.require_unexpired()
    grant_remaining = (grant.expires_at - datetime.now(timezone.utc)).total_seconds()
    deadline = timer.time() + min(browser.config.login_ready_seconds, grant_remaining)
    ready_since = None
    source = None
    facts = {}
    index = -1
    stable = False
    progression = []
    capture = grant.scope == LOGIN_ONLY_SCOPE and diagnostic_dir is not None
    pixels = {'screenshot_status': 'NOT_CAPTURED'}
    route_error = 'AUTONOMOUS_AUTHENTICATION_PROTECTED_TENANT_DOCUMENT_REQUIRED'

    async def sample_route():
        observed, path, predicates = await observe_protected_route(browser, binding, grant, dashboard_path, login_paths)
        failed = [key for key, value in predicates.items() if value is not True]
        # Paths outside the approved origin and handful of known routes may
        # contain private data. Retain only allowlisted paths and fixed facts.
        scope = ('origin_policy_permits', 'protected_host', 'https', 'no_url_credentials', 'tenant_login_route_allowed')
        route = {'host': browser.config.expected_host, 'path': path} if all(predicates[key] for key in scope) else None
        if route is not None and predicates['tenant_dashboard_route']:
            route['matches_expected_query'] = urlsplit(observed[1]).query == '_smt_c=1'
        if not progression or (route, predicates) != (progression[-1]['route'], progression[-1]['predicates']):
            entry = {'sample': index, 'route': route, 'predicates': predicates, 'failed_predicates': failed}
            progression.append(entry)
            browser.trace.agent_event('autonomous_login_route', role='observer', **entry)
        if any(key != 'tenant_dashboard_route' for key in failed):
            raise authentication_stop(route_error, predicates, sample=index)
        return observed if not failed else None

    def require_same_document(observed):
        if source != observed:
            raise authentication_stop('AUTONOMOUS_AUTHENTICATION_DOCUMENT_CHANGED',
                                      {'document_context_unchanged': False}, sample=index)

    window = asyncio.timeout_at(deadline)
    try:
        try:
            async with window:
                while True:
                    index += 1
                    observed = await sample_route()
                    if observed is None and source is None:
                        # The owned tenant admin landing can settle into the dashboard.
                        await asyncio.sleep(browser.config.login_poll_seconds)
                        continue
                    if source is None:
                        source = observed
                    require_same_document(observed)
                    current = await observe_autonomous_landmarks(browser)
                    require_same_document(await sample_route())
                    facts = current
                    browser.trace.agent_event('autonomous_login_landmarks', role='observer', sample=index, **facts)
                    if all(facts.get(key) is True for key in LANDMARK_PREDICATES):
                        now = timer.time()
                        ready_since = now if ready_since is None else ready_since
                        if now - ready_since >= browser.config.login_stable_seconds:
                            stable = True
                            break
                    else:
                        ready_since = None
                    await asyncio.sleep(browser.config.login_poll_seconds)
        except TimeoutError:
            if not window.expired():
                raise

        grant.require_unexpired()
        if source is None and progression:
            pixels = {'screenshot_status': 'SKIPPED_DASHBOARD_NOT_REACHED'}
            raise authentication_stop(route_error, progression[-1]['predicates'],
                                      sample=index, readiness_timeout=window.expired())
        if capture and facts:
            async def require_current():
                require_same_document(await sample_route())

            async with asyncio.timeout(2):
                await require_current()
            pixels = await capture_dashboard_pixels(browser, grant, require_current)
            async with asyncio.timeout(2):
                await require_current()
        if not stable:
            predicates = {key: facts.get(key) for key in LANDMARK_PREDICATES}
            if not facts:
                predicates['protected_observation_completed'] = False
            elif all(predicates.values()):
                predicates['landmarks_stable'] = False
            raise authentication_stop('AUTONOMOUS_AUTHENTICATION_LANDMARKS_INSUFFICIENT',
                                      predicates, sample=max(index, 0), readiness_timeout=window.expired())
        await grant.bind(browser, binding)
        return {'verification': 'AUTHENTICATED_AND_VERIFIED', 'authentication_verified': True,
                'method': 'PROTECTED_DASHBOARD_NAVIGATION_DOM', 'page_context': source[0]}
    finally:
        if capture and progression:
            write_dashboard_diagnostic(browser, diagnostic_dir, progression, facts, index, stable, window.expired(),
                                       pixels)
