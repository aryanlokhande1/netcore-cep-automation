"""Record the expected private state from the source agent checkout, without importing its code.

Host-side and read-only: it hashes files and reads the active pointers as plain JSON, so it is an
independent reference for verify_private_state.py inside the container. Writes the record to the
private directory, never to the source checkout.
    python tools/record_source_state.py <Netcore_agent root> <private dir>/expected-state.json
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from private_state import select, sha256, tree  # noqa: E402

source, out = Path(sys.argv[1]), Path(sys.argv[2])
paths = select(source)
_, digest = tree(source, paths)


def pointer(rel):
    data = json.loads((source / rel).read_bytes())
    return {'version': data.get('version'), 'sha256': data['sha256']}


login = json.loads((source / 'skills/login/version.json').read_bytes())
approval = json.loads((source / '.runtime-state/skill_history/login/approved/netcore-login/approval.json').read_bytes()) \
    if (source / '.runtime-state/skill_history/login/approved/netcore-login/approval.json').is_file() else {}
record = {
    'tree_sha256': digest,
    'files': len(paths),
    'login': {'bundle_digest': login['bundle_digest'], 'approved': login['approved'] is True,
              'skill_md_sha256': login['content_sha256'], 'approval_digest': approval.get('digest')},
    'channels': {
        'sms': pointer('.runtime-state/skill_history/sms/generic/active.json'),
        'rcs': pointer('.runtime-state/rcs/strategies/generic/active.json'),
        'whatsapp': pointer('.runtime-state/whatsapp/strategies/generic/active.json'),
    },
    'knowledge_overlay_sha256': pointer('.runtime-state/knowledge/active.json')['sha256'],
    'fixtures': {name: sha256(source / rel) for name, rel in (
        ('whatsapp-page1.json', 'modules/whatsapp/page1.json'),
        ('rcs-payload.json', 'modules/rcs/payload.json'),
        ('sms-payload.json', 'modules/sms/payload.json'))},
}
out.write_text(json.dumps(record, indent=2) + '\n', encoding='utf-8')
print(json.dumps(record, indent=2))
