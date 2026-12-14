"""Observer.protect() in actual local Chromium (opt-in: RUN_RCS_TTL_FIXTURE=1). No Netcore, no model, no credentials.

Production pieces throughout: StagehandClient with its navigation guard and origin policy, create_protected_tab,
the SDK page as the campaign uses it, Observer.protect. Only the tenant and campaign route predicates are pointed at the local server.

Live 0df2280f and 91ac466c (WhatsApp, 2026-12-14): on the newly opened Setup page, beside an iframe whose document
the policy blocked, one Observer sample outlasted the 1-second window while the page's URL gained its fragment between
the two reads of that sample (sdk_url_stable false, SDK/CDP difference empty), and that one sample stopped the run.
"""
import asyncio
import json
import os
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from modules.whatsapp.contract import SetupStop, V2Stop

ROUTE = '/tenant/admin/index.php/campaign/whatsapp_campaign/create/whatsapp/regular'
OTHER_TENANT_PAGE = '/tenant/admin/index.php/campaign/list'
pytestmark = pytest.mark.skipif(os.getenv('RUN_RCS_TTL_FIXTURE') != '1', reason='Explicit local Chromium fixture')


@contextmanager
def server(html=''):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.server.paths.append(self.path)
            body = html.replace('OUTSIDE', getattr(self.server, 'outside', '')).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    httpd.paths = []
    httpd.origin = f'http://127.0.0.1:{httpd.server_port}'
    worker = Thread(target=lambda: httpd.serve_forever(poll_interval=.05), daemon=True)
    worker.start()
    try:
        yield httpd
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(2)


SETUP_HTML = ('<html><body><h1>Create campaign</h1><form><label>Campaign name<input name="n"></label></form>'
              '<iframe src="OUTSIDE/widget"></iframe></body></html>')


class LocalChannel:
    """The WhatsApp channel, with its campaign route pointed at the local Setup page."""

    def __init__(self, base, entry):
        self.base, self.entry = base, entry

    def __getattr__(self, name):
        return getattr(self.base, name)

    def campaign_route(self, url, stage):
        return stage == 'setup' and url.split('#')[0] == self.entry


@pytest.mark.asyncio
async def test_protect_in_actual_chromium(monkeypatch):
    from app.config import Config, OriginPolicy
    from app.trace import Trace
    from browser.protected_tabs import create_protected_tab
    from browser.stagehand_client import StagehandClient
    from evals.local_browser_baseline import settled
    from modules.rcs import observer as observer_module
    from modules.rcs.observer import Observer
    from modules.whatsapp.campaign_channel import WHATSAPP

    with server() as outside, server(SETUP_HTML) as site:
        site.outside = outside.origin
        netloc = urlsplit(site.origin).netloc
        monkeypatch.setattr(observer_module, 'tenant_route', lambda url: (
            urlsplit(url).netloc == netloc and urlsplit(url).path.startswith('/tenant/admin/index.php')))
        entry = site.origin + ROUTE
        trace = Trace()
        browser = StagehandClient(Config(Config.load().executable, headless=False, login_url='about:blank',
                                         expected_host='127.0.0.1', max_actions=250, timeout_seconds=120),
                                  OriginPolicy({site.origin}), trace, fixture=True)
        try:
            await browser.start()
            await browser.page.goto('about:blank')
            await settled(browser, browser.guard.primary_session)
            page, binding = await create_protected_tab(browser)
            browser.page = page
            guard = browser.guard
            dashboard = SimpleNamespace(browser=browser.browser, same_owning_session=lambda _guard: True)
            obs = Observer(browser, binding, {}, dashboard=dashboard, channel=LocalChannel(WHATSAPP, entry))

            # Entry: the bound blank document, exactly as recorded at binding.
            blank = await obs.protect()
            assert blank[-1] == 'about:blank'

            # Approved navigation to Setup; the page's iframe document on another origin is blocked as a subframe.
            await browser.navigate(entry)
            obs.stage = 'setup'
            setup = await obs.protect(settling=True)
            assert setup[-1] == entry and setup[3] > blank[3]
            for _ in range(40):
                if any(e.get('state') == 'REQUEST_DECISION' and e.get('policy') == 'DENY' for e in guard.lifecycle):
                    break
                await asyncio.sleep(.05)
            denied = [e for e in guard.lifecycle if e.get('state') == 'REQUEST_DECISION' and e.get('policy') == 'DENY']
            assert denied and {e['scope'] for e in denied} == {'subframe'}
            assert {e['blocked_host'] for e in denied} == {'127.0.0.1'}
            assert not guard.blocking_hosts and outside.paths == []
            assert (await obs.protect())[:-1] == setup[:-1]                       # still the same, readable document

            # Run 2 reproduced: the URL gains its fragment after the sample's first read and before its CDP frame
            # read, and that sample outlasts the whole 1-second window (a busy page). The application's own
            # same-document update; target, session, frame and loader do not change.
            send = guard.send
            armed = []

            async def slow_frame_tree(method, params=None, session=None):
                if method == 'Page.getFrameTree' and armed:
                    await send('Runtime.evaluate', {'expression': armed.pop()}, binding.session)
                    await asyncio.sleep(1.2)
                return await send(method, params, session)

            monkeypatch.setattr(guard, 'send', slow_frame_tree)
            add_fragment = 'history.replaceState(null,"",location.pathname+"#setup")'
            drop_fragment = 'history.replaceState(null,"",location.pathname)'

            # Before the correction (one sample decides): exactly the live stop.
            monkeypatch.setattr(observer_module, 'MIN_PROTECT_SAMPLES', 1)
            armed.append(add_fragment)
            with pytest.raises(V2Stop) as stop:
                await obs.protect()
            assert stop.value.code == 'WHATSAPP_PROTECTED_DOCUMENT_NOT_COHERENT' and stop.value.unsafe
            live_shape = obs.coherence[-2]
            assert live_shape['status'] == 'WAIT_READ_ONLY' and 'sdk_url_stable' in live_shape['failed_predicates']
            assert live_shape['read_differences'] == ['fragment'] and live_shape['samples'] == 1

            # After it: the same event is read again, and the settled document is admitted.
            monkeypatch.setattr(observer_module, 'MIN_PROTECT_SAMPLES', 3)
            armed.append(drop_fragment)
            document = await obs.protect()
            assert document[-1] == entry and document[:-1] == setup[:-1]
            assert [row['status'] for row in obs.coherence[-2:]] == ['WAIT_READ_ONLY', 'STABILIZED']
            assert obs.coherence[-1]['previous_failed_predicates'] == ['sdk_url_stable']

            # A real new document on the approved route: a new, coherent document generation.
            await browser.navigate(entry)
            reloaded = await obs.protect(settling=True)
            assert reloaded[3] > setup[3] and reloaded[-1] == entry

            # Unauthorized same-document route (same tenant, not this stage's route): still stops, after its samples.
            # Every sample is slow (1.2 s each, past the 1 s deadline from the first one), as on the busy live page:
            # the stop comes at exactly the third sample, so slow samples cannot extend protect() any further.
            await guard.send('Runtime.evaluate', {'expression': 'history.replaceState(null,"",'
                                                  + json.dumps(OTHER_TENANT_PAGE) + ')'}, binding.session)
            armed.extend(['0', '0', '0'])
            with pytest.raises(V2Stop) as stop:
                await obs.protect()
            assert stop.value.code == 'WHATSAPP_PROTECTED_DOCUMENT_NOT_COHERENT'
            final = obs.coherence[-1]
            assert 'approved_stage_route' in final['failed_predicates'] and final['samples'] == 3 and not armed
            assert 3600 <= final['elapsed_ms'] < 6000

            # Top-level navigation to an unapproved origin: blocked by the guard, and protect() refuses the tab.
            await guard.send('Runtime.evaluate', {'expression': 'location.href=' + json.dumps(outside.origin + '/x')},
                             binding.session)
            for _ in range(40):
                if guard.blocking_hosts or obs.stop_code:
                    break
                await asyncio.sleep(.05)
            with pytest.raises((V2Stop, SetupStop)):
                await obs.protect()
            assert outside.paths == []
            assert site.paths.count(ROUTE) == 2
        finally:
            await browser.close()
        assert trace.cleanup_result == 'CLOSED_AND_PROFILE_REMOVED'

