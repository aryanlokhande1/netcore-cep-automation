"""Print the payload of the last job of one campaign operation that reached Preview, with a new name, date and
Google Analytics.

Piped into the deployed worker's container; only reads its job store:
    ... exec -T -w /opt/netcore worker /opt/venv/service/bin/python - OPERATION NAME YYYY-MM-DD < prepare_payload.py > FILE
The payload goes to stdout, for a private file. stderr never shows its values.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.getcwd())
from service.store import Store  # noqa: E402

ANALYTICS = {"google_analytics_tracking": True, "utm_source": "INT_CAMP", "use_case_name": "UseCase01"}


def main(operation, name, date):
    store = Store(Path(os.environ.get("NETCORE_SERVICE_DATA", "/var/lib/netcore-service")) / "jobs.sqlite3")
    found = [job for job in store.list("succeeded", 1000) if job["operation"] == operation
             and job["mode"] == "live" and (job["result"] or {}).get("outcome") == "preview_verified"]
    if not found:
        print(f"no {operation} job reached Preview in this job store", file=sys.stderr)
        return 1
    payload = json.loads(found[0]["payload"].decode("utf-8-sig"))
    payload.update(campaign_name=name, **ANALYTICS)
    payload["schedule"]["date"] = date
    json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
    print(f"payload of job {found[0]['id']}; fields: {', '.join(payload)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
