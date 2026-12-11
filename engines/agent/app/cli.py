"""Scoped login CLI. Live execution is opt-in; all evaluation remains synthetic."""
import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from uuid import UUID
from app.config import Config,ConfigurationError,ROOT
from app.console import add_console_verbosity
from app.model import OpenAIReasoner,ReplayReasoner
from app.codex_reasoner import CodexReasoner
from evals.fixture import fixture_server,SCENARIOS
from learning.runner import learn,local_attempt
from deep_agents.schemas import DEFAULT_TASK
from deep_agents.controller import run_synthetic,run_live
from learning.skill_storage.registry import SkillStore


def load_evidence():
    from modules.login.evidence import EvidenceConfig
    return EvidenceConfig.load(os.getenv('NETCORE_EVIDENCE_FILE'))


def readiness(config):
    from modules.login.evidence import EvidenceConfig
    evidence_valid=False
    evidence_error=False
    try:
        evidence_valid=EvidenceConfig.load(config.evidence_file) is not None
    except Exception:
        evidence_error=True
    credentials_present=all(bool(os.getenv(name)) for name in ('NETCORE_ACCOUNT_NAME','NETCORE_USERNAME','NETCORE_PASSWORD'))
    return {'live_enabled':config.live_login_enabled,'headed':not config.headless,
        'one_submission':config.max_login_submissions==1,'teacher_live_replay_disabled':not config.teacher_live_replay_enabled,
        'private_credentials_present':credentials_present,'api_key_present':bool(os.getenv('OPENAI_API_KEY')),
        'model_selection_valid':os.getenv('OPENAI_MODEL','gpt-6-luna')=='gpt-6-luna',
        'reviewed_evidence_configured':evidence_valid,'evidence_config_error':evidence_error,
        'model_availability':'NOT_CHECKED_WITHOUT_AUTHORIZED_RUN','live_execution':'NOT_EXECUTED',
        'verification_readiness':'REVIEWED_CONFIG_AVAILABLE' if evidence_valid else 'FIRST_RUN_WILL_REMAIN_UNVERIFIED_UNTIL_EVIDENCE_IS_REVIEWED'}


async def run(args):
    if args.command == 'rcs':
        from modules.rcs.workflow import run as run_rcs

        return await run_rcs(args)
    if args.command == 'segment':
        from modules.segment.workflow import run as run_segment

        return await run_segment(args)
    if args.command == 'whatsapp-campaign':
        from modules.whatsapp.campaign_workflow import run as run_whatsapp_campaign

        return await run_whatsapp_campaign(args)
    if args.command == 'sms-preflight':
        from modules.sms.contract import ENGINEERING_CAMPAIGN_NAME, SCHEDULE, load_sms_payload
        from modules.sms.preflight import Preflight, verify_future_schedule
        from modules.sms.skill import load_skill
        from modules.whatsapp.workflow import run_human_assisted

        if (bool(args.payload) != bool(args.approve_payload_sha256)
                or (args.sms_teacher or args.through_preview or getattr(args, 'content_diagnostic', False)) and not args.payload):
            raise ConfigurationError('Supply the SMS payload and its approved SHA-256')
        if args.sms_tag_investigation and (not args.through_preview or not args.sms_iteration):
            raise ConfigurationError('SMS Tag investigation requires --through-preview and a named iteration')
        if args.sms_reconcile_before_write:
            raise ConfigurationError('Run --through-preview for the supervised SMS campaign; tag investigation is read-only')
        content_diagnostic = getattr(args, 'content_diagnostic', False)
        if content_diagnostic and (args.through_preview or args.sms_tag_investigation or args.sms_teacher
                                   or args.sms_iteration or args.iterations != 1):
            raise ConfigurationError('Content diagnostic is a separate single supervised attempt')
        phase2 = content_diagnostic or (args.through_preview and not args.sms_tag_investigation)
        if args.iterations != 1 and not phase2:
            raise ConfigurationError('--iterations is available only for the supervised SMS campaign')
        if phase2 and any((args.sms_iteration, args.sms_skill_version, args.sms_skill_sha256)):
            raise ConfigurationError('Supervised SMS automatically selects validated working strategy and iteration')
        payload, digest = load_sms_payload(args.payload, approved_digest=args.approve_payload_sha256) if args.payload else (None, None)
        recovery_seconds = getattr(args, 'engineering_recovery_seconds', None)
        independent_ids = tuple(getattr(args, 'independent_attempt_id', None) or ())
        if args.iterations > 3 and not independent_ids:
            raise ConfigurationError('Four or five SMS iterations require one independent UUID per attempt')
        teacher_screenshots = getattr(args, 'authorized_teacher_screenshots', False)
        if teacher_screenshots and (not phase2 or not independent_ids or not args.authorized_inference):
            raise ConfigurationError('Teacher screenshots require an authorized independent SMS Preview attempt')
        if independent_ids and (not phase2 or len(independent_ids) != args.iterations
                                or len(set(independent_ids)) != len(independent_ids) or args.operator_confirmed_unused_name):
            raise ConfigurationError('Supply one distinct independent UUID per supervised SMS Preview iteration')
        if content_diagnostic and (len(independent_ids) != 1 or not teacher_screenshots or recovery_seconds):
            raise ConfigurationError('Content diagnostic requires one independent UUID and authorized privacy-safe captures')
        repeatability = getattr(args, 'independent_repeatability', False)
        if repeatability and (not phase2 or len(independent_ids) < 2):
            raise ConfigurationError('Independent repeatability requires multiple authorized independent SMS attempts')
        if recovery_seconds and (not phase2 or not independent_ids and args.iterations != 1
                                 or payload.campaign_name != ENGINEERING_CAMPAIGN_NAME
                                 or args.operator_confirmed_unused_name):
            raise ConfigurationError('Engineering recovery requires one supervised iteration for the independently approved payload')
        attestation = args.operator_confirmed_unused_name
        if attestation is not None and (not args.through_preview or not payload or attestation != payload.campaign_name):
            raise ConfigurationError('Operator name evidence must match the exact SMS payload name and requires --through-preview')
        scheduled = None
        if payload:
            scheduled = verify_future_schedule(schedule=payload.schedule_datetime)
        if getattr(args, 'autonomous_campaign', False):
            if not phase2 or not independent_ids or content_diagnostic or recovery_seconds:
                raise ConfigurationError('Autonomous SMS requires exact independent Preview attempts without operator recovery')
            if not getattr(args, 'check_only', False):
                from modules.login.autonomous import CampaignLaunchGrant
                for ident in independent_ids:
                    CampaignLaunchGrant.from_args(args, channel='sms', digest=digest, attempt_id=ident)
        check_only = getattr(args, 'check_only', False)
        if check_only and (not phase2 or not independent_ids):
            raise ConfigurationError('SMS check-only requires through-preview and an independent attempt UUID')
        renewal_check = None
        accept_test_drafts = getattr(args, 'accept_test_drafts', False)
        from modules.sms.eligibility import PRIOR_APPROVED_DIGESTS, prerequisites as sms_prerequisites
        if (check_only or getattr(args, 'autonomous_campaign', False) or digest in PRIOR_APPROVED_DIGESTS
                or payload and payload.schedule_datetime == SCHEDULE):
            renewal_check = sms_prerequisites(args.payload, digest, independent_ids,
                                              accept_test_drafts=accept_test_drafts)
            if check_only:
                print(json.dumps(renewal_check, indent=2))
                return renewal_check
        if phase2:
            from app.config import PRIVATE_STATE
            from modules.sms.workflow import (
                independent_attempt_claim_path, independent_attempt_record, preview_claim_path,
                record_settled_claim, require_settled_claim, run_learning_iterations,
            )
            from modules.whatsapp.contract import V2Stop
            from modules.whatsapp.unattended import claim_write

            if not args.authorized_live or not args.authorized_inference:
                raise ConfigurationError('Supervised SMS requires explicit live and inference authorization')
            operator_handoff_seconds = getattr(args, 'operator_handoff_seconds', 900)
            if not 60 <= operator_handoff_seconds <= 1800:
                raise ConfigurationError('SMS handoff window must be 60 to 1800 seconds')
            if args.total_api_budget is not None:
                raise ConfigurationError('Supervised SMS uses separate Login, Campaign Doer and Teacher budgets. '
                                         'Use --login-api-budget, SMS_DOER_MAX_* and TEACHER_* instead.')
            if not 1 <= args.login_api_budget <= 8:
                raise ConfigurationError('Supervised SMS Login allows one to eight provider requests')
            if not getattr(args, 'autonomous_campaign', False) and not sys.stdin.isatty():
                raise ConfigurationError('Run supervised SMS in an interactive PowerShell terminal with stdin available')
            claim = preview_claim_path(PRIVATE_STATE, payload)
            lock = claim.with_suffix('.lock')
            claim_write(lock, {'status': 'SMS_RUN_LOCKED', 'payload_sha256': digest}, 'SMS_CAMPAIGN_ALREADY_IN_PROGRESS')

            def iteration_not_started(number, independent_id, error):
                # Pre-browser, pre-reservation stop recorded inside the batch lifecycle.
                code = error.code if isinstance(error, V2Stop) else str(error)
                # A pre-browser eligibility check is neither a Login, payload nor browser failure.
                owner = getattr(error, 'owner', 'eligibility' if isinstance(error, ConfigurationError) else 'authorization')
                failure = {'code': code, 'owner': owner, 'unsafe': False, 'category': 'SECURITY_OR_AUTHORIZATION'
                           if owner in {'authorization', 'authentication'} else 'PRE_START_ELIGIBILITY'
                           if owner == 'eligibility' else 'EXECUTION_STOPPED',
                           'dispatch_status': 'NOT_DISPATCHED', 'phase': 'BEFORE_RESERVATION_AND_BROWSER'}
                print(f'[RESULT] Iteration {number} SMS_ITERATION_NOT_STARTED | {code} | cleanup browser not started',
                      flush=True)
                return {'run_id': None, 'status': 'SMS_ITERATION_NOT_STARTED', 'iteration': number,
                        'independent_attempt_id': str(independent_id) if independent_id else None,
                        'attempt_reserved': False, 'payload_sha256': digest, 'login_verification': None,
                        'authentication_verified': False, 'failure': failure,
                        'dashboard_handoff_evidence': {'failure': failure}, 'cleanup': 'BROWSER_NOT_STARTED',
                        'artifact_directory': None, 'elapsed_seconds': 0,
                        **{role + '_usage': {'requests': 0, 'dispatch_ready_requests': 0, 'provider_responses': 0,
                                             'usage_reported_requests': 0, 'usage_unavailable_requests': 0}
                           for role in ('login_doer', 'task_doer', 'teacher')}}

            async def run_iteration(number):
                independent_id = independent_ids[number - 1] if independent_ids else None
                iteration_grant = None
                try:
                    if renewal_check is not None:
                        sms_prerequisites(args.payload, digest, independent_ids[number - 1:],
                                          owned_lock=lock, accept_test_drafts=accept_test_drafts)
                    iteration_schedule = verify_future_schedule(schedule=payload.schedule_datetime)
                    if getattr(args, 'autonomous_campaign', False):
                        # Fresh per-iteration grant within the operator's single batch
                        # ceiling; never renewed. Created before reservation so a
                        # failure leaves this UUID unused.
                        from modules.login.autonomous import CampaignLaunchGrant
                        iteration_grant = CampaignLaunchGrant.from_args(
                            args, channel='sms', digest=digest, attempt_id=independent_id)
                except (ConfigurationError, V2Stop) as error:
                    return iteration_not_started(number, independent_id, error)
                if independent_id:
                    independent_claim = independent_attempt_claim_path(PRIVATE_STATE, independent_id)
                    claim_write(independent_claim.with_suffix('.reserved'),
                                independent_attempt_record(independent_id, payload, digest),
                                'SMS_INDEPENDENT_ATTEMPT_ALREADY_RESERVED')
                print(f'[ITERATION] Starting fresh execution {number}/{args.iterations}.', flush=True)
                diagnostic = Preflight(args.operator_review_seconds, payload=payload, digest=digest,
                                       campaign_iteration=number)
                diagnostic.engineering_recovery_seconds = recovery_seconds
                diagnostic.independent_attempt_id = independent_id
                diagnostic.authorized_teacher_screenshots = teacher_screenshots
                diagnostic.content_diagnostic = content_diagnostic
                diagnostic.operator_handoff_seconds = operator_handoff_seconds
                handoff = argparse.Namespace(**vars(args))
                handoff.launch_grant = iteration_grant
                handoff.dashboard_handoff_only = handoff.operator_confirmed_login = handoff.phase2_sms = True
                handoff.browser_actions = 1000  # generic Doer: two protected checks per tool call
                handoff.sms_terminal_progress = True
                handoff.through_preview = handoff.sms_teacher = False
                handoff.task_api_budget = 0
                handoff.total_api_budget = args.login_api_budget
                result = await run_human_assisted(handoff, after_dashboard_handoff=diagnostic,
                                                  before_dashboard_handoff=diagnostic.start)
                if not independent_id:
                    record_settled_claim(claim, result, digest)
                details = {key: result.get(key) for key in (
                    'run_id', 'status', 'last_verified_step', 'login_verification', 'authentication_verified',
                    'login_doer_outcome', 'login_submissions', 'dashboard_handoff_evidence', 'failure', 'elapsed_seconds', 'cleanup',
                    'login_doer_usage', 'task_doer_usage', 'teacher_usage', 'artifact_directory', 'reporting_error')}
                details.update(iteration=number, payload_sha256=digest, future_schedule=iteration_schedule.isoformat())
                if independent_id:
                    details['independent_attempt_id'] = str(independent_id)
                artifact = Path(result['artifact_directory']) / 'sms-result.json'
                from modules.sms.skill import _atomic_write, graduation_summary

                _atomic_write(artifact, (json.dumps(details, indent=2) + '\n').encode('utf-8'))
                network_evidence = artifact.with_name('sms-persistence-network.json')
                try:
                    diagnostic.diagnostic.save(network_evidence)
                except Exception as error:
                    details['passive_persistence_evidence_error'] = type(error).__name__
                else:
                    details['passive_persistence_evidence'] = network_evidence.name
                if independent_id:
                    from hashlib import sha256

                    try:
                        prior = json.loads(independent_claim.read_bytes())
                        sealed = (artifact.parent / 'sms-attempt-evidence.json').read_bytes()
                        expected = (details['dashboard_handoff_evidence'] or {}).get('attempt_evidence') or {}
                        details['independent_claim_and_evidence_preserved'] = (
                            prior.get('status') == 'PREVIEW_ATTEMPT_CLAIMED'
                            and prior.get('run_id') == details['run_id'] and prior.get('payload_sha256') == digest
                            and prior.get('independent_attempt_id') == str(independent_id)
                            and sha256(sealed).hexdigest() == expected.get('sha256'))
                    except (OSError, ValueError, AttributeError):
                        details['independent_claim_and_evidence_preserved'] = False
                try:
                    graduation = graduation_summary(details)
                except (OSError, ValueError, KeyError, TypeError) as error:
                    graduation = {'state': 'GRADUATION_EVIDENCE_UNAVAILABLE', 'error': type(error).__name__}
                details['graduation'] = graduation
                print(f'[GRADUATION] {graduation["state"]} | {graduation.get("verified_runs", "unknown")}/3', flush=True)
                _atomic_write(artifact, (json.dumps(details, indent=2) + '\n').encode('utf-8'))
                print(f'[RESULT] Iteration {number} {details["status"]} | cleanup {details["cleanup"]}', flush=True)
                print(f'[RESULT] Evidence {artifact}', flush=True)
                return details

            try:
                if independent_ids:
                    if any(independent_attempt_claim_path(PRIVATE_STATE, value).with_suffix('.reserved').exists()
                           for value in independent_ids):
                        raise V2Stop('SMS_INDEPENDENT_ATTEMPT_ALREADY_RESERVED', owner='authorization', unsafe=True)
                elif claim.exists():
                    if recovery_seconds:
                        raise V2Stop('PRIOR_SMS_PREVIEW_REQUIRES_READ_ONLY_RECONCILIATION',
                                     owner='uncertain_write', unsafe=True)
                    try:
                        require_settled_claim(claim, digest)
                    except V2Stop:
                        print('[RECONCILIATION] Existing claim is unsettled. No browser or Campaigns lookup started.', flush=True)
                        raise
                attempts = await run_learning_iterations(run_iteration, args.iterations,
                                                         independent_batch=len(independent_ids) > 1,
                                                         repeatability=repeatability)
            finally:
                lock.unlink()
            batch_usage = {}
            for role in ('login_doer', 'task_doer', 'teacher'):
                records = [attempt.get(role + '_usage') for attempt in attempts]
                used = [row for row in records if row and row.get('requests') != 0]
                requests = (sum(row['requests'] for row in records)
                            if all(row and type(row.get('requests')) is int for row in records) else None)
                totals = {'requests': requests, 'reported_usage': {}}
                for key in ('dispatch_ready_requests', 'provider_responses', 'usage_reported_requests',
                            'usage_unavailable_requests'):
                    totals[key] = (sum(row[key] for row in records)
                                   if all(row and type(row.get(key)) is int for row in records) else None)
                reported = [row.get('reported_usage', {}) for row in used if row.get('usage_reported_requests')]
                for key in ('input_tokens', 'output_tokens', 'total_tokens', 'cached_input_tokens', 'reasoning_tokens'):
                    totals[key] = (sum(row[key] for row in used) if used and all(records)
                                   and all(type(row.get(key)) is int for row in used) else None)
                    totals['reported_usage'][key] = (sum(row[key] for row in reported)
                                                     if reported and all(type(row.get(key)) is int for row in reported)
                                                     else None)
                batch_usage[role] = totals
            attempts[-1]['batch_provider_usage'] = batch_usage
            print('[RESULT] Batch provider usage ' + json.dumps(batch_usage), flush=True)
            for attempt in attempts:
                if not attempt.get('artifact_directory'):
                    continue  # Not started: no browser, reservation or artifact.
                artifact = Path(attempt['artifact_directory']) / 'sms-result.json'
                from modules.sms.skill import _atomic_write

                _atomic_write(artifact, (json.dumps(attempt, indent=2) + '\n').encode('utf-8'))
            blockers = attempts[-1]['iteration_retry']['blockers']
            print(f'[RESULT] Batch ended after {len(attempts)} of {args.iterations} authorized iterations.', flush=True)
            print('[RESULT] Retry blockers ' + ', '.join(blockers), flush=True)
            expected = 'SMS_CONTENT_DIAGNOSTIC_CAPTURED' if content_diagnostic else 'SMS_PREVIEW_VERIFIED'
            if (not any(attempt['status'] == expected for attempt in attempts)
                    or attempts[-1]['cleanup'] not in {'CLOSED_AND_PROFILE_REMOVED', 'BROWSER_NOT_STARTED'}):
                raise SystemExit(1)
            return

        skill = load_skill(version=args.sms_skill_version, expected_digest=args.sms_skill_sha256,
                           task_digest=digest) if args.through_preview else None
        diagnostic = Preflight(args.operator_review_seconds, payload=payload, teacher=args.sms_teacher or args.through_preview,
                               preview=args.through_preview, digest=digest, operator_confirmed_unused_name=attestation,
                               skill=skill, iteration=args.sms_iteration, tag_investigation=args.sms_tag_investigation,
                               reconcile_before_write=args.sms_reconcile_before_write)
        handoff = argparse.Namespace(**vars(args), dashboard_handoff_only=True, operator_confirmed_login=True,
                                     task_api_budget=0)
        handoff.total_api_budget = 6 if args.total_api_budget is None else args.total_api_budget
        result = await run_human_assisted(handoff, after_dashboard_handoff=diagnostic,
                                          before_dashboard_handoff=diagnostic.start)
        fields = ('run_id', 'status', 'last_verified_step', 'login_verification', 'authentication_verified',
                  'login_doer_outcome', 'login_submissions', 'dashboard_handoff_evidence', 'failure', 'elapsed_seconds', 'cleanup',
                  'login_doer_usage', 'task_doer_usage', 'teacher_usage', 'artifact_directory')
        details = {field: result.get(field) for field in fields}
        details.update(payload_path=args.payload, payload_sha256=digest, future_schedule=scheduled.isoformat() if scheduled else None)
        artifact = Path(result['artifact_directory']) / 'sms-result.json'
        artifact.write_text(json.dumps(details, indent=2) + '\n', encoding='utf-8')
        evidence = result.get('dashboard_handoff_evidence') or {}
        review = evidence.get('review_status')
        if review == 'SMS_REVIEW_WINDOW_EXPIRED':
            print('SMS inspection window expired.', flush=True)
        elif review != 'RELEASED':
            failure = (result.get('failure') or {}).get('code') or result['status']
            print(evidence.get('message') if review is None and evidence.get('message') else
                  f'SMS stopped at {review or failure}.', flush=True)
        expected = {'SMS_PREVIEW_VERIFIED' if args.through_preview else 'SMS_PREFLIGHT_VERIFIED'}
        if args.sms_tag_investigation:
            expected.add('SMS_TAG_INVESTIGATION_COMPLETE')
        if (result['status'] not in expected or review != 'RELEASED'
                or result['cleanup'] != 'CLOSED_AND_PROFILE_REMOVED'):
            raise SystemExit(1)
        return
    if args.command=='whatsapp-contract':
        from modules.whatsapp.contract import v2_contract_summary
        print(json.dumps(v2_contract_summary(),indent=2));return
    if args.command=='whatsapp':
        from modules.whatsapp.workflow import run_v2
        print(json.dumps(await run_v2(args),indent=2));return
    if args.command=='whatsapp-login-capture':
        from modules.whatsapp.login_capture import run_login_capture
        await run_login_capture(args.authorized_live,dashboard_only=args.dashboard_only);return
    if args.command=='whatsapp-human-assisted':
        from modules.whatsapp.workflow import run_human_assisted
        if getattr(args, 'unattended_config', None):
            result = await run_human_assisted(args)
            print(json.dumps({key: result.get(key) for key in ('run_id', 'status', 'last_verified_step', 'selected_skill_sha256', 'task_doer_invoked',
                  'login_verification', 'login_gate_status', 'reconciliation', 'schedule_draft_preview',
                  'failure', 'cleanup', 'login_doer_usage', 'task_doer_usage', 'teacher_usage')}, indent=2))
            read_only = result.get('unattended_action') == 'READ_DRAFT'
            saved_record = result.get('schedule_draft_preview') or {}
            verified = (result.get('status') == 'PERSISTED_SCHEDULE_MATCH' if read_only else
                        result.get('unattended_action') == 'SAVE_AND_PREVIEW'
                        and result.get('status') == 'DRAFT_RECORD_VERIFIED'
                        and saved_record.get('status') == 'PERSISTED_DRAFT_MATCH'
                        and saved_record.get('netcore_status') == 'Draft'
                        and saved_record.get('configuration_source') == 'SAVED_RECORD'
                        and all(saved_record.get(key) for key in ('campaign_id', 'campaign_name', 'netcore_status',
                                                                 'date', 'time', 'timezone', 'sender', 'template')))
            if (not verified
                    or result.get('authentication_verified') is not True
                    or result.get('cleanup') != 'CLOSED_AND_PROFILE_REMOVED'):
                raise SystemExit(1)
            return
        runs = args.operator_confirmed_runs
        if runs != 1 and not args.operator_confirmed_login:
            raise ConfigurationError('Multiple headed runs require explicit operator-confirmed mode')
        if not args.operator_confirmed_login:
            print(json.dumps(await run_human_assisted(args), indent=2))
            return
        for index in range(1, runs + 1):
            print(f'OPERATOR_CONFIRMED_RUN {index}/{runs}', flush=True)
            result = await run_human_assisted(args)
            evaluation = result.get('evaluation') or {}
            print('OPERATOR_RUN_SUMMARY ' + json.dumps({
                'attempt': index,
                **{key: result.get(key) for key in ('run_id', 'status', 'login_verification',
                   'authentication_verified', 'last_verified_step', 'written_fields', 'verified_fields',
                   'teacher_status', 'failure', 'cleanup', 'artifact_directory', 'login_doer_outcome',
                   'audience_transition', 'reconciliation', 'selected_skill_sha256', 'ga_readback', 'candidate_review')},
                'schedule_draft_preview': result.get('schedule_draft_preview'),
                'write_results': evaluation.get('write_results', []),
            }), flush=True)
            failure = result.get('failure') or {}
            if getattr(args, 'mcp_ga_setup', False):
                clean = result.get('cleanup') == 'CLOSED_AND_PROFILE_REMOVED'
                passed = clean and result.get('status') == 'MCP_GA_VERIFIED'
                print('MCP_GA_ATTEMPT_RESULT ' + json.dumps({
                    'attempt': index, 'run_id': result.get('run_id'), 'exit_code': int(not passed),
                }), flush=True)
                if passed:
                    continue
                retry = result.get('mcp_ga_retry')
                if index < runs and clean and result.get('status') == 'STUCK' and retry and not failure.get('unsafe'):
                    args.mcp_ga_retry = retry
                    continue
                raise SystemExit(1)
            mcp_success = ('MCP_CAMPAIGN_NAME_WRITE_VERIFIED' if args.mcp_campaign_name_write
                           else 'MCP_READ_ONLY_DISCOVERY_VERIFIED')
            if getattr(args, 'browser_mode', 'direct') == 'mcp' and (
                    result.get('status') != mcp_success
                    or result.get('cleanup') != 'CLOSED_AND_PROFILE_REMOVED'):
                raise SystemExit(1)
            if getattr(args, 'campaign_b_draft', False) and result.get('status') not in {'DRAFT_PREVIEW_VERIFIED', 'DRAFT_RECORD_VERIFIED'}:
                raise SystemExit(1)
            if (result.get('cleanup') != 'CLOSED_AND_PROFILE_REMOVED' or failure.get('unsafe')
                    or failure.get('code') == 'OPERATOR_CANCELLED'):
                print('OPERATOR_BATCH_STOPPED', flush=True)
                break
            if result.get('status') == 'STUCK' and result.get('teacher_status') != 'ANALYZED':
                print('OPERATOR_BATCH_STOPPED TEACHER_REVIEW_UNAVAILABLE', flush=True)
                break
        return
    if args.command=='whatsapp-setup':
        raise ConfigurationError('RETIRED_WHATSAPP_PATH: use app.cli whatsapp')
        from modules.whatsapp.contract import Phase1Limits,Page1Limits
        if not args.authorized_live or not args.authorized_setup:
            raise ConfigurationError('Explicit login and Setup authorization required before configuration loading')
        limits_type=Page1Limits if args.doer_only else Phase1Limits
        limits=limits_type(args.login_api_budget,args.setup_api_budget,args.teacher_request_budget,
            args.total_api_budget,args.checkpoint_seconds,args.setup_seconds,args.hold_seconds).validate()
        from modules.whatsapp.workflow import run_phase1
        if args.doer_only:
            result=await run_phase1(Config.load(),args.authorized_live,args.authorized_setup,limits,doer_only=True)
        else:result=await run_phase1(Config.load(),args.authorized_live,args.authorized_setup,limits)
        print(json.dumps(result,indent=2));return
    if args.command=='teacher-replay':
        from deep_agents.teacher_replay import teacher_replay
        result=await teacher_replay(args.run_id,args.authorized_api,args.api_request_budget,args.max_output_tokens)
        print(json.dumps(result,indent=2))
        if result['teacher_status']!='ANALYZED':raise SystemExit(1)
        return

    if args.command=='draft':
        import re
        if not re.fullmatch('[a-f0-9]{32}',args.run_id):raise ConfigurationError('Invalid sanitized run ID')
        from learning.skill_storage.procedure import partial_candidate
        result=json.loads((ROOT/'outputs'/f'{args.run_id}-result.json').read_text())
        events=json.loads((ROOT/'outputs'/f'{args.run_id}.json').read_text())
        print(json.dumps(partial_candidate(result,events),indent=2));return
    if args.command=='learn':
        if args.mode!='offline':raise ConfigurationError('Repeated evaluation is offline-only')
        from learning.three_run import run_three
        path=os.getenv('CHROMIUM_EXECUTABLE_PATH','')
        if not Path(path).is_file():raise ConfigurationError('Set CHROMIUM_EXECUTABLE_PATH; controlled learning does not load private .env')
        result=await run_three(Config(path),args.task,args.scenario)
        print(json.dumps({k:result[k] for k in ('cycle_id','candidate_skill','graduation','actual_api_requests')},indent=2));return
    if args.command=='learn-three':
        from learning.three_run import run_three
        if args.mode=='live':
            if not args.authorized_live or not args.authorized_live_comparison or not args.total_api_budget:
                raise ConfigurationError('Explicit three-run live authorization and budgets required before loading configuration')
            cfg=Config.load()
        else:
            path=os.getenv('CHROMIUM_EXECUTABLE_PATH','')
            if not Path(path).is_file():raise ConfigurationError('Set CHROMIUM_EXECUTABLE_PATH for controlled fixtures; private .env is not loaded')
            cfg=Config(path)
        if args.evidence_review_file:
            from dataclasses import replace
            cfg=replace(cfg,evidence_file=args.evidence_review_file)
        result=await run_three(cfg,args.task,args.scenario,args.mode,args.learning_runs,
            args.authorized_live,args.authorized_live_comparison,args.doer_api_budget,args.teacher_api_budget,args.total_api_budget,
            tuple(args.approve_origin),args.hold_seconds,args.review_evidence)
        print(json.dumps({k:result[k] for k in ('cycle_id','mode','stop_reason','candidate_skill','graduation','actual_api_requests')},indent=2));return
    if args.command=='skill':
        if args.skill_command == 'promote-sms':
            from modules.sms.skill import promote_sms_strategy

            digest = promote_sms_strategy(args.version, args.approve_digest, approved=args.approved)
            print(json.dumps({'operation': args.skill_command, 'approved_digest': digest}))
            return
        store=SkillStore()
        if args.skill_command=='status':
            snapshot=store.snapshot()
            print(json.dumps({'approved_digest':snapshot.digest if snapshot else None,'state':'APPROVED' if snapshot else 'NONE'}))
        else:
            method=store.promote if args.skill_command=='promote' else store.rollback
            digest=method(args.version,args.approve_digest,args.approved)
            print(json.dumps({'operation':args.skill_command,'approved_digest':digest}))
        return
    if args.command=='live' and (not getattr(args,'authorized_live',False) or not 1<=getattr(args,'api_request_budget',0)<=8):
        raise ConfigurationError('Explicit live authorization and an API request budget from 1 to 8 are required')
    cfg=Config.load()
    if args.command=='readiness':
        print(json.dumps(readiness(cfg),indent=2));return
    if args.command=='live':
        from dataclasses import replace

        calibration = getattr(args, 'calibrate_whatsapp_login', False)
        if calibration:
            if (not args.login_only or args.review_evidence or args.evidence_review_file
                    or args.hold_seconds or args.approve_origin or args.diagnostics):
                raise ConfigurationError('WhatsApp Login calibration requires the isolated Login-only mode.')
            result = await run_live(replace(cfg, max_actions=120, headless=False, evidence_file=None),
                args.task, args.authorized_live, args.api_request_budget,
                teacher_request_budget=0, review=False, learning=False,
                evidence_review=False, login_calibration=True)
            calibration_report = result.get('login_calibration') or {
                'run_id': result.get('run_id'), 'status': 'BLOCKED', 'authentication_verified': False,
                'failed_checks': [result.get('error') or result.get('reason_code') or 'CALIBRATION_NOT_CAPTURED'],
            }
            print(json.dumps(calibration_report, indent=2))
            return
        if args.evidence_review_file:
            cfg=replace(cfg,evidence_file=args.evidence_review_file)
        if args.login_only and args.review_evidence:
            # Readiness, final verification and held discovery share this cap.
            cfg = replace(cfg, max_actions=120)
        result=await run_live(cfg,args.task,args.authorized_live,args.api_request_budget,
            tuple(args.approve_origin),args.hold_seconds,args.diagnostics,
            teacher_request_budget=0 if args.login_only else args.teacher_request_budget,
            evidence_review=args.review_evidence,review=not args.login_only,learning=not args.login_only)
        print(json.dumps(result,indent=2));return
    if args.command in {'run','fixture','smoke','learn'}:
        mode='offline' if args.command=='smoke' else args.mode
        if args.command=='learn' and mode!='offline':
            raise ConfigurationError('Repeated evaluation is offline-only; use one explicitly budgeted run for actual inference')
        result=await run_synthetic(cfg,getattr(args,'task',DEFAULT_TASK),
            'already' if args.command=='smoke' else args.scenario,mode,
            api_request_budget=getattr(args,'api_request_budget',0),review=True,learning=True,
            diagnostics=getattr(args,'diagnostics',False))
        print(json.dumps(result,indent=2))
        if result['error']:
            raise RuntimeError('Execution stopped; inspect sanitized evidence')
        return
    provider='openai' if args.command=='models' else args.reasoner
    reasoner={'offline':ReplayReasoner,'openai':OpenAIReasoner,'codex':CodexReasoner}[provider]()
    if not reasoner.is_mock:
        await reasoner.validate_model()
    if args.command=='models':
        print('Configured model is visible; inference compatibility requires a successful request.')
    elif args.command=='legacy-fixture':
        with fixture_server() as server:
            outcome,trace=await local_attempt(cfg,reasoner,server,args.scenario,strategy=True)
        print(json.dumps({'verification':outcome,'run_id':trace.run_id,'legacy':True}))
    elif args.command=='legacy-learn':
        print(json.dumps(await learn(cfg,reasoner),indent=2))


def build_parser():
    parser=argparse.ArgumentParser(description='Genuine Deep Agents login, trusted credentials and controlled learning')
    sub=parser.add_subparsers(dest='command',required=True)
    sub.add_parser('whatsapp-contract',help='Inspect the V2 contract; no private values or external actions')
    whatsapp=sub.add_parser('whatsapp',help='Canonical V2 draft workflow; requires separate explicit live authorization')
    add_console_verbosity(whatsapp)
    whatsapp.add_argument('--payload',default=str(ROOT/'credentials'/'whatsapp-v2-payload.json'))
    whatsapp.add_argument('--approve-payload-sha256',required=True)
    whatsapp.add_argument('--ui-evidence',help='Optional incremental reviewed UI/record evidence; no guessed selectors')
    whatsapp.add_argument('--approve-ui-sha256',help='Exact approval required when --ui-evidence is supplied')
    whatsapp.add_argument('--login-evidence-file',help='Existing Login evidence contract; private observed/reviewed input')
    whatsapp.add_argument('--review-login-evidence',action='store_true',help='Reuse bounded existing interactive Login evidence review, without resubmission')
    whatsapp.add_argument('--login-review-seconds',type=int,default=120)
    for permission in ('live','inference','edits','persistence','vision','learning','fresh-iterations','candidate-evaluation'):
        whatsapp.add_argument('--authorized-'+permission,action='store_true')
    whatsapp.add_argument('--iterations',type=int,default=1)
    whatsapp.add_argument('--candidate')
    whatsapp.add_argument('--browser-mode', choices=('direct', 'mcp'), default='direct',
                          help='Use the private in-process MCP connection for WhatsApp task steps')
    whatsapp.add_argument('--login-api-budget',type=int,default=6)
    whatsapp.add_argument('--total-api-budget',type=int,default=24)
    whatsapp.add_argument('--max-turns',type=int,default=20)
    whatsapp.add_argument('--session-seconds',type=int,default=900)
    login_capture=sub.add_parser('whatsapp-login-capture',help='Capture passive Login signals after operator sign-in')
    login_capture.add_argument('--authorized-live',action='store_true')
    login_capture.add_argument('--dashboard-only',action='store_true')
    from modules.rcs.contract import PAYLOAD_FILE

    rcs = sub.add_parser('rcs', help='Run an approved RCS campaign through independent Preview')
    add_console_verbosity(rcs)
    rcs.add_argument('--payload', default=str(PAYLOAD_FILE))
    rcs.add_argument('--approve-payload-sha256', required=True)
    rcs.add_argument('--attempt-id', type=UUID, action='append')
    rcs.add_argument('--check-only', action='store_true')
    rcs.add_argument('--authorized-live', action='store_true')
    rcs.add_argument('--authorized-inference', action='store_true')
    rcs.add_argument('--accept-test-drafts', action='store_true')
    rcs.add_argument('--independent-attempts', action='store_true')
    rcs.add_argument('--first-iteration', type=int, choices=(1, 2, 3), default=1)
    rcs.add_argument('--autonomous-login-only', action='store_true',
                     help='Autonomous Login diagnostic: stop at the independently verified dashboard; no campaign entry')
    from modules.whatsapp.campaign_contract import PAYLOAD_FILE as WHATSAPP_PAYLOAD_FILE

    whatsapp_campaign = sub.add_parser('whatsapp-campaign',
                                       help='Run the approved WhatsApp campaign through Preview on the shared runtime')
    add_console_verbosity(whatsapp_campaign)
    whatsapp_campaign.add_argument('--payload', default=str(WHATSAPP_PAYLOAD_FILE))
    whatsapp_campaign.add_argument('--approve-payload-sha256', required=True)
    whatsapp_campaign.add_argument('--attempt-id', type=UUID, action='append')
    for flag in ('--check-only', '--authorized-live', '--authorized-inference', '--accept-test-drafts',
                 '--independent-attempts'):
        whatsapp_campaign.add_argument(flag, action='store_true')
    whatsapp_campaign.add_argument('--first-iteration', type=int, choices=(1, 2, 3), default=1)
    sms_preflight = sub.add_parser('sms-preflight', help='Check SMS prerequisites after protected operator-confirmed Login')
    add_console_verbosity(sms_preflight)
    sms_preflight.add_argument('--check-only', action='store_true',
                               help='Read-only exact-grant independent SMS eligibility check; no reservation, browser or inference')
    sms_preflight.add_argument('--authorized-live', action='store_true')
    sms_preflight.add_argument('--authorized-inference', action='store_true')
    sms_preflight.add_argument('--payload')
    sms_preflight.add_argument('--approve-payload-sha256')
    sms_preflight.add_argument('--sms-teacher', action='store_true', help='Reserve one real, analysis-only Teacher request')
    sms_preflight.add_argument('--content-diagnostic', action='store_true',
                              help='Capture one supervised Content diagnostic and stop before Template selection or progression')
    sms_preflight.add_argument('--through-preview', action='store_true', help='Run the supervised SMS campaign through independently verified Preview')
    sms_preflight.add_argument('--iterations', type=int, choices=(1, 2, 3, 4, 5), default=1,
                              help='Maximum fresh supervised attempts authorized for failure-driven learning')
    sms_preflight.add_argument('--independent-repeatability', action='store_true',
                               help='Use explicitly authorized independent slots for repeatability, including unchanged safe outcomes.')
    sms_preflight.add_argument('--independent-attempt-id', type=UUID, action='append', metavar='UUID',
                               help='Single-use fresh SMS creation UUID. Supply once per authorized iteration.')
    sms_preflight.add_argument('--operator-confirmed-unused-name', metavar='EXACT_NAME',
                              help='Legacy diagnostic only. Supervised SMS does not use name-availability attestation.')
    sms_preflight.add_argument('--sms-iteration', choices=('baseline', 'recovery', 'retention'))
    sms_preflight.add_argument('--sms-tag-investigation', action='store_true',
                              help='After read-only name reconciliation, investigate the Setup Tag binding with all write tools withheld')
    sms_preflight.add_argument('--sms-reconcile-before-write', action='store_true', help=argparse.SUPPRESS)
    sms_preflight.add_argument('--sms-skill-version', help='Load this exact unapproved, validated SMS candidate')
    sms_preflight.add_argument('--sms-skill-sha256', help='Pin the baseline or candidate bytes')
    sms_preflight.add_argument('--login-api-budget', type=int, default=6)
    sms_preflight.add_argument('--total-api-budget', type=int, help='Shared cap for read-only diagnostic routes')
    sms_preflight.add_argument('--login-evidence-file')
    sms_preflight.add_argument('--operator-review-seconds', type=int, default=300)
    sms_preflight.add_argument('--operator-handoff-seconds', type=int, default=900,
                               help='Supervised Content and Schedule handoff window, with one optional extension')
    sms_preflight.add_argument('--engineering-recovery-seconds', type=int, choices=(120,),
                               help='Keep the approved independent SMS Setup session for bounded same-browser recovery')
    sms_preflight.add_argument('--authorized-teacher-screenshots', action='store_true',
                               help='Authorize privacy-masked campaign UI captures for the read-only Teacher')
    sms_preflight.add_argument('--session-seconds', type=int, default=900)
    sms_preflight.add_argument('--accept-test-drafts', action='store_true')
    from modules.segment.cli import add_parser as add_segment_parser

    segment = add_segment_parser(sub, add_console_verbosity=add_console_verbosity)
    for campaign_parser in (sms_preflight, rcs, whatsapp_campaign, segment):
        campaign_parser.add_argument('--autonomous-campaign', action='store_true', help='Use independently verified normal Login and exact launch payload authorization')
        campaign_parser.add_argument('--launch-tenant', default='bajajfinservmarket')
        campaign_parser.add_argument('--launch-expires-at', help='Timezone-aware ISO expiry required for an autonomous live grant')
    human_assisted=sub.add_parser('whatsapp-human-assisted',
        help='One headed Login attempt and consent-gated WhatsApp Doer diagnostic (read-only by default)')
    human_assisted.add_argument('--browser-mode', choices=('direct', 'mcp'), default='direct',
                                help='Opt in to operator-confirmed MCP Setup validation')
    human_assisted.add_argument('--mcp-campaign-name-write', action='store_true',
        help='Validate one pinned Campaign Name edit via MCP with separate operator approval')
    human_assisted.add_argument('--mcp-ga-setup', action='store_true',
        help='Validate only the pinned GA Tracking boolean via MCP at Setup')
    for permission in ('live','inference','candidate-evaluation'):
        human_assisted.add_argument('--authorized-'+permission,action='store_true')
    human_assisted.add_argument('--manual-form-test',action='store_true',
        help='Authorize fixed-payload Setup field entry without persistence; authentication remains independently verified')
    login_mode = human_assisted.add_mutually_exclusive_group()
    login_mode.add_argument('--operator-login', action='store_true',
        help='Sign in personally in the owned browser, then independently verify the same session before Setup')
    login_mode.add_argument('--operator-confirmed-login', action='store_true',
        help='Explicit operator tenant confirmation in the protected tab, followed by separate Setup write approval')
    human_assisted.add_argument('--operator-confirmed-runs', type=int, choices=(1, 2, 3), default=1)
    human_assisted.add_argument('--page1-through-audience', action='store_true')
    human_assisted.add_argument('--through-schedule', action='store_true')
    human_assisted.add_argument('--reconcile-run')
    human_assisted.add_argument('--dashboard-handoff-only', action='store_true',
        help='Run the Login Doer, confirm the tenant, and hold the owned dashboard without opening a campaign')
    human_assisted.add_argument('--save-schedule-draft', action='store_true')
    human_assisted.add_argument('--one-approval-draft', action='store_true')
    human_assisted.add_argument('--preview-draft-validation', action='store_true')
    draft_payload = human_assisted.add_mutually_exclusive_group()
    draft_payload.add_argument('--campaign-a-draft', action='store_true', help='Use the reviewed campaign A payload for one operator-confirmed draft')
    draft_payload.add_argument('--campaign-b-draft', action='store_true', help='Use the reviewed campaign B payload for one operator-confirmed draft')
    human_assisted.add_argument('--campaigns-diagnostic', action='store_true')
    human_assisted.add_argument('--campaigns-reload-once', action='store_true')
    human_assisted.add_argument('--through-audience', action='store_true')
    human_assisted.add_argument('--capture-audience-failure', action='store_true')
    human_assisted.add_argument('--authorized-learning',action='store_true',
        help='Reserve one Teacher review and permit an unapproved candidate after recoverable failure; no live retry')
    human_assisted.add_argument('--login-api-budget',type=int,default=6)
    human_assisted.add_argument('--task-api-budget',type=int,default=12)
    human_assisted.add_argument('--total-api-budget',type=int,default=20)
    human_assisted.add_argument('--browser-actions',type=int,default=300)
    human_assisted.add_argument('--max-turns',type=int,default=20)
    human_assisted.add_argument('--doer-tool-budget',type=int,default=160)
    human_assisted.add_argument('--browser-operation-seconds',type=int,default=30)
    strategy = human_assisted.add_mutually_exclusive_group()
    strategy.add_argument('--candidate', help='Evaluate an existing WhatsApp candidate with its exact --candidate-sha256')
    strategy.add_argument('--baseline-sha256', help='Select the exact WhatsApp module baseline bytes for this run')
    human_assisted.add_argument('--candidate-sha256', help='Expected SHA-256 of the explicitly selected candidate')
    human_assisted.add_argument('--operator-review-seconds',type=int,default=300)
    human_assisted.add_argument('--session-seconds',type=int,default=900)
    human_assisted.add_argument('--login-evidence-file',
        help='Optional existing private Login evidence contract; campaign values remain in the approved private payload')
    human_assisted.add_argument('--unattended-config', help='Trusted read-only operator approval JSON')
    human_assisted.add_argument('--unattended-payload', help='Read-only payload file matched to the unattended approval digest')
    human_assisted.add_argument('--ga-setup-payload', help='Fixed payload for the operator-confirmed GA Setup-only test')
    human_assisted.add_argument('--ga-setup-sha256', help='Exact reviewed GA payload SHA-256')
    human_assisted.add_argument('--ga-teacher-inspection', action='store_true',
        help='Allow bounded read-only DOM/AX and scoped vision review of the held GA Setup tab')
    replay=sub.add_parser('teacher-replay',help='Teacher-only review of saved real evidence; no browser/fixtures/credentials')
    replay.add_argument('--run-id',required=True)
    replay.add_argument('--mode',choices=['openai'],default='openai')
    replay.add_argument('--authorized-api',action='store_true')
    replay.add_argument('--api-request-budget',type=int,default=0)
    replay.add_argument('--max-output-tokens',type=int,default=2000)
    for name in ('run','fixture','learn'):
        command=sub.add_parser(name)
        command.add_argument('--task',default=DEFAULT_TASK)
        mode=command.add_mutually_exclusive_group()
        mode.add_argument('--mode',choices=['offline','openai'],default='offline')
        mode.add_argument('--offline',dest='mode',action='store_const',const='offline')
        mode.add_argument('--reasoner',dest='mode',choices=['offline','openai'])
        command.add_argument('--scenario',choices=sorted(SCENARIOS),default='valid')
        command.add_argument('--api-request-budget',type=int,default=0)
        command.add_argument('--review',action='store_true',help='Compatibility flag; Teacher review is automatic')
        command.add_argument('--diagnostics',action='store_true')
    sub.add_parser('smoke');sub.add_parser('models');sub.add_parser('readiness')
    for name in ('legacy-fixture','legacy-learn'):
        command=sub.add_parser(name)
        mode=command.add_mutually_exclusive_group()
        mode.add_argument('--reasoner',choices=['offline','openai','codex'],default='offline')
        mode.add_argument('--offline',dest='reasoner',action='store_const',const='offline')
        if name=='legacy-fixture':
            command.add_argument('--scenario',choices=sorted(SCENARIOS),default='valid')
    live=sub.add_parser('live')
    live.add_argument('--task',default=DEFAULT_TASK)
    live.add_argument('--login-only',action='store_true',help='One login execution without Teacher review, learning, candidate generation or promotion')
    live.add_argument('--authorized-live',action='store_true')
    live.add_argument('--api-request-budget',type=int,default=0)
    live.add_argument('--approve-origin',action='append',default=[])
    live.add_argument('--hold-seconds',type=int,default=0)
    live.add_argument('--diagnostics',action='store_true')
    live.add_argument('--teacher-request-budget',type=int,default=2)
    live.add_argument('--review-evidence',action='store_true')
    live.add_argument('--evidence-review-file')
    live.add_argument('--calibrate-whatsapp-login', action='store_true',
        help='Collect protected read-only Login signal candidates without approving evidence or starting Setup')
    cycle=sub.add_parser('learn-three')
    cycle.add_argument('--mode',choices=['controlled','live'],default='controlled')
    cycle.add_argument('--learning-runs',type=int,default=3)
    cycle.add_argument('--task',default=DEFAULT_TASK)
    cycle.add_argument('--scenario',choices=sorted(SCENARIOS),default='valid')
    cycle.add_argument('--authorized-live',action='store_true')
    cycle.add_argument('--authorized-live-comparison',action='store_true')
    cycle.add_argument('--doer-api-budget',type=int,default=6)
    cycle.add_argument('--teacher-api-budget',type=int,default=2)
    cycle.add_argument('--total-api-budget',type=int,default=0)
    cycle.add_argument('--approve-origin',action='append',default=[])
    cycle.add_argument('--hold-seconds',type=int,default=0)
    cycle.add_argument('--review-evidence',action='store_true')
    cycle.add_argument('--evidence-review-file')
    draft=sub.add_parser('draft')
    draft.add_argument('--run-id',required=True)
    skill=sub.add_parser('skill')
    skill_sub=skill.add_subparsers(dest='skill_command',required=True)
    skill_sub.add_parser('status')
    for name in ('promote', 'rollback', 'promote-sms'):
        operation=skill_sub.add_parser(name)
        operation.add_argument('--version',required=True)
        operation.add_argument('--approve-digest',required=True)
        operation.add_argument('--approved',action='store_true')
    return parser


def main():
    parser=build_parser()
    args=parser.parse_args()
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        print('Cancelled; owned browser cleanup was requested.')
        if getattr(args, 'unattended_config', None):
            raise SystemExit(130)
    except Exception as error:
        from modules.whatsapp.contract import V2Stop
        from browser.evidence_diagnostics import EvidenceFailure
        if isinstance(error,EvidenceFailure):
            print(error.code);raise SystemExit(1)
        print(error.code if isinstance(error,V2Stop) else str(error) if isinstance(error,ConfigurationError) else 'Execution stopped; inspect sanitized outputs and configuration.')
        raise SystemExit(1)

if __name__=='__main__':
    main()
