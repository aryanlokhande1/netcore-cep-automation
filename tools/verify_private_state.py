"""Verify the provisioned private state and fixtures with the agent's own loaders (read-only).

Run inside the container from /opt/netcore/agent, with the private fixtures and the host-recorded
expected-state.json mounted (compose.private.yaml):
    netcore-verify-state
Fails on any difference. Adapted from the 4 December migration verifier; the evidence links
(sealed attempt evidence under outputs/) are counted, not required, because outputs/ is not
provisioned.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, '/opt/netcore/tools')
sys.path.insert(0, str(Path.cwd()))
from private_state import sha256, tree  # noqa: E402

expected = json.loads(Path(sys.argv[1] if len(sys.argv) > 1 else
                           '/run/netcore-private/expected-state.json').read_bytes())
_, before = tree('.')
failures = []


def check(name, actual, wanted):
    if actual != wanted:
        failures.append(f'{name}: {actual!r} != {wanted!r}')


check('state tree before', before, expected['tree_sha256'])

# Fixtures: mounted read-only, byte-identical to the source and accepted by the pinned contracts.
fixtures = {'whatsapp-page1.json': 'modules/whatsapp/page1.json', 'rcs-payload.json': 'modules/rcs/payload.json',
            'sms-payload.json': 'modules/sms/payload.json'}
fixture_result = {}
for name, rel in fixtures.items():
    fixture_result[name] = sha256(rel)
    check(f'fixture {name}', fixture_result[name], expected['fixtures'][name])
from modules.rcs import contract as rcs_contract  # noqa: E402
from modules.sms import eligibility as sms_eligibility  # noqa: E402
from modules.whatsapp import contract as whatsapp_contract  # noqa: E402,F401  (validates page1.json on import)
check('rcs payload vs contract.APPROVED_DIGEST', fixture_result['rcs-payload.json'], rcs_contract.APPROVED_DIGEST)
check('sms payload vs eligibility.APPROVED_DIGEST', fixture_result['sms-payload.json'], sms_eligibility.APPROVED_DIGEST)

from learning import knowledge  # noqa: E402
from learning.skill_storage.registry import SkillStore, module_baseline  # noqa: E402
from modules.rcs import learning as rcs  # noqa: E402
from modules.rcs.skill import load as load_rcs  # noqa: E402
from modules.sms import learning as sms  # noqa: E402
from modules.whatsapp import campaign_learning as whatsapp  # noqa: E402

login = SkillStore().snapshot()
if login is None or not login.approved:
    failures.append('Login: no approved bundle')
else:
    check('Login bundle digest', login.digest, expected['login']['bundle_digest'])
result = {'fixtures': fixture_result,
          'login': None if login is None else {'sha256': login.digest, 'approved': login.approved},
          'whatsapp_baseline': module_baseline('whatsapp').digest, 'channels': {}}

for name, mod in (('sms', sms), ('rcs', rcs), ('whatsapp', whatsapp)):
    current = mod.load_generic_strategy()
    if current.metadata.get('skipped_versions'):
        failures.append(f'{name}: loader skipped versions {current.metadata["skipped_versions"]}')
    base = mod.generic_root()
    active = json.loads((base / 'active.json').read_bytes())
    check(f'{name} active version', current.metadata['version'], expected['channels'][name]['version'])
    check(f'{name} active sha256', current.digest, expected['channels'][name]['sha256'])
    check(f'{name} pointer', (active['version'], active['sha256']), (current.metadata['version'], current.digest))
    seed = mod.load_seed()
    versions, count, linked, unlinked = base / 'versions', 0, 0, 0
    for folder in sorted(p for p in versions.iterdir() if p.is_dir()):
        meta = json.loads((folder / 'provenance.json').read_bytes())
        check(f'{name} {folder.name[:12]} name', meta['version'], folder.name)
        check(f'{name} {folder.name[:12]} content', sha256(folder / 'strategy.md'), meta['content_sha256'])
        parent = meta['parent_version']
        check(f'{name} {folder.name[:12]} parent', meta['parent_sha256'],
              seed.digest if parent == seed.metadata['version'] else sha256(versions / parent / 'strategy.md'))
        if not (folder / 'journal.jsonl').is_file():
            failures.append(f'{name} {folder.name[:12]}: journal missing')
        if meta.get('source_run'):
            sealed = Path('outputs/human-assisted') / ('login-whatsapp-' + meta['source_run']) / mod.CHANNEL.sealed_evidence
            linked, unlinked = (linked + 1, unlinked) if sealed.is_file() else (linked, unlinked + 1)
        count += 1
    result['channels'][name] = {'version': current.metadata['version'], 'sha256': current.digest,
                                'retained_versions': count, 'evidence_links_present': linked,
                                'evidence_links_not_provisioned': unlinked}

stable, approach = load_rcs()
result['rcs_stable'], result['rcs_approach'] = stable.digest, approach.digest
for path in Path('.runtime-state/knowledge/versions').glob('*.json'):
    check(f'knowledge version {path.stem[:12]}', sha256(path), path.stem)
result['knowledge'] = knowledge.load_store().provenance()
check('knowledge overlay', result['knowledge']['overlay_sha256'], expected['knowledge_overlay_sha256'])

files, after = tree('.')
check('state tree after (loaders must not write)', after, before)
result['state'] = {'files': len(files), 'tree_sha256': after}
print(json.dumps(result, indent=2))
if failures:
    print('VERIFY FAILED:\n  ' + '\n  '.join(failures))
    sys.exit(1)
print('VERIFY PASSED')
