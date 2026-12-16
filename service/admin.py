"""Operator commands: netcore-service admin list [status] | show JOB | resolve JOB failed|succeeded|partial NOTE

resolve closes a job that needs reconciliation, after a person has checked Netcore:
  failed     nothing of it exists in Netcore (or it was removed); its name may be submitted again
  succeeded  it did complete; its name stays taken
  partial    combined jobs only: the list exists, the campaign does not; the campaign name may be submitted again
"""
import json
import sys

from service.store import Store
from service.views import job_view


def resolve(store: Store, job_id: str, status: str, note: str) -> None:
    if status not in ("failed", "succeeded", "partial") or not note.strip():
        raise ValueError("resolve needs failed, succeeded or partial, and a note")
    if not store.resolve(job_id, status, note.strip()):
        raise ValueError("no job with this ID needs reconciliation" + (" or is combined" if status == "partial" else ""))


def main(argv: list, store: Store) -> int:
    if argv[:1] == ["list"] and len(argv) <= 2:
        for job in store.list(argv[1] if len(argv) == 2 else None):
            print(job["id"], job["created_at"], job["operation"], job["mode"], job["status"])
        return 0
    if argv[:1] == ["show"] and len(argv) == 2 and (job := store.get(argv[1])):
        print(json.dumps(job_view(job), indent=2))
        return 0
    if argv[:1] == ["resolve"] and len(argv) == 4:
        try:
            resolve(store, *argv[1:])
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
        return 0
    print(__doc__, file=sys.stderr)
    return 2
