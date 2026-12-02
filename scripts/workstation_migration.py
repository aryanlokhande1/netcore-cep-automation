"""Verify or restore a reviewed Netcore workstation checkpoint ZIP."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import zipfile


MANIFEST = "migration-manifest.json"


def sha256(stream):
    return hashlib.file_digest(stream, "sha256").hexdigest()


def git(*args, **kwargs):
    return subprocess.run(["git", *args], check=True, capture_output=True, **kwargs).stdout


def checkpoint_paths(root, archive, manifest):
    if manifest.get("schema_version") != 1:
        raise ValueError("Unsupported migration manifest")
    git("merge-base", "--is-ancestor", manifest["source_commit"], "HEAD")
    records = manifest["files"]
    names = [row["path"] for row in records]
    if (len(names) != manifest["file_count"] or len(set(map(str.casefold, names))) != len(names)
            or archive.namelist().count(MANIFEST) != 1
            or sorted(archive.namelist()) != sorted([MANIFEST, *names])
            or sum(row["bytes"] for row in records) != manifest["total_bytes"]):
        raise ValueError("Archive entries and manifest totals disagree")
    for name in names:
        relative = PurePosixPath(name)
        if (relative.is_absolute() or relative.as_posix() != name or ".." in relative.parts
                or any(part.endswith((".", " ")) for part in relative.parts)
                or "\\" in name or ":" in name or not (root / name).resolve().is_relative_to(root)):
            raise ValueError(f"Invalid migration path: {name}")
    paths = ("\0".join(names) + "\0").encode("utf-8")
    ignored = git("check-ignore", "-z", "--stdin", input=paths).decode("utf-8").split("\0")
    if set(ignored) - {""} != set(names):
        raise ValueError("Every migration path must be ignored by the checkout")
    return records


def verify_stream(stream, row):
    if sha256(stream) != row["sha256"]:
        raise ValueError(f"SHA-256 mismatch: {row['path']}")


def verify_archive(archive, records):
    for row in records:
        name = row["path"]
        if archive.getinfo(name).file_size != row["bytes"]:
            raise ValueError(f"Size mismatch: {name}")
        with archive.open(name) as stream:
            verify_stream(stream, row)


def verify_tree(root, records, *, allow_missing=False):
    for row in records:
        path = root / row["path"]
        if allow_missing and not path.exists():
            continue
        if path.stat().st_size != row["bytes"]:
            raise ValueError(f"Size mismatch: {row['path']}")
        with path.open("rb") as stream:
            verify_stream(stream, row)


def restore(root, archive, records):
    verify_tree(root, records, allow_missing=True)
    for row in records:
        name = row["path"]
        path = root / name
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(name) as source, path.open("xb") as destination:
            shutil.copyfileobj(source, destination)
    verify_tree(root, records)


def repack(root, destination, archive, records):
    if destination.resolve().is_relative_to(root):
        raise ValueError("Store the private archive outside the repository")
    verify_tree(root, records)
    with zipfile.ZipFile(destination, "x", compression=zipfile.ZIP_DEFLATED) as export:
        export.writestr(MANIFEST, archive.read(MANIFEST))
        for row in records:
            export.write(root / row["path"], row["path"])
    with zipfile.ZipFile(destination) as export:
        verify_archive(export, records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    operations = parser.add_mutually_exclusive_group()
    operations.add_argument("--restore", action="store_true")
    operations.add_argument("--check-tree", action="store_true")
    operations.add_argument("--repack-to", type=Path)
    args = parser.parse_args()
    root = Path.cwd().resolve()
    if root != Path(__file__).resolve().parents[1]:
        parser.error("Run from the repository root")
    with zipfile.ZipFile(args.archive) as archive:
        manifest = json.loads(archive.read(MANIFEST))
        records = checkpoint_paths(root, archive, manifest)
        verify_archive(archive, records)
        if args.restore:
            restore(root, archive, records)
        if args.check_tree:
            verify_tree(root, records)
        if args.repack_to:
            repack(root, args.repack_to, archive, records)
    print(f"Verified {len(records)} files and {manifest['total_bytes']:,} bytes "
          f"for source {manifest['source_commit']}")


if __name__ == "__main__":
    main()
