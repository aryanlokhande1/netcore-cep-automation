"""Version selection, regression detection, truncation, and promotion for healed scripts."""
import json
import os
from pathlib import Path
from typing import Any


class VersionManager:
    """Tracks V1/V2/V3 candidates, truncates regressions, and promotes only at 100% verified."""

    def __init__(self, state_dir: Path, active_script_path: Path) -> None:
        self.state_dir = Path(state_dir)
        self.active_script_path = Path(active_script_path)
        self.candidates_dir = self.state_dir / "candidates"
        self.state_file = self.state_dir / "state.json"

    def _load_state(self) -> dict[str, Any]:
        if self.state_file.is_file():
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        return {
            "best_version": None,
            "best_score": -1,
            "best_code_path": None,
            "next_seq": 1,
            "rejected_lessons": [],
            "history": [],
        }

    def _save_state(self, state: dict[str, Any]) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2, ensure_ascii=True), encoding="utf-8")
        os.replace(tmp, self.state_file)

    def initialize_baseline(self, score: int, failure_reason: str | None = None) -> str:
        """Register the current active script as V1 if no baseline is recorded yet."""
        state = self._load_state()
        if state["best_version"] is not None and Path(state["best_code_path"]).is_file():
            return state["best_version"]

        self.candidates_dir.mkdir(parents=True, exist_ok=True)
        v1_id = "v1"
        v1_path = self.candidates_dir / f"{v1_id}.py"
        v1_path.write_text(self.active_script_path.read_text(encoding="utf-8"), encoding="utf-8")
        state.update({
            "best_version": v1_id,
            "best_score": score,
            "best_code_path": str(v1_path),
            "next_seq": 2,
            "history": [{
                "version": v1_id,
                "parent": None,
                "score": score,
                "status": "ACTIVE_BEST",
                "truncated": False,
                "reason": failure_reason,
            }],
        })
        self._save_state(state)
        return v1_id

    def best_version_info(self) -> tuple[str, int, Path]:
        state = self._load_state()
        if not state["best_version"] or not state["best_code_path"]:
            raise RuntimeError("Baseline version not initialized")
        return state["best_version"], int(state["best_score"]), Path(state["best_code_path"])

    def rejected_lessons(self) -> list[str]:
        return list(self._load_state().get("rejected_lessons", []))

    def create_candidate(self, source_code: str, parent_version: str) -> tuple[str, Path]:
        state = self._load_state()
        seq = int(state.get("next_seq", 2))
        version_id = f"v{seq}"
        state["next_seq"] = seq + 1
        self.candidates_dir.mkdir(parents=True, exist_ok=True)
        cand_path = self.candidates_dir / f"{version_id}.py"
        cand_path.write_text(source_code, encoding="utf-8")
        state["history"].append({
            "version": version_id,
            "parent": parent_version,
            "score": None,
            "status": "CANDIDATE_CREATED",
            "truncated": False,
        })
        self._save_state(state)
        return version_id, cand_path

    def evaluate_candidate(
        self,
        version_id: str,
        cand_path: Path,
        score: int,
        failure_summary: str | None = None,
    ) -> dict[str, Any]:
        """Compare candidate score against best_score; promote at 100%, advance if higher, else truncate."""
        state = self._load_state()
        best_score = int(state["best_score"])
        prev_best_path = Path(state["best_code_path"]) if state.get("best_code_path") else None

        if score == 100:
            # Promote only after 100% real-browser Preview verification: v2 replaces active_script_path,
            # and failed v1 + candidate snapshots are deleted so only the working script remains.
            tmp = self.active_script_path.with_suffix(".tmp")
            tmp.write_text(cand_path.read_text(encoding="utf-8"), encoding="utf-8")
            os.replace(tmp, self.active_script_path)

            for item in list(self.candidates_dir.glob("*.py")):
                if item.is_file():
                    item.unlink()
            for row in state["history"]:
                if row["version"] == version_id:
                    row.update({"score": 100, "status": "PROMOTED", "truncated": False})
                elif not row.get("truncated"):
                    row["truncated"] = True
            state.update({
                "best_version": version_id,
                "best_score": 100,
                "best_code_path": str(self.active_script_path),
            })
            self._save_state(state)
            return {"decision": "PROMOTED", "version": version_id, "score": 100, "truncated": False}

        if score > best_score:
            if prev_best_path and prev_best_path != cand_path and prev_best_path.is_file():
                prev_best_path.unlink()
            for row in state["history"]:
                if row["version"] == version_id:
                    row.update({"score": score, "status": "ACTIVE_BEST", "truncated": False})
                elif row["version"] == state["best_version"]:
                    row.update({"status": "SUPERSEDED", "truncated": True})
            state.update({
                "best_version": version_id,
                "best_score": score,
                "best_code_path": str(cand_path),
            })
            self._save_state(state)
            return {"decision": "ADVANCED_BEST", "version": version_id, "score": score, "truncated": False}

        # Regression or no improvement (e.g., V2 at 60% < V1 at 95%): truncate immediately.
        if cand_path.is_file():
            cand_path.unlink()
        lesson = f"{version_id} scored {score}% (<= best {best_score}%): {failure_summary or 'regressed'}"
        state["rejected_lessons"].append(lesson)
        for row in state["history"]:
            if row["version"] == version_id:
                row.update({"score": score, "status": "REJECTED_REGRESSION", "truncated": True, "reason": failure_summary})
        self._save_state(state)
        return {
            "decision": "TRUNCATED_REGRESSION",
            "version": version_id,
            "score": score,
            "best_version": state["best_version"],
            "best_score": best_score,
            "truncated": True,
            "lesson": lesson,
        }

