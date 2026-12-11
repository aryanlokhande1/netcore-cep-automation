"""From a request body to a stored job: idempotency, validation by the engine itself, duplicate names."""
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path

from service.config import Config
from service.contracts import OPERATIONS
from service.results import clean
from service.script_adapter import engine_command
from service.store import NameTaken, Store

KEY = re.compile(r"[A-Za-z0-9._:-]{8,128}")
MAX_BODY = 64 * 1024                            # the engine's own payload limit


class Rejected(Exception):
    def __init__(self, status: int, code: str, message: str, details: list | None = None,
                 job_id: str | None = None) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.details, self.job_id = status, code, message, details, job_id


def _unique(pairs: list) -> dict:
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate field")
    return dict(pairs)


def _refuse_constant(_):
    raise ValueError("not a JSON number")


def parse(body: bytes) -> dict:
    try:
        payload = json.loads(body.decode("utf-8-sig"), object_pairs_hook=_unique, parse_constant=_refuse_constant)
    except (ValueError, RecursionError):
        payload = None
    if not isinstance(payload, dict):
        raise Rejected(400, "invalid_json", "the body must be one UTF-8 JSON object without duplicate fields")
    return payload


class Submitter:
    def __init__(self, config: Config, store: Store) -> None:
        self.config, self.store = config, store

    def submit(self, operation: str, body: bytes, key: str | None) -> tuple[dict, bool]:
        """(job, replayed). Raises Rejected."""
        spec, mode = OPERATIONS[operation], self.config.mode
        if not key or not KEY.fullmatch(key):
            raise Rejected(400, "invalid_idempotency_key",
                           "send an Idempotency-Key header of 8 to 128 letters, digits or . _ : -")
        payload = parse(body)
        digest = hashlib.sha256(json.dumps([operation, payload], sort_keys=True).encode()).hexdigest()
        # Before validation: a repeat of an accepted request must work even after its send time has passed.
        if job := self.store.by_key(mode, key):
            return self._replay(job, digest)
        if payload.get(spec.selector) != spec.value:
            raise Rejected(422, "invalid_payload", "the payload is not valid",
                           [f'{spec.selector}: must be "{spec.value}" for this endpoint'])
        uri = payload.get("s3_uri")
        if self.config.s3_prefixes and isinstance(uri, str) and not uri.startswith(self.config.s3_prefixes):
            raise Rejected(422, "invalid_payload", "the payload is not valid", ["s3_uri: this location is not allowed"])
        if self.store.count("queued") >= self.config.max_queued:
            raise Rejected(503, "queue_full", "too many jobs are waiting; try again later")
        self._validate(operation, body)
        target = " ".join(payload[spec.name_field].casefold().split())
        try:
            job, created = self.store.add(operation=operation, mode=mode, key=key, request_sha256=digest, payload=body,
                                          payload_sha256=hashlib.sha256(body).hexdigest(), target=target)
        except NameTaken as exc:
            raise Rejected(409, "name_already_submitted", f"another job already uses this {spec.name_field}",
                           job_id=exc.job_id) from None
        return (job, False) if created else self._replay(job, digest)

    @staticmethod
    def _replay(job: dict, digest: str) -> tuple[dict, bool]:
        if job["request_sha256"] != digest:
            raise Rejected(409, "idempotency_key_reused", "this Idempotency-Key was used for a different request",
                           job_id=job["id"])
        return job, True

    def _validate(self, operation: str, body: bytes) -> None:
        """The engine's own payload check, so the API can never accept what the engine would refuse."""
        command, folder = engine_command(self.config, operation)
        with tempfile.TemporaryDirectory(prefix="netcore-validate-") as temporary:
            path = Path(temporary) / "payload.json"
            path.write_bytes(body)
            try:
                done = subprocess.run([*command, "--payload", str(path), "--validate-only"], cwd=folder, timeout=30,
                                      env=self.config.engine_env, stdin=subprocess.DEVNULL, capture_output=True,
                                      text=True, errors="replace")
            except (OSError, subprocess.TimeoutExpired):
                done = None
        if done and done.returncode == 0:
            return
        first, _, rest = (done.stderr if done else "").partition("\n")
        if done and done.returncode == 2 and first.startswith("Failed step: validate inputs"):
            separator = "; " if operation == "segment" else "\n"
            raise Rejected(422, "invalid_payload", "the payload is not valid",
                           [clean(m) for m in rest.strip().split(separator) if m.strip()])
        raise Rejected(503, "validator_unavailable", "the payload could not be checked; try again later")
