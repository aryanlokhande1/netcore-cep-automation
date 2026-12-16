"""Runs a job with the Doer-Teacher agent (engines/agent), as a subprocess of its own Python environment.

The job's authenticated submission is the authorization: the grant names exactly this payload and expires with the
run. The agent signs in once, in a browser of its own, and stops at Preview like the script.
"""
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from service.adapters import Outcome
from service.config import Config
from service.progress import reporter_of
from service.results import interpret_agent
from service.script_adapter import run_engine


class AgentAdapter:
    def __init__(self, config: Config) -> None:
        self.config = config

    def execute(self, job: dict, directory: Path, stopping) -> tuple[Outcome, dict | None]:
        """A new execution attempt in a fresh browser. Its stages are reported live from the progress file it is
        told to write (service/progress.py), and settled by its result."""
        progress, events = reporter_of(stopping), None
        if progress:
            # Job-scoped and emptied first, with a token of this attempt's own: no other run's lines can count.
            events = (directory / "agent-progress.jsonl", uuid.uuid4().hex, job["payload_sha256"])
            events[0].unlink(missing_ok=True)
            progress.engine_started("agent", job["operation"], agent_events=events)
        outcome, document = self._execute(job, directory, stopping, events)
        if progress:
            progress.engine_finished(job["operation"], outcome.status, outcome.result, outcome.error)
        return outcome, document

    def _execute(self, job: dict, directory: Path, stopping, events: tuple | None) -> tuple[Outcome, dict | None]:
        result = directory / "agent-result.json"
        result.unlink(missing_ok=True)
        expires = datetime.now(timezone.utc) + timedelta(seconds=self.config.agent_timeout)
        command = [self.config.agent_python, "-m", "modules.campaign_job", "--operation", job["operation"],
                   "--payload", str(directory / "payload.json"), "--context", str(directory / "fallback-context.json"),
                   "--result-file", str(result), "--approve-payload-sha256", job["payload_sha256"],
                   "--launch-expires-at", expires.isoformat(timespec="seconds"), "--authorized-fallback"]
        # Live sign-in is switched on for this process only.
        env = {**self.config.agent_env, "NETCORE_LIVE_LOGIN_ENABLED": "true", "HEADLESS": "false"}
        if events:                      # an agent that does not know these ignores them
            env.update(NETCORE_AGENT_PROGRESS_FILE=str(events[0]), NETCORE_AGENT_PROGRESS_ID=events[1])
        run = run_engine(command, self.config.agent_dir, env, directory, "agent", self.config.display_command,
                         self.config.agent_timeout + 60, self.config.grace, stopping)
        if not run.started:
            return Outcome("failed", None, {"code": "agent_not_started", "message": "the agent could not start"}), None
        outcome = interpret_agent(job, run.returncode, result)
        if run.interrupted and outcome.status != "succeeded":
            outcome = Outcome(outcome.status, outcome.result, {**outcome.error, "code": run.interrupted})
        try:
            return outcome, json.loads(result.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return outcome, None
