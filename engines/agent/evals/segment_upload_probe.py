"""Offline proof, in the real container browser, of what cannot be tested without one:

1. the page readings understand the modelled pages and return no contact value;
2. the production upload tool (SegmentTools.upload_segment_csv: protected tab, Observer, job journal, Stagehand)
   gives a file to the hidden input, and the page sends it once, whole and under its own name;
3. an input of a page that has since been replaced is refused, and nothing is sent.

Local pages only: no Netcore, no model. Only the tenant's address is replaced, by the local server's.
Run: netcore-xvfb /opt/venv/agent/bin/python -m evals.segment_upload_probe
"""
import asyncio
import hashlib
import json
import re
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.config import Config, OriginPolicy
from app.trace import Trace
from browser.observed_control import observed_node
from browser.protected_tabs import bind_confirmed_primary_tab, create_protected_tab
from browser.stagehand_client import StagehandClient
from evals.segment_pages import CONFIG, PAGES, problems
from modules.rcs import observer as shared_observer
from modules.segment import contract, job as jobs, pages
from modules.segment.input_file import PreparedFile
from modules.segment.tools import GOAL_COMPLETE, SegmentTools
from modules.segment.upload import select_file
from modules.segment.workflow import MAX_AGENT_CSV_BYTES
from modules.whatsapp.contract import SetupStop

LIST_ID = '40001'
PAYLOAD = contract.validate({
    'operation': contract.OPERATION, 'list_name': CONFIG['list_name'], 'audience_type': 'identified',
    'upload_method': 'bulk_upload', 'fix_typos': True, 'columns': list(contract.COLUMNS),
    'attribute_mapping': dict(CONFIG['mapping'])})
STYLE = ('<style>' + ','.join(('nxt-lists-listing', 'nxt-data-table', 'nxt-create-list', 'nxt-add-contacts',
         'nxt-upload-file', 'nxt-file-upload', 'nxt-map-attributes', 'nxt-status', 'nxt-view-logs', 'mat-select',
         'mat-chip-option', 'mat-radio-button')) + '{display:block}</style>')
SIZES = (200, 64 * 1024, MAX_AGENT_CSV_BYTES)
# The file input is hidden and a visible button opens it. Choosing a file uploads it; NEXT STEP follows the answer.
PAGE = '<!doctype html><title>probe</title>' + STYLE + '''<main><nxt-upload-file>
<nxt-file-upload><button id="choose">Choose file</button><input type="file" accept=".csv" style="display:none"></nxt-file-upload>
<span id="name"></span><h3>Fix typos</h3><button role="switch" aria-checked="true">on</button>
<mat-select id="nxt-select_lists_dropdown"><mat-chip-option><button role="option">ATTO_TEST_LIST</button></mat-chip-option>
</mat-select></nxt-upload-file><button data-sit="contact-next-step" disabled>NEXT STEP</button></main><script>
const input = document.querySelector('input');
document.querySelector('#choose').addEventListener('click', () => input.click());
input.addEventListener('change', async event => {
 const file = event.target.files[0], form = new FormData(); form.append('file', file);
 const answer = await fetch('/contacts/upload_contacts', {method: 'POST', body: form});
 if (!answer.ok) return;
 const name = document.querySelector('#name');
 name.className = 'nxt-semi-bold word-break'; name.textContent = file.name;
 document.querySelector('[data-sit="contact-next-step"]').disabled = false; });
</script>'''


class Server:
    def __enter__(self):
        received = self.received = []

        class Handler(BaseHTTPRequestHandler):
            def answer(self, body, kind):
                self.send_response(200)
                self.send_header('Content-Type', kind)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self.answer(PAGE.encode(), 'text/html; charset=utf-8')

            def do_POST(self):
                received.append(self.rfile.read(int(self.headers['Content-Length'])))
                self.answer(b'{}', 'application/json')

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.origin = f'http://127.0.0.1:{self.server.server_port}'
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()


def csv_file(folder, size):
    path = Path(folder) / f'atto-probe-u{size}.csv'
    path.write_bytes((b'CUSTID,EMAIL,MOBILE,FIRSTNAME\r\n' + b'T1,a@example.test,,A\r\n' * (size // 22 + 1))[:size])
    return PreparedFile(path, path.name, size, hashlib.sha256(path.read_bytes()).hexdigest(), 1)


async def open_upload_page(tools, server):
    await tools.browser.navigate(f'{server.origin}/admin{contract.UPLOAD_PATH}?list_id={LIST_ID}')
    tools.observer.stage = 'audience'
    await tools.observer.protect(settling=True)


async def stale_input_refused(tools, server, prepared):
    """The target check itself: an input of an earlier document must not receive the file."""
    page, _ = await tools.observer.sample()
    selector = page['controls']['file_input']
    identity = await observed_node(tools.browser, selector)
    await open_upload_page(tools, server)
    try:
        await select_file(tools.browser, selector, identity, prepared.path)
    except SetupStop as error:
        return error.code == 'STALE_CONTROL_REFERENCE' and not server.received
    return False


async def upload(browser, dashboard, binding, server, size, folder):
    """One upload through the production tool, on the CONTINUE route of a new job in a temporary folder."""
    prepared = csv_file(folder, size)
    job = jobs.open_job(Path(folder) / f'job-{size}', tenant=contract.TENANT, list_name=PAYLOAD['list_name'],
                        payload_sha256='a' * 64, csv_sha256=prepared.sha256, approval='c' * 64)[0]
    server.received.clear()
    with job.lock():
        job.claim(jobs.CREATE)
        job.dispatched(jobs.CREATE)
        job.list_verified(LIST_ID, 'probe')
        job.resolve(jobs.CREATE, 'verified')
        tools = SegmentTools(
            browser, binding, PAYLOAD, dashboard=dashboard, job=job, route=jobs.ROUTE_CONTINUE,
            stage_fields=contract.stage_fields(jobs.ROUTE_CONTINUE), goal=GOAL_COMPLETE,
            grant=SimpleNamespace(require_unexpired=lambda: None), prepared=prepared, list_id=LIST_ID)
        async with tools.observer_scope() as observer:
            tools.observer_client = observer
            await open_upload_page(tools, server)
            stale = await stale_input_refused(tools, server, prepared)
            await open_upload_page(tools, server)
            for name in ('contact_type', 'upload_method'):      # proved on the drawer, which this probe skips
                tools.observer.established[name] = True
            result = await tools.upload_segment_csv()
        outcome = job.state().write(jobs.UPLOAD)
    await asyncio.sleep(1)
    bodies, data = list(server.received), prepared.path.read_bytes()
    names = [re.search(rb'filename="([^"]*)"', body) for body in bodies]
    return {'size': size, 'tool_ok': result.get('ok') is True, 'code': result.get('code'),
            'journal_verified': outcome is not None and outcome.outcome == 'verified', 'requests': len(bodies),
            'whole': len(bodies) == 1 and data in bodies[0],
            'own_name': len(bodies) == 1 and bool(names[0]) and names[0].group(1).decode() == prepared.name,
            'stale_input_refused': stale}


REQUIRED = ('tool_ok', 'journal_verified', 'whole', 'own_name', 'stale_input_refused')


def failure(error):
    """An error as one line, with the code locations that led to it (no values)."""
    where, trace = [], error.__traceback__
    while trace is not None:
        where.append(f'{Path(trace.tb_frame.f_code.co_filename).name}:{trace.tb_lineno}')
        trace = trace.tb_next
    cause = error.__cause__ or error.__context__
    return {'error': type(error).__name__, 'code': getattr(error, 'code', None), 'text': str(error)[:200],
            'cause': f'{type(cause).__name__}: {cause}'[:200] if cause else None, 'where': where[-6:]}


async def main():
    failed = False
    with Server() as server, tempfile.TemporaryDirectory() as folder, \
            patch.object(contract, 'ROOT_URL', server.origin + '/admin'), \
            patch.object(shared_observer, 'tenant_route', lambda url: url.startswith(server.origin + '/admin/')):
        # As in production: incognito, headed, and the work done in a protected tab beside the dashboard's.
        browser = StagehandClient(
            Config(Config.load().executable, headless=False, login_url='about:blank', expected_host='127.0.0.1',
                   max_actions=1000, timeout_seconds=900, incognito=True),
            OriginPolicy({server.origin}), Trace(), fixture=True)
        try:
            await browser.start()
            await browser.page.goto(server.origin + '/')
            for name, body in PAGES.items():
                await browser.page.evaluate('(html => { document.body.innerHTML = html })(' + json.dumps(STYLE + body) + ')')
                wrong = problems(name, await browser.page.evaluate(pages.probe(CONFIG)))
                failed |= bool(wrong)
                print(json.dumps({'page': name, 'ok': not wrong, 'problems': wrong}), flush=True)
            dashboard = bind_confirmed_primary_tab(browser)
            browser.page, binding = await create_protected_tab(browser, explicit_context=True)
            for size in SIZES:
                try:
                    found = await upload(browser, dashboard, binding, server, size, folder)
                    good = all(found[key] for key in REQUIRED)
                except Exception as error:
                    found, good = {'size': size, **failure(error)}, False
                failed |= not good
                print(json.dumps({'upload': found, 'ok': good}), flush=True)
        except Exception as error:
            failed = True
            print(json.dumps({'probe': failure(error), 'stage': getattr(browser, 'tab_binding_stage', None), 'ok': False}),
                  flush=True)
        finally:
            await browser.close()
    print('SEGMENT PROBE ' + ('FAILED' if failed else 'OK'), flush=True)
    raise SystemExit(int(failed))


if __name__ == '__main__':
    asyncio.run(main())
