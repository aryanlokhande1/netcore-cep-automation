"""Which files changed the agent's verified private state, and whether they are known test leftovers.

Runs in the container, on standard input, from /opt/netcore/agent (docs/PRIVATE_PROVISIONING.md):
    ... run --rm -T -w /opt/netcore/agent offline /opt/venv/agent/bin/python -B - < tools/state_drift.py
It changes nothing. With NETCORE_REMOVE_TEST_FILES=<digest it printed>, it deletes exactly the listed files, and only if
 - the state without them is byte for byte the expected one (so nothing else was changed, added or removed), and
 - every one is a Login Teacher note holding the fixed text of an offline test.
"""
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, '/opt/netcore/tools')
from private_state import tree  # noqa: E402

NOTE = re.compile(r'learning/pass1_candidates/[0-9a-f]{32}\.md')
TEST_FINDINGS = {     # tests/test_final_readiness.py and deep_agents/offline.py
    'Synthetic verification passed.', 'Submission completed; independent evidence is unresolved.',
    'Verified dashboard access.', 'Execution stopped without verified access.',
    'Submission completed; independent destination evidence is unresolved.'}


def test_note(path):
    text = Path(path).read_text(encoding='utf-8', errors='replace')
    found = re.search(r'^Finding: (.*)$', text, re.M)
    return bool(NOTE.fullmatch(path) and text.startswith('# Pass 1 candidate analysis\n') and found
                and found.group(1) in TEST_FINDINGS)


def digest(files):
    return hashlib.sha256(''.join(f'{value}  {name}\n' for name, value in sorted(files.items())).encode()).hexdigest()


files, now = tree('.')
wanted = json.loads(Path('/run/netcore-private/expected-state.json').read_bytes())['tree_sha256']
newest = sorted(files, key=lambda name: os.stat(name).st_ctime_ns, reverse=True)
rest, extra = dict(files), []
for name in [None, *newest[:200]]:
    if name is not None:
        extra.append(name)
        del rest[name]
    if digest(rest) == wanted:
        break
else:
    print('NOT EXPLAINED BY ADDED FILES: something existing was changed or removed. The 40 newest files:')
    for name in newest[:40]:
        print(' ', datetime.fromtimestamp(os.stat(name).st_ctime, timezone.utc).isoformat()[:19], name)
    sys.exit(1)
print(f'{len(files)} files; without the {len(extra)} below, the state is exactly the expected one.')
notes = {name: test_note(name) for name in extra}
for name in sorted(extra, key=lambda name: os.stat(name).st_ctime_ns):
    print(' ', datetime.fromtimestamp(os.stat(name).st_ctime, timezone.utc).isoformat()[:19], name,
          'TEST FILE' if notes[name] else 'UNKNOWN')
approval = digest({name: files[name] for name in extra})
if not extra or not all(notes.values()):
    print('Nothing to remove.' if not extra else 'NOT REMOVABLE: unknown files are present.')
    sys.exit(0 if not extra else 1)
asked = os.environ.get('NETCORE_REMOVE_TEST_FILES')
if not asked:
    print('All are test files. Removal digest:', approval)
elif asked != approval:
    sys.exit('REFUSED: these are not the files that were approved.')
else:
    for name in extra:
        os.unlink(name)
    print(f'Removed {len(extra)} test files.')
