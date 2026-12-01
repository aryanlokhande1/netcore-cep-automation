"""Operator-driven read-only reconciliation of explicitly approved SMS claims."""
import argparse
import asyncio
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.cli import build_parser
from app.config import Config, PRIVATE_STATE, ROOT
from browser.inspection import inspection_hold
from browser.observed_control import protected_document
from browser.protected_tabs import TabProtectionError
from modules.sms.contract import load_sms_payload
from modules.sms.preflight import Preflight
from modules.sms.workflow import independent_attempt_claim_path, preview_claim_path, read_only_name_status, settle_read_only_claim
from modules.whatsapp.browser_baseline import reject_security_negatives
from modules.whatsapp.contract import SetupStop, V2Stop
from modules.whatsapp.destination import cdp_frame_url
from modules.whatsapp.reconciliation import CAMPAIGN_LIST
from modules.whatsapp.unattended import claim_write
from modules.whatsapp.workflow import run_human_assisted


APPROVED_CLAIMS = {
    '25nov_testing': ('b97edb2aba824c24a2e2a6f42fdfe908',
                       'f46a033aef2f21c4fdd7d0802d850e196f3e21501c76de5f7cd602e8b114b940',
                       'sms-preview-validation-payload.json'),
    '25nov_sms_testing': ('e9df972a1c6f4a4ebf2f343994c310ed',
                           '691f105380e1a8e5cba55427ff94b67854f26b6ecf653ac6536e4458a564e043',
                           'sms-preview-validation-25nov-sms-testing.json'),
    '25nov_sms_final_testing': ('89a300904dcc41ebb51da243d279141b',
                                 '4f9e26cd901c63af35f4f97a0364e80bc5dd21d6fc904fc2f6c010bd4a63493a',
                                 'sms-preview-validation-25nov-sms-final-testing.json'),
}
RECORD_STATES = frozenset({'draft', 'scheduled', 'active', 'sent', 'paused', 'completed',
                           'failed', 'cancelled', 'canceled', 'pending', 'archived'})


async def observe_list(browser, binding, hostname, path, name):
    await binding.require_current(browser)
    page = browser.page
    document = protected_document(browser)
    url = await page.url()
    parts = urlsplit(url)
    if (parts.scheme != 'https' or parts.netloc != hostname or parts.path != path
            or parts.fragment or not browser.policy.permits(url)):
        raise V2Stop('SMS_RECONCILIATION_CAMPAIGNS_ROUTE_UNVERIFIED', owner='authorization', unsafe=True)
    tree = await browser.guard.send('Page.getFrameTree', session=binding.session)
    if cdp_frame_url(tree.get('frameTree', {}).get('frame', {})) != url:
        raise V2Stop('SMS_RECONCILIATION_CAMPAIGNS_DOCUMENT_UNVERIFIED', owner='browser', unsafe=True)
    await reject_security_negatives(browser)
    browser.budget()
    sample = await page.evaluate(CAMPAIGN_LIST.replace('SETTINGS', json.dumps({'name': name, 'campaignsPath': path})))
    await binding.require_current(browser)
    if protected_document(browser) != document or await page.url() != url:
        raise V2Stop('SMS_RECONCILIATION_CAMPAIGNS_DOCUMENT_CHANGED', owner='browser', unsafe=True)

    matches = []
    for match in sample['matches']:
        record_id = str(match.get('id') or '')
        status = str(match.get('status') or '').casefold().strip()
        channel = str(match.get('channel') or '').casefold().strip()
        matches.append({'id': record_id if re.fullmatch(r'[0-9]{1,30}', record_id) else None,
                        'status': status if status in RECORD_STATES else 'unverified',
                        'channel': channel if channel in {'sms', 'whatsapp', 'rcs', 'email'} else 'unverified'})
    return document, url, {
        'document_ready': sample['shape']['ready_state'] == 'complete',
        'busy': sample['busy'],
        'table_count': sample['table_count'],
        'visible_rows': sample['visible_rows'],
        'search_unfiltered': sample['search_value'] in (None, ''),
        'applied_input_exact': sample['search_count'] == 1 and sample['search_value'] == name,
        'explicit_no_results': sample['no_results'],
        'explicitly_empty_campaigns': sample['explicitly_empty_campaigns'],
        'further_pages': sample['further_pages'],
        'exact_matches': matches,
    }


def read_only_callback(payload):
    route = urlsplit(payload.create_url)
    host = route.netloc
    path = route.path.split('/campaign/', 1)[0] + '/campaign/unified'

    async def reconcile(browser, binding, directory, **_):
        evidence = {'status': 'CAMPAIGN_SEARCH_RESULTS_NOT_VERIFIED', 'last_verified_step': 'OPERATOR_CONFIRMED',
                    'tenant': payload.tenant, 'campaign_name': payload.campaign_name}
        try:
            await binding.require_current(browser)
            browser.setup_binding = binding
            await inspection_hold(90, prompt=(
                '[RECONCILIATION] In the owned Chromium window, open Campaigns for bajajfinservmarket '
                'and clear Search and any filters. Use the all-campaigns list. Once the results have loaded, '
                'press Enter here to record the starting list. Leave campaign records unopened.'))
            baseline_doc, baseline_url, baseline = await observe_list(browser, binding, host, path, payload.campaign_name)
            evidence['baseline'] = baseline
            if not baseline['document_ready'] or baseline['busy'] or not baseline['search_unfiltered']:
                evidence['status'] = 'CAMPAIGN_LIST_BASELINE_UNVERIFIED'
                return evidence

            await inspection_hold(90, prompt=(
                f'[RECONCILIATION] Apply the exact search {payload.campaign_name}. Leave the applied search value '
                'and completed results visible and press Enter here. Leave all records unchanged.'))
            ready = await observe_list(browser, binding, host, path, payload.campaign_name)
            await asyncio.sleep(.5)
            settled = await observe_list(browser, binding, host, path, payload.campaign_name)
            evidence['observations'] = [ready[2], settled[2]]
            if ready[:2] != settled[:2] or baseline_doc[:3] != settled[0][:3] or baseline_url.partition('?')[0] != settled[1].partition('?')[0]:
                evidence['status'] = 'CAMPAIGN_SEARCH_DOCUMENT_CHANGED'
                return evidence
            evidence['protected_readback_complete'] = True
            evidence['status'] = read_only_name_status(baseline, evidence['observations'])
            if evidence['status'] in {'CAMPAIGN_NAME_UNUSED', 'CAMPAIGN_NAME_ALREADY_USED'}:
                evidence['last_verified_step'] = evidence['status']
        except (TimeoutError, SetupStop, TabProtectionError, V2Stop) as error:
            evidence['status'] = getattr(error, 'code', 'SMS_RECONCILIATION_OPERATOR_TIMEOUT')
        return evidence

    return reconcile


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--campaign', choices=APPROVED_CLAIMS)
    parser.add_argument('--independent-attempt-id', type=UUID)
    parser.add_argument('--prior-run')
    options = parser.parse_args()
    independent = options.independent_attempt_id
    if bool(independent) != bool(options.prior_run):
        parser.error('Supply both --independent-attempt-id and --prior-run')
    if independent:
        from modules.sms.eligibility import APPROVED_DIGEST, PAYLOAD_FILE

        name = '25nov_sms_final_testing'
        if (options.campaign not in {None, name} or independent.version != 4
                or not re.fullmatch(r'[a-f0-9]{32}', options.prior_run)):
            parser.error('Independent reconciliation requires the approved SMS identity and an exact run ID')
        prior_run, approved_digest, payload_file = options.prior_run, APPROVED_DIGEST, PAYLOAD_FILE
    else:
        name = options.campaign or '25nov_testing'
        prior_run, approved_digest, filename = APPROVED_CLAIMS[name]
        payload_file = ROOT / 'credentials' / filename
    if not sys.stdin.isatty():
        raise SystemExit('Use a real interactive PowerShell terminal with stdin available.')
    config = Config.load()
    if config.headless or not config.live_login_enabled or config.evidence_file:
        raise SystemExit('Reconciliation requires headed live Login and an empty NETCORE_EVIDENCE_FILE.')
    payload, digest = load_sms_payload(payload_file, approved_digest=approved_digest)
    if payload.campaign_name != name:
        raise SystemExit('Approved reconciliation name mismatch.')
    same_name_claim = preview_claim_path(PRIVATE_STATE, payload)
    claim = independent_attempt_claim_path(PRIVATE_STATE, independent) if independent else same_name_claim
    lock = same_name_claim.with_suffix('.lock')
    claim_write(lock, {'status': 'SMS_READ_ONLY_RECONCILIATION_LOCKED', 'payload_sha256': digest},
                'SMS_CAMPAIGN_ALREADY_IN_PROGRESS')
    try:
        claim_bytes = claim.read_bytes()
        prior = json.loads(claim_bytes)
        if (prior.get('run_id') != prior_run or prior.get('payload_sha256') != digest
                or independent and prior.get('independent_attempt_id') != str(independent)):
            raise SystemExit('The current claim does not match the approved prior run.')

        args = build_parser().parse_args(['sms-preflight', '--authorized-live', '--authorized-inference',
                                         '--login-api-budget', '6', '--session-seconds', '600'])
        args.dashboard_handoff_only = args.operator_confirmed_login = args.phase2_sms = True
        args.sms_terminal_progress = True
        args.task_api_budget = 0
        args.total_api_budget = 6
        diagnostic = Preflight(90, campaign_iteration=1)
        result = await run_human_assisted(args, after_dashboard_handoff=read_only_callback(payload),
                                          before_dashboard_handoff=diagnostic.start)
        readback = result.get('dashboard_handoff_evidence') or {}
        facts = {key: result.get(key) for key in ('run_id', 'status', 'login_verification',
                                                  'login_doer_usage', 'task_doer_usage',
                                                  'teacher_usage', 'cleanup', 'elapsed_seconds', 'task_doer_invoked')}
        facts.update(prior_run=prior_run, payload_sha256=digest, readback=readback,
                  mode='OPERATOR_READ_ONLY_RECONCILIATION', claim_archived=False, claim_settled=False)
        readback_path = Path(result['artifact_directory']) / 'sms-operator-readback.json'
        evidence_path = Path(result['artifact_directory']) / 'sms-operator-reconciliation.json'

        def save():
            evidence_path.write_text(json.dumps(facts, indent=2) + '\n', encoding='utf-8')

        # The immutable observation is hashed into the settlement receipt before archival.
        claim_write(readback_path, facts, 'SMS_RECONCILIATION_READBACK_ALREADY_RECORDED')
        if (result['status'] == 'CAMPAIGN_NAME_UNUSED' and result['cleanup'] == 'CLOSED_AND_PROFILE_REMOVED'
                and result['login_verification'] == 'OPERATOR_CONFIRMED' and claim.read_bytes() == claim_bytes):
            try:
                settle_read_only_claim(claim, digest, result['run_id'], retain_claim=bool(independent))
            except V2Stop as stop:
                facts['claim_blocker'] = stop.code
                print(f'[RECONCILIATION] Claim retained | {stop.code}', flush=True)
            else:
                facts['claim_archived'] = not independent
                facts['claim_settled'] = True
        if result['status'] == 'CAMPAIGN_NAME_ALREADY_USED':
            matches = readback['observations'][-1]['exact_matches']
            for match in matches:
                print(f'[RECONCILIATION] Exact matching record | ID {match["id"] or "unverified"} | '
                      f'state {match["status"]} | channel {match["channel"]}', flush=True)
            print('[RECONCILIATION] The supervised creation route cannot safely resume an existing SMS draft.', flush=True)
        save()
        print(f'[RESULT] {result["status"]} | cleanup {result["cleanup"]} | '
              f'claim {"archived" if facts["claim_archived"] else "retained"}', flush=True)
        print(f'[RESULT] Evidence {evidence_path}', flush=True)
        if facts['claim_archived']:
            print('[RESULT] Canonical supervised SMS command after separate execution authorization:', flush=True)
            iteration_options = ('--iterations 1 --engineering-recovery-seconds 120'
                                 if name == '25nov_sms_final_testing' else '--iterations 3')
            print('& .\\.venv\\Scripts\\python.exe -m app.cli sms-preflight --authorized-live '
                  f'--authorized-inference --through-preview {iteration_options} --login-api-budget 6 '
                  f'--payload ".\\credentials\\{filename}" --approve-payload-sha256 "{digest}"', flush=True)
        return 0 if facts['claim_settled'] else 1
    finally:
        lock.unlink()


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
