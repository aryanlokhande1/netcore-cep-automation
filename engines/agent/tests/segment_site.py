"""A pretend Netcore for the segment tests: what each page would report, and what each save would do.

It holds no contact data. The tools and the Observer's own rules are the real ones; only the browser is replaced.
"""
import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

from modules.segment import contract, job as jobs, observer as observer_module, pages, tools as tools_module

LIST_ID = '40001'
PAYLOAD = contract.validate({
    'operation': 'create_list_bulk_upload', 'list_name': 'ATTO_TEST_LIST', 'audience_type': 'identified',
    'upload_method': 'bulk_upload', 'fix_typos': True, 'columns': list(contract.COLUMNS),
    'attribute_mapping': {'CUSTID': 'CUSTID', 'EMAIL': 'EMAIL', 'MOBILE': 'MOBILE', 'FIRSTNAME': 'FIRST_NAME'}})
DOCUMENT = ('target', 'session', 1, 1, 'frame', 'loader')


class Site:
    """Netcore's state. ``lose`` names saves whose answer never arrives; ``fail`` maps a save to an HTTP error."""

    def __init__(self, *, existing=None, users=0, lose=(), fail=None, mapping_problems=(), shown_list=None):
        self.total = 20
        self.lists = dict(existing or {})        # list id -> users
        self.users, self.lose, self.fail = users, set(lose), dict(fail or {})
        self.mapping_problems, self.shown_list = list(mapping_problems), shown_list
        self.page, self.query, self.name, self.drawer_for = 'blank', None, '', None
        self.log = []                            # contact log rows
        self.saves, self.requests = [], []       # what really happened, and the network rows
        self.file = None
        self.url_list = None
        self.search_open = False
        self.other_names = 0

    # ----- what the Doer does with the generic tools
    def search(self, text):
        self.query = text
        self.requests.append({'kind': 'list_table', 'status': 200})

    def open_drawer(self):
        self.page, self.drawer_for = 'drawer', next(iter(self.lists))

    # ----- what saves
    def save(self, kind):
        row = {'kind': kind, 'status': None}
        self.requests.append(row)
        if kind in self.fail:
            row['status'] = self.fail[kind]
            return
        self.saves.append(kind)
        if kind == 'create':
            self.lists[LIST_ID] = self.users
        if kind in self.lose:
            return
        row['status'] = 200
        if kind == 'create':
            self.page, self.drawer_for = 'drawer', LIST_ID
        elif kind == 'upload':
            self.file = True
        elif kind == 'options':
            self.page = 'mapping'
        elif kind == 'submit':
            self.page = 'status'

    def press(self, control):
        if control == 'create_new':
            self.page = 'create'
        elif control == 'create_submit':
            self.save('create')
        elif control == 'drawer_next':
            self.page, self.url_list = 'upload', self.drawer_for
        elif control == 'next_step':
            self.save('submit' if self.page == 'mapping' else 'options')
        elif control == 'done':
            self.page, self.query = 'lists', None
        elif control in ('search_open', 'logs_search_open'):
            self.search_open = True

    def navigate(self, url):
        self.page = 'logs' if 'view_logs' in url else 'lists'
        self.query, self.search_open = None, False

    # ----- what the page reports
    def facts(self, config):
        path = {'upload': contract.UPLOAD_PATH, 'mapping': contract.UPLOAD_PATH, 'status': contract.UPLOAD_PATH,
                'logs': contract.LOGS_PATH}.get(self.page, contract.LISTS_PATH)
        shown = self.shown_list or self.url_list
        query = f'?list_id={shown}' if path == contract.UPLOAD_PATH else ''
        controls, out = {}, {'menu_open': False, 'ready': True}

        def control(*names):
            controls.update({name: name for name in names})

        if self.page == 'lists':
            found = list(self.lists.items()) if self.query else []
            by_id = bool(self.query) and self.query in self.lists
            found = [(i, u) for i, u in found if not by_id or i == self.query]
            total = len(found) + self.other_names if self.query else self.total
            out['lists'] = {'total': total, 'rows': min(total, 20), 'empty': total == 0, 'exact': len(found), 'short': 0,
                            'found': [{'id': i, 'name': 'exact', 'users': u} for i, u in found
                                      if not config['list_id'] or i == config['list_id']],
                            'search': ('id' if by_id else 'name') if self.query else 'empty' if self.search_open else None}
            control('create_new', 'search_input' if self.query or self.search_open else 'search_open', 'row_menu')
        elif self.page == 'create':
            named = self.name == config['list_name']
            out['create'] = {'name': named, 'description': True, 'submit': named}
            control('create_name', *(['create_submit'] if named else []))
        elif self.page == 'drawer':
            out['drawer'] = {'identified': True, 'bulk': True, 'next': True}
            control('drawer_next')
        elif self.page == 'upload':
            out['upload'] = {'inputs': 1, 'file': bool(self.file), 'any_file': bool(self.file), 'next': bool(self.file),
                             'fix_typos': 'true', 'chips': 1, 'list': True}
            control('file_input', *(['next_step'] if self.file else []))
        elif self.page == 'mapping':
            out['mapping'] = {'rows': 4, 'complete': True, 'problems': self.mapping_problems, 'next': True}
            control('next_step')
        elif self.page == 'status':
            out['status'] = {'accepted': True, 'request_id': '700001'}
            control('done')
        elif self.page == 'logs':
            out['logs'] = {'rows': 5, 'found': [dict(row) for row in self.log] if self.query else [],
                           'search': 'set' if self.query else None}
            control('logs_search_input' if self.query or self.search_open else 'logs_search_open')
        return {**out, 'controls': controls, 'url': contract.ROOT_URL + path + query}


class Page:
    def __init__(self, site):
        self.site, self.target, self.typed = site, None, None

    async def evaluate(self, script):
        if script.startswith(pages.CLICK_POINT):
            self.target = json.loads(script[len(pages.CLICK_POINT) + 1:-1])
            return [1, 1]
        raise AssertionError('unexpected script')

    async def click(self, x, y):
        self.site.press(self.target)

    def locator(self, selector):
        async def fill(text, timeout=None):
            self.typed = text

        async def click(timeout=None):
            pass
        return SimpleNamespace(fill=fill, click=click)

    async def key_press(self, key):
        self.site.search(self.typed)


class Trace:
    def __init__(self):
        self.events, self.actions, self.run_id, self.agent_stage = [], 0, 'a' * 32, 'login'

    def agent_event(self, kind, *, role=None, **data):
        self.events.append({'agent_execution': {'id': f'{self.run_id}:{len(self.events)}', 'kind': kind, 'role': role, **data}})


class Client:
    """The Observer's read-only scope."""

    def __init__(self, observer):
        self.observer = observer

    async def read(self, name, arguments):
        facts, _ = await self.observer.sample()
        return self.observer.readback(facts)


def make_tools(site, job, *, route, goal='complete', file_name='atto.csv'):
    """SegmentTools on the pretend site."""
    site.requests = []                           # a new browser has seen no request yet
    trace = Trace()
    browser = SimpleNamespace(page=Page(site), trace=trace, budget=lambda: None,
                              guard=SimpleNamespace(readonly_observer=None))

    async def navigate(url):
        site.navigate(url)

    browser.navigate = navigate

    def init(self, browser, binding, payload, *, dashboard, channel):
        self.browser, self.binding, self.payload, self.stage, self.last, self.coherence = (
            browser, binding, payload, 'entry', {}, [])

    async def protect(self, **_):
        return DOCUMENT

    async def sample(self, **_):
        self.network.rows = site.requests
        facts = site.facts(self.config())
        self.absorb(facts)
        return facts, DOCUMENT

    class FakeObserver(observer_module.SegmentObserver):
        pass

    FakeObserver.protect, FakeObserver.sample = protect, sample
    grant = SimpleNamespace(require_unexpired=lambda: None)
    prepared = SimpleNamespace(name=file_name, path=Path('/tmp') / file_name, recheck=lambda: None)
    state = job.state()
    with patch.object(observer_module.ProtectedObserver, '__init__', init), \
            patch.object(tools_module, 'SegmentObserver', FakeObserver):
        tools = tools_module.SegmentTools(
            browser, SimpleNamespace(session='session'), PAYLOAD, dashboard=None, job=job, route=route,
            stage_fields=contract.stage_fields(route if route == 'CREATE' else 'CONTINUE'), goal=goal, grant=grant,
            prepared=prepared, list_id=state.list_id)
    tools.observer_client = Client(tools.observer)
    return tools


@asynccontextmanager
async def fast(site):
    """Replace the two calls that need a real browser, and wait less."""
    async def node(browser, selector):
        return selector

    async def select(browser, selector, identity, path):
        site.save('upload')

    real = asyncio.sleep
    with patch.object(tools_module, 'observed_node', node), patch.object(tools_module, 'select_file', select), \
            patch.object(observer_module, 'monotonic', lambda: monotonic() * 40), \
            patch('asyncio.sleep', lambda seconds: real(min(seconds, .01))):
        yield


def open_job(root, **changes):
    return jobs.open_job(root, **{'tenant': contract.TENANT, 'list_name': PAYLOAD['list_name'],
                                  'payload_sha256': 'a' * 64, 'csv_sha256': 'b' * 64, 'approval': 'c' * 64, **changes})[0]


def call(tools, name):
    """A Doer tool call, with the same error handling the Doer's calls have."""
    return tools._invoke(name, getattr(tools, name))


async def to_list(site, tools):
    """The CREATE route up to the open upload page."""
    results = [await call(tools, 'open_segment_lists')]
    site.search(PAYLOAD['list_name'])
    await call(tools, 'observe_segment')
    results.append(await call(tools, 'observe_segment'))
    results.append(await call(tools, 'advance_segment'))
    site.name = PAYLOAD['list_name']
    results.append(await call(tools, 'create_segment_list'))
    results.append(await call(tools, 'advance_segment'))
    return results


async def to_drawer(site, tools):
    """The CONTINUE route up to the Add contacts drawer."""
    results = [await call(tools, 'open_segment_lists')]
    site.search(tools.observer.list_id)
    await call(tools, 'observe_segment')
    results.append(await call(tools, 'observe_segment'))
    site.open_drawer()
    results.append(await call(tools, 'advance_segment'))
    results.append(await call(tools, 'advance_segment'))
    return results


async def to_end(site, tools):
    """From the open upload page to the final check."""
    return [await call(tools, name) for name in ('upload_segment_csv', 'save_upload_options', 'submit_segment_upload',
                                                 'advance_segment')]
