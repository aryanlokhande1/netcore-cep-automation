"""From a request body to a stored job: idempotency, validation by the engine itself, duplicate names.

A campaign endpoint also takes the combined request (service/combined.py): both generated payloads are checked by
the engines' own validators, and a reused segment against the registry, before the job exists."""
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path

from service import combined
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
        workflow = combined.WORKFLOWS.get(operation) if combined.is_combined(payload) else None
        digest = hashlib.sha256(json.dumps([workflow or operation, payload], sort_keys=True).encode()).hexdigest()
        # Before validation: a repeat of an accepted request must work even after its send time has passed.
        if job := self.store.by_key(mode, key):
            return self._replay(job, digest)
        if payload.get(spec.selector) != spec.value:
            raise Rejected(422, "invalid_payload", "the payload is not valid",
                           [f'{spec.selector}: must be "{spec.value}" for this endpoint'])
        if workflow:
            return self._submit_combined(operation, workflow, payload, body, key, digest)
        uri = payload.get("s3_uri")
        if self.config.s3_prefixes and isinstance(uri, str) and not uri.startswith(self.config.s3_prefixes):
            raise Rejected(422, "invalid_payload", "the payload is not valid", ["s3_uri: this location is not allowed"])
        if self.store.count("queued") >= self.config.max_queued:
            raise Rejected(503, "queue_full", "too many jobs are waiting; try again later")
        self._validate(operation, body)
        return self._add(operation, body, key, digest, combined.target(payload[spec.name_field]), spec.name_field)

    def _add(self, operation: str, body: bytes, key: str, digest: str, target: str, name_field: str,
             workflow: dict | None = None) -> tuple[dict, bool]:
        try:
            job, created = self.store.add(operation=operation, mode=self.config.mode, key=key, request_sha256=digest,
                                          payload=body, payload_sha256=hashlib.sha256(body).hexdigest(), target=target,
                                          workflow=workflow)
        except NameTaken as exc:
            raise Rejected(409, "name_already_submitted", f"another job already uses this {exc.field or name_field}",
                           job_id=exc.job_id) from None
        return (job, False) if created else self._replay(job, digest)

    def _submit_combined(self, operation: str, workflow: str, payload: dict, body: bytes, key: str,
                         digest: str) -> tuple[dict, bool]:
        """Everything is checked before the job exists: nothing of an invalid request reaches Netcore."""
        try:
            plan = combined.plan(OPERATIONS[operation].value, payload)
        except combined.Invalid as exc:
            raise Rejected(422, "invalid_payload", "the payload is not valid", exc.details) from None
        uri = (plan.segment or {}).get("s3_uri")
        if plan.segment and self.config.s3_prefixes and not uri.startswith(self.config.s3_prefixes):
            raise Rejected(422, "invalid_payload", "the payload is not valid",
                           ["segment.s3_uri: this location is not allowed"])
        if self.store.count("queued") >= self.config.max_queued:
            raise Rejected(503, "queue_full", "too many jobs are waiting; try again later")
        if plan.segment:
            self._validate("segment", plan.segment_bytes(), "segment.")
        else:
            found = self.store.segment(plan.reference["segment_id"])
            # A validate-mode service has made no segments: there a reference is checked only if it is known.
            if (found or self.config.mode == "live") and (
                    problem := combined.reference_problem(found, plan.reference, self.config.mode)):
                raise Rejected(422, "invalid_payload", "the payload is not valid", [problem])
        self._validate(operation, plan.campaign_bytes(), "campaign.")
        return self._add(workflow, body, key, digest, combined.target(plan.campaign["campaign_name"]), "campaign_name",
                         {"channel": plan.channel, "segment_mode": plan.segment_mode,
                          "list_target": combined.target(plan.list_name) if plan.segment else None,
                          "segment_id": (plan.reference or {}).get("segment_id")})

    @staticmethod
    def _replay(job: dict, digest: str) -> tuple[dict, bool]:
        if job["request_sha256"] != digest:
            raise Rejected(409, "idempotency_key_reused", "this Idempotency-Key was used for a different request",
                           job_id=job["id"])
        return job, True

    def _validate(self, operation: str, body: bytes, prefix: str = "") -> None:
        """The engine's own payload check, so the API can never accept what the engine would refuse. prefix names
        the part of a combined request that the messages are about."""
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
                           [prefix + clean(m) for m in rest.strip().split(separator) if m.strip()])
        raise Rejected(503, "validator_unavailable", "the payload could not be checked; try again later")
