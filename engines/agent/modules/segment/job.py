"""The durable record of one segment job: one list, over any number of attempts.

    .runtime-state/segment/jobs/<job id>/journal.jsonl      append-only; the state is derived from it
    .runtime-state/segment/jobs/<job id>/lock               held by the one process working on the job
    .runtime-state/segment/names/<hash of tenant and name>  -> job id, created once, never replaced

Four actions change data in Netcore: ``create`` (once per job) and ``upload``, ``options`` and ``submit``
(once per numbered upload). Each is claimed on disk before it is dispatched, and resolved as verified,
rejected or uncertain. A claim is never reused or removed, so no new attempt, job, list name or payload can
repeat an action whose outcome is unknown. A damaged journal is refused, never read as empty.

Standard library only; holds no contact data.
"""
import fcntl
import hashlib
import json
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

CREATE, UPLOAD, OPTIONS, SUBMIT = 'create', 'upload', 'options', 'submit'
ACTIONS = (CREATE, UPLOAD, OPTIONS, SUBMIT)
OUTCOMES = ('verified', 'rejected', 'uncertain')

NEW, CREATING, CREATE_UNCERTAIN, LIST_READY = 'NEW', 'CREATING', 'CREATE_UNCERTAIN', 'LIST_READY'
UPLOADING, SUBMITTING, SUBMIT_UNCERTAIN = 'UPLOADING', 'SUBMITTING', 'SUBMIT_UNCERTAIN'
SUBMITTED, COMPLETE, CLOSED = 'SUBMITTED', 'COMPLETE', 'CLOSED'

# Routes: what the next attempt may do.
ROUTE_CREATE, ROUTE_CONTINUE, ROUTE_RECONCILE, ROUTE_VERIFY = 'CREATE', 'CONTINUE', 'RECONCILE', 'VERIFY'
ROUTE_APPROVAL, ROUTE_NONE = 'NEEDS_DECISION', 'NONE'
WRITING_ROUTES = frozenset({ROUTE_CREATE, ROUTE_CONTINUE})

# Operator decisions. Each is used once and changes exactly one thing.
ADOPT_LIST = 'adopt-list'                        # the uncertain create made this list (needs list_id)
NOT_CREATED = 'not-created'                      # the uncertain create made nothing: create may be tried again
ALLOW_REUPLOAD = 'allow-reupload'                # abandon the unsubmitted upload and start a new one
NOT_ACCEPTED = 'not-accepted'                    # the uncertain submit was not accepted: a new upload may start
CLOSE = 'close'                                  # end the job
DECISIONS = {ADOPT_LIST: {CREATE_UNCERTAIN}, NOT_CREATED: {CREATE_UNCERTAIN},
             ALLOW_REUPLOAD: {UPLOADING}, NOT_ACCEPTED: {SUBMIT_UNCERTAIN}, CLOSE: None}

LIST_ID = re.compile(r'\d{1,20}')
JOB_ID = re.compile(r'[a-f0-9]{12}')


class JobError(RuntimeError):
    """Refused; ``code`` is safe to show. Nothing was dispatched because of it."""

    def __init__(self, code, message=None):
        super().__init__(message or code)
        self.code = code


class JournalDamaged(JobError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def name_key(tenant, list_name):
    """Names are compared as Netcore may compare them: without case or repeated spaces."""
    return hashlib.sha256(f'{tenant}\0{" ".join(list_name.split()).casefold()}'.encode()).hexdigest()


@dataclass
class Write:
    """The latest claim of one action."""
    upload: int
    outcome: str = 'claimed'                     # claimed | dispatched | verified | rejected | uncertain
    evidence: dict = field(default_factory=dict)

    @property
    def open(self):
        return self.outcome in ('claimed', 'dispatched', 'uncertain')


@dataclass
class State:
    name: str = NEW
    facts: dict = field(default_factory=dict)    # the opening line
    list_id: str | None = None
    list_id_source: str | None = None
    upload: int = 1                              # the upload the next action belongs to
    writes: dict = field(default_factory=dict)   # (action, upload) -> Write
    request_id: str | None = None
    upload_file: str | None = None
    attempts: list = field(default_factory=list)
    checkpoint: str | None = None
    reconciliations: list = field(default_factory=list)
    reason: str | None = None

    def write(self, action):
        return self.writes.get((action, 0 if action == CREATE else self.upload))

    def submit_uncertain_at(self):
        row = self.write(SUBMIT)
        return row.evidence.get('at') if row and row.open else None


def derive(rows):
    """The state a sequence of journal lines establishes."""
    state = State()
    if not rows:
        return state
    if rows[0].get('event') != 'opened':
        raise JournalDamaged('SEGMENT_JOURNAL_DAMAGED', 'the journal does not start with an opening line')
    closed = completed = False
    for row in rows:
        event = row.get('event')
        if event == 'opened':
            if state.facts:
                raise JournalDamaged('SEGMENT_JOURNAL_DAMAGED', 'the journal is opened twice')
            state.facts = {key: value for key, value in row.items() if key not in ('event', 'seq')}
        elif event == 'attempt':
            state.attempts.append({key: row.get(key) for key in ('attempt_id', 'executor', 'route', 'at')})
        elif event == 'list':
            if state.list_id not in (None, row['list_id']):
                raise JournalDamaged('SEGMENT_JOURNAL_DAMAGED', 'the journal names two lists')
            state.list_id, state.list_id_source = row['list_id'], row.get('source')
        elif event == 'checkpoint':
            state.checkpoint = row['name']
        elif event == 'claimed':
            key = (row['action'], row['upload'])
            if key in state.writes and state.writes[key].outcome != 'released':
                raise JournalDamaged('SEGMENT_JOURNAL_DAMAGED', 'an action is claimed twice')
            state.writes[key] = Write(row['upload'], evidence={'at': row.get('at')})
        elif event in ('dispatched', *OUTCOMES):
            write = state.writes.get((row['action'], row['upload']))
            if write is None:
                raise JournalDamaged('SEGMENT_JOURNAL_DAMAGED', 'an outcome has no claim')
            write.outcome = event
            write.evidence.update(row.get('evidence') or {})
        elif event == 'released':                # claimed, provably never dispatched
            write = state.writes.get((row['action'], row['upload']))
            if write is None or write.outcome != 'claimed':
                raise JournalDamaged('SEGMENT_JOURNAL_DAMAGED', 'a dispatched action cannot be released')
            write.outcome = 'released'
        elif event == 'upload_file':
            state.upload_file = row['name']
        elif event == 'request_id':
            state.request_id = row['request_id']
        elif event == 'reconciled':
            state.reconciliations.append({key: row.get(key) for key in ('at', 'finding', 'evidence')})
        elif event == 'decision':
            decision = row['decision']
            if decision == CLOSE:
                closed = True
            elif decision == ADOPT_LIST:
                state.writes[(CREATE, 0)].outcome = 'verified'
                state.list_id, state.list_id_source = row['list_id'], 'operator_decision'
            elif decision == NOT_CREATED:
                state.writes[(CREATE, 0)].outcome = 'released'
            elif decision in (ALLOW_REUPLOAD, NOT_ACCEPTED):
                state.upload += 1
                state.upload_file = None
        elif event == 'new_upload':
            state.upload += 1
            state.upload_file = None
        elif event == 'completed':
            completed = True
        else:
            raise JournalDamaged('SEGMENT_JOURNAL_DAMAGED', 'unknown journal line')
    state.name = CLOSED if closed else COMPLETE if completed else _name(state)
    return state


def _name(state):
    create, submit, upload = state.write(CREATE), state.write(SUBMIT), state.write(UPLOAD)
    if submit is not None and submit.outcome != 'released':
        if submit.outcome == 'verified':
            return SUBMITTED
        return SUBMITTING if submit.outcome in ('claimed', 'dispatched') else SUBMIT_UNCERTAIN
    if upload is not None and upload.outcome != 'released':
        return UPLOADING
    if create is None or create.outcome in ('released', 'rejected'):
        # A rejected create was answered with an error before any list existed.
        return NEW if create is None or create.outcome == 'released' else CREATE_UNCERTAIN
    if create.outcome == 'verified':
        return LIST_READY if state.list_id else CREATE_UNCERTAIN
    return CREATING if create.outcome in ('claimed', 'dispatched') else CREATE_UNCERTAIN


def settle(state):
    """The state for a *new* attempt: an action left in progress by an earlier process is uncertain."""
    return {CREATING: CREATE_UNCERTAIN, SUBMITTING: SUBMIT_UNCERTAIN}.get(state.name, state.name)


def route(state):
    """(route, reason) a new attempt must take. Never guessed, and never repeats an unresolved action."""
    name = settle(state)
    if name == NEW:
        return ROUTE_CREATE, 'nothing has been created'
    if name == LIST_READY:
        return ROUTE_CONTINUE, 'the list exists and nothing has been uploaded to it'
    if name == CREATE_UNCERTAIN:
        return ROUTE_RECONCILE, 'whether the list was created is not known'
    if name == SUBMIT_UNCERTAIN:
        return ROUTE_RECONCILE, 'whether Netcore accepted the upload is not known'
    if name == UPLOADING:
        return ROUTE_APPROVAL, ('a file was sent but never submitted; uploading it again needs an operator '
                                f'decision ({ALLOW_REUPLOAD})')
    if name == SUBMITTED:
        return ROUTE_VERIFY, 'the upload was accepted; only its read-only verification remains'
    return ROUTE_NONE, 'the job is ' + name.lower()


class Job:
    """One job's journal. Every write needs ``lock()`` held by this process."""

    def __init__(self, root, job_id):
        if not JOB_ID.fullmatch(job_id or ''):
            raise JobError('SEGMENT_JOB_ID_INVALID')
        self.job_id = job_id
        self.folder = Path(root) / 'jobs' / job_id
        self.path = self.folder / 'journal.jsonl'
        self._held = False

    # ----- reading ----------------------------------------------------------------------------

    def rows(self):
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            raise JobError('SEGMENT_JOB_UNKNOWN') from None
        if not raw.endswith(b'\n'):
            raise JournalDamaged('SEGMENT_JOURNAL_DAMAGED', 'the last line of the journal is incomplete')
        rows = []
        try:
            for number, line in enumerate(raw.decode('utf-8').splitlines(), 1):
                row = json.loads(line)
                if row['seq'] != number:
                    raise ValueError
                rows.append(row)
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            raise JournalDamaged('SEGMENT_JOURNAL_DAMAGED', 'a journal line cannot be read') from None
        return rows

    def state(self):
        try:
            return derive(self.rows())
        except (KeyError, TypeError, AttributeError):
            raise JournalDamaged('SEGMENT_JOURNAL_DAMAGED', 'a journal line is incomplete') from None

    # ----- writing ----------------------------------------------------------------------------

    @contextmanager
    def lock(self):
        """One process at a time. The lock ends with the process, so a crash never leaves it held."""
        self.folder.mkdir(parents=True, exist_ok=True)
        with (self.folder / 'lock').open('a+b') as stream:
            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise JobError('SEGMENT_JOB_BUSY', 'another process is working on this job') from None
            self._held = True
            try:
                yield self
            finally:
                self._held = False

    def _append(self, event, **facts):
        if not self._held:
            raise JobError('SEGMENT_JOB_NOT_LOCKED')
        seq = len(self.rows()) + 1 if self.path.exists() else 1
        line = json.dumps({'seq': seq, 'event': event, 'at': now(), **facts}, sort_keys=True) + '\n'
        descriptor = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            if os.write(descriptor, line.encode('utf-8')) != len(line.encode('utf-8')):
                raise JobError('SEGMENT_JOURNAL_WRITE_INCOMPLETE')
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        if seq == 1:
            _sync_folder(self.folder)

    def attempt(self, attempt_id, *, executor, route, **facts):
        self._append('attempt', attempt_id=str(attempt_id), executor=executor, route=route, **facts)

    def checkpoint(self, name):
        if self.state().checkpoint != name:
            self._append('checkpoint', name=name)

    def list_verified(self, list_id, source):
        if not isinstance(list_id, str) or not LIST_ID.fullmatch(list_id):
            raise JobError('SEGMENT_LIST_ID_INVALID')
        known = self.state().list_id
        if known is None:
            self._append('list', list_id=list_id, source=source)
        elif known != list_id:
            raise JobError('SEGMENT_LIST_ID_CHANGED', 'the page shows a different list than the job recorded')

    def set_upload_file(self, name):
        self._append('upload_file', name=name)

    def set_request_id(self, request_id):
        if self.state().request_id is None:
            self._append('request_id', request_id=request_id)

    def claimable(self, action):
        """None, or the code saying why this action may not be dispatched now."""
        state = self.state()
        if state.name in (COMPLETE, CLOSED):
            return 'SEGMENT_JOB_FINISHED'
        existing = state.write(action)
        if existing is not None and existing.outcome != 'released':
            return 'SEGMENT_ACTION_ALREADY_CLAIMED'
        if action == CREATE:
            return None if state.list_id is None else 'SEGMENT_LIST_ALREADY_RECORDED'
        if state.list_id is None:
            return 'SEGMENT_LIST_NOT_RECORDED'
        before = {UPLOAD: CREATE, OPTIONS: UPLOAD, SUBMIT: OPTIONS}[action]
        previous = state.write(before)
        if previous is None or previous.outcome != 'verified':
            return 'SEGMENT_PREVIOUS_ACTION_UNVERIFIED'
        return None

    def claim(self, action):
        if action not in ACTIONS:
            raise JobError('SEGMENT_ACTION_UNKNOWN')
        refusal = self.claimable(action)
        if refusal:
            raise JobError(refusal)
        self._append('claimed', action=action, upload=self._upload(action))

    def _upload(self, action):
        return 0 if action == CREATE else self.state().upload

    def dispatched(self, action):
        self._resolve('dispatched', action, {}, ('claimed',))

    def release(self, action):
        """Only before dispatch: the browser is known not to have been asked."""
        self._resolve('released', action, {}, ('claimed',))

    def resolve(self, action, outcome, **evidence):
        if outcome not in OUTCOMES:
            raise JobError('SEGMENT_OUTCOME_UNKNOWN')
        # Reconciliation may prove an uncertain action; nothing ever weakens a verified one.
        self._resolve(outcome, action, evidence, ('claimed', 'dispatched', 'uncertain'))

    def _resolve(self, event, action, evidence, allowed):
        write = self.state().write(action)
        if write is None or write.outcome not in allowed:
            raise JobError('SEGMENT_ACTION_NOT_OPEN')
        self._append(event, action=action, upload=self._upload(action), **({'evidence': evidence} if evidence else {}))

    def reconciled(self, finding, evidence):
        self._append('reconciled', finding=finding, evidence=evidence)

    def complete(self):
        if self.state().name != SUBMITTED:
            raise JobError('SEGMENT_JOB_NOT_SUBMITTED')
        self._append('completed')

    def allow_new_upload(self, reason):
        """Policy only (never the Doer): an abandoned, unsubmitted upload may be replaced."""
        if self.state().name != UPLOADING:
            raise JobError('SEGMENT_NO_UNSUBMITTED_UPLOAD')
        self._append('new_upload', reason=reason)

    def decide(self, decision, *, by, reason, list_id=None, expect_seq=None):
        """One operator decision. ``expect_seq`` ties it to the journal the operator looked at."""
        if decision not in DECISIONS:
            raise JobError('SEGMENT_DECISION_UNKNOWN')
        if not (by or '').strip() or not (reason or '').strip():
            raise JobError('SEGMENT_DECISION_NEEDS_NAME_AND_REASON')
        rows = self.rows()
        if expect_seq is not None and expect_seq != len(rows):
            raise JobError('SEGMENT_JOB_CHANGED_SINCE_STATUS')
        state = derive(rows)
        allowed = DECISIONS[decision]
        if state.name in (CLOSED, COMPLETE) or (allowed is not None and settle(state) not in allowed):
            raise JobError('SEGMENT_DECISION_NOT_APPLICABLE', f'the job is {state.name}')
        facts = {'decision': decision, 'by': by.strip()[:80], 'reason': reason.strip()[:200]}
        if decision == ADOPT_LIST:
            if not isinstance(list_id, str) or not LIST_ID.fullmatch(list_id):
                raise JobError('SEGMENT_LIST_ID_INVALID')
            facts['list_id'] = list_id
        self._append('decision', **facts)


def _sync_folder(folder):
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


# ----- the set of jobs ------------------------------------------------------------------------

def jobs(root):
    folder = Path(root) / 'jobs'
    return [Job(root, path.name) for path in sorted(folder.iterdir())
            if JOB_ID.fullmatch(path.name) and (path / 'journal.jsonl').exists()] if folder.is_dir() else []


def job_for_name(root, tenant, list_name):
    marker = Path(root) / 'names' / name_key(tenant, list_name)
    if not marker.exists():
        return None
    job_id = marker.read_text(encoding='utf-8').strip()
    if not JOB_ID.fullmatch(job_id) or not (Path(root) / 'jobs' / job_id / 'journal.jsonl').exists():
        raise JournalDamaged('SEGMENT_NAME_MARKER_DAMAGED', 'the list name belongs to a job that cannot be read')
    return Job(root, job_id)


def same_file_jobs(root, csv_sha256, *, exclude=None):
    """Jobs that have, or may have, uploaded this exact file and were not closed by the operator."""
    found = []
    for job in jobs(root):
        if job.job_id == exclude:
            continue
        state = job.state()                      # a damaged journal raises: never ignored
        if state.facts.get('csv_sha256') == csv_sha256 and state.name != CLOSED:
            found.append(job)
    return found


def open_job(root, *, tenant, list_name, payload_sha256, csv_sha256, approval, allow_same_file=None, **facts):
    """The job that owns this list name, created on first use."""
    root = Path(root)
    (root / 'names').mkdir(parents=True, exist_ok=True)
    with (root / 'open.lock').open('a+b') as stream:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        existing = job_for_name(root, tenant, list_name)
        if existing is not None:
            known = existing.state().facts
            if known.get('payload_sha256') != payload_sha256 or known.get('csv_sha256') != csv_sha256:
                raise JobError('SEGMENT_JOB_INPUT_CHANGED',
                               'this list name belongs to a job with a different payload or CSV file')
            return existing, False
        others = same_file_jobs(root, csv_sha256)
        if others and not (allow_same_file and allow_same_file == csv_sha256):
            raise JobError('SEGMENT_SAME_FILE_IN_ANOTHER_JOB',
                           'job ' + others[0].job_id + ' already uses this exact CSV file')
        job = Job(root, uuid4().hex[:12])
        with job.lock():
            job._append('opened', job_id=job.job_id, tenant=tenant, list_name=list_name,
                        payload_sha256=payload_sha256, csv_sha256=csv_sha256, approval=approval,
                        **({'same_file_approved': True} if others else {}), **facts)
        # The journal exists first: a crash here leaves an unused job, never a name without one.
        marker = root / 'names' / name_key(tenant, list_name)
        temporary = marker.with_name('.' + marker.name + '.' + job.job_id)
        temporary.write_text(job.job_id + '\n', encoding='utf-8')
        os.replace(temporary, marker)
        _sync_folder(marker.parent)
        return job, True
