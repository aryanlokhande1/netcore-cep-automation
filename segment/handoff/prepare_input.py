"""Prepare the segment CSV for the agent: download it from S3, check it, hold it while the agent runs.

    /opt/venv/script/bin/python -I /opt/netcore/segment/handoff/prepare_input.py [--s3-uri URI] [--name FILE.csv]
        [--allow-blank-sha256 SHA256]

Prints one JSON line (path, size, checksum, row count; never cell values), then waits until its
standard input closes and deletes the file. It runs in the script engine's environment because that is where
Boto3 is, and reuses the verified script's own download and CSV checks unchanged.

Two checks are stricter than the script's, because Netcore documents the effect on existing contacts:
a blank cell overwrites the stored value, so it is refused unless that exact file was approved; and a
mobile number with a leading "+" is rejected by Netcore, so it is refused.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # run with python -I

from segment import s3_input  # noqa: E402
from segment.csv_check import COLUMNS, CsvInputError, check_file  # noqa: E402

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,59}\.csv")


class Refused(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def cell_findings(data: bytes) -> dict:
    """{"blank": {column: count}, "plus_mobile": count}. Counts only."""
    blank = dict.fromkeys(COLUMNS, 0)
    plus = 0
    rows = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    next(rows, None)
    for row in rows:
        if len(row) != len(COLUMNS):
            continue                             # check_file reports these
        for column, cell in zip(COLUMNS, row):
            if not cell.strip():
                blank[column] += 1
        plus += row[COLUMNS.index("MOBILE")].strip().startswith("+")
    return {"blank": {column: count for column, count in blank.items() if count}, "plus_mobile": plus}


def document(path: Path, sha256: str, source: dict, allow_blank: str | None) -> dict:
    report = check_file(path)
    if not report.valid:
        raise Refused("SEGMENT_CSV_INVALID", "; ".join(report.errors[:5]))
    if report.sha256 != sha256:
        raise Refused("SEGMENT_CSV_CHANGED", "the file changed after it was downloaded")
    found = cell_findings(path.read_bytes())
    if found["plus_mobile"]:
        raise Refused("SEGMENT_CSV_MOBILE_PLUS", f"{found['plus_mobile']} MOBILE value(s) start with '+'; Netcore rejects them")
    if found["blank"] and allow_blank != sha256:
        columns = ", ".join(f"{column} ({count})" for column, count in found["blank"].items())
        raise Refused("SEGMENT_CSV_BLANK_CELLS", "blank cells would erase stored contact values: " + columns)
    return {"ok": True, "path": str(path), "name": path.name, "size": report.size_bytes, "sha256": sha256,
            "rows": report.rows, "columns": list(COLUMNS), "blank_cells": found["blank"],
            "warnings": list(report.warnings), "source": source}


def main(argv=None, *, client=None, settings_path: Path = s3_input.DEFAULT_SETTINGS, stdin=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--s3-uri")
    parser.add_argument("--name", default="segment.csv", help="file name Netcore will show for this upload")
    parser.add_argument("--allow-blank-sha256")
    args = parser.parse_args(argv)
    os.umask(0o077)

    def reply(data: dict) -> None:
        print(json.dumps(data), flush=True)

    try:
        if not NAME.fullmatch(args.name):
            raise Refused("SEGMENT_UPLOAD_NAME_INVALID", "the upload file name is not a plain .csv name")
        settings = s3_input.load_settings(settings_path, require_uri=not args.s3_uri)
        location = s3_input.parse_s3_uri(args.s3_uri or settings["uri"])
        client = client or s3_input.make_client(settings["region"])
        with s3_input.downloaded(location, client) as got:
            # A unique name makes this one upload findable in Netcore's contact logs. The bytes are unchanged.
            path = got.path.with_name(args.name)
            if path != got.path:
                os.rename(got.path, path)
            reply(document(path, got.sha256, {"bucket": location.bucket, "key": location.key, "etag": got.etag,
                                              "version_id": got.version_id}, args.allow_blank_sha256))
            (stdin or sys.stdin.buffer).read()   # until the agent closes the pipe or ends
        return 0
    except Refused as exc:
        reply({"ok": False, "code": exc.code, "message": str(exc)})
    except s3_input.SettingsError as exc:
        reply({"ok": False, "code": "SEGMENT_S3_SETTINGS", "message": str(exc)})
    except s3_input.S3InputError as exc:
        reply({"ok": False, "code": "SEGMENT_S3_FAILED", "message": str(exc)})
    except CsvInputError as exc:
        reply({"ok": False, "code": "SEGMENT_CSV_INVALID", "message": str(exc)})
    except Exception as exc:                     # a raw message could hold file content
        reply({"ok": False, "code": "SEGMENT_INPUT_FAILED", "message": type(exc).__name__})
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
