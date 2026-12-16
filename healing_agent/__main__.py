"""CLI entrypoint for the standalone healing_agent (`python -m healing_agent`)."""
import argparse
from functools import partial
import json
from pathlib import Path
import sys

from healing_agent.draft_ledger import DraftLedger
from healing_agent.runner import heal_and_verify, run_playwright_subprocess
from healing_agent.wrapper import run_with_healing


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="healing_agent",
        description="Standalone Script Healing Agent (reads engines/script in place without modifying it).",
    )
    parser.add_argument("--channel", required=True, choices=["rcs", "sms", "whatsapp"])
    parser.add_argument("--job-id", default="manual-heal-001")
    parser.add_argument("--payload", required=True, help="Path to original payload.json (never modified)")
    parser.add_argument("--state-dir", default="healing_agent/state", help="Directory for ledger & candidate versions")
    parser.add_argument("--script-dir", default="engines/script", help="Read-only source Playwright script directory")
    parser.add_argument("--script-python", default=sys.executable, help="Python executable with playwright installed")
    parser.add_argument("--skill-md", default=None, help="Override path to channel SKILL.md")
    parser.add_argument("--strategy-md", default=None, help="Override path to active strategy.md")
    parser.add_argument("--doer-evidence", default=None, help="Path to <channel>-attempt-evidence.json")
    parser.add_argument("--doer-trace", default=None, help="Path to agent-trace.json")
    parser.add_argument("--max-heals", type=int, default=3)
    parser.add_argument("--wrap", action="store_true", help="Run full 3-stage pipeline: Script -> Agent -> Healer")
    parser.add_argument("--initial-script", default=None, help="Initial Playwright script for --wrap (default: <script-dir>/campaign.py)")
    parser.add_argument("--agent-dir", default="engines/agent", help="Path to Deep Agent directory for --wrap")
    parser.add_argument("--agent-python", default=sys.executable, help="Python executable for Deep Agent in --wrap")
    parser.add_argument("--promote-main", action="store_true", help="Replace --initial-script directly at 100%% instead of promoted_campaign.py")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    state_dir = Path(args.state_dir)
    script_dir = Path(args.script_dir)
    payload_path = Path(args.payload)
    if not payload_path.is_file():
        print(json.dumps({"error": f"Payload file not found: {payload_path}"}))
        return 2

    src_campaign = Path(args.initial_script) if args.initial_script else (script_dir / "campaign.py")
    if not src_campaign.is_file():
        print(json.dumps({"error": f"Source script not found: {src_campaign}"}))
        return 2

    if args.wrap:
        outcome = run_with_healing(
            job_id=args.job_id,
            channel=args.channel,
            payload_path=payload_path,
            initial_script_path=src_campaign,
            state_dir=state_dir,
            script_dir=script_dir,
            agent_dir=Path(args.agent_dir),
            script_python=args.script_python,
            agent_python=args.agent_python,
            skill_md_path=Path(args.skill_md) if args.skill_md else None,
            strategy_md_path=Path(args.strategy_md) if args.strategy_md else None,
            promote_main=args.promote_main,
            max_heals=args.max_heals,
        )
        print(json.dumps(outcome, indent=2))
        return 0 if outcome.get("status") in {"SCRIPT_SUCCEEDED", "HEALED_AND_PROMOTED"} else 1

    # Promoted output stays inside healing_agent/state so frozen engines/script/campaign.py is never modified.
    promoted_path = state_dir / "versions" / args.channel / "promoted_campaign.py"
    if not promoted_path.is_file():
        promoted_path.parent.mkdir(parents=True, exist_ok=True)
        promoted_path.write_text(src_campaign.read_text(encoding="utf-8"), encoding="utf-8")

    ledger = DraftLedger(state_dir / "draft-ledger.jsonl")
    skill_md = Path(args.skill_md) if args.skill_md else Path("engines/agent/skills") / args.channel / "SKILL.md"
    strategy_md = Path(args.strategy_md) if args.strategy_md else None
    doer_evidence = Path(args.doer_evidence) if args.doer_evidence else None
    doer_trace = Path(args.doer_trace) if args.doer_trace else None

    executor = partial(
        run_playwright_subprocess,
        script_dir=script_dir,
        python_executable=args.script_python,
    )
    outcome = heal_and_verify(
        job_id=args.job_id,
        channel=args.channel,
        payload_path=payload_path,
        active_script_path=promoted_path,
        state_dir=state_dir,
        ledger=ledger,
        skill_md_path=skill_md,
        strategy_md_path=strategy_md,
        doer_evidence_path=doer_evidence,
        doer_trace_path=doer_trace,
        executor_fn=executor,
        max_heals=args.max_heals,
    )
    print(json.dumps(outcome, indent=2))
    return 0 if outcome.get("status") == "HEALED_AND_PROMOTED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
