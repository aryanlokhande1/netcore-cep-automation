"""Fetch the segment CSV from S3 and validate it; nothing is created in Netcore.

    netcore-segment-check [--settings PATH] [--s3-uri URI] [--region REGION]

Prints one JSON summary without cell values. Exit codes: 0 valid, 1 retrieval failed,
2 invalid settings or invalid CSV. The temporary copy is deleted before the summary is printed.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # run with python -I

from segment.csv_check import CsvInputError, check_file  # noqa: E402
from segment.s3_input import (DEFAULT_SETTINGS, S3InputError, SettingsError, downloaded,  # noqa: E402
                              load_settings, make_client, parse_s3_uri)


def run(argv=None, client=None) -> tuple[int, dict]:
    parser = argparse.ArgumentParser(prog="netcore-segment-check", description=__doc__.splitlines()[0])
    parser.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS)
    parser.add_argument("--s3-uri", help="overrides NETCORE_SEGMENT_S3_URI (the future API payload value)")
    parser.add_argument("--region", help="overrides AWS_DEFAULT_REGION")
    args = parser.parse_args(argv)
    result: dict = {"status": "invalid_settings"}
    try:
        if args.s3_uri and args.region:
            settings = {"uri": args.s3_uri, "region": args.region}
        else:
            settings = load_settings(args.settings)
            settings.update({k: v for k, v in (("uri", args.s3_uri), ("region", args.region)) if v})
        location = parse_s3_uri(settings["uri"])
    except SettingsError as exc:
        return 2, {**result, "error": str(exc)}
    result = {"source": {"bucket": location.bucket, "key": location.key, "region": settings["region"]}}
    temp_dir = None
    try:
        with downloaded(location, client or make_client(settings["region"])) as obj:
            temp_dir = obj.path.parent
            result["source"].update(size_bytes=obj.size, etag=obj.etag, version_id=obj.version_id,
                                    sha256=obj.sha256)
            try:
                report = check_file(obj.path)
                result["csv"] = report.as_dict()
                result["status"] = "valid" if report.valid else "invalid_csv"
            except CsvInputError as exc:
                result.update(status="invalid_csv", error=str(exc))
    except S3InputError as exc:
        result.update(status="retrieval_failed", error=str(exc))
    if temp_dir is not None:
        result["temporary_copy_deleted"] = not temp_dir.exists()
    code = {"valid": 0, "retrieval_failed": 1}.get(result["status"], 2)
    return code, result


def main(argv=None) -> int:
    code, result = run(argv)
    print(json.dumps(result, indent=1))
    return code


if __name__ == "__main__":
    sys.exit(main())
