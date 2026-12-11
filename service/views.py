"""The public view of a job. It holds no payload, customer data, credential or path."""
FINAL = ("succeeded", "failed", "cancelled")


def job_view(job: dict) -> dict:
    return {
        "job_id": job["id"], "operation": job["operation"], "execution_mode": job["mode"], "status": job["status"],
        "finished": job["status"] in FINAL or job["status"] == "needs_reconciliation",
        "requires_reconciliation": job["status"] == "needs_reconciliation",
        "created_at": job["created_at"], "started_at": job["started_at"], "finished_at": job["finished_at"],
        "payload_sha256": job["payload_sha256"], "result": job["result"], "error": job["error"],
        "resolution": job["resolution"],
    }
