"""Independent Observer for the segment agent: what the page and the network prove.

Ownership, tenant and document checks are the shared RCS Observer's, unchanged. This module adds the segment
page reading, which fields are established, and which server requests were answered.
"""
import asyncio
from time import monotonic

from stagehand.rpc_client import RPCError

from app.browser_mcp import EmptyArguments
from modules.rcs.observer import SAMPLE_ATTEMPTS, Observer as ProtectedObserver, context_lost
from modules.segment import pages
from modules.segment.contract import COLUMNS, page_route
from modules.whatsapp.contract import V2Stop


class SegmentChannel:
    """What the shared Observer and evidence code ask a channel for."""
    name, code, slug = 'Segment', 'SEGMENT', 'segment'

    @staticmethod
    def c(suffix):
        return 'SEGMENT_' + suffix

    @staticmethod
    def kind(suffix):
        return 'segment_' + suffix

    @staticmethod
    def campaign_route(url, stage):
        return page_route(url) != 'other'


SEGMENT_CHANNEL = SegmentChannel()


class NetworkEvidence:
    """Counts and answers of the known requests. Only the request kind and status are kept: the event itself,
    which may carry the uploaded file, is dropped at once."""

    def __init__(self, session):
        self.session = session
        self.rows = []
        self.open = {}

    def attach(self, guard):
        previous = guard.readonly_observer

        def observe(event):
            self.see(event)
            if previous:
                previous(event)

        guard.readonly_observer = observe
        self.guard, self.observe = guard, observe

    def attached(self):
        """The guard drops an observer that ever raised; without it no write can be verified."""
        return self.guard.readonly_observer is self.observe

    def see(self, event):
        if event.get('sessionId') not in (None, self.session):
            return
        params = event.get('params') or {}
        if event.get('method') == 'Network.requestWillBeSent':
            request = params.get('request') or {}
            if request.get('method') != 'POST':
                return
            path = str(request.get('url') or '').split('?')[0].split('#')[0]
            for kind, suffix in (*pages.WRITE_API.items(), *pages.READ_API.items()):
                if path.endswith(suffix):
                    row = {'kind': kind, 'status': None}
                    self.rows.append(row)
                    self.open[params.get('requestId')] = row
        elif event.get('method') == 'Network.responseReceived':
            row = self.open.get(params.get('requestId'))
            status = (params.get('response') or {}).get('status')
            if row is not None and isinstance(status, (int, float)):
                row['status'] = int(status)

    def of(self, kind, since=0):
        return [row for row in self.rows[since:] if row['kind'] == kind]

    def mark(self):
        return len(self.rows)

    def writes(self):
        return [row['kind'] for row in self.rows if row['kind'] in pages.WRITE_API]


class SegmentObserver(ProtectedObserver):
    channel = SEGMENT_CHANNEL

    def __init__(self, browser, binding, payload, *, dashboard, route, fields, list_id=None, file_name=None,
                 request_id=None):
        super().__init__(browser, binding, payload, dashboard=dashboard, channel=SEGMENT_CHANNEL)
        self.network = NetworkEvidence(binding.session)
        self.network.attach(browser.guard)
        self.route, self.stage_field_names = route, fields
        self.list_id, self.file_name, self.request_id = list_id, file_name, request_id
        self.log_query = None
        self.baseline = None                     # (total, table requests) of the unfiltered lists page
        self.verdict = None
        self.users = None
        self.established = {}                    # proved earlier in this session; the page has moved on since
        self.facts = {}
        self.previous_lists = None

    # ----- reading ----------------------------------------------------------------------------

    def config(self):
        payload = self.payload
        return {'list_name': payload['list_name'], 'list_id': self.list_id, 'file_name': self.file_name,
                'request_id': self.request_id, 'log_query': self.log_query, 'columns': list(COLUMNS),
                'description': payload.get('list_description', ''), 'mapping': payload['attribute_mapping'],
                'defaults': payload['default_values']}

    async def sample(self, **_):
        """One coherent read: the same protected document before and after it."""
        script = pages.probe(self.config())
        for attempt in range(SAMPLE_ATTEMPTS):
            document = await self.protect()
            try:
                facts = await self.browser.page.evaluate(script)
            except RPCError as error:
                if attempt + 1 >= SAMPLE_ATTEMPTS or not context_lost(error):
                    raise
            else:
                if document == await self.protect():
                    break
                if attempt + 1 >= SAMPLE_ATTEMPTS:
                    raise V2Stop('SEGMENT_OBSERVATION_DOCUMENT_CHANGED', owner='browser', unsafe=True)
            await asyncio.sleep(.25)
        self.absorb(facts)
        return facts, document

    def absorb(self, facts):
        """Update what this session has established. ``url`` is used here and goes no further."""
        url = facts.pop('url')
        facts['route'] = page_route(url)
        lists = facts.get('lists')
        settled = pages.lists_settled(lists) and lists == self.previous_lists
        self.previous_lists = lists
        facts['lists_settled'] = settled
        if settled and lists['search'] in (None, 'empty'):
            self.baseline = (lists['total'], len(self.network.of('list_table')))
        if facts['route'] == 'upload':
            shown = pages.upload_page_list_id(url)
            facts['upload_list_id'] = shown
            if self.list_id and shown and shown != self.list_id:
                raise V2Stop('SEGMENT_LIST_IDENTITY_CHANGED', owner='uncertain_write', unsafe=True)
        if settled and lists['search'] in ('name', 'id') and self.searched(lists):
            if self.route == 'CREATE' and not self.list_id:
                self.verdict = pages.name_verdict(lists)
                if self.verdict == 'absent':
                    self.established['list_search'] = True
            elif self.list_id:
                row = pages.own_row(lists, self.list_id)
                self.users = row['users'] if row else None
                self.established['list_search'] = bool(row) and (
                    row['users'] == 0 or self.established.get('upload_request') is True)
        for key, name in (('identified', 'contact_type'), ('bulk', 'upload_method')):
            if facts.get('drawer'):
                self.established[name] = facts['drawer'][key] is True
        upload = facts.get('upload')
        if upload and upload['any_file']:
            self.established['csv_file'] = upload['file'] and upload['next']
            self.established['fix_typos'] = upload['fix_typos'] == ('true' if self.payload['fix_typos'] else 'false')
            self.established['selected_list'] = upload['list']
        if (facts.get('status') or {}).get('accepted'):
            self.established['upload_request'] = True
            self.request_id = self.request_id or facts['status']['request_id']
        self.facts = facts

    def searched(self, lists):
        """The table was reloaded for this search and shows fewer lists than before it."""
        return (self.baseline is not None and lists['total'] < self.baseline[0]
                and len(self.network.of('list_table')) > self.baseline[1])

    def readback(self, facts):
        """Every field of the current stage, from the page now or proved earlier in this session."""
        create, mapping, drawer = facts.get('create') or {}, facts.get('mapping') or {}, facts.get('drawer')
        now = {
            'list_search': self.established.get('list_search') is True,
            'list_name': create.get('name') is True,
            'list_description': create.get('description') is True,
            'add_contacts': drawer is not None or facts['route'] == 'upload',
            'attribute_mapping': bool(mapping) and mapping['complete'] and not mapping['problems'],
            'final_list': self.established.get('final_list') is True,
        }
        names = self.stage_field_names.get(self.stage, ())
        fields = {name: now.get(name, self.established.get(name) is True) for name in names}
        result = {'stage': self.stage, 'visible': self.visible(facts), 'fields': fields,
                  'bound_controls': self.bound(facts), 'page': self.page_state(facts)}
        self.last = result
        return result

    def visible(self, facts):
        return {'setup': bool(facts.get('lists') or facts.get('create') or facts.get('drawer')),
                'audience': bool(facts.get('drawer') or facts.get('upload')),
                'content': bool((facts.get('upload') or {}).get('any_file') or facts.get('mapping')),
                'schedule': bool(facts.get('status')), 'preview': bool(facts.get('lists'))}.get(self.stage, False)

    @staticmethod
    def bound(facts):
        """Fields whose own control the page shows now."""
        controls = facts['controls']
        owners = {'list_search': ('search_input', 'search_open'), 'list_name': ('create_name',),
                  'list_description': ('create_description',), 'add_contacts': ('row_menu', 'menu_add_contacts'),
                  'contact_type': ('identified',), 'upload_method': ('bulk',), 'csv_file': ('file_input',),
                  'fix_typos': ('fix_typos',)}
        bound = [name for name, keys in owners.items() if any(key in controls for key in keys)]
        if (facts.get('upload') or {}).get('chips'):
            bound.append('selected_list')
        if facts.get('mapping'):
            bound.append('attribute_mapping')
        return bound

    def page_state(self, facts):
        """A short, public description of where the page is."""
        lists, mapping = facts.get('lists') or {}, facts.get('mapping')
        state = {'route': facts['route'], 'create_form_open': bool(facts.get('create')),
                 'add_contacts_open': bool(facts.get('drawer')), 'actions_menu_open': facts['menu_open'],
                 'upload_page_open': bool(facts.get('upload')), 'mapping_open': bool(mapping),
                 'confirmation_open': bool(facts.get('status'))}
        if lists:
            state.update(search=lists['search'] or 'closed', lists_settled=facts['lists_settled'])
        if self.verdict and self.route == 'CREATE':
            state['name_check'] = self.verdict
        if mapping:
            state['mapping_problems'] = mapping['problems']
        return {key: value for key, value in state.items() if value not in (False, None, [])}


class ObserverMCP:
    """The read-only Observer tool, served in its own scope."""
    mcp_scope_stage = 'segment_observer'

    def __init__(self, executor):
        self.executor, self.observer, self.browser = executor, executor.observer, executor.browser

    @property
    def stage(self):
        return self.observer.stage

    async def protect(self):
        return await self.observer.protect()

    async def inspect(self):
        facts, _ = await self.observer.sample()
        return self.observer.readback(facts)

    def registered_tools(self):
        from langchain_core.tools import StructuredTool

        async def read_segment_page():
            return await self.inspect()

        return [StructuredTool.from_function(coroutine=read_segment_page, name='read_segment_page',
                                             args_schema=EmptyArguments,
                                             description='Read the segment page and which fields it proves.')]


async def until(observer, predicate, seconds, *, poll=.5):
    """Sample until ``predicate(facts)`` is true. Returns the facts, or None after ``seconds``. Read only."""
    deadline = monotonic() + seconds
    while True:
        facts, _ = await observer.sample()
        if predicate(facts):
            return facts
        if monotonic() >= deadline:
            return None
        await asyncio.sleep(poll)
