"""Runs a job with the deterministic script engine, as a subprocess of its own Python environment.

Campaigns: run.py --stop-after preview. Segments: run_segment.py --stop-after complete --confirm-create.
In validate mode both run with --validate-only: no settings, no browser, no network.
"""
import os
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from service.adapters import Outcome
from service.config import Config
from service.progress import reporter_of
from service.results import interpret

POLL = 0.2
# Records the engine's own process ID and becomes the engine. An interruption must reach that process, not the
# display wrapper around it, or it cannot write its result (docs/EXECUTION_RESULT.md).
RECORD_PID = 'echo $$ > "$1"; shift; exec "$@"'


def engine_command(config: Config, operation: str) -> tuple[list, Path]:
    if operation == "segment":
        return [config.engine_python, "-I", "run_segment.py"], config.segment_dir
    return [config.engine_python, "run.py"], config.script_dir


@dataclass(frozen=True)
class EngineRun:
    started: bool
    returncode: int | None = None
    interrupted: str | None = None               # "service_stopped" or "timeout"


def run_engine(command: list, folder: Path, env: dict, directory: Path, name: str, display: tuple,
               timeout: float, grace: float, stopping) -> EngineRun:
    """Run one engine process to its end. Nothing of it is left running when this returns.

    Writes <name>.log and <name>.pid in directory."""
    pid_file = directory / f"{name}.pid"
    pid_file.unlink(missing_ok=True)
    if not os.access(command[0], os.X_OK):
        return EngineRun(False)
    with open(directory / f"{name}.log", "wb") as log:
        try:
            process = subprocess.Popen([*display, "sh", "-c", RECORD_PID, "sh", str(pid_file), *command], cwd=folder,
                                       env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                       start_new_session=True, umask=0o022)     # as in the engine's own containers
        except OSError:
            return EngineRun(False)
        interrupted = None
        try:
            deadline = time.monotonic() + timeout
            while process.poll() is None:
                if stopping():
                    interrupted = "service_stopped"
                elif time.monotonic() > deadline:
                    interrupted = "timeout"
                if interrupted:
                    _interrupt(process, pid_file, grace, stopping)
                    break
                time.sleep(POLL)
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)       # whatever is left of the run
            except ProcessLookupError:
                pass
            process.wait()
    return EngineRun(pid_file.exists(), process.returncode, interrupted)


def _interrupt(process, pid_file: Path, grace: float, stopping) -> None:
    """Ask the engine to stop, and give it time to record what it had done."""
    try:
        os.kill(int(pid_file.read_text()), signal.SIGTERM)
    except (OSError, ValueError):
        process.terminate()
    deadline = time.monotonic() + grace
    while process.poll() is None and time.monotonic() < deadline:
        stopping()                                           # keeps the heartbeat going
        time.sleep(POLL)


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
        progress = reporter_of(stopping)
        if progress:                    # the run folder the engine will create: the segment's here, the script's own
            progress.engine_started("script", job["operation"], directory / "runs" if job["operation"] == "segment"
                                    else self.config.script_dir / "runs")
        outcome = self._run(job, directory, command, folder, display, stopping)
        if progress:
            progress.engine_finished(job["operation"], outcome.status, outcome.result, outcome.error)
        return outcome

    def _run(self, job: dict, directory: Path, command: list, folder: Path, display: tuple, stopping) -> Outcome:
        run = run_engine([*command, *self._options(job, directory)], folder, self.config.engine_env, directory,
                         "engine", display, self.config.timeout, self.config.grace, stopping)
        if not run.started:
            return self._not_started()
        outcome = interpret(job, run.returncode, directory / "result.json")
        if run.interrupted and outcome.status != "succeeded":
            return Outcome(outcome.status, outcome.result, {**outcome.error, "code": run.interrupted})
        return outcome

    @staticmethod
    def _not_started() -> Outcome:
        return Outcome("failed", None, {"code": "engine_not_started", "message": "the script engine could not start"})
