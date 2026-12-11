import os
import re
from dataclasses import dataclass
from pathlib import Path

MODES = ("validate", "live")
# All an engine process gets from the service's environment. Its Netcore settings come from its .env secret.
ENGINE_VARIABLES = ("PATH", "HOME", "LANG", "TZ", "PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE",
                    "PLAYWRIGHT_BROWSERS_PATH", "NETCORE_VIEWER", "NETCORE_DISPLAY_DIR",
                    "NETCORE_MAX_BROWSER_ATTEMPTS", "NETCORE_MAX_CREDENTIAL_SUBMISSIONS")


@dataclass(frozen=True)
class Config:
    data_dir: Path
    mode: str                   # validate: check payloads, never open a browser; live: run against Netcore
    engine_python: str
    script_dir: Path
    segment_dir: Path
    display_command: tuple      # what gives a headed browser its display
    timeout: float              # seconds one run may take
    grace: float                # seconds an interrupted engine gets to record its result
    engine_env: dict
    s3_prefixes: tuple          # allowed s3_uri prefixes; empty (validate mode only): any
    max_queued: int

    @property
    def database(self) -> Path:
        return self.data_dir / "jobs.sqlite3"

    @classmethod
    def from_env(cls) -> "Config":
        env = os.environ
        mode = env.get("NETCORE_EXECUTION") or "validate"
        if mode not in MODES:
            raise SystemExit('netcore-service: NETCORE_EXECUTION must be "validate" or "live"')
        prefixes = tuple(p.strip() for p in (env.get("NETCORE_SEGMENT_S3_PREFIXES") or "").split(",") if p.strip())
        # A prefix without the slash after the bucket would also allow buckets whose name starts the same.
        if mode == "live" and not (prefixes and all(re.match(r"s3://[^/\s]+/", p) for p in prefixes)):
            raise SystemExit("netcore-service: live mode needs NETCORE_SEGMENT_S3_PREFIXES, as s3://bucket/... prefixes")
        return cls(
            data_dir=Path(env.get("NETCORE_SERVICE_DATA", "/var/lib/netcore-service")), mode=mode,
            engine_python="/opt/venv/script/bin/python", script_dir=Path("/opt/netcore/script"),
            segment_dir=Path("/opt/netcore/segment"), display_command=("netcore-xvfb",),
            timeout=float(env.get("NETCORE_JOB_TIMEOUT") or 1800), grace=45.0,
            engine_env={k: env[k] for k in ENGINE_VARIABLES if k in env},
            s3_prefixes=prefixes,
            max_queued=50)
