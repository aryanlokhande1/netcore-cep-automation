"""Segment payload: one list created and filled by a CSV bulk upload.

    {
      "operation": "create_list_bulk_upload",
      "list_name": "Attributics test 2026-12-09",
      "list_description": "optional",
      "s3_uri": "optional; defaults to NETCORE_SEGMENT_S3_URI (later: the API request)",
      "audience_type": "identified",
      "upload_method": "bulk_upload",
      "fix_typos": true,
      "columns": ["CUSTID", "EMAIL", "MOBILE", "FIRSTNAME"],
      "attribute_mapping": {"CUSTID": "<attribute>", "EMAIL": "<attribute>", "MOBILE": "<attribute>",
                            "FIRSTNAME": "<attribute>"},
      "default_values": {"<column>": "<expected default value>"}
    }

attribute_mapping and default_values are what the upload screen must show; the run verifies them and
never changes them. Columns without a default_values entry must show no default value.
Standard library only.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from segment.csv_check import COLUMNS

OPERATION = "create_list_bulk_upload"
REQUIRED = {"operation", "list_name", "audience_type", "upload_method", "fix_typos", "columns",
            "attribute_mapping"}
OPTIONAL = {"list_description", "s3_uri", "default_values"}
# Netcore's own rule, shown on the create form: alphanumeric, space, _, - and &; at most 100 characters.
LIST_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _&\-]{0,99}$")
ATTRIBUTE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_ .\-]{0,99}$")
MAX_PAYLOAD_BYTES = 64 * 1024


class PayloadError(ValueError):
    """The payload is invalid; messages name fields, never values."""


def _unique(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise PayloadError(f"duplicate field: {key}")
        data[key] = value
    return data


def _text(errors: list, name: str, value, pattern=None, limit: int = 100, required: bool = True) -> None:
    if not isinstance(value, str):
        errors.append(f"{name}: must be a string")
    elif value != value.strip() or "  " in value:
        errors.append(f"{name}: no leading, trailing or repeated spaces")
    elif required and not value:
        errors.append(f"{name}: must not be empty")
    elif len(value) > limit or any(ord(ch) < 32 for ch in value):
        errors.append(f"{name}: at most {limit} printable characters")
    elif re.fullmatch(r"<[^<>]+>", value):
        errors.append(f"{name}: replace the placeholder")
    elif pattern and value and not pattern.fullmatch(value):
        errors.append(f"{name}: contains characters that are not allowed")


def validate(payload) -> dict:
    errors: list[str] = []
    if not isinstance(payload, dict):
        raise PayloadError("payload: must be a JSON object")
    unknown = set(payload) - REQUIRED - OPTIONAL
    missing = REQUIRED - set(payload)
    errors += [f"{key}: unknown field" for key in sorted(unknown)]
    errors += [f"{key}: required" for key in sorted(missing)]
    if errors:
        raise PayloadError("; ".join(errors))
    if payload["operation"] != OPERATION:
        errors.append(f'operation: must be "{OPERATION}"')
    _text(errors, "list_name", payload["list_name"], LIST_NAME)
    if "list_description" in payload:
        _text(errors, "list_description", payload["list_description"], limit=500, required=False)
    if "s3_uri" in payload:
        from segment.s3_input import SettingsError, parse_s3_uri
        try:
            parse_s3_uri(payload["s3_uri"])
        except SettingsError:
            errors.append("s3_uri: must be s3://<bucket>/<key>")
    if payload["audience_type"] != "identified":
        errors.append('audience_type: must be "identified"')
    if payload["upload_method"] != "bulk_upload":
        errors.append('upload_method: must be "bulk_upload"')
    if not isinstance(payload["fix_typos"], bool):
        errors.append("fix_typos: must be true or false")
    if payload["columns"] != list(COLUMNS):
        errors.append("columns: must be exactly " + ", ".join(COLUMNS) + " in this order")
    mapping = payload["attribute_mapping"]
    if not isinstance(mapping, dict) or set(mapping) != set(COLUMNS):
        errors.append("attribute_mapping: must map each of " + ", ".join(COLUMNS))
    else:
        for column in COLUMNS:
            _text(errors, f"attribute_mapping.{column}", mapping[column], ATTRIBUTE)
    defaults = payload.get("default_values", {})
    if not isinstance(defaults, dict) or not set(defaults) <= set(COLUMNS):
        errors.append("default_values: keys must be among " + ", ".join(COLUMNS))
    else:
        for column, value in defaults.items():
            _text(errors, f"default_values.{column}", value, required=False)
    if errors:
        raise PayloadError("; ".join(errors))
    return {**payload, "default_values": dict(defaults)}


def load(path: Path) -> tuple[dict, str]:
    """(validated payload, SHA-256 of the exact file bytes)."""
    try:
        data = path.read_bytes()
    except OSError:
        raise PayloadError("payload: file cannot be read") from None
    if len(data) > MAX_PAYLOAD_BYTES:
        raise PayloadError("payload: file is too large")
    try:
        payload = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique)
    except (UnicodeDecodeError, ValueError) as exc:
        if isinstance(exc, PayloadError):
            raise
        raise PayloadError("payload: not valid UTF-8 JSON") from None
    return validate(payload), hashlib.sha256(data).hexdigest()
