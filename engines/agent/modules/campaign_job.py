"""One job of the automation API, run by the agent after the deterministic script failed (docs/FALLBACK.md).

    python -m modules.campaign_job --operation campaign_rcs --payload FILE --approve-payload-sha256 HEX
        --launch-expires-at ISO --context FILE --result-file FILE --authorized-fallback

A fresh browser from Login, one attempt, and a stop at the verified Preview. Every exit writes one result file:
"netcore.agent.result" v1 for a campaign, the segment module's "netcore.segment.result" v1 for a segment.
Exit codes: 0 verified, 1 failed, 2 refused before any browser, 3 a write in doubt, 130 interrupted.
"""
import argparse
import asyncio
import hashlib
import json
import os
import signal
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

CAMPAIGNS = ('campaign_rcs', 'campaign_whatsapp', 'campaign_sms')
TENANT = 'bajajfinservmarket'
CLEAN = 'CLOSED_AND_PROFILE_REMOVED'


class Interrupted(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def write(path, document):
    path = Path(path)
    temporary = path.with_name(f'.{path.name}.{uuid.uuid4().hex}')
    with temporary.open('w', encoding='utf-8') as stream:
        json.dump(document, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def script_failure(path, payload_sha256):
    """What the failed script reported, or None. Only named fields reach the Doer's prompt."""
    if not path:
        return None
    try:
        context = json.loads(Path(path).read_bytes())
    except (OSError, ValueError):
        return None
    if context.get('schema') != 'netcore.fallback.context' or context.get('payload_sha256') != payload_sha256:
        return None
    script = context.get('script') or {}
    return {key: script.get(key) for key in ('failure', 'last_verified', 'remaining_stages')}


# ----- campaign ----------------------------------------------------------------------------------

def draft_state(report, claim):
    """What may exist in Netcore: none, possible or saved. The claim is written before the first page write."""
    if report is None:
        return 'possible' if claim.exists() else 'none'
    if report.get('preview_reached') or report.get('verified_stages'):
        return 'saved'                           # a stage counts only once Netcore took its Next Step
    if not claim.exists():
        return 'none'
    if report.get('transitions_dispatched') == 0 and report.get('dispatch_uncertain') is False:
        return 'none'                            # it filled Setup, and never pressed Next Step
    return 'possible'


def classify(channel, report, draft, error):
    """(status, exit code, category)."""
    if isinstance(error, Interrupted):
        return 'interrupted', 130, 'failed' if draft == 'none' else 'reconciliation_required'
    failure = (report or {}).get('failure') or {}
    owner = failure.get('owner') or getattr(error, 'owner', None)
    if (report and report.get('status') == channel.c('PREVIEW_VERIFIED') and report.get('cleanup') == CLEAN
            and report.get('dispatch_uncertain') is False and error is None):
        return 'verified', 0, 'verified_completion'
    if (report or {}).get('dispatch_uncertain') or owner == 'uncertain_write':
        return 'uncertain', 3, 'uncertain_mutation'
    if draft != 'none':
        return 'failed', 1, 'reconciliation_required'
    if owner in ('authentication', 'security', 'operator'):
        return 'failed', 1, 'human_intervention_required'
    if report is None and error is not None:
        return 'refused', 2, 'authorization_refused'
    if owner == 'authorization':
        return 'failed', 1, 'authorization_refused'
    return 'failed', 1, 'failed'


def document(channel, payload_sha256, operation, started, report, claim, error):
    draft = draft_state(report, claim)
    status, code, category = classify(channel, report, draft, error) if channel else ('refused', 2, 'authorization_refused')
    report = report or {}
    failure = report.get('failure') or {}
    readback = report.get('field_readback') or {}
    fields = readback.get('fields') or {}
    at_preview = bool(report.get('preview_reached')) and readback.get('stage') == 'preview'
    review, campaign = report.get('teacher_review') or {}, report.get('campaign_id')
    reason = None
    if code:
        reason = (failure.get('code') or getattr(error, 'code', None)
                  or (str(error) if error is not None else report.get('status')) or 'no reason was recorded')
    return {
        'schema': 'netcore.agent.result', 'schema_version': 1, 'operation': operation,
        'started_at': started, 'finished_at': now(), 'status': status, 'exit_code': code, 'category': category,
        'published': False, 'payload_sha256': payload_sha256,
        'campaign': {'id': campaign, 'verification': 'read_from_page_url' if campaign else 'not_found',
                     'name_matched_at_preview': (readback.get('campaign_identity_verified') is True) if at_preview else None},
        'draft': {'state': draft},
        'failure': {'classification': failure.get('owner') or getattr(error, 'owner', None),
                    'reason': reason, 'stage': readback.get('stage'),
                    'op': (report.get('last_recoverable_failure') or {}).get('operation'),
                    'step': report.get('last_verified_step')} if code else None,
        'progress': {'last_verified_stage': (list(report.get('verified_stages') or ()) or [None])[-1],
                     'last_verified_step': report.get('last_verified_step')},
        'verification': {'stages': list(report.get('verified_stages') or ()),
                         'confirmed_at_preview': sorted(n for n, ok in fields.items() if ok is True) if at_preview else [],
                         'not_displayed_at_preview': list(readback.get('not_displayed_at_preview') or ()) if at_preview else []},
        'learning': {'teacher': review.get('status', 'NOT_RUN'), 'teacher_ran': teacher_ran(review),
                     'strategy_before': report.get('strategy_version'),
                     'strategy_after': review.get('strategy_after') or report.get('strategy_version')},
        'evidence': {'run_id': report.get('run_id'), 'attempt_id': report.get('attempt_id'),
                     'run_dir': str(Path(report['artifact_directory']).resolve())
                     if report.get('artifact_directory') else None, 'cleanup': report.get('cleanup'),
                     'login_verification': report.get('login_verification')},
    }


def teacher_ran(review):
    """Did the Teacher model answer anything? A review after success only updates procedure statuses."""
    return bool(((review or {}).get('usage') or {}).get('requests'))


def write_teacher(result_file, payload_sha256, operation, review, run_dir, review_file=None):
    """agent-teacher.json, beside the result: what the Teacher did, for the healing agent. Never costs the result."""
    review = review or {'status': 'NOT_RUN'}
    try:
        folder = Path(run_dir).resolve() if run_dir else None
        # The Teacher's own assessment, already redacted by the module that writes it.
        found = sorted(folder.glob('*-teacher-review*.json'), key=lambda p: p.stat().st_mtime) if folder else []
        write(Path(result_file).with_name('agent-teacher.json'), {
            'schema': 'netcore.agent.teacher', 'schema_version': 1, 'operation': operation,
            'payload_sha256': payload_sha256, 'ran': teacher_ran(review), 'status': review.get('status'),
            'review': review, 'assessment': json.loads(found[-1].read_bytes()) if found else None,
            'files': {'run_dir': str(folder) if folder else None,
                      'review': str(Path(review_file).resolve()) if review_file and Path(review_file).exists() else None,
                      'assessments': [str(p) for p in found]}})
    except Exception as error:
        print(f'[FALLBACK] the Teacher evidence was not written ({type(error).__name__})', flush=True)


def campaign_namespace(args, ident, failure):
    return argparse.Namespace(
        command=None, payload=args.payload, approve_payload_sha256=args.approve_payload_sha256, attempt_id=[ident],
        independent_attempts=True, first_iteration=1, check_only=False, authorized_live=True,
        authorized_inference=True, accept_test_drafts=True, autonomous_campaign=True, autonomous_login_only=False,
        launch_tenant=TENANT, launch_expires_at=args.launch_expires_at, console_verbosity='normal', reports=[],
        script_failure=failure)


async def campaign(args, payload_sha256):
    from app.config import ConfigurationError
    from modules.rcs.job import job_channel
    from modules.whatsapp.contract import V2Stop

    started, ident = now(), uuid.uuid4()
    channel, error, claim, run_args = None, None, Path(os.devnull) / 'none', argparse.Namespace(reports=[])
    try:
        payload = json.loads(Path(args.payload).read_bytes())
        if payload.get('channel') != args.operation.removeprefix('campaign_'):
            raise ConfigurationError('The payload is for another channel than the job')
        channel = job_channel(payload, payload_sha256)
        claim = channel.state / 'attempts' / str(ident) / 'claim.json'
        from modules.rcs.workflow import run

        run_args = campaign_namespace(args, ident, script_failure(args.context, payload_sha256))
        await run(run_args, channel)
    except asyncio.CancelledError:
        error = Interrupted('the run was interrupted')
    except SystemExit as stop:
        if not run_args.reports:
            error = ConfigurationError(f'the run ended with code {stop.code}')
    except (ConfigurationError, V2Stop, OSError, ValueError, KeyError, TypeError, AttributeError) as stopped:
        error = stopped
    except Exception as stopped:                 # a defect is a result too; the claim says what may be saved
        error = stopped
    report = run_args.reports[-1] if run_args.reports else None
    if error is not None and not isinstance(error, (Interrupted, ConfigurationError)):
        print(f'[FALLBACK] {type(error).__name__}: {error}', flush=True)
    result = document(channel, payload_sha256, args.operation, started, report, claim, error)
    # Interrupted or broken after a browser started, without a report: this is no refusal.
    reserved = claim.with_name('reserved.json')
    if report is None and result['category'] == 'authorization_refused' and reserved.exists():
        result.update(status='failed', exit_code=1, category='failed')
    write(args.result_file, result)
    write_teacher(args.result_file, payload_sha256, args.operation, (report or {}).get('teacher_review'),
                  (report or {}).get('artifact_directory'), claim.with_name('review.json'))
    print(f'[FALLBACK] {result["status"]} | {result["category"]} | draft {result["draft"]["state"]}', flush=True)
    return result['exit_code']


# ----- segment -----------------------------------------------------------------------------------

def explain(path):
    """Add what the API reads and the segment agent's own result does not say: why it failed, and whether before
    any write. The journal's list of writes decides that, not the failure."""
    built = json.loads(Path(path).read_bytes())
    failure = built.get('failure')
    if not failure or failure.get('classification'):
        return
    failure['reason'] = failure.get('reason') or failure.get('code')
    failure['classification'] = 'after_dispatch' if built.get('server_writes') else 'before_dispatch'
    write(path, built)


async def segment(args, payload_sha256):
    """The segment agent as it is. The job's payload is the approval; the CSV is pinned to the bytes checked first."""
    from modules.segment import contract, job as jobs, result as results
    from modules.segment.workflow import input_options, run_job
    from modules.segment.input_file import prepared_input

    started = results.now()
    run_args = argparse.Namespace(
        command='segment', action='run', payload=args.payload, s3_uri=None, allow_blank_sha256=None,
        allow_same_file=None, stop_after='complete', attempts=1, check_only=False, result_file=args.result_file,
        authorized_live=True, authorized_inference=True, autonomous_campaign=True, accept_segment_upload=True,
        accept_test_drafts=False, launch_tenant=TENANT, launch_expires_at=args.launch_expires_at,
        console_verbosity='normal', segment_scope=None)
    payload, code, failure, csv_sha256 = None, 1, None, None
    try:
        payload, _ = contract.load_payload(args.payload)
        async with prepared_input(**input_options(run_args, payload)) as found:
            csv_sha256 = run_args.csv_sha256 = found.sha256
        run_args.approve_payload_sha256 = contract.approval_digest(payload_sha256, csv_sha256)
        await run_job(run_args)
        code = 0
    except SystemExit as stop:                   # run_job wrote its own result before this
        code = stop.code if isinstance(stop.code, int) else 1
    except asyncio.CancelledError:
        code, failure = 130, {'code': 'INTERRUPTED', 'reason': 'the run was interrupted'}
    except Exception as stopped:
        reason = getattr(stopped, 'code', None) or str(stopped) or type(stopped).__name__
        print(f'[FALLBACK] {type(stopped).__name__}: {reason}', flush=True)
        code, failure = 1, {'code': reason, 'reason': reason}
    if Path(args.result_file).exists():
        explain(args.result_file)
        built = json.loads(Path(args.result_file).read_bytes())
        write_teacher(args.result_file, payload_sha256, args.operation, (built.get('agent') or {}).get('teacher_review'),
                      (built.get('evidence') or {}).get('run_dir'))
        return code
    # Nothing was written: say what the job's own journal knows.
    from modules.segment.workflow import STATE

    job = jobs.job_for_name(STATE, contract.TENANT, payload['list_name']) if payload else None
    state = job.state() if job is not None else None
    touched = bool(state and state.writes)
    if touched and code == 1:
        code = 3
    built = results.build(code=code, mode='complete', started_at=started, payload=payload,
                          payload_sha256=payload_sha256, csv_sha256=csv_sha256, job=job, state=state,
                          report={'status': 'SEGMENT_ATTEMPT_NOT_STARTED', 'failure': {
                              **(failure or {'code': 'NO_RESULT', 'reason': f'the run ended with code {code}'}),
                              'classification': 'after_dispatch' if touched else 'before_dispatch'}})
    results.write(args.result_file, built)
    return code


# ----- entry -------------------------------------------------------------------------------------

def parse(argv=None):
    parser = argparse.ArgumentParser(description='Run one job after its script failed', allow_abbrev=False)
    parser.add_argument('--operation', required=True, choices=(*CAMPAIGNS, 'segment'))
    parser.add_argument('--payload', required=True)
    parser.add_argument('--approve-payload-sha256', required=True)
    parser.add_argument('--launch-expires-at', required=True)
    parser.add_argument('--result-file', required=True)
    parser.add_argument('--context')
    parser.add_argument('--authorized-fallback', action='store_true',
                        help='This run signs in to Netcore, uses paid inference and saves a draft (never publishes)')
    return parser.parse_args(argv)


async def supervised(args, payload_sha256):
    task = asyncio.current_task()
    loop = asyncio.get_running_loop()
    for name in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(name, task.cancel)
    return await (segment if args.operation == 'segment' else campaign)(args, payload_sha256)


def main(argv=None):
    args = parse(argv)
    if not args.authorized_fallback:
        print('campaign_job: --authorized-fallback is required', file=sys.stderr)
        return 2
    # Absolute before anything changes the folder, and no result of an earlier run can be taken for this one's.
    args.payload, args.result_file = str(Path(args.payload).resolve()), str(Path(args.result_file).resolve())
    Path(args.result_file).unlink(missing_ok=True)
    try:
        actual = hashlib.sha256(Path(args.payload).read_bytes()).hexdigest()
    except OSError:
        print('campaign_job: the payload cannot be read', file=sys.stderr)
        return 2
    if actual != args.approve_payload_sha256:
        print('campaign_job: the payload is not the approved one', file=sys.stderr)
        return 2
    from modules.job_progress import install
    install(args.operation, actual)                 # live stage progress for the API; observation only
    return asyncio.run(supervised(args, actual))


if __name__ == '__main__':
    raise SystemExit(main())
