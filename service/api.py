"""The HTTP layer (FastAPI). It checks the API key, hands the body to Submitter and shows jobs; nothing else."""
import hashlib
import hmac
import sqlite3
from typing import Annotated

from fastapi import Depends, FastAPI, Header, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.exceptions import HTTPException

from service.combined import WORKFLOWS
from service.config import Config
from service.contracts import OPERATIONS, Operation, combined_schema
from service.store import Store
from service.submission import MAX_BODY, Rejected, Submitter
from service.views import job_view

WORKER_LOST = 30                                # seconds without a heartbeat
DESCRIPTION = """Creates Netcore lists and campaigns. Requests are accepted at once (202) and run one at a time;
poll `GET /jobs/{job_id}`.

* A campaign ends at a verified **Preview**. It is never published, activated or sent.
* A finished segment means that Netcore **accepted the upload**. Contact processing is not checked.
* `needs_reconciliation`: something was, or may have been, saved in Netcore. Do not submit it again; a person must look.
* `execution_mode` "validate": payloads are only checked and nothing reaches Netcore.
* A campaign endpoint also takes a **combined request** (`segment` + `campaign`): one job creates or reuses the list,
  then configures the campaign for it. Its result and `workflow` show each phase.
"""
ERRORS = {401: "Missing or wrong API key", 400: "Not JSON, or no valid Idempotency-Key",
          409: "The Idempotency-Key, the campaign name or the list name was already used", 413: "Body over 64 KiB",
          422: "The payload is not valid; `error.details` names the fields", 503: "The queue is full"}


def error(status: int, code: str, message: str, headers: dict | None = None, **more) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, **{k: v for k, v in more.items() if v}}},
                        status, headers)


def create_app(config: Config, api_key: str) -> FastAPI:
    store = Store(config.database)
    submitter = Submitter(config, store)
    wanted = hashlib.sha256(api_key.encode()).digest()
    bearer = HTTPBearer(auto_error=False, scheme_name="API key")
    app = FastAPI(title="Netcore automation API", version="1.0.0", description=DESCRIPTION, redoc_url=None)

    def authorized(given: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> None:
        token = given.credentials if given else ""
        if not hmac.compare_digest(hashlib.sha256(token.encode()).digest(), wanted):
            raise Rejected(401, "unauthorized", "send the API key as Authorization: Bearer <key>")

    @app.exception_handler(Rejected)
    async def rejected(_, exc: Rejected):
        headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else None
        return error(exc.status, exc.code, exc.message, headers, details=exc.details, job_id=exc.job_id)

    @app.exception_handler(HTTPException)
    async def http_error(_, exc: HTTPException):
        return error(exc.status_code, "not_found" if exc.status_code == 404 else "http_error", str(exc.detail),
                     exc.headers)

    @app.exception_handler(Exception)
    async def unexpected(*_):
        return error(500, "internal_error", "the service failed; the request may be repeated with the same "
                                            "Idempotency-Key")

    async def submit(operation: str, request: Request, key: str | None):
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY:
                raise Rejected(413, "body_too_large", f"the body must be at most {MAX_BODY} bytes")
        job, replayed = await run_in_threadpool(submitter.submit, operation, body, key)
        return JSONResponse(job_view(job), 202, {"Location": f"/jobs/{job['id']}",
                                                 "Idempotent-Replayed": str(replayed).lower()})

    def add_operation(name: str, spec: Operation) -> None:
        async def endpoint(request: Request, idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key",
                description="Required. 8 to 128 letters, digits or . _ : - . One value per campaign or list; "
                            "repeat it when repeating a request.")] = None):
            return await submit(name, request, idempotency_key)
        body = {"schema": spec.schema, "example": spec.example}
        if name in WORKFLOWS:
            body = {"schema": {"oneOf": [spec.schema, combined_schema(name)]}, "examples": {
                "campaign": {"summary": "Campaign only, for existing lists", "value": spec.example},
                "combined": {"summary": "Combined: a new segment from S3, then the campaign",
                             "value": spec.combined_example}}}
        app.add_api_route(
            spec.path, endpoint, methods=["POST"], name=name, operation_id=name, summary=spec.summary, status_code=202,
            dependencies=[Depends(authorized)], responses={code: {"description": text} for code, text in ERRORS.items()},
            openapi_extra={"requestBody": {"required": True, "content": {"application/json": body}}})

    for name, spec in OPERATIONS.items():
        add_operation(name, spec)

    @app.get("/jobs/{job_id}", dependencies=[Depends(authorized)], summary="Status and result of a job",
             responses={401: {"description": ERRORS[401]}, 404: {"description": "No such job"}})
    def get_job(job_id: str):
        job = store.get(job_id)
        if job is None:
            raise Rejected(404, "not_found", "no job has this ID")
        return job_view(job)

    @app.get("/health", summary="Whether jobs are being run", responses={503: {"description": "No worker is running"}})
    def health():
        try:
            running = store.heartbeat_age() < WORKER_LOST
        except sqlite3.Error:
            running = False
        return JSONResponse({"status": "ok" if running else "degraded", "worker": "running" if running else "lost",
                             "execution_mode": config.mode}, 200 if running else 503)

    return app
