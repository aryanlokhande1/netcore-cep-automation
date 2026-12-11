"""What Netcore shows about a job, read only: the lists page and the Contact logs table.

Absence proves nothing: processing can take 30 minutes, the log's date filter may hide an entry, and Netcore does
not document how long entries are kept. Only a positive finding changes the job.
"""
import asyncio

from modules.segment import job as jobs, pages
from modules.segment.contract import LISTS_PATH, LOGS_PATH, ROOT_URL
from modules.segment.observer import until
from modules.whatsapp.contract import V2Stop

# Contact logs statuses Netcore documents for a request it took on.
ACCEPTED_STATUSES = frozenset({'processed', 'completed'})


async def open_page(tools, path, ready, code):
    await tools.protect()
    tools.count_action()
    tools.observer.previous_lists = None
    await tools.browser.navigate(ROOT_URL + path)
    if tools.observer.stage == 'entry':
        tools.observer.stage = 'setup'
    await tools.observer.protect(settling=True)
    if await until(tools.observer, ready, 20) is None:
        raise V2Stop(code, owner='browser')


async def search(tools, text, *, opener, field):
    """Type a fixed, approved text into a page's own search box."""
    observer = tools.observer
    if field not in observer.facts['controls']:
        if not await tools.press(opener):
            return False
        if await until(observer, lambda facts: field in facts['controls'], 6) is None:
            return False
    await tools.protect()
    tools.count_action()
    locator = tools.browser.page.locator(observer.facts['controls'][field])
    await locator.fill(text, timeout=3000)
    await locator.click(timeout=3000)
    await tools.browser.page.key_press('Enter')
    await asyncio.sleep(1)
    return True


async def find_list(tools):
    """The job's list, looked up by its name: {found, list_id, users, candidates}."""
    observer = tools.observer
    await open_page(tools, LISTS_PATH, lambda facts: facts['lists_settled'], 'SEGMENT_LISTS_PAGE_NOT_READY')
    baseline = observer.baseline
    empty = {'found': False, 'list_id': None, 'users': None, 'candidates': None}
    if not await search(tools, observer.list_id or tools.payload['list_name'], opener='search_open', field='search_input'):
        return empty

    def narrowed(facts):
        lists = facts.get('lists')
        return facts['lists_settled'] and lists['search'] in ('name', 'id') and (
            baseline is None or lists['total'] < baseline[0])

    facts = await until(observer, narrowed, 15)
    if facts is None:
        return empty
    lists = facts['lists']
    if observer.list_id:
        row = pages.own_row(lists, observer.list_id)
        return {'found': bool(row), 'list_id': observer.list_id if row else None,
                'users': row['users'] if row else None, 'candidates': len(lists['found'])}
    exact = [row for row in lists['found'] if row['name'] == 'exact' and row['id']]
    certain = len(exact) == 1 and not lists['short'] and lists['rows'] == lists['total']
    return {'found': certain, 'list_id': exact[0]['id'] if certain else None,
            'users': exact[0]['users'] if certain else None, 'candidates': lists['exact'] + lists['short']}


async def contact_log_entry(tools, file_name, request_id):
    """The Contact logs entry of one upload: {found, request_id, status, lists}. The page shows only how many lists were
    selected, not which, and no success or failure counts."""
    observer = tools.observer
    observer.file_name, observer.request_id = file_name, request_id
    observer.log_query = request_id or file_name
    await open_page(tools, LOGS_PATH, lambda facts: 'logs' in facts and bool(
        facts['controls'].get('logs_search_input') or facts['controls'].get('logs_search_open')),
        'SEGMENT_CONTACT_LOGS_NOT_READY')
    missing = {'found': False, 'request_id': None, 'status': None, 'lists': None}
    if not await search(tools, observer.log_query, opener='logs_search_open', field='logs_search_input'):
        return missing
    facts = await until(observer, lambda facts: (facts.get('logs') or {}).get('search') == 'set' and (
        len(facts['logs']['found']) == 1), 12)
    if facts is None:
        return missing
    row = facts['logs']['found'][0]
    return {'found': True, 'request_id': row['request_id'], 'status': row['status'], 'lists': row['lists']}


def accepted(state, found, entry):
    """Why the upload is proved to have been accepted, or None.

    A log entry for our own file counts only when Netcore processed it for exactly one list: whether a file that was
    chosen but never submitted also appears there is not known."""
    if found.get('found') and state.list_id and found.get('list_id') == state.list_id and (found.get('users') or 0) > 0:
        return 'the list, which was empty, now has users'
    if entry.get('found') and (entry.get('status') or '').casefold() in ACCEPTED_STATUSES and entry.get('lists') == 1:
        return 'Contact logs show the upload as ' + entry['status'].lower()
    return None


async def reconcile(tools):
    """Read Netcore and record what it proves. Writes nothing in Netcore. Returns the finding."""
    job, state = tools.job, tools.job.state()
    name = jobs.settle(state)
    tools.observer.list_id = state.list_id
    found = await find_list(tools)
    entry = {'found': False}
    if state.upload_file or state.request_id:
        entry = await contact_log_entry(tools, state.upload_file, state.request_id)
    evidence = {'list': found, 'contact_log': entry}
    if name == jobs.CREATE_UNCERTAIN:
        create = state.write(jobs.CREATE)
        if found['found'] and found['users'] == 0 and create is not None and create.outcome == 'verified':
            job.list_verified(found['list_id'], 'lists_page')   # Netcore had confirmed the create
            finding = 'list_found_and_recorded'
        else:
            finding = 'list_found_needs_decision' if found['found'] else 'list_not_found_needs_decision'
    elif name == jobs.SUBMIT_UNCERTAIN:
        proof = accepted(state, found, entry)
        if proof:
            job.resolve(jobs.SUBMIT, 'verified', proof=proof)
            if entry.get('request_id'):
                job.set_request_id(entry['request_id'])
            finding = 'upload_accepted'
        else:
            finding = 'upload_not_proved'
    elif name == jobs.SUBMITTED:
        finding = 'upload_verified' if found['found'] else 'list_not_found'
        if entry.get('request_id'):
            job.set_request_id(entry['request_id'])
    else:
        finding = 'nothing_to_reconcile'
    job.reconciled(finding, evidence)
    if finding in ('upload_verified', 'upload_accepted') and found['found']:
        job.complete()
    tools.event('reconciled', finding=finding)
    return {'finding': finding, **evidence}
