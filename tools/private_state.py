"""Allowlist and tree digest of the agent's private runtime state (stdlib only).

Shared by the host-side source record, in-container provisioning and verification, so all three
select exactly the same files. Paths are relative to the agent root (Netcore_agent or
/opt/netcore/agent).
"""
import hashlib
import os
from pathlib import Path, PurePosixPath

# Private stores the agent reads at run time. Each maps onto a named volume in compose.yaml.
ROOTS = (
    '.runtime-state',                 # Login bundle history, strategy stores, knowledge, claims
    'learning/strategies',
    'learning/attempts',
    'learning/cycles',
    'learning/whatsapp_setup',
    'learning/pass1_candidates',
)
FILES = ('skills/rcs/strategy.md',)    # Git-ignored RCS working-strategy projection

# Not read by any agent code: Windows launch wrappers and their logs, Phase 1 migration records
# (including the retired Page 1 archive) and the old draft-launch container's reconciliation.
EXCLUDE_TOP = {'.runtime-state/docker-live', '.runtime-state/phase1-migration-manifest.json',
               '.runtime-state/phase1-output-retention.json', '.runtime-state/phase1-retired-page1.zip'}
EXCLUDE_SUFFIX = ('.ps1', '.log', '.pyc')


def excluded(rel):
    rel = PurePosixPath(rel)
    if '__pycache__' in rel.parts or rel.name.endswith(EXCLUDE_SUFFIX):
        return True
    return any(str(rel) == top or str(rel).startswith(top + '/') for top in EXCLUDE_TOP)


def select(root):
    """Sorted relative POSIX paths of every allowlisted file under root. Symlinks are refused."""
    root = Path(root)
    found = []
    for top in ROOTS:
        base = root / top
        if not base.exists():
            continue
        for directory, dirs, files in os.walk(base):
            for name in dirs + files:
                if (Path(directory) / name).is_symlink():
                    raise SystemExit(f'refusing symlink: {Path(directory, name).relative_to(root)}')
            for name in files:
                rel = Path(directory, name).relative_to(root).as_posix()
                if not excluded(rel):
                    found.append(rel)
    for rel in FILES:
        path = root / rel
        if path.is_symlink():
            raise SystemExit(f'refusing symlink: {rel}')
        if path.is_file():
            found.append(rel)
    return sorted(found)


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tree(root, paths=None):
    """{path: sha256} plus a digest over the sorted 'sha256  path' lines."""
    root = Path(root)
    files = {rel: sha256(root / rel) for rel in (paths if paths is not None else select(root))}
    lines = ''.join(f'{digest}  {rel}\n' for rel, digest in sorted(files.items()))
    return files, hashlib.sha256(lines.encode()).hexdigest()
