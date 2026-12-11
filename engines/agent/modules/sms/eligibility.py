"""Read-only eligibility for the explicitly authorized SMS schedule-only renewal.

The named predecessor remains unresolved. Its evidence supports isolation of this
independent execution, never reconciliation or permission to retry its writes.
"""
from hashlib import sha256
import json
from uuid import UUID

from app.config import ConfigurationError, PRIVATE_STATE, ROOT
from app.trace import Trace
from modules.sms.contract import load_sms_payload
from modules.sms.preflight import verify_future_schedule

PAYLOAD_FILE = ROOT / 'modules/sms/payload.json'
APPROVED_DIGEST = 'fee6581370e03caff978c3f2c3120ea2c0a2748f684f99e6d4daf5426a41ab65'  # schedule-only renewal to 2026-12-04T16:00+05:30
# Earlier approved grants of the same campaign. Their claims and reservations stay linked
# and must keep their original stop/cleanup proof; renewal never discards them.
RENEWED_FROM_DIGEST = '2d7e720e9c458edaf12307e7edbce6c2583037b89cc1acee03c00bc68e2c0c7c'
PREVIOUS_APPROVED_DIGEST = 'aeebe367b8c3ab4ea5e0b304725886ddfb5abc67ef32c4374cbe0aee46f72b7a'
RENEWAL_FROM = 'ac5fa2839308f569eec35097cd0a6093074c414c76068bdf1a2029961245571d'
HISTORICAL_ATTEMPT = 'b5e98717-5a2a-410c-847a-1f83d2d45c49'
PRIOR_APPROVED_DIGESTS = frozenset({RENEWED_FROM_DIGEST, PREVIOUS_APPROVED_DIGEST})
ISOLATED_OBSERVER_STOPS = frozenset({
    (HISTORICAL_ATTEMPT, 'a6ac3480687d4822a13564f5f4094346', RENEWAL_FROM),
    ('191eb91b-4aa0-4128-af1b-0cc1be170e19', '6a0bcbab10c24f3699b19190d2ca6233', PREVIOUS_APPROVED_DIGEST),
})
SAFE_CAMPAIGN_STOP_CATEGORIES = frozenset({
    None, 'DEPENDENT_CONTROL_BLOCKED', 'INCOMPLETE_PROVIDER_RESPONSE', 'RESOURCE_EXHAUSTION',
    'OPERATOR_HANDOFF_TIMEOUT', 'STUCK', 'BROWSER_INTERACTION_FAILURE', 'UNRESOLVED_CONTROL', 'EXECUTION_STOPPED',
})
SAFE_RUNTIME_STOP_CATEGORIES = {
    'controller': frozenset({'EXECUTION_STOPPED', 'RESOURCE_EXHAUSTION'}),
    'provider': frozenset({'TRANSIENT_PROVIDER_ERROR'}),
}


def _legacy_safe_terminal_stop(failure, *, allow_runtime_stop):
    if not failure or failure.get('unsafe') is not False:
        return False
    owner, category = failure.get('owner'), failure.get('category')
    if owner in {'model', 'recognition', 'observer'}:
        return category in SAFE_CAMPAIGN_STOP_CATEGORIES
    return allow_runtime_stop and category in SAFE_RUNTIME_STOP_CATEGORIES.get(owner, ())


def _sealed_attempt_matches(approval, seal, attempt):
    # The durable reservation, claim and outcome have already bound the full UUID.
    # Sanitized copies must agree with that UUID or its exact standard redaction.
    approval_id = approval['independent_attempt_id']
    sealed_id = seal.get('independent_attempt_id', attempt if approval_id == attempt else None)
    forms = {attempt, Trace().redact_agent(attempt)}
    return approval_id in forms and sealed_id in forms


SECURITY_OWNERS = frozenset({'authentication', 'authorization', 'security'})
DISPATCH_CONTAINMENT_CODES = frozenset({'MCP_TRANSPORT_FAILED', 'SMS_STAGE_DOCUMENT_CHANGED', 'SMS_STAGE_ROUTE_UNVERIFIED'})


def _contained_uncertainty(failure, seal, evidence):
    """Whether a sealed uncertain stop leaves only this attempt's own possible draft unresolved.

    Always required: no authentication, authorization or security stop anywhere in the sealed
    execution. When the stop followed a dispatched Preview, or the protected document, route or
    transport changed, the seal must also show that the owned browser stayed contained after the
    last dispatched mutation: a coherent top-level document on the expected host in the same
    protected session and target as before it. Without that proof the stop stays unreconciled and
    blocks fresh creation. A fresh attempt never settles, replays or edits the earlier campaign.
    """
    rows = seal.get('execution') or []  # older seals have no execution list; dispatch proof below needs it
    if any(row.get('owner') in SECURITY_OWNERS or row.get('category') == 'SECURITY_OR_AUTHORIZATION'
           for row in rows):
        return False
    if evidence.get('preview_dispatched') is not True and failure.get('code') not in DISPATCH_CONTAINMENT_CODES:
        return True
    dispatched = [index for index, row in enumerate(rows) if row.get('kind') == 'sms_campaign_mutation_dispatched']
    if not dispatched:
        return False
    before = [row.get('diagnostic') or {} for row in rows[:dispatched[-1]]
              if row.get('kind') == 'browser_diagnostic' and row.get('component') == 'LOGIN_CONTEXT']
    after = [row.get('diagnostic') or {} for row in rows[dispatched[-1] + 1:]
             if row.get('kind') == 'browser_diagnostic' and row.get('component') == 'LOGIN_CONTEXT']
    if not before or not after:
        return False
    identity = ('primary_session_alias', 'primary_target_alias', 'generation')
    prior = before[-1]
    return all(row.get('primary_document_coherent') is True and row.get('expected_host') is True
               and row.get('top_level_frame') is True and row.get('sdk_page_active') is True
               and all(row.get(key) is not None and row.get(key) == prior.get(key) for key in identity)
               for row in after)


def historical_link(claim_path, *, root=ROOT, expected_digest=RENEWAL_FROM, expected_identity,
                    accept_test_drafts=False):
    try:
        claim_raw = claim_path.read_bytes()
        claim = json.loads(claim_raw)
        reserved_raw = claim_path.with_suffix('.reserved').read_bytes()
        reserved = json.loads(reserved_raw)
        attempt = str(UUID(claim_path.stem))
        run_id = claim['run_id']
        if len(run_id) != 32 or any(c not in '0123456789abcdef' for c in run_id):
            raise ValueError
        directory = root / 'outputs/human-assisted' / ('login-whatsapp-' + run_id)
        outcome_raw = (directory / 'sms-result.json').read_bytes()
        outcome = json.loads(outcome_raw)
        evidence = outcome['dashboard_handoff_evidence']
        approval = evidence['payload_approval']
        seal_raw = (directory / 'sms-attempt-evidence.json').read_bytes()
        seal = json.loads(seal_raw)
        cleanup_raw = (root / 'outputs' / (run_id + '-summary.json')).read_bytes()
        cleanup = json.loads(cleanup_raw)['cleanup_diagnostic']
        if (claim['status'] != 'PREVIEW_ATTEMPT_CLAIMED'
                or claim['action'] not in {'Campaign mutation', 'Next Step', 'Preview'}
                or claim['payload_sha256'] != expected_digest
                or reserved['payload_sha256'] != expected_digest
                or outcome['payload_sha256'] != expected_digest
                or approval['payload_sha256'] != expected_digest
                or seal['payload_sha256'] != expected_digest
                or outcome['run_id'] != run_id or seal['run_id'] != run_id
                or any(record['independent_attempt_id'] != attempt for record in (claim, reserved, outcome))
                or not _sealed_attempt_matches(approval, seal, attempt)
                or any(reserved[key] != value for key, value in expected_identity.items())
                or any(approval[key] != expected_identity[key] for key in ('tenant', 'campaign_name'))
                or approval['accepted'] is not True or approval.get('duplicate_uncertainty_accepted') is not True
                or evidence['attempt_evidence']['file'] != 'sms-attempt-evidence.json'
                or sha256(seal_raw).hexdigest() != evidence['attempt_evidence']['sha256']
                or outcome['cleanup'] != 'CLOSED_AND_PROFILE_REMOVED'
                or cleanup['state'] != 'CONFIRMED'
                or any(cleanup[key] is not True for key in ('process_exit_confirmed', 'profile_removed', 'transport_closed'))):
            raise ValueError
        # Older seals lack mutation counters. Where supplied, reconcile the count
        # with the sealed dispatches and keep the claim's possible persistence.
        has_mutation_summary = ('campaign_mutations_dispatched' in evidence or 'possible_persistence' in seal)
        if has_mutation_summary:
            count = evidence['campaign_mutations_dispatched']
            if (type(count) is not int or not isinstance(seal['execution'], list)
                    or count != sum(row.get('kind') == 'sms_campaign_mutation_dispatched' for row in seal['execution'])
                    or evidence.get('possible_persistence') is not True or seal.get('possible_persistence') is not True
                    or type(evidence.get('preview_dispatched')) is not bool
                    or evidence['preview_dispatched'] and count == 0):
                raise ValueError
        # Preserve original observer-stop isolation and the authorized fresh draft
        # after a sealed safe Setup tag binding miss. Neither reconciles claims.
        failure = outcome['failure']
        observer_stop = (failure is not None and failure['owner'] == 'observer'
                         and failure['code'] == 'SMS_WRITE_READBACK_MISMATCH'
                         and failure == seal['failure'] == evidence.get('failure'))
        reconciled = False
        separate_creation = False
        uncertain = failure is not None and (failure.get('unsafe') is True
                     or str(failure.get('category', '')).startswith('UNCERTAIN_'))
        if uncertain and not (observer_stop and (attempt, run_id, expected_digest) in ISOLATED_OBSERVER_STOPS):
            from modules.sms.workflow import _read_only_receipt
            eligible_uncertainty = (
                failure.get('category') in {'UNCERTAIN_FIELD_MUTATION', 'UNCERTAIN_CAMPAIGN_PERSISTENCE'}
                and failure.get('owner') in {'observer', 'uncertain_write', 'browser'}
                and failure == seal['failure'] == evidence.get('failure'))
            # Fresh creation uses its own reservation and claim. This decision
            # grants no authority over the historical campaign or operation.
            separate_creation = (accept_test_drafts is True and eligible_uncertainty
                                 and _contained_uncertainty(failure, seal, evidence))
            try:
                receipt = json.loads(claim_path.with_name(f'{claim_path.stem}.{run_id}.settled').read_bytes())
                reconciled = (eligible_uncertainty
                              and receipt == _read_only_receipt(claim_raw, run_id, expected_digest,
                                                                receipt['reconciliation_run_id']))
            except (OSError, ValueError, KeyError, TypeError):
                reconciled = False
            if not (reconciled or separate_creation):
                raise ConfigurationError(f'Prior independent SMS claim {attempt} requires read-only reconciliation')
        fingerprint = seal.get('failure_fingerprint') or {}
        safe_tag_stop = (
            failure is not None and expected_digest in {APPROVED_DIGEST} | PRIOR_APPROVED_DIGESTS
            and failure == seal['failure'] == evidence.get('failure')
            and failure.get('owner') == 'recognition'
            and failure.get('code') == 'SMS_STUCK_NO_MEANINGFUL_PROGRESS'
            and failure.get('unsafe') is False and failure.get('stage') == 'setup'
            and failure.get('predicate') == 'SMS_TAG_OWNED_EXISTING_OPTION_UNVERIFIED'
            and fingerprint == evidence.get('failure_fingerprint')
            and fingerprint.get('stage') == 'setup' and fingerprint.get('field') == 'tag'
            and fingerprint.get('operation') == 'set_sms_field'
            and fingerprint.get('predicate') == failure['predicate']
            and fingerprint.get('dispatch') is False
            and isinstance(seal.get('execution'), list)
            and not any(row.get('field') == 'tag' and (
                row.get('kind') == 'sms_campaign_mutation_dispatched' or row.get('unsafe') is True)
                for row in seal.get('execution', ())))
        # Verified Preview and sealed safe stops can precede a fresh attempt.
        # A stop with mutation evidence requires acceptance of another draft.
        preview_verified = (
            outcome.get('status') == evidence.get('status') == 'SMS_PREVIEW_VERIFIED'
            and outcome.get('failure') is None and evidence.get('failure') is None
            and 'failure' in seal and seal['failure'] is None and seal.get('stage') == 'preview')
        settled_safe_stop = (
            failure is not None and failure == seal['failure'] == evidence.get('failure')
            and failure.get('unsafe') is False and not uncertain
            and failure.get('owner') not in {None, 'authentication', 'authorization', 'security', 'uncertain_write'}
            and failure.get('category') != 'SECURITY_OR_AUTHORIZATION'
            and (accept_test_drafts is True if has_mutation_summary else
                 _legacy_safe_terminal_stop(failure, allow_runtime_stop=accept_test_drafts is True))
            and outcome.get('status') == evidence.get('status') == failure['code']
            and isinstance(seal.get('execution'), list)
            and not any(row.get('unsafe') is True for row in seal['execution']))
        if not (observer_stop or safe_tag_stop or preview_verified or settled_safe_stop or reconciled or separate_creation):
            raise ValueError
    except ConfigurationError:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise ConfigurationError('SMS historical claim/outcome/sealed evidence/cleanup agreement unverified') from None
    return {'independent_attempt_id': attempt, 'run_id': run_id, 'payload_sha256': expected_digest,
            'claim_sha256': sha256(claim_raw).hexdigest(), 'reservation_sha256': sha256(reserved_raw).hexdigest(),
            'outcome_sha256': sha256(outcome_raw).hexdigest(), 'sealed_evidence_sha256': sha256(seal_raw).hexdigest(),
            'cleanup_receipt_sha256': sha256(cleanup_raw).hexdigest(), 'reconciled': reconciled}


def _pre_campaign_trace(directory, outcome, summary, *, approved_handoff=False):
    """Verify the retained workflow ended before any campaign interaction was possible.

    Either the graph never entered a campaign route, or (``approved_handoff``: payload-approved handoff evidence
    recording zero mutations) it entered ``verified_doer`` and stopped there before the Campaign Doer started
    (live 3610874e: the working strategy failed to load after payload approval). Every event stays in the Login
    phase, no MCP scope opened, no Doer or campaign mutation was recorded and no task Doer request was made."""
    nodes = {'login', 'blocked', 'finish', 'verified_doer'} if approved_handoff else {'login', 'blocked', 'finish'}
    run_id, status = outcome['run_id'], outcome['status']
    manifest = json.loads((directory / 'evidence-manifest.json').read_bytes())
    raw = (directory / 'agent-trace.json').read_bytes()
    digest = sha256(raw).hexdigest()
    events = json.loads(raw)['events']
    terminal = [row for row in events if row['kind'] == 'workflow_finished']
    # The manifest records the report classification: an unsafe or authorization stop is reported as
    # BLOCKED_SECURITY_OR_SCOPE (diagnostic_artifacts.classify_human_assisted_outcome).
    failure = outcome.get('failure') or {}
    blocked = ('BLOCKED_SECURITY_OR_SCOPE' if failure.get('unsafe') is True or failure.get('owner') == 'authorization'
               else status)
    if (manifest['run_id'] != run_id or summary['run_id'] != run_id
            or manifest['outcome'] not in {status, blocked} or summary['final_outcome'] != status
            or summary['cleanup_result'] != outcome['cleanup']
            or manifest['artifacts']['agent-trace.json'] != {'sha256': digest, 'bytes': len(raw)}
            or not events or events[0]['kind'] != 'graph_started'
            or events[0].get('workflow') != 'HUMAN_ASSISTED_LOGIN_WHATSAPP'
            or any(row['run_id'] != run_id or row['phase'] not in {'login_doer', 'operator_login'}
                   or (row['kind'] in {'graph_node_started', 'graph_node_finished'}
                       and row['node'] not in nodes)
                   or row['kind'] in {'sms_campaign_doer_invoked', 'sms_campaign_mutation_dispatched',
                                      'mcp_scope_open'}
                   for row in events)
            or len(terminal) != 1 or terminal[0]['status'] != status
            or terminal[0]['cleanup'] != outcome['cleanup']
            or terminal[0]['login_submissions'] != outcome['login_submissions']
            or terminal[0]['authentication_verified'] != outcome['authentication_verified']
            or (outcome.get('task_doer_usage') or {}).get('requests', 0) != 0):
        raise ValueError
    return {'execution_trace_sha256': digest}


def unclaimed_reservation_link(reserved_path, *, root=ROOT, expected_digest, expected_identity):
    """Require confirmed cleanup and evidence that this reservation dispatched no campaign mutation."""
    try:
        reserved_raw = reserved_path.read_bytes()
        reserved = json.loads(reserved_raw)
        attempt = str(UUID(reserved_path.stem))
        matches = []
        for result in (root / 'outputs/human-assisted').glob('login-whatsapp-*/sms-result.json'):
            try:
                raw = result.read_bytes()
                outcome = json.loads(raw)
            except (OSError, ValueError):
                continue
            if outcome.get('independent_attempt_id') == attempt:
                matches.append((result, raw, outcome))
        if len(matches) != 1:
            raise ValueError
        result, outcome_raw, outcome = matches[0]
        run_id = outcome['run_id']
        if len(run_id) != 32 or any(c not in '0123456789abcdef' for c in run_id) or result.parent.name != 'login-whatsapp-' + run_id:
            raise ValueError
        cleanup_raw = (root / 'outputs' / (run_id + '-summary.json')).read_bytes()
        summary = json.loads(cleanup_raw)
        cleanup = summary['cleanup_diagnostic']
        if (reserved['status'] != 'SMS_INDEPENDENT_ATTEMPT_RESERVED' or reserved['independent_attempt_id'] != attempt
                or reserved['payload_sha256'] != expected_digest
                or any(reserved[key] != value for key, value in expected_identity.items())
                or outcome['independent_attempt_id'] != attempt or outcome['payload_sha256'] != expected_digest
                or reserved_path.with_suffix('.json').exists()
                or outcome['cleanup'] != 'CLOSED_AND_PROFILE_REMOVED' or cleanup['state'] != 'CONFIRMED'
                or any(cleanup[key] is not True for key in ('process_exit_confirmed', 'profile_removed', 'transport_closed'))):
            raise ValueError
        evidence = outcome['dashboard_handoff_evidence']
        seal_path = result.parent / 'sms-attempt-evidence.json'
        if not seal_path.exists() and (evidence is None or (
                evidence['payload_approval']['payload_sha256'] == expected_digest
                and evidence.get('independent_attempt_id') == attempt
                and evidence.get('campaign_mutations_dispatched') == 0 and evidence.get('possible_persistence') is False
                and evidence.get('preview_dispatched') is False and evidence.get('failure') == outcome['failure']
                and evidence.get('status') == outcome['status'])):
            # Stopped before the Campaign Doer: no seal exists because nothing in the campaign ran.
            proof = _pre_campaign_trace(result.parent, outcome, summary, approved_handoff=evidence is not None)
        else:
            approval = evidence['payload_approval']
            seal_raw = seal_path.read_bytes()
            seal = json.loads(seal_raw)
            digest = sha256(seal_raw).hexdigest()
            failure = outcome['failure']
            if (seal['payload_sha256'] != expected_digest or approval['payload_sha256'] != expected_digest
                    or not _sealed_attempt_matches(approval, seal, attempt) or 'independent_attempt_id' not in seal
                    or seal['run_id'] != run_id
                    or evidence['attempt_evidence']['file'] != seal_path.name
                    or digest != evidence['attempt_evidence']['sha256']
                    or type(evidence.get('campaign_mutations_dispatched')) is not int
                    or evidence['campaign_mutations_dispatched'] != 0 or evidence.get('possible_persistence') is not False
                    or seal.get('possible_persistence') is not False or evidence.get('preview_dispatched') is not False
                    or not isinstance(seal['execution'], list)
                    or any(row.get('kind') == 'sms_campaign_mutation_dispatched' or row.get('unsafe') is True
                           for row in seal['execution'])
                    or failure is None or failure != seal['failure'] or failure != evidence.get('failure')
                    or outcome.get('status') != failure['code'] or evidence.get('status') != failure['code']
                    or failure.get('owner') == 'uncertain_write'
                    or str(failure.get('category', '')).startswith('UNCERTAIN_')):
                raise ValueError
            proof = {'sealed_evidence_sha256': digest}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise ConfigurationError('SMS unclaimed reservation/outcome/sealed evidence/cleanup agreement unverified') from None
    return {'independent_attempt_id': attempt, 'run_id': run_id, 'payload_sha256': expected_digest, 'claimed': False,
            'reservation_sha256': sha256(reserved_raw).hexdigest(), 'outcome_sha256': sha256(outcome_raw).hexdigest(),
            'cleanup_receipt_sha256': sha256(cleanup_raw).hexdigest(), **proof}


def prerequisites(path, digest, ids, *, now=None, owned_lock=None, accept_test_drafts=False):
    from modules.sms.workflow import independent_attempt_claim_path, preview_claim_path

    payload, digest = load_sms_payload(path, approved_digest=digest)
    if digest != APPROVED_DIGEST:
        raise ConfigurationError('SMS schedule-only renewal requires the exact approved replacement grant')
    scheduled = verify_future_schedule(now, schedule=payload.schedule_datetime)
    if not 1 <= len(ids) <= 3 or len(set(ids)) != len(ids) or any(UUID(str(value)).version != 4 for value in ids):
        raise ConfigurationError('Supply one to three distinct version-4 independent SMS UUIDs')
    for value in ids:
        claim = independent_attempt_claim_path(PRIVATE_STATE, value)
        if claim.exists() or claim.with_suffix('.reserved').exists():
            raise ConfigurationError('SMS independent UUID already reserved or claimed')
    lock = preview_claim_path(PRIVATE_STATE, payload).with_suffix('.lock')
    if lock.exists() and lock != owned_lock:
        raise ConfigurationError('SMS same-name execution is already locked')
    previous = PRIVATE_STATE / 'sms-preview/independent-attempts' / (HISTORICAL_ATTEMPT + '.json')
    identity = {key: getattr(payload, key) for key in ('tenant', 'campaign_name', 'create_url')}
    link = historical_link(previous, expected_identity=identity, accept_test_drafts=accept_test_drafts)
    # The named predecessor never authorizes ignoring a later renewal execution.
    # Retain every new-grant claim and require its original linked stop/cleanup
    # proof too. Security, identity and incomplete outcomes still fail closed.
    histories = PRIVATE_STATE / 'sms-preview/independent-attempts'
    pairs = {}
    for record_path in (*histories.glob('*.reserved'), *histories.glob('*.json')):
        try:
            record = json.loads(record_path.read_bytes())
        except (OSError, ValueError):
            raise ConfigurationError('SMS historical claim or reservation unreadable') from None
        historical_digest = record.get('payload_sha256')
        if (historical_digest in {digest} | PRIOR_APPROVED_DIGESTS
                and record.get('campaign_name', payload.campaign_name) == payload.campaign_name):
            pair = pairs.setdefault(record_path.stem, (record_path.with_suffix('.json'), historical_digest))
            if pair[1] != historical_digest:
                raise ConfigurationError('SMS historical claim and reservation payload grants disagree')
    for claim, historical_digest in pairs.values():
        if not claim.exists() and claim.with_suffix('.reserved').exists():
            # Reserved but never claimed: no persistence-capable dispatch happened before its stop.
            unclaimed_reservation_link(claim.with_suffix('.reserved'), expected_digest=historical_digest,
                                       expected_identity=identity)
            continue
        historical_link(claim, expected_digest=historical_digest, expected_identity=identity,
                        accept_test_drafts=accept_test_drafts)
    return {'status': 'SMS_CHECK_PASSED', 'payload_sha256': digest, 'future_schedule': scheduled.isoformat(),
            'independent_attempt_ids': [str(value) for value in ids], 'historical_link': link,
            'attempt_reserved': False, 'live_execution': 'NOT_EXECUTED', 'provider_inference': 'NOT_EXECUTED'}
