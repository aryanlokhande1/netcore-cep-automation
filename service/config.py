import os
import re
from dataclasses import dataclass, field
from pathlib import Path

MODES = ("validate", "live")
# All an engine process gets from the service's environment. Its Netcore settings come from its .env secret.
ENGINE_VARIABLES = ("PATH", "HOME", "LANG", "TZ", "PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE",
                    "PLAYWRIGHT_BROWSERS_PATH", "NETCORE_VIEWER", "NETCORE_DISPLAY_DIR",
                    "NETCORE_MAX_BROWSER_ATTEMPTS", "NETCORE_MAX_CREDENTIAL_SUBMISSIONS",
                    "NETCORE_INDUCED_FAILURE")
# What the agent engine gets besides ENGINE_VARIABLES. Its Netcore and model settings come from its .env secret.
AGENT_VARIABLES = ("CHROMIUM_EXECUTABLE_PATH", "TIKTOKEN_CACHE_DIR", "NETCORE_SKILL_HISTORY_DIR")
MAX_SUBMISSIONS = 2             # sign-ins one job may submit, whichever engines run it
FALLBACK_OPERATIONS = ("campaign_rcs", "campaign_whatsapp", "campaign_sms", "segment")


def engine_environment(env) -> dict:
    """The engines' environment. The script's own sign-in limit can never exceed the job's."""
    found = {k: env[k] for k in ENGINE_VARIABLES if k in env}
    value = found.get("NETCORE_MAX_CREDENTIAL_SUBMISSIONS", "")
    if re.fullmatch(r"[0-9]{1,4}", value):           # the engine reads anything else as 1
        found["NETCORE_MAX_CREDENTIAL_SUBMISSIONS"] = str(min(int(value), MAX_SUBMISSIONS))
    return found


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
    fallback: tuple = ()        # operations the agent may finish after a script failure; empty: no fallback
    agent_python: str = "/opt/venv/agent/bin/python"
    agent_dir: Path = Path("/opt/netcore/agent")
    agent_env: dict = field(default_factory=dict)
    agent_timeout: float = 1800.0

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
        fallback = tuple(o.strip() for o in (env.get("NETCORE_AGENT_FALLBACK") or "").split(",") if o.strip())
        if unknown := [o for o in fallback if o not in FALLBACK_OPERATIONS]:
            raise SystemExit(f"netcore-service: NETCORE_AGENT_FALLBACK names unknown operations: {', '.join(unknown)}")
        return cls(
            data_dir=Path(env.get("NETCORE_SERVICE_DATA", "/var/lib/netcore-service")), mode=mode,
            engine_python="/opt/venv/script/bin/python", script_dir=Path("/opt/netcore/script"),
            segment_dir=Path("/opt/netcore/segment"), display_command=("netcore-xvfb",),
            timeout=float(env.get("NETCORE_JOB_TIMEOUT") or 1800), grace=45.0,
            engine_env=engine_environment(env),
            s3_prefixes=prefixes,
            max_queued=50, fallback=fallback,
            agent_env={**engine_environment(env), **{k: env[k] for k in AGENT_VARIABLES if k in env}},
            agent_timeout=float(env.get("NETCORE_AGENT_TIMEOUT") or 1800))
