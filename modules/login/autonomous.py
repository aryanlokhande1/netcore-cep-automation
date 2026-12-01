"""Exact, expiring Preview launch grants; independent of operator checkpoints."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import re
from uuid import UUID
from modules.whatsapp.contract import V2Stop


@dataclass
class CampaignLaunchGrant:
    channel: str
    digest: str
    attempt_id: str
    tenant: str
    expires_at: datetime
    scope: str = field(default='THROUGH_VERIFIED_PREVIEW', init=False)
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
        result.require_unexpired()
        return result

    def require_unexpired(self):
        if datetime.now(timezone.utc) >= self.expires_at:
            raise V2Stop('AUTONOMOUS_LAUNCH_GRANT_EXPIRED', owner='authorization', unsafe=True)

    async def bind(self, browser, binding):
        self.require_unexpired()
        if self._browser is not None:
            raise V2Stop('AUTONOMOUS_LAUNCH_GRANT_ALREADY_BOUND',owner='authorization',unsafe=True)
        await binding.require_current(browser)
        self._browser,self._binding = browser,binding

    async def require(self,browser,binding,digest,attempt_id):
        self.require_unexpired()
        if (self._browser is not browser or self._binding is not binding or self._browser is None
                or digest != self.digest or str(attempt_id) != self.attempt_id):
            raise V2Stop('AUTONOMOUS_LAUNCH_GRANT_BINDING_CHANGED',owner='authorization',unsafe=True)
        await binding.require_current(browser)

LANDMARK_PREDICATES = ('tenant_dom','application_shell','native_actionable_control',
                       'tenant_navigation','tenant_ax','shell_ax','navigation_ax')


def require_landmarks(facts):
    failed = [key for key in LANDMARK_PREDICATES if facts.get(key) is not True]
    if failed:
        error = V2Stop('AUTONOMOUS_AUTHENTICATION_LANDMARKS_INSUFFICIENT',owner='authentication',unsafe=True)
        error.diagnostic = {'failed_predicates':failed}
        raise error


# Reuse the existing visibility contract. Scope queries to semantic shells and
# identity/navigation landmarks; never scan authentication storage or invent labels.
from modules.login.discovery import VISIBILITY_HELPERS
LANDMARK_DOM = r'''(settings => {''' + VISIBILITY_HELPERS + r'''
 const eligible=e=>visible(e)&&!e.closest('form,dialog,[role=dialog],[role=alert],[aria-hidden=true],[inert]');
 const shells=[...document.querySelectorAll('main,[role=main],[role=application]')].filter(eligible);
 const shell=shells.length===1?shells[0]:null;
 const identityRoots=[...document.querySelectorAll('header,[role=banner],nav,[role=navigation],main,[role=main],[role=application]')].filter(eligible);
 let inspected=0,tenant=false,bounded=identityRoots.length<=8;
 const structural=e=>{const parts=[];for(let n=e;n&&n.parentElement;n=n.parentElement){
 const siblings=[...n.parentElement.children];parts.unshift(':nth-child('+(siblings.indexOf(n)+1)+')');
 if(parts.length>64)return null;}return 'html > '+parts.join(' > ');};
 for(const root of identityRoots.slice(0,8)){
   const nodes=root.querySelectorAll('span,p,a,strong,small,[aria-label]');
   bounded&&=nodes.length<=500;
   for(const e of [...nodes].slice(0,500)){
     inspected++;
     if(eligible(e)&&!e.children.length&&(e.innerText||e.textContent||'').trim()===settings.tenant)tenant=true;
   }
 }
 const controls=shell?[...shell.querySelectorAll('button,a[href],input:not([type=password]),select')].slice(0,200)
   .filter(e=>eligible(e)&&!e.disabled&&e.getAttribute('aria-disabled')!=='true'):[];
 const links=[...document.querySelectorAll('nav a[href],[role=navigation] a[href],main a[href],[role=main] a[href],[role=application] a[href]')].slice(0,300)
   .filter(e=>eligible(e)&&e.getAttribute('aria-disabled')!=='true'&&(()=>{
     try{const u=new URL(e.href,location.href);return u.origin===location.origin&&u.pathname.startsWith('/'+settings.tenant+'/admin/')&&u.pathname!==location.pathname}catch{return false}
   })());
 return {tenant_dom:tenant,application_shell:!!shell,native_actionable_control:controls.length>0,
   tenant_navigation:links.length>0,scope_bounded:bounded&&inspected<=4000,
   shell_selector:shell?structural(shell):null,link_selectors:links.slice(0,32).map(structural).filter(Boolean),
   link_names:links.map(e=>(e.getAttribute('aria-label')||e.innerText||e.textContent||'').trim()).filter(Boolean).slice(0,32)};
})(SETTINGS)'''


async def verify_autonomous_login(browser, binding, grant):
    """A separate compound DOM/AX capability, never a fabricated EvidenceConfig."""
    import asyncio
    import json
    from urllib.parse import urlsplit
    from browser.discovery import login_page_context
    from modules.whatsapp.browser_baseline import reject_security_negatives

    samples=[]
    for index in range(2):
        grant.require_unexpired()
        await binding.require_current(browser)
        await reject_security_negatives(browser)
        before=await login_page_context(browser)
        url=await browser.page.url()
        parsed=urlsplit(url)
        if (not browser.policy.permits(url) or parsed.hostname!='tprappin2r.netcoresmartech.com'
                or parsed.scheme!='https' or parsed.username or parsed.password
                or parsed.path!='/'+grant.tenant+'/admin/index.php/campaign/unified'
                or not before.get('primary_document_coherent') or not before.get('sdk_page_active')):
            raise V2Stop('AUTONOMOUS_AUTHENTICATION_PROTECTED_TENANT_DOCUMENT_REQUIRED',owner='authentication',unsafe=True)
        facts=await observe_autonomous_landmarks(browser,binding,grant.tenant)
        after=await login_page_context(browser)
        await binding.require_current(browser)
        await reject_security_negatives(browser)
        if before!=after or url!=await browser.page.url():
            raise V2Stop('AUTONOMOUS_AUTHENTICATION_DOCUMENT_CHANGED',owner='authentication',unsafe=True)
        if facts.get('scope_bounded') is not True:
            raise V2Stop('AUTONOMOUS_AUTHENTICATION_SCOPE_INCOMPLETE',owner='authentication',unsafe=True)
        browser.trace.agent_event('autonomous_login_landmarks',role='observer',**facts)
        require_landmarks(facts)
        samples.append(before)
        if index==0:
            await asyncio.sleep(browser.config.login_stable_seconds)
    if samples[0]!=samples[1]:
        raise V2Stop('AUTONOMOUS_AUTHENTICATION_DOCUMENT_CHANGED',owner='authentication',unsafe=True)
    await grant.bind(browser,binding)
    return {'verification':'AUTHENTICATED_AND_VERIFIED','authentication_verified':True,
            'method':'PROTECTED_SEMANTIC_DOM_AX','page_context':samples[-1]}


async def observe_autonomous_landmarks(browser, binding, tenant):
    """Read bounded semantic DOM and native AX identities; no route authorization."""
    import json
    facts=await browser.page.evaluate(LANDMARK_DOM.replace('SETTINGS',json.dumps({'tenant':tenant})))
    shell_selector=facts.pop('shell_selector',None)
    link_selectors=facts.pop('link_selectors',[])
    async def native_backend(selector):
        object_id=None
        try:
            result=await browser.guard.send('Runtime.evaluate',{'expression':'document.querySelector('+json.dumps(selector)+')','returnByValue':False},binding.session)
            object_id=result.get('result',{}).get('objectId')
            if object_id:
                result=await browser.guard.send('DOM.describeNode',{'objectId':object_id,'depth':0},binding.session)
                return result.get('node',{}).get('backendNodeId')
        finally:
            if object_id:
                await browser.guard.send('Runtime.releaseObject',{'objectId':object_id},binding.session)
    shell_backend=await native_backend(shell_selector) if shell_selector else None
    link_backends={await native_backend(selector) for selector in link_selectors}
    link_backends.discard(None)
    response=await browser.guard.send('Accessibility.getFullAXTree',{},binding.session)
    nodes=response.get('nodes',[])
    exposed=[n for n in nodes if n.get('ignored') is False]
    # Values are compared privately in memory and never enter evidence/logs.
    names=facts.pop('link_names',[])
    facts.update(tenant_ax=any(n.get('name',{}).get('value')==tenant for n in exposed),
        shell_ax=bool(shell_backend) and any(n.get('role',{}).get('value') in {'main','application'} and n.get('backendDOMNodeId')==shell_backend for n in exposed),
        navigation_ax=any(n.get('role',{}).get('value')=='link' and n.get('backendDOMNodeId') in link_backends and n.get('name',{}).get('value') in names for n in exposed))
    return facts
