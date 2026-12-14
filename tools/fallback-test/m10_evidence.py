"""Read-only: which condition the retained live 3610874e SMS evidence fails in
eligibility.unclaimed_reservation_link. Prints condition names and true/false only, never a value.
Run in the agent container from /opt/netcore/agent (stdin)."""
import json
from hashlib import sha256
from pathlib import Path

from app.config import PRIVATE_STATE
from modules.sms import eligibility

RUN = '3610874e1c944a5c9a9069a8e3a52ed4'
out = Path('outputs')
art = out / 'human-assisted' / f'login-whatsapp-{RUN}'


def check(name, fn):
    try:
        print(f'{name}: {bool(fn())}')
    except Exception as error:  # noqa: BLE001 - report the type only
        print(f'{name}: ERROR {type(error).__name__}')


check('artifact_dir_exists', art.exists)
result = lambda: json.loads((art / 'sms-result.json').read_text())
attempt = lambda: result()['independent_attempt_id']
reserved = lambda: PRIVATE_STATE / 'sms-preview' / 'independent-attempts' / f'{attempt()}.reserved'
check('reservation_file_exists', lambda: reserved().exists())
check('reservation_claimed_json_exists', lambda: reserved().with_suffix('.json').exists())
check('payload_loads_with_approved_digest',
      lambda: eligibility.load_sms_payload(eligibility.PAYLOAD_FILE, approved_digest=eligibility.APPROVED_DIGEST))
digest = lambda: eligibility.load_sms_payload(eligibility.PAYLOAD_FILE, approved_digest=eligibility.APPROVED_DIGEST)[1]
check('reservation_digest_matches', lambda: json.loads(reserved().read_text())['payload_sha256'] == digest())
check('outcome_digest_matches', lambda: result()['payload_sha256'] == digest())
check('payload_identity_matches', lambda: (lambda p, r: all(r[k] == getattr(p, k) for k in
      ('tenant', 'campaign_name', 'create_url')))(eligibility.load_sms_payload(
          eligibility.PAYLOAD_FILE, approved_digest=eligibility.APPROVED_DIGEST)[0], json.loads(reserved().read_text())))
check('exactly_one_result_for_attempt', lambda: sum(
    json.loads(p.read_text()).get('independent_attempt_id') == attempt()
    for p in (out / 'human-assisted').glob('login-whatsapp-*/sms-result.json')) == 1)
check('summary_exists', lambda: (out / f'{RUN}-summary.json').exists())
check('cleanup_confirmed', lambda: result()['cleanup'] == 'CLOSED_AND_PROFILE_REMOVED' and json.loads(
    (out / f'{RUN}-summary.json').read_text())['cleanup_diagnostic']['state'] == 'CONFIRMED')
check('seal_absent', lambda: not (art / 'sms-attempt-evidence.json').exists())
check('trace_matches_manifest', lambda: json.loads((art / 'evidence-manifest.json').read_text())['artifacts'][
    'agent-trace.json']['sha256'] == sha256((art / 'agent-trace.json').read_bytes()).hexdigest())
