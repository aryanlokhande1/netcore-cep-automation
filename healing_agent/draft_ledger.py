"""Append-only JSONL draft & failure-trace ledger for healing_agent."""
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from healing_agent.schema import LedgerEntry, compute_progress_score


class DraftLedger:
    """Stores every script, agent, and heal-verify run with draft IDs, version scores, and failure traces."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def read_all(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        entries: list[dict[str, Any]] = []
        for raw in self.path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line:
                entries.append(json.loads(line))
        return entries

    def has_publish_candidate(self, campaign_name: str) -> bool:
        return any(
            row.get("campaign_name") == campaign_name and row.get("publish_candidate") is True
            for row in self.read_all()
        )

    def append(self, entry: LedgerEntry) -> dict[str, Any]:
        # Enforce single publish_candidate per campaign_name across all recorded runs.
        if entry.publish_candidate and self.has_publish_candidate(entry.campaign_name):
            entry.publish_candidate = False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        record = entry.to_dict()
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=True) + "\n")
        return record

    def record_from_result(
        self,
        *,
        job_id: str,
        run_id: str,
        runner: str,
        channel: str,
        campaign_name: str,
        result: dict[str, Any],
        script_version: str,
        parent_version: str | None = None,
        is_best_version: bool = False,
        truncated: bool = False,
        rejected_lesson: str | None = None,
        artifacts: dict[str, str | None] | None = None,
    ) -> dict[str, Any]:
        """Build and append a LedgerEntry directly from a script/agent result dict."""
        campaign = result.get("campaign") or {}
        netcore_id = campaign.get("id") or campaign.get("observed_id")
        draft = result.get("draft") or {}
        draft_state = str(draft.get("state") or "none")
        status = str(result.get("status") or "failed")
        score = compute_progress_score(result)
        is_verified = score == 100 and status.lower() in {"verified", "succeeded"}

        # Heal-verification runs never become the publish candidate if a verified draft already exists.
        publish_candidate = (
            is_verified
            and runner != "heal_verify"
            and not self.has_publish_candidate(campaign_name)
        )

        raw_failure = result.get("failure")
        failure_block: dict[str, Any] | None = None
        if raw_failure or not is_verified:
            raw_failure = raw_failure or {}
            failure_block = {
                "status": status,
                "classification": raw_failure.get("classification"),
                "stage": raw_failure.get("stage"),
                "op": raw_failure.get("op"),
                "step": raw_failure.get("step"),
                "error_type": raw_failure.get("error_type"),
                "reason": raw_failure.get("reason"),
                "rejected_lesson": rejected_lesson,
            }

        entry = LedgerEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            job_id=job_id,
            run_id=run_id,
            runner=runner,
            channel=channel,
            campaign_name=campaign_name,
            netcore_id=netcore_id,
            draft_state=draft_state,
            publish_candidate=publish_candidate,
            version={
                "script_version": script_version,
                "parent_version": parent_version,
                "progress_score": score,
                "is_best_version": is_best_version,
                "truncated": truncated,
            },
            progress=dict(result.get("progress") or {}),
            failure=failure_block,
            artifacts=dict(artifacts or {}),
        )
        return self.append(entry)

    def latest_failure(self, channel: str | None = None) -> dict[str, Any] | None:
        for row in reversed(self.read_all()):
            if channel and row.get("channel") != channel:
                continue
            if row.get("failure"):
                return row
        return None

    def best_attempt(self, channel: str) -> dict[str, Any] | None:
        candidates = [
            row for row in self.read_all()
            if row.get("channel") == channel and not (row.get("version") or {}).get("truncated")
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda r: int((r.get("version") or {}).get("progress_score", 0)))

    def publish_target(self, campaign_name: str) -> dict[str, Any] | None:
        for row in self.read_all():
            if row.get("campaign_name") == campaign_name and row.get("publish_candidate") is True:
                return row
        return None

