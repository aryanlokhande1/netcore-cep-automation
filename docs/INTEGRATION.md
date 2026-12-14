# Integrating the automation API

For the developer connecting the internal website to this service. It covers the four operations, how to call them,
how to follow a job to its end, and what each answer means. Operating the service (deploying, keys, live mode) is in
[API.md](API.md); the agent fallback in detail is in [FALLBACK.md](FALLBACK.md).

## What the service does

Each request creates **one** Netcore object and stops before anything reaches a customer:

| Operation | Endpoint | Ends with |
|---|---|---|
| WhatsApp campaign | `POST /make_campaign_whatsapp` | the campaign configured and its Preview verified; **never published** |
| SMS campaign | `POST /make_campaign_sms` | the same |
| RCS campaign | `POST /make_campaign_rcs` | the same |
| Contact list (segment) | `POST /make_segment` | a new list, and a CSV from S3 uploaded into it |

Work is asynchronous. A POST only queues a job and answers at once with its ID; the job then runs in a browser for one to
several minutes, one job at a time. Your site polls the job until it is finished.

Each job runs the deterministic script first. If the script fails **and** has proved that it saved nothing in Netcore,
the service may let the AI agent finish the same job in a fresh browser (when that operation is enabled for fallback).
This is the same job: the same ID, the same payload and one final status. You do not call anything else for it.
As deployed on 2026-12-14 the fallback is **off** (scripts only); when the operator enables it, nothing in these calls
changes; only `result.execution` shows which engine finished the job.

## Calling it

The base URL is the service on the server, by default `http://127.0.0.1:8090`. It has no TLS: call it from the website's
backend, never from a browser.

**Network.** As deployed, the API listens on the EC2 host's loopback only (`127.0.0.1:8090`, `compose.service.yaml`
`ports`), so only a process on that host can reach it. If the website's backend runs elsewhere, the operator must expose it
deliberately: either a reverse proxy on the host with TLS, or a change of that `ports` line to a private address, plus a
security-group rule that admits only the website's backend. That is a deployment decision, not part of this service.
Outbound, the service needs HTTPS to Netcore, to OpenAI (agent fallback only) and to S3 (segments only).

Every request except `GET /health` needs:

```
Authorization: Bearer <API key>
```

The key is one shared secret that the operator gives you (`/srv/netcore-private/api-key`). Keep it on the server side.

Every POST also needs:

```
Idempotency-Key: <8 to 128 letters, digits or . _ : ->
Content-Type: application/json
```

Use one key per campaign or list you intend to create, and **send the same key again when you repeat a request** (for
example after a timeout). The service then returns the existing job instead of creating a second one; the response header
`Idempotent-Replayed: true` says so. Sending the same key with a different body is refused (409).

```bash
curl -s -X POST http://127.0.0.1:8090/make_campaign_whatsapp \
  -H "Authorization: Bearer $KEY" -H "Idempotency-Key: wa-diwali-2026-001" \
  -H "Content-Type: application/json" --data-binary @payload.json
```

Answer: **202 Accepted**, a `Location: /jobs/<job_id>` header, and the job (below) with `status: "queued"`.

## Payloads

Swagger at `GET /docs` shows every field of every operation, with its rules. Complete examples are in
`service/examples/` (`make_campaign_whatsapp.json`, `make_campaign_sms.json`, `make_campaign_rcs.json`,
`make_segment.json`); replace every `<placeholder>`, which the service refuses as such. The body is at most 64 KiB.

The campaign fields (`service/contracts.py` is the source; unknown fields are refused):

| Field | WhatsApp | SMS | RCS | Rule |
|---|---|---|---|---|
| `channel` | `"whatsapp"` | `"sms"` | `"rcs"` | must match the endpoint |
| `campaign_name` | required | required | required | new name, at most 100 characters |
| `waba`, `business_number` | required | — | — | as listed in Netcore |
| `bot_name` | — | — | required | as listed in Netcore |
| `tags` | required | required | required | 1 to 5 existing tags |
| `audience.type` | `"Lists/Segments"` | `"Segments/Lists"` | `"Lists/Segments"` | Netcore's own label per channel |
| `audience.include` | required | required | required | 1 to 10 existing lists or segments |
| `audience.exclude_enabled` | required | optional | required | boolean |
| `audience.exclude` | when enabled | when enabled | when enabled | up to 10; empty or absent when not enabled |
| `content.template_name` | required | required | required | existing template |
| `content.sms_channel`, `sender_id`, `custom_domain`, `template_id` | — | required | — | `template_id` an integer of at least 1 |
| `schedule` | required | required | required | `type: "send_later"`, `date`, `time`, `timezone` |
| `schedule.ttl` | — | — | optional | only `"preserve_default"`: Netcore's default TTL is kept |
| `google_analytics_tracking`, `utm_source`, `use_case_name` | optional | optional | optional | see below |
| `delivery_controls.frequency_cap_enabled`, `contact_limit_enabled` | optional | — | — | booleans |

Every list field may hold several values (several tags, include or exclude lists); the service selects each one and
verifies it. The examples in `service/examples/` are complete for each operation; the SMS example's `template_id` of
`0` is a placeholder too.

- Names of WhatsApp accounts, business numbers, senders, tags, lists, segments and templates must already exist in
  Netcore, written exactly as Netcore lists them. The service never creates them.
- `campaign_name` (campaigns) and `list_name` (segments) must be new. A name already used by another live job of this
  service is refused with 409; one that exists in Netcore makes the job fail without saving anything.
- Schedules are "send later" only: `date` (`YYYY-MM-DD`), `time` (`HH:MM`) and `timezone`, in the future.
- Google Analytics (campaigns, optional): with `google_analytics_tracking: true`, send `utm_source` and
  `use_case_name` together (for example `INT_CAMP` and `UseCase01`). Netcore then gets Source = `utm_source`,
  Campaign = `campaign_name`, Term = `use_case_name`; Medium keeps what Netcore shows (on RCS, `RCS` is filled in only if
  it is blank and editable).
- Not supported: sending now, recurring campaigns, other audience types, creating or editing templates, template
  variables, publishing.

### Segment: the S3 contract

`make_segment` does not take a file upload. Put the CSV in S3 first, then send its location:

```json
{
  "operation": "create_list_bulk_upload",
  "list_name": "Diwali 2026 high value",
  "list_description": "",
  "s3_uri": "s3://<bucket>/<prefix>/<file>.csv",
  "audience_type": "identified",
  "upload_method": "bulk_upload",
  "fix_typos": true,
  "columns": ["CUSTID", "EMAIL", "MOBILE", "FIRSTNAME"],
  "attribute_mapping": {"CUSTID": "...", "EMAIL": "...", "MOBILE": "...", "FIRSTNAME": "..."},
  "default_values": {"FIRSTNAME": "..."}
}
```

- `s3_uri` must start with one of the prefixes the operator allowed (`NETCORE_SEGMENT_S3_PREFIXES`); any other location
  is refused with 422 before a job is created. The service reads the object with its own AWS credentials, so your site
  needs write access to that prefix only, and never sends AWS keys.
- The CSV: UTF-8, a header row with exactly the columns `CUSTID, EMAIL, MOBILE, FIRSTNAME`, at most 10 MiB. Upload it
  completely before the POST; the service reads it when the job runs, not when it is queued, so do not change or
  delete it until the job has finished.
- One CSV per list. A new list is always created; adding to an existing list is not supported.
- `attribute_mapping` and `default_values` are checked against what Netcore shows, not changed by the service.

## Following a job

```bash
curl -s http://127.0.0.1:8090/jobs/<job_id> -H "Authorization: Bearer $KEY"
```

Poll every 10 to 30 seconds until `finished` is `true`. Allow up to an hour: a job waits for the jobs before it, the script
may take a few minutes, and an agent fallback up to 30 minutes more. There is no endpoint to list or cancel jobs.

A finished campaign job that fell back to the agent (shortened; a real record of 2026-12-14, whose agent stopped in
Audience):

```json
{
  "job_id": "8eb941c2465a4e78b3e06f3decc98603",
  "operation": "campaign_whatsapp",
  "execution_mode": "live",
  "status": "needs_reconciliation",
  "finished": true,
  "requires_reconciliation": true,
  "created_at": "2026-12-14T06:47:38.979+00:00",
  "started_at": "2026-12-14T06:47:39.366+00:00",
  "finished_at": "2026-12-14T06:50:50.250+00:00",
  "payload_sha256": "…",
  "result": {
    "outcome": "not_completed",
    "published": false,
    "category": "uncertain_mutation",
    "campaign_id": null,
    "draft_state": "saved",
    "last_verified_stage": "setup",
    "execution": {
      "engine": "agent",
      "category": "uncertain_mutation",
      "fallback": {"used": true, "reason": "script_failed_before_saving"},
      "script": {"started_at": "…", "finished_at": "…", "status": "failed",
                 "error": {"code": "failed", "message": "…", "stage": "setup"}, "saved_in_netcore": "none"},
      "agent": {"started_at": "…", "finished_at": "…", "status": "needs_reconciliation",
                "error": {"code": "uncertain", "message": "WHATSAPP_DISPATCH_OUTCOME_UNVERIFIED", "stage": "audience"},
                "saved_in_netcore": "saved", "teacher": {"ran": true, "status": "ANALYZED"}}
    }
  },
  "error": {"code": "uncertain", "message": "WHATSAPP_DISPATCH_OUTCOME_UNVERIFIED", "stage": "audience"},
  "resolution": null
}
```

### `status`: what to do

| `status` | `finished` | Meaning | Your site should |
|---|---|---|---|
| `queued`, `running` | false | waiting or working | keep polling |
| `succeeded` | true | done (see below) | show success; the name is now taken |
| `failed` | true | stopped, and nothing was saved in Netcore | show `error`; the user may fix the input and submit again with a **new** Idempotency-Key |
| `needs_reconciliation` | true | something was, or may have been, saved | show "needs a person"; **never resubmit automatically** |
| `cancelled` | true | never started (the service changed mode) | may submit again with a new Idempotency-Key |

In validate mode (`execution_mode: "validate"`) a job only checks the payload: it ends `succeeded` with
`result.outcome: "validated_only"`, and nothing happens in Netcore. Treat only `"preview_verified"` and
`"upload_submitted"` as real success.

`needs_reconciliation` is closed by an operator after looking in Netcore; `resolution` then holds their decision and
note, and `status` becomes `failed` or `succeeded`. Keep polling such jobs occasionally, or show them as open.

### `result` when it succeeded

- Campaigns: `outcome: "preview_verified"`, `published: false`. `campaign_id` is set only when two sources agree;
  otherwise the ID seen is in `observed_campaign_id`. `name_matched_at_preview` says whether Preview showed the exact
  name. The campaign is a **draft** in Netcore: publishing it is done by a person in Netcore.
- Segment: `outcome: "upload_submitted"`, `list_id`, `upload_request_id`, `csv_rows`, `warnings`, and
  `contact_processing: "not_verified"`: Netcore accepted the file, but the service does not check that it finished
  processing the contacts.

### `result.execution`: which engine did the work

Present on live jobs.

| Field | Meaning |
|---|---|
| `engine` | `script`, or `agent` when the fallback ran |
| `category` | `verified_completion`, `failed`, `authorization_refused`, `human_intervention_required`, `reconciliation_required` or `uncertain_mutation` |
| `fallback.used`, `fallback.reason` | whether the agent ran, and why or why not (`script_failed_before_saving` when it ran; otherwise for example `not_needed`, `fallback_not_enabled`, `reconciliation_required`, `sign_in_not_verified`) |
| `script`, `agent` | each engine's start and end time, status, error, last verified stage and `saved_in_netcore` |
| `agent.teacher` | whether the Teacher reviewed the failure (`ran`) and its `status` |

`induced_failure: true` appears only on test jobs where the operator forced the script to fail.

### Errors on the request itself

All errors have the body `{"error": {"code": "...", "message": "...", ...}}`.

| HTTP | `code` | Meaning |
|---|---|---|
| 400 | `invalid_json`, `invalid_idempotency_key` | not one JSON object; missing or malformed Idempotency-Key |
| 401 | `unauthorized` | missing or wrong API key |
| 404 | `not_found` | no job with that ID |
| 409 | `idempotency_key_reused` | the key was used with a different body; `error.job_id` is that job |
| 409 | `name_already_submitted` | another job uses this campaign or list name; `error.job_id` is that job |
| 413 | `body_too_large` | over 64 KiB |
| 422 | `invalid_payload` | `error.details` lists each field and what is wrong (including a disallowed `s3_uri`) |
| 503 | `queue_full`, `validator_unavailable` | try again later, with the same Idempotency-Key |
| 500 | `internal_error` | try again with the same Idempotency-Key |

`GET /health` (no key) answers 200 `{"status": "ok", "worker": "running", "execution_mode": "live"}` while the worker
runs, and 503 otherwise.

## Rules for the website

- Never send a request again with a new Idempotency-Key just because a job is slow; poll the existing job.
- Never resubmit a `needs_reconciliation` job.
- Do not let two requests create the same campaign or list name; the service refuses the second (409).
- Show `error.message` and `error.stage` to users as diagnostic text; do not parse `message` for logic. Use `status`,
  `finished`, `result.outcome` and `result.execution.category`.
- The service never publishes, sends or activates anything; a person does that in Netcore.
- The API returns no customer data, credentials or file paths, but campaign names and IDs are business data: keep the
  responses on the internal site.
