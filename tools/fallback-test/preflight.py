"""Everything the agent checks before it opens a browser, for this payload. No browser, no model, no Netcore.

Piped into a one-off container of the test worker, in /opt/netcore/agent, with the payload at /input/payload.json.
"""
import argparse
import asyncio
import hashlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

os.environ.update(NETCORE_LIVE_LOGIN_ENABLED="true", HEADLESS="false")   # as the service sets them for a run
sys.path.insert(0, os.getcwd())
PAYLOAD = Path("/input/payload.json")


def main():
    raw = PAYLOAD.read_bytes()
    payload, digest = json.loads(raw), hashlib.sha256(raw).hexdigest()
    if not payload["campaign_name"] or os.environ.get("NETCORE_INDUCED_FAILURE") != payload["campaign_name"]:
        raise SystemExit("FAIL: NETCORE_INDUCED_FAILURE is not this payload's campaign name")
    if os.environ.get("NETCORE_AGENT_FALLBACK") != f"campaign_{payload['channel']}":
        raise SystemExit("FAIL: the fallback is not set to this payload's channel only")
    from learning.skill_storage.registry import SkillStore
    from modules import campaign_job
    from modules.rcs.job import job_channel
    from modules.rcs.workflow import run

    login = SkillStore().snapshot()
    if login is None or not login.approved:
        raise SystemExit("FAIL: the agent's state holds no approved Login skill")
    channel = job_channel(payload, digest)
    if not {"utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term"} <= channel.fields.keys():
        raise SystemExit("FAIL: the payload has no Google Analytics fields")
    args = argparse.Namespace(payload=str(PAYLOAD), approve_payload_sha256=digest, launch_expires_at=(
        datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(timespec="seconds"))
    grant = campaign_job.campaign_namespace(args, uuid4(), None)
    grant.check_only = True
    asyncio.run(run(grant, channel))
    print("PREFLIGHT OK: nothing was started")


if __name__ == "__main__":
    main()
