"""Schemas, stage progress scoring, and validation helpers for healing_agent."""
from dataclasses import asdict, dataclass, field
from typing import Any

STAGE_SCORES: dict[str, int] = {
    "entry": 5,
    "login": 10,
    "setup": 30,
    "audience": 50,
    "content": 70,
    "schedule": 90,
    "preview": 100,
}

# Stages ordered from earliest to latest for deterministic scoring.
STAGE_ORDER: tuple[str, ...] = (
    "entry",
    "login",
    "setup",
    "audience",
    "content",
    "schedule",
    "preview",
)


def compute_progress_score(result: dict[str, Any]) -> int:
    """Compute a deterministic 0-100 progress score from a script or agent result dict."""
    if not isinstance(result, dict):
        return 0
    status = str(result.get("status") or "").lower()
    if status in {"verified", "succeeded", "rcs_preview_verified", "sms_preview_verified", "whatsapp_preview_verified"}:
        return 100

    progress = result.get("progress") or {}
    last_stage = str(progress.get("last_verified_stage") or "").lower()
    base = STAGE_SCORES.get(last_stage, 0)

    # Give small partial credit inside the failing stage when ops progressed beyond last_verified_stage.
    failure = result.get("failure") or {}
    fail_stage = str(failure.get("stage") or "").lower()
    if fail_stage in STAGE_SCORES:
        fail_score = STAGE_SCORES[fail_stage]
        if fail_score > base:
            # Midpoint credit for reaching the failing stage after completing the previous one.
            base = max(base, base + (fail_score - base) // 2)

    completed_ops = progress.get("completed_ops")
    if isinstance(completed_ops, int) and completed_ops > 0 and base < 99:
        base = min(99, base + min(4, completed_ops // 5))
    return max(0, min(100, base))


@dataclass(frozen=True)
class ScriptPatch:
    """Structured patch returned by the Healer LLM before AST/safety validation."""
    root_cause: str
    target_function: str
    replacement_code: str
    verification_check: str

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ScriptPatch":
        required = ("root_cause", "target_function", "replacement_code", "verification_check")
        missing = [k for k in required if not isinstance(data.get(k), str) or not data[k].strip()]
        if missing:
            raise ValueError(f"ScriptPatch missing required non-empty fields: {missing}")
        return cls(
            root_cause=data["root_cause"].strip(),
            target_function=data["target_function"].strip(),
            replacement_code=data["replacement_code"],
            verification_check=data["verification_check"].strip(),
        )

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass
class LedgerEntry:
    """One append-only JSONL record capturing draft identity, version score, and failure trace."""
    timestamp: str
    job_id: str
    run_id: str
    runner: str  # "script" | "agent" | "heal_verify"
    channel: str
    campaign_name: str
    netcore_id: str | None
    draft_state: str  # "none" | "saved" | "possible"
    publish_candidate: bool
    version: dict[str, Any] = field(default_factory=dict)
    progress: dict[str, Any] = field(default_factory=dict)
    failure: dict[str, Any] | None = None
    artifacts: dict[str, str | None] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

