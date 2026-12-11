"""Download the segment CSV from S3 into a private temporary directory.

Credentials come from the standard AWS provider chain (the EC2 instance role through IMDSv2); none
are read from the settings file. The object is read once, pinned to the ETag seen by HeadObject,
written with mode 0600 inside a mode 0700 directory, and deleted when the context exits.
"""
from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from segment.csv_check import MAX_BYTES

DEFAULT_SETTINGS = Path("/opt/netcore/script/.env")   # -> /run/secrets/script_env
CHUNK = 64 * 1024


class S3InputError(RuntimeError):
    """Retrieval failed; the message names the cause, never file content or credentials."""


class SettingsError(ValueError):
    pass


@dataclass(frozen=True)
class S3Location:
    bucket: str
    key: str

    def __str__(self) -> str:
        return f"s3://{self.bucket}/{self.key}"


@dataclass(frozen=True)
class Downloaded:
    path: Path
    location: S3Location
    size: int
    etag: str
    version_id: str | None
    sha256: str


def parse_s3_uri(uri: str) -> S3Location:
    uri = (uri or "").strip()
    if not uri.startswith("s3://"):
        raise SettingsError("NETCORE_SEGMENT_S3_URI must start with s3://")
    bucket, _, key = uri[5:].partition("/")
    if not bucket or not key or key.endswith("/"):
        raise SettingsError("NETCORE_SEGMENT_S3_URI must name a bucket and an object key")
    if any(ch.isspace() for ch in bucket) or any(ord(ch) < 32 for ch in key):
        raise SettingsError("NETCORE_SEGMENT_S3_URI contains whitespace or control characters")
    return S3Location(bucket, key)


def load_settings(path: Path = DEFAULT_SETTINGS, require_uri: bool = True) -> dict:
    """AWS_DEFAULT_REGION and NETCORE_SEGMENT_S3_URI from the settings file (no other keys).
    require_uri=False: the payload names the object, so the setting may be empty."""
    from dotenv import dotenv_values

    if not path.is_file():
        raise SettingsError(f"settings file not found: {path} (mount it with compose.runtime.yaml)")
    wanted = ("AWS_DEFAULT_REGION", "NETCORE_SEGMENT_S3_URI")
    lines = [line for line in path.read_text(encoding="utf-8-sig").splitlines(keepends=True)
             if line.split("=", 1)[0].strip().removeprefix("export ").strip() in wanted]
    values = dotenv_values(stream=io.StringIO("".join(lines)), interpolate=False)
    region = (values.get("AWS_DEFAULT_REGION") or "").strip()
    if not region:
        raise SettingsError("AWS_DEFAULT_REGION is not set in the settings file")
    uri = (values.get("NETCORE_SEGMENT_S3_URI") or "").strip()
    if require_uri and not uri:
        raise SettingsError("NETCORE_SEGMENT_S3_URI is not set in the settings file")
    return {"region": region, "uri": uri}


def make_client(region: str):
    import boto3
    from botocore.config import Config

    config = Config(region_name=region, retries={"mode": "standard", "max_attempts": 3},
                    connect_timeout=10, read_timeout=30)
    return boto3.session.Session(region_name=region).client("s3", config=config)


def _explain(exc: Exception) -> str:
    from botocore.exceptions import (ClientError, EndpointConnectionError, NoCredentialsError,
                                     ConnectTimeoutError, ReadTimeoutError)
    if isinstance(exc, NoCredentialsError):
        return ("no AWS credentials: the instance role was not reachable (from a container this "
                "usually means the IMDSv2 hop limit is 1)")
    if isinstance(exc, ClientError):
        error = exc.response.get("Error", {})
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        code = error.get("Code") or status
        hints = {"403": "access denied (s3:GetObject, or kms:Decrypt for SSE-KMS; a missing object also "
                        "returns 403 without s3:ListBucket)",
                 "AccessDenied": "access denied (s3:GetObject, or kms:Decrypt for SSE-KMS)",
                 "404": "the object does not exist", "NoSuchKey": "the object does not exist",
                 "NoSuchBucket": "the bucket does not exist",
                 "412": "the object changed during download", "PreconditionFailed": "the object changed during download"}
        return f"S3 error {code} (HTTP {status}): {hints.get(str(code), 'see the code')}"
    if isinstance(exc, (EndpointConnectionError, ConnectTimeoutError, ReadTimeoutError)):
        return f"cannot reach S3 ({type(exc).__name__})"
    return f"{type(exc).__name__}"


def upload_file_name(key: str) -> str:
    """The local file name used for the browser upload: the object's own base name when it is a
    plain .csv name (Netcore may show it in its upload history), otherwise segment.csv."""
    name = key.rsplit("/", 1)[-1]
    return name if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}\.csv", name, re.IGNORECASE) else "segment.csv"


@contextmanager
def downloaded(location: S3Location, client, max_bytes: int = MAX_BYTES, parent: str | None = None):
    from botocore.exceptions import BotoCoreError, ClientError

    directory = Path(tempfile.mkdtemp(prefix="netcore-segment-", dir=parent))   # mode 0700
    try:
        path = directory / upload_file_name(location.key)
        try:
            head = client.head_object(Bucket=location.bucket, Key=location.key)
            size = int(head["ContentLength"])
            if size > max_bytes:
                raise S3InputError(f"the object is {size} bytes; the limit is {max_bytes}")
            if size == 0:
                raise S3InputError("the object is empty")
            obj = client.get_object(Bucket=location.bucket, Key=location.key, IfMatch=head["ETag"])
            digest = hashlib.sha256()
            written = 0
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as out:
                body = obj["Body"]
                try:
                    while chunk := body.read(CHUNK):
                        written += len(chunk)
                        if written > max_bytes:
                            raise S3InputError(f"the object is larger than {max_bytes} bytes")
                        digest.update(chunk)
                        out.write(chunk)
                finally:
                    body.close()
        except (ClientError, BotoCoreError) as exc:
            raise S3InputError(_explain(exc)) from None
        if written != size:
            raise S3InputError(f"incomplete download: {written} of {size} bytes")
        yield Downloaded(path, location, size, head["ETag"].strip('"'), head.get("VersionId"), digest.hexdigest())
    finally:
        shutil.rmtree(directory, ignore_errors=True)
