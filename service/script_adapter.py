"""Runs a job with the deterministic script engine, as a subprocess of its own Python environment.

Campaigns: run.py --stop-after preview. Segments: run_segment.py --stop-after complete --confirm-create.
In validate mode both run with --validate-only: no settings, no browser, no network.
"""
import os
import signal
import subprocess
import time
from pathlib import Path

from service.adapters import Outcome
from service.config import Config
from service.results import interpret

POLL = 0.2
# Records the engine's own process ID and becomes the engine. An interruption must reach that process, not the
# display wrapper around it, or it cannot write its result (docs/EXECUTION_RESULT.md).
RECORD_PID = 'echo $$ > "$1"; shift; exec "$@"'


def engine_command(config: Config, operation: str) -> tuple[list, Path]:
    if operation == "segment":
        return [config.engine_python, "-I", "run_segment.py"], config.segment_dir
    return [config.engine_python, "run.py"], config.script_dir


class ScriptAdapter:
    def __init__(self, config: Config) -> None:
        self.config = config

    def _options(self, job: dict, directory: Path) -> list:
        options = ["--payload", str(directory / "payload.json"), "--result-file", str(directory / "result.json")]
        if job["mode"] != "live":
            options += ["--validate-only"]
        if job["operation"] == "segment":
            return options + ["--stop-after", "complete", "--confirm-create", "--run-root", str(directory / "runs")]
        return options + ["--stop-after", "preview"]

    def execute(self, job: dict, directory: Path, stopping) -> Outcome:
        (directory / "payload.json").write_bytes(job["payload"])
        command, folder = engine_command(self.config, job["operation"])
        display = self.config.display_command if job["mode"] == "live" else ()
        pid_file = directory / "engine.pid"
        argv = [*display, "sh", "-c", RECORD_PID, "sh", str(pid_file), *command, *self._options(job, directory)]
        if not os.access(command[0], os.X_OK):
            return self._not_started()
        with open(directory / "engine.log", "wb") as log:
            try:
                process = subprocess.Popen(argv, cwd=folder, env=self.config.engine_env, stdin=subprocess.DEVNULL,
                                           stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                                           umask=0o022)      # as in the engine's own containers
            except OSError:
                return self._not_started()
            interrupted = None
            try:
                deadline = time.monotonic() + self.config.timeout
                while process.poll() is None:
                    if stopping():
                        interrupted = "service_stopped"
                    elif time.monotonic() > deadline:
                        interrupted = "timeout"
                    if interrupted:
                        self._interrupt(process, pid_file, stopping)
                        break
                    time.sleep(POLL)
            finally:
                try:
                    os.killpg(process.pid, signal.SIGKILL)       # whatever is left of the run
                except ProcessLookupError:
                    pass
                process.wait()
        if not pid_file.exists():
            return self._not_started()
        outcome = interpret(job, process.returncode, directory / "result.json")
        if interrupted and outcome.status != "succeeded":
            return Outcome(outcome.status, outcome.result, {**outcome.error, "code": interrupted})
        return outcome

    def _interrupt(self, process, pid_file: Path, stopping) -> None:
        """Ask the engine to stop, and give it time to record what it had done."""
        try:
            os.kill(int(pid_file.read_text()), signal.SIGTERM)
        except (OSError, ValueError):
            process.terminate()
        deadline = time.monotonic() + self.config.grace
        while process.poll() is None and time.monotonic() < deadline:
            stopping()                                           # keeps the heartbeat going
            time.sleep(POLL)

    @staticmethod
    def _not_started() -> Outcome:
        return Outcome("failed", None, {"code": "engine_not_started", "message": "the script engine could not start"})
