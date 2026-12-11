"""Result of one segment agent run: schema "netcore.segment.result" v1, the same as the verified script's, plus
``agent`` and ``job``. Holds identities, states and codes; never a CSV value, a default value or a credential.

Standard library only.
"""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from modules.segment import job as jobs

SCHEMA, SCHEMA_VERSION = 'netcore.segment.result', 1
STATUS_BY_CODE = {0: 'verified', 1: 'failed', 2: 'invalid_input', 3: 'uncertain', 4: 'conflict', 130: 'interrupted'}
UPLOAD_ACCEPTED, LIST_READY = 'SEGMENT_UPLOAD_ACCEPTED', 'SEGMENT_LIST_READY'
READ_ONLY_VERIFIED, RECONCILED = 'SEGMENT_READ_ONLY_VERIFIED', 'SEGMENT_RECONCILED'
SUCCESS = frozenset({UPLOAD_ACCEPTED, LIST_READY, READ_ONLY_VERIFIED, RECONCILED})
PROVED_FINDINGS = frozenset({'upload_accepted', 'upload_verified', 'list_found_and_recorded'})
UNCERTAIN_STATES = frozenset({jobs.CREATING, jobs.CREATE_UNCERTAIN, jobs.UPLOADING, jobs.SUBMITTING,
                              jobs.SUBMIT_UNCERTAIN})
OP_NAMES = {jobs.CREATE: 'create.submit', jobs.UPLOAD: 'upload.file', jobs.OPTIONS: 'upload.options',
            jobs.SUBMIT: 'submit.click'}


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def exit_code(report, state):
    status = report.get('status')
    if status == RECONCILED:
        return 0 if (report.get('reconciliation') or {}).get('finding') in PROVED_FINDINGS else 3
    if status in SUCCESS:
        return 0
    failure = report.get('failure') or {}
    if state is not None and state.name in UNCERTAIN_STATES or failure.get('owner') == 'uncertain_write' or report.get(
            'dispatch_uncertain'):
        return 3
    return 4 if failure.get('code') == 'SEGMENT_LIST_NAME_IN_USE' else 1


def _done(state, action, verified):
    write = state.write(action) if state else None
    if write is None or write.outcome in ('released', 'rejected'):
        return None
    return verified if write.outcome == 'verified' else 'possible'


def build(*, code, mode, started_at, payload=None, payload_sha256=None, csv=None, csv_sha256=None, job=None, state=None,
          report=None):
    report = report or {}
    failure = report.get('failure') if code not in (0,) else None
    writes = [{'op': OP_NAMES[action], 'upload': upload, 'persistence': 'server', 'outcome': write.outcome,
               'verified': write.outcome == 'verified', 'evidence': write.evidence}
              for (action, upload), write in (state.writes.items() if state else ())]
    submitted = _done(state, jobs.SUBMIT, 'submitted')
    return {
        'schema': SCHEMA, 'schema_version': SCHEMA_VERSION,
        'engine': {'name': 'segment-agent', 'skill_sha256': report.get('skill_sha256'),
                   'strategy_version': report.get('strategy_version'),
                   'strategy_sha256': report.get('strategy_sha256')},
        'run': {'mode': mode, 'started_at': started_at, 'finished_at': now()},
        'status': ('stage_verified' if code == 0 and report.get('status') in (LIST_READY, READ_ONLY_VERIFIED)
                   else STATUS_BY_CODE.get(code, 'failed')),
        'exit_code': code,
        'payload_sha256': payload_sha256,
        'input': {'source': None, 'csv': {'sha256': csv_sha256, **({'rows': csv.rows, 'size_bytes': csv.size} if csv else {})},
                  'temporary_copy_deleted': None if csv is None else not Path(csv.path).exists()},
        'list': {'name': (payload or {}).get('list_name'), 'state': _done(state, jobs.CREATE, 'created') or 'none',
                 'id': state.list_id if state else None,
                 'id_status': 'found' if state and state.list_id else 'not_found',
                 'id_sources': {state.list_id_source: state.list_id} if state and state.list_id_source else {},
                 'existing_list_check': report.get('name_check'),
                 'found_after_upload': report.get('list_found')},
        'upload': {'state': submitted or ('file_sent' if _done(state, jobs.UPLOAD, 'sent') else 'none'),
                   'request_id': state.request_id if state else None,
                   'request_id_status': 'found' if state and state.request_id else 'not_found',
                   'mapping': None, 'file_name': state.upload_file if state else None},
        'warnings': list(report.get('warnings') or ()) + list(csv.warnings if csv else ()),
        'progress': {'last_verified_op': report.get('last_verified_step'), 'completed_ops': []},
        'failure': failure,
        'server_writes': writes,
        'action_outcome': writes[-1] if writes else None,
        'evidence': {'run_id': report.get('run_id'), 'run_dir': report.get('artifact_directory'), 'failure_dom': None},
        'agent': {key: report.get(key) for key in (
            'status', 'attempt_id', 'route', 'goal', 'task_doer_invoked', 'session_recovery', 'teacher_review',
            'cleanup', 'task_doer_usage', 'campaign_doer_seconds', 'reconciliation')},
        'job': None if job is None else {
            'id': job.job_id, 'state': jobs.settle(state) if state else None,
            'next_route': jobs.route(state)[0] if state else None, 'upload': state.upload if state else None,
            'attempts': len(state.attempts) if state else 0},
    }


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.{uuid4().hex}')
    with temporary.open('w', encoding='utf-8') as stream:
        stream.write(json.dumps(data, indent=2) + '\n')
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    return path
