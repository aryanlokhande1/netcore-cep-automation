"""What the worker needs from an execution engine. The agent fallback will be another adapter (for example
one that wraps ScriptAdapter), so neither the worker nor the public API changes when it arrives."""
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol


@dataclass(frozen=True)
class Outcome:
    """status: "succeeded", "failed" (certain that nothing was saved in Netcore) or "needs_reconciliation"
    (something was, or may have been, saved: never run it again blindly). result and error are public."""
    status: str
    result: dict | None
    error: dict | None


class ExecutionAdapter(Protocol):
    def execute(self, job: dict, directory: Path, stopping: Callable[[], bool]) -> Outcome:
        """Run the job once, keeping private files in directory. Poll stopping() at least once a second;
        when it returns True, interrupt the run and return what is known."""
