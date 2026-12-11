"""Copy the agent's private runtime state into the service volumes, byte for byte.

Run inside the container with the source agent checkout mounted read-only at /source and no
network (see docs/PRIVATE_PROVISIONING.md):
    netcore-provision-state --expect-tree <digest from tools/record_source_state.py>

Refuses to overwrite a different existing file and refuses symlinks. Never deletes anything.
"""
import argparse
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from private_state import select, sha256, tree  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument('--source', default='/source')
parser.add_argument('--dest', default='/opt/netcore/agent')
parser.add_argument('--expect-tree', required=True, help='tree digest recorded on the host from the source')
args = parser.parse_args()
source, dest = Path(args.source), Path(args.dest)

paths = select(source)
src_files, src_digest = tree(source, paths)
if src_digest != args.expect_tree:
    sys.exit(f'source tree digest {src_digest} != expected {args.expect_tree}; source changed since it was recorded')

copied = identical = 0
for rel in paths:
    target = dest / rel
    if target.is_symlink():
        sys.exit(f'refusing symlink at destination: {rel}')
    if target.exists():
        if sha256(target) != src_files[rel]:
            sys.exit(f'destination differs and will not be overwritten: {rel}')
        identical += 1
        continue
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source / rel, target)
    os.chmod(target, 0o640)
    copied += 1

dest_files, dest_digest = tree(dest, paths)
if dest_digest != src_digest:
    bad = [rel for rel in paths if dest_files[rel] != src_files[rel]]
    sys.exit(f'destination mismatch after copy: {bad[:10]}')
print(json.dumps({'files': len(paths), 'copied': copied, 'already_identical': identical,
                  'tree_sha256': dest_digest}, indent=2))
