"""Exact, expiring Preview launch grants; independent of operator checkpoints."""
import asyncio
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
import re
from urllib.parse import urlsplit
from uuid import UUID, uuid4
from modules.login.discovery import VISIBILITY_HELPERS
from modules.whatsapp.contract import V2Stop

PREVIEW_SCOPE = 'THROUGH_VERIFIED_PREVIEW'
LOGIN_ONLY_SCOPE = 'AUTHENTICATED_DASHBOARD_ONLY'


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
            valid = (channel in {'sms','rcs'} and args.autonomous_campaign is True
                and args.authorized_live is True and args.authorized_inference is True
                and args.accept_test_drafts is True and args.launch_tenant == 'bajajfinservmarket'
                and isinstance(digest,str) and re.fullmatch('[a-f0-9]{64}',digest)
                and args.approve_payload_sha256 == digest and expiry.utcoffset() is not None)
        except (AttributeError, TypeError, ValueError):
            valid = False
        if not valid:
            raise V2Stop('AUTONOMOUS_EXACT_LAUNCH_GRANT_REQUIRED', owner='authorization')
        result = cls(channel,digest,ident,args.launch_tenant,expiry)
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
        if self.scope != PREVIEW_SCOPE and digest is not None:
            raise V2Stop('AUTONOMOUS_LAUNCH_GRANT_SCOPE_EXCEEDED',owner='authorization',unsafe=True)
        if (self._browser is not browser or self._binding is not binding or self._browser is None
                or digest != self.digest or str(attempt_id) != self.attempt_id):
            raise V2Stop('AUTONOMOUS_LAUNCH_GRANT_BINDING_CHANGED',owner='authorization',unsafe=True)
        await binding.require_current(browser)

LANDMARK_PREDICATES = ('document_rendered', 'campaigns_link', 'campaign_name_column',
                       'populated_campaign_list', 'dashboard_ax')

def authentication_stop(code, predicates, **observed):
    """Stop with sanitized booleans only."""
    error = V2Stop(code, owner='authentication', unsafe=True)
    error.diagnostic = {
        'failed_predicates': [key for key, value in predicates.items() if value is not True],
        'predicates': {key: value is True for key, value in predicates.items()}, **observed,
    }
    return error


# The visible Campaigns link, Campaign name column and populated list were
# observed on the protected unified route in the sanitized Campaigns diagnostics.
# Observe the list's structure without exporting cell contents or page labels.
LANDMARK_DOM = r'''(settings => {''' + VISIBILITY_HELPERS + r'''
 const eligible=e=>visible(e)&&!e.closest('dialog,[role=dialog],[role=alertdialog],[role=alert],[aria-hidden=true],[inert]');
 const words=s=>s.trim().replace(/\s+/g,' ').toLowerCase();
 const label=e=>words(e.getAttribute('aria-label')||e.getAttribute('title')||e.innerText||'');
 const campaignsLink=[...document.querySelectorAll('a[href]')].some(e=>{
   if(!eligible(e)||e.closest('[aria-disabled=true]')||e.hasAttribute('download')||
      !['campaigns','all campaigns'].includes(label(e)))return false;
   try{
     const dest=new URL(e.href);
     return dest.origin===location.origin&&dest.pathname===settings.path&&!dest.search&&!dest.hash;
   }catch{return false;}
 });
 const tableSelector='table,[role=table],[role=grid],mat-table';
 const tables=[...document.querySelectorAll(tableSelector)].filter(eligible);
 let campaignColumn=false,populatedList=false;
 for(const table of tables){
   const belongs=e=>e.closest(tableSelector)===table&&eligible(e);
   if(![...table.querySelectorAll('thead th,[role=columnheader],mat-header-cell')]
       .some(e=>belongs(e)&&words(e.innerText||'')==='campaign name'))continue;
   campaignColumn=true;
   populatedList||=[...table.querySelectorAll('tr,[role=row],mat-row')].some(row=>
     belongs(row)&&!row.closest('thead')&&
     !row.querySelector('th,[role=columnheader],mat-header-cell')&&
     [...row.querySelectorAll('td,[role=cell],[role=gridcell],mat-cell')].some(e=>
       belongs(e)&&!!words(e.innerText||'')&&
       !/^(?:loading|no (?:campaigns|results|records|data)|no matching campaigns)\b/.test(words(e.innerText||''))));
 }
 return {document_rendered:document.readyState!=='loading',campaigns_link:campaignsLink,
         campaign_name_column:campaignColumn,populated_campaign_list:populatedList};
})(SETTINGS)'''


async def observe_autonomous_landmarks(browser, binding, dashboard_path):
    """Return only fixed DOM and AX predicates from the current protected page."""
    facts = await browser.page.evaluate(LANDMARK_DOM.replace('SETTINGS', json.dumps({'path': dashboard_path})))
    response = await browser.guard.send('Accessibility.getFullAXTree', {}, binding.session)
    exposed = [node for node in response.get('nodes', []) if node.get('ignored') is False]
    link_ax = column_ax = False
    for node in exposed:
        role = node.get('role', {}).get('value')
        if role not in {'link', 'columnheader'}:
            continue
        name = ' '.join(str(node.get('name', {}).get('value', '')).casefold().split())
        link_ax |= role == 'link' and name in {'campaigns', 'all campaigns'}
        column_ax |= role == 'columnheader' and name == 'campaign name'
    return {**{key: facts.get(key) is True for key in LANDMARK_PREDICATES[:-1]},
            'campaigns_link_ax': link_ax, 'campaign_name_column_ax': column_ax,
            'dashboard_ax': link_ax or column_ax}


async def protected_dashboard(browser, binding, grant, dashboard_path, *, sample):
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
        'tenant_dashboard_route': parsed.path == dashboard_path,
        'primary_document_coherent': before.get('primary_document_coherent') is True,
        'sdk_page_active': before.get('sdk_page_active') is True,
    }
    if not all(document.values()):
        raise authentication_stop('AUTONOMOUS_AUTHENTICATION_PROTECTED_TENANT_DOCUMENT_REQUIRED', document, sample=sample)
    return before, url


async def capture_dashboard_diagnostic(browser, directory, grant, dashboard_path, facts, sample, stable,
                                       require_current):
    """Keep the verified route, fixed landmark facts and privacy-filtered pixels."""
    from browser.diagnostics import ScreenshotDiagnostics

    grant.require_unexpired()
    remaining = (grant.expires_at - datetime.now(timezone.utc)).total_seconds()
    try:
        async with asyncio.timeout(min(15, remaining)):
            pixel_evidence = await ScreenshotDiagnostics(browser).compare(
                {}, {}, enabled=True, require_current=require_current)
    except TimeoutError:
        pixel_evidence = {'screenshot_status': 'NOT_CAPTURED_TIMEOUT'}
    result = {
        'route': {'host': browser.config.expected_host, 'path': dashboard_path},
        'sample': sample, 'landmarks_stable': stable,
        'landmarks': {key: facts.get(key) is True for key in
                      (*LANDMARK_PREDICATES, 'campaigns_link_ax', 'campaign_name_column_ax')},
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
    """Wait for stable DOM/AX evidence in the same owned, exact tenant document."""
    dashboard_path = '/' + grant.tenant + '/admin/index.php/campaign/unified'
    timer = asyncio.get_running_loop()
    grant.require_unexpired()
    grant_remaining = (grant.expires_at - datetime.now(timezone.utc)).total_seconds()
    deadline = timer.time() + min(browser.config.login_ready_seconds, grant_remaining)
    ready_since = None
    source = None
    facts = {}
    index = -1
    stable = False

    def require_same_document(observed):
        if source != observed:
            raise authentication_stop('AUTONOMOUS_AUTHENTICATION_DOCUMENT_CHANGED',
                                      {'document_context_unchanged': False}, sample=index)

    window = asyncio.timeout_at(deadline)
    try:
        async with window:
            while True:
                observed = await protected_dashboard(browser, binding, grant, dashboard_path, sample=index + 1)
                if source is None:
                    source = observed
                require_same_document(observed)
                current = await observe_autonomous_landmarks(browser, binding, dashboard_path)
                require_same_document(await protected_dashboard(browser, binding, grant, dashboard_path, sample=index + 1))
                index += 1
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
    if grant.scope == LOGIN_ONLY_SCOPE and diagnostic_dir is not None and index >= 0:
        async def require_current():
            require_same_document(await protected_dashboard(browser, binding, grant, dashboard_path, sample=index))

        async with asyncio.timeout(2):
            await require_current()
        await capture_dashboard_diagnostic(browser, diagnostic_dir, grant, dashboard_path, facts, index, stable,
                                           require_current)
        async with asyncio.timeout(2):
            await require_current()
    if not stable:
        predicates = {key: facts.get(key) for key in LANDMARK_PREDICATES}
        if index < 0:
            predicates['protected_observation_completed'] = False
        elif all(predicates.values()):
            predicates['landmarks_stable'] = False
        raise authentication_stop('AUTONOMOUS_AUTHENTICATION_LANDMARKS_INSUFFICIENT',
                                  predicates, sample=max(index, 0), readiness_timeout=window.expired())
    await grant.bind(browser, binding)
    return {'verification': 'AUTHENTICATED_AND_VERIFIED', 'authentication_verified': True,
            'method': 'PROTECTED_CAMPAIGN_DASHBOARD_DOM_AX', 'page_context': source[0]}
