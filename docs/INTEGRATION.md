# Integrating the automation API

For the developer connecting the internal website to this service. It covers the four operations, how to call them,
how to follow a job to its end, and what each answer means. Operating the service (deploying, keys, live mode) is in
[API.md](API.md); the agent fallback in detail is in [FALLBACK.md](FALLBACK.md).

## What the service does

Each request creates **one** Netcore object, or with a combined request a list and a campaign, and stops before
anything reaches a customer:

| Operation | Endpoint | Ends with |
|---|---|---|
| WhatsApp campaign | `POST /make_campaign_whatsapp` | the campaign configured and its Preview verified; **never published** |
| SMS campaign | `POST /make_campaign_sms` | the same |
| RCS campaign | `POST /make_campaign_rcs` | the same |
| Contact list (segment) | `POST /make_segment` | a new list, and a CSV from S3 uploaded into it |
| Segment and campaign together | `POST /make_campaign_<channel>` with a [combined request](#combined-request-segment-and-campaign-in-one-job) | the list created (or reused), then the campaign for it up to Preview, as **one** job |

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

## Combined request: segment and campaign in one job

The three campaign endpoints also take a combined request. One job creates the list from a prepared CSV in S3, or
reuses a list this service made earlier. It waits until Netcore accepts the upload, then configures the campaign for
that list up to Preview. Design and state details: [WORKFLOW.md](WORKFLOW.md).

```json
{
  "channel": "sms",
  "segment": { "mode": "create", ...the make_segment fields, without "operation"; s3_uri is required... },
  "campaign": { ...the make_campaign_sms fields, without "channel" and without audience.include... }
}
```

Complete examples: `service/examples/combined_whatsapp.json`, `combined_sms.json`, `combined_rcs.json`. Their
`<placeholders>` are refused until replaced.

- **`channel`**: once, at the top level. It must match the endpoint.
- **`segment`, create**: `{"mode": "create", "list_name": ..., "s3_uri": ..., ...}`: the [segment fields](#segment-the-s3-contract),
  with the same S3 rules. `s3_uri` is required here.
- **`segment`, reuse**: `{"mode": "reuse", "segment_id": "...", "list_name": "...", "list_id": "..."}`, copied from an
  earlier job's `result.segment` (combined job) or `result` (`/make_segment`). All three must match what the
  service recorded, and that upload must have been accepted. Otherwise 422. The same segment may serve campaigns on
  any channel, any number of times.
- **`campaign`**: the campaign fields of the [table above](#payloads), except `channel`. In `audience`, leave out
  `include`: the audience is exactly the segment's list. `type` is optional. `exclude_enabled` and `exclude`
  work as before. Tags, template and content, analytics, delivery controls and schedule are unchanged.

Before a job exists, the service checks the combined form, the segment payload and the campaign payload. Any
problem is answered with 422, `error.details` prefixed `segment.` or `campaign.`, and nothing reaches Netcore.

Reuse example:

```json
{
  "channel": "whatsapp",
  "segment": {"mode": "reuse", "segment_id": "5f0c9a1e2b3d4c5e6f708192a3b4c5d6", "list_name": "Diwali 2026 high value",
              "list_id": "1234"},
  "campaign": {"campaign_name": "Diwali WA 2", "waba": "...", "business_number": "...", "tags": ["..."],
               "audience": {"exclude_enabled": false}, "content": {"template_name": "..."},
               "schedule": {"type": "send_later", "date": "2026-12-31", "time": "16:00", "timezone": "Asia/Kolkata"}}
}
```

The job's `operation` is `workflow_<channel>`. Besides `result`, it has `workflow`: the current `phase` and one record
per phase, updated as the job runs. Show progress from [`progress`](#progress-live-stages-for-the-progress-display),
which has the stages of both phases; `workflow` holds the detail of each phase. The final
`result` has `segment` (list name and ID, upload request ID, `upload_accepted`, `contact_processing: "not_verified"`,
source CSV identity, `segment_id`), `campaign` (engine, fallback, last verified stage, campaign ID, draft
verification, `published: false`), `mutations` (what this job saved, per phase), `failure` and `reconciliation`.

| `status` | Meaning | Your site should |
|---|---|---|
| `succeeded` | the list is ready, and the campaign's Preview was verified | show success |
| `failed` | nothing of this job exists in Netcore (`error.phase` says where it stopped; for example `error.code` `s3_download_failed` or `csv_invalid`) | fix the input; submit again with a new Idempotency-Key |
| `partial` | the list was created and is reusable; the campaign failed and saved nothing | offer a new attempt that **reuses** `result.segment.segment_id` with a new Idempotency-Key; never create the list again |
| `needs_reconciliation` | one of the phases may have saved something (`result.reconciliation.phases`) | show "needs a person"; never resubmit |

Campaign-only requests are unchanged. A campaign or list name cannot be used by a campaign-only and a combined
request at the same time; the second is refused with 409.

## Following a job

```bash
curl -s http://127.0.0.1:8090/jobs/<job_id> -H "Authorization: Bearer $KEY"
```

Poll every 5 seconds while `status` is `running`, every 15 seconds while it is `queued`, and stop when `finished` is
`true`. Allow up to an hour: a job waits for the jobs before it, the script may take a few minutes, and an agent fallback
up to 30 minutes more. There is no endpoint to list or cancel jobs. Every response has a [`progress`](#progress-live-stages-for-the-progress-display)
object for a progress display.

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
| `partial` | true | combined requests only: the list exists, the campaign saved nothing | see [combined request](#combined-request-segment-and-campaign-in-one-job) |

In validate mode (`execution_mode: "validate"`) a job only checks the payload: it ends `succeeded` with
`result.outcome: "validated_only"`, and nothing happens in Netcore. Treat only `"preview_verified"` and
`"upload_submitted"` as real success.

`needs_reconciliation` is closed by an operator after looking in Netcore; `resolution` then holds their decision and
note, and `status` becomes `failed` or `succeeded`. Keep polling such jobs occasionally, or show them as open.

### `progress`: live stages for the progress display

Every `GET /jobs/{job_id}` response has `progress`. It is written by the service while the job runs, at most about once a
second and only when something changed, so polling more often than every few seconds shows nothing new. Its fields
are added to the existing response: nothing else in the response changed.

| Field | Meaning |
|---|---|
| `state` | what to show; the table below |
| `draft_ready` | `true` only when the campaign draft was created **and** its Preview was verified against the request |
| `published` | always `false`: the service never publishes, sends or schedules |
| `phase` | `segment` or `campaign` (null before the first engine starts) |
| `current_stage` | the stage running now, or null (between stages, when finished, or before the engine has reported) |
| `last_verified_stage` | the furthest stage the running attempt has verified, or that the job verified overall when it ended |
| `engine` | `script` (the deterministic automation) or `agent` (the AI fallback), whichever runs or ran last |
| `attempt` | the number of the latest execution attempt in this job, from 1 (0 while queued) |
| `stage_reporting` | `live`: stages change while the engine runs (script and AI agent alike). `on_completion`: this attempt's stages arrive only when it ends (an agent that has not reported yet, or an older agent) |
| `fallback` | `{"invoked": true/false, "reason": "..."}` for the current phase; `reason` is null until the decision is made |
| `stages` | the stages of this kind of job, in order, each `{name, status, updated_at}`; null for jobs older than this field |
| `attempts` | one entry per engine run: `attempt`, `phase`, `engine`, `status`, `stage_reporting`, `reason` (why the agent ran), `started_at`, `finished_at`, `last_verified_stage` (set when the attempt ends); `restarts` when the agent started its browser again; `login_confirmed_by: "operator"` when a person confirmed the sign-in (never on API jobs, which sign in autonomously) |
| `updated_at` | when progress last changed |

**`state`**

| `state` | Job `status` | Show |
|---|---|---|
| `queued` | `queued` | waiting for earlier jobs |
| `in_progress` | `running` | the stages; the engine; "AI agent" when `engine` is `agent` |
| `draft_ready` | `succeeded` | the draft was created and its Preview verified; a person publishes it in Netcore |
| `segment_ready` | `succeeded` | segment jobs: Netcore accepted the upload |
| `validated` | `succeeded` | validate mode: the request is valid, nothing was done in Netcore |
| `completed` | `succeeded` | an operator closed a reconciliation as succeeded; no verified Preview is claimed |
| `partial` | `partial` | combined jobs: the segment exists and can be reused, the campaign saved nothing |
| `failed` | `failed` | nothing was saved in Netcore; the user may correct and resubmit with a new key |
| `reconciliation_required` | `needs_reconciliation` | something may exist in Netcore; a person must look. Never resubmit |
| `cancelled` | `cancelled` | never started |

`queued`, `in_progress` are the only states that change by themselves. `reconciliation_required` changes when an operator
closes the job.

**Stages.** The same names for WhatsApp, SMS and RCS:

| Job | Stages, in order |
|---|---|
| campaign only | `validation`, `login`, `setup`, `audience`, `content`, `schedule`, `preview_verified`, `draft_completed` |
| combined | `validation`, `segment`, `segment_upload_accepted`, then the campaign stages from `login` |
| segment | `validation`, `segment`, `segment_upload_accepted` |

| Stage | Completed when |
|---|---|
| `validation` | the request passed validation (when the job was accepted) |
| `segment` | the list was created and verified in Netcore, or an existing segment's reference was verified (reuse) |
| `segment_upload_accepted` | Netcore accepted the CSV upload, or the reused segment's upload had been accepted earlier |
| `login` | the signed-in Campaigns page was verified |
| `setup`, `audience`, `content`, `schedule` | every field of that page was read back and matched the request |
| `preview_verified` | the Preview page was compared with the request and matched |
| `draft_completed` | the job's final, verified result says the draft is saved and verified (`draft_ready: true`) |

Stage `status`:

| `status` | Meaning |
|---|---|
| `pending` | not started (in this attempt) |
| `running` | started, not yet verified |
| `completed` | verified. Starting a stage, or reaching its page, never makes it completed |
| `failed` | the job stopped in this stage and Netcore holds nothing from it |
| `uncertain` | the job stopped in this stage and Netcore may hold part of it: the job needs reconciliation |
| `skipped` | never reached, because the job ended (failure, validate mode, or a stop) |

**Script and AI agent.** The script runs first. If it fails before saving anything, and the agent fallback is enabled, the
AI agent starts in a fresh browser from Login: a new entry in `attempts`, `engine: "agent"`, `fallback.invoked: true`
with its `reason`. The campaign stages start again from `pending`: what the script verified is not counted for the
agent (it stays in `attempts[0].last_verified_stage`). A segment completed earlier in the job stays completed.

The agent reports its stages live, exactly like the script: the same stage names, the same statuses, the same fields.
Its attempt shows `stage_reporting: "on_completion"` for the first moments, until its first report arrives, and then
`"live"`. If the agent starts its browser again inside the same attempt (after a safe stop), the stages of the phase go
back to `pending` and `restarts` counts it: progress can move backwards, and the display should follow it.

What "completed" means does not depend on the engine: a stage is completed only when an independent check confirmed it.

| Stage | Script | AI agent |
|---|---|---|
| `login` | the signed-in Campaigns page was verified | the independent sign-in check (two observations of the tenant) passed |
| `setup` to `schedule` | every field read back and matched | the agent's independent Observer read every required field of the page before moving on, and saw the next page |
| `preview_verified` | Preview compared with the request | the Observer's Preview check passed |
| `segment` | the list was created and verified | the list's creation was confirmed by Netcore's answer and the page |

The agent's own statements, its clicks, reaching a page, and its Teacher (which reviews a run afterwards) never complete
a stage. And whatever the live reports said, the engine's final result decides: a stage it does not confirm is
not left `completed`, and `draft_ready` comes only from the final result.

The AI agent while it fills Content, after the script failed in Audience (a real response from the offline test
harness, `progress` only):

```json
{
  "state": "in_progress", "draft_ready": false, "published": false, "phase": "campaign",
  "current_stage": "content", "last_verified_stage": "audience", "engine": "agent", "attempt": 2,
  "stage_reporting": "live", "fallback": {"invoked": true, "reason": "script_failed_before_saving"},
  "stages": [
    {"name": "validation", "status": "completed", "updated_at": "2026-12-16T06:40:04.506+00:00"},
    {"name": "login", "status": "completed", "updated_at": "2026-12-16T06:40:05.721+00:00"},
    {"name": "setup", "status": "completed", "updated_at": "2026-12-16T06:40:05.721+00:00"},
    {"name": "audience", "status": "completed", "updated_at": "2026-12-16T06:40:05.721+00:00"},
    {"name": "content", "status": "running", "updated_at": "2026-12-16T06:40:05.721+00:00"},
    {"name": "schedule", "status": "pending", "updated_at": "2026-12-16T06:40:04.506+00:00"},
    {"name": "preview_verified", "status": "pending", "updated_at": "2026-12-16T06:40:04.506+00:00"},
    {"name": "draft_completed", "status": "pending", "updated_at": "2026-12-16T06:40:04.506+00:00"}
  ],
  "attempts": [
    {"attempt": 1, "phase": "campaign", "engine": "script", "status": "failed", "stage_reporting": "live", "reason": null, "started_at": "2026-12-16T06:40:04.508+00:00", "finished_at": "2026-12-16T06:40:04.713+00:00", "last_verified_stage": "setup"},
    {"attempt": 2, "phase": "campaign", "engine": "agent", "status": "running", "stage_reporting": "live", "reason": "script_failed_before_saving", "started_at": "2026-12-16T06:40:04.717+00:00", "finished_at": null, "last_verified_stage": null}
  ],
  "updated_at": "2026-12-16T06:40:05.721+00:00"
}
```

The same agent after starting its browser again: Login verified anew, Setup running, the rest back to `pending`, and
`"restarts": 1` on its attempt:

```json
"current_stage": "setup", "last_verified_stage": "login", "engine": "agent", "attempt": 2, "stage_reporting": "live",
"attempts": [
  {"attempt": 1, "phase": "campaign", "engine": "script", "status": "failed", "last_verified_stage": "setup", "...": "..."},
  {"attempt": 2, "phase": "campaign", "engine": "agent", "status": "running", "stage_reporting": "live",
   "reason": "script_failed_before_saving", "restarts": 1, "...": "..."}
]
```

**Examples.** Real responses from the offline test harness (fake engines, so the times are a few milliseconds apart).

A combined WhatsApp job while the script fills Content, complete:

```json
{
  "job_id": "fdf73886e8a94d3fbd579aad69eb52a6",
  "operation": "workflow_whatsapp",
  "execution_mode": "live",
  "status": "running",
  "finished": false,
  "requires_reconciliation": false,
  "created_at": "2026-12-16T05:53:00.485+00:00",
  "started_at": "2026-12-16T05:53:00.489+00:00",
  "finished_at": null,
  "payload_sha256": "466ab0071272495ddff0c4865e3ee065cd4eb02417baa019a4a3f2dadfd7866a",
  "result": null,
  "error": null,
  "resolution": null,
  "workflow": {
    "channel": "whatsapp", "segment_mode": "create", "segment_id": "7dea351aa1084b13951dbb403ac28941",
    "phase": "campaign", "updated_at": "2026-12-16T05:53:00.700+00:00",
    "phases": {
      "segment": {"status": "succeeded", "mode": "create", "list_name": "Flow list", "list_id": "77",
                  "upload_accepted": true, "saved_in_netcore": "created", "...": "as in the combined request section"},
      "campaign": {"status": "running", "channel": "whatsapp", "campaign_name": "Flow campaign",
                   "list_name": "Flow list", "engine": "script", "started_at": "2026-12-16T05:53:00.699+00:00",
                   "updated_at": "2026-12-16T05:53:00.700+00:00"}
    }
  },
  "progress": {
    "state": "in_progress",
    "draft_ready": false,
    "published": false,
    "phase": "campaign",
    "current_stage": "content",
    "last_verified_stage": "audience",
    "engine": "script",
    "attempt": 2,
    "stage_reporting": "live",
    "fallback": {"invoked": false, "reason": null},
    "stages": [
      {"name": "validation", "status": "completed", "updated_at": "2026-12-16T05:53:00.489+00:00"},
      {"name": "segment", "status": "completed", "updated_at": "2026-12-16T05:53:00.695+00:00"},
      {"name": "segment_upload_accepted", "status": "completed", "updated_at": "2026-12-16T05:53:00.696+00:00"},
      {"name": "login", "status": "completed", "updated_at": "2026-12-16T05:53:01.706+00:00"},
      {"name": "setup", "status": "completed", "updated_at": "2026-12-16T05:53:01.706+00:00"},
      {"name": "audience", "status": "completed", "updated_at": "2026-12-16T05:53:01.706+00:00"},
      {"name": "content", "status": "running", "updated_at": "2026-12-16T05:53:01.706+00:00"},
      {"name": "schedule", "status": "pending", "updated_at": "2026-12-16T05:53:00.489+00:00"},
      {"name": "preview_verified", "status": "pending", "updated_at": "2026-12-16T05:53:00.489+00:00"},
      {"name": "draft_completed", "status": "pending", "updated_at": "2026-12-16T05:53:00.489+00:00"}
    ],
    "attempts": [
      {"attempt": 1, "phase": "segment", "engine": "script", "status": "succeeded", "stage_reporting": "live", "reason": null, "started_at": "2026-12-16T05:53:00.492+00:00", "finished_at": "2026-12-16T05:53:00.696+00:00", "last_verified_stage": "segment_upload_accepted"},
      {"attempt": 2, "phase": "campaign", "engine": "script", "status": "running", "stage_reporting": "live", "reason": null, "started_at": "2026-12-16T05:53:00.701+00:00", "finished_at": null, "last_verified_stage": null}
    ],
    "updated_at": "2026-12-16T05:53:01.706+00:00"
  }
}
```

The same job when it ended (`status: "succeeded"`, `result.outcome: "preview_verified"`), `progress` only:

```json
{
  "state": "draft_ready", "draft_ready": true, "published": false, "phase": "campaign",
  "current_stage": null, "last_verified_stage": "draft_completed", "engine": "script", "attempt": 2,
  "stage_reporting": "live", "fallback": {"invoked": false, "reason": null},
  "stages": [
    {"name": "validation", "status": "completed", "updated_at": "2026-12-16T05:53:00.489+00:00"},
    {"name": "segment", "status": "completed", "updated_at": "2026-12-16T05:53:00.695+00:00"},
    {"name": "segment_upload_accepted", "status": "completed", "updated_at": "2026-12-16T05:53:00.696+00:00"},
    {"name": "login", "status": "completed", "updated_at": "2026-12-16T05:53:01.706+00:00"},
    {"name": "setup", "status": "completed", "updated_at": "2026-12-16T05:53:01.706+00:00"},
    {"name": "audience", "status": "completed", "updated_at": "2026-12-16T05:53:01.706+00:00"},
    {"name": "content", "status": "completed", "updated_at": "2026-12-16T05:53:01.908+00:00"},
    {"name": "schedule", "status": "completed", "updated_at": "2026-12-16T05:53:01.908+00:00"},
    {"name": "preview_verified", "status": "completed", "updated_at": "2026-12-16T05:53:01.908+00:00"},
    {"name": "draft_completed", "status": "completed", "updated_at": "2026-12-16T05:53:01.911+00:00"}
  ],
  "attempts": [
    {"attempt": 1, "phase": "segment", "engine": "script", "status": "succeeded", "stage_reporting": "live", "reason": null, "started_at": "2026-12-16T05:53:00.492+00:00", "finished_at": "2026-12-16T05:53:00.696+00:00", "last_verified_stage": "segment_upload_accepted"},
    {"attempt": 2, "phase": "campaign", "engine": "script", "status": "succeeded", "stage_reporting": "live", "reason": null, "started_at": "2026-12-16T05:53:00.701+00:00", "finished_at": "2026-12-16T05:53:01.909+00:00", "last_verified_stage": "preview_verified"}
  ],
  "updated_at": "2026-12-16T05:53:01.911+00:00"
}
```

An SMS campaign whose script failed in Audience before saving anything, finished by an AI agent that sent no live
reports (`status: "succeeded"`; stages filled in from its result, hence `on_completion`):

```json
{
  "state": "draft_ready", "draft_ready": true, "published": false, "phase": "campaign",
  "current_stage": null, "last_verified_stage": "draft_completed", "engine": "agent", "attempt": 2,
  "stage_reporting": "on_completion", "fallback": {"invoked": true, "reason": "script_failed_before_saving"},
  "stages": [
    {"name": "validation", "status": "completed", "updated_at": "2026-12-16T05:53:02.801+00:00"},
    {"name": "login", "status": "completed", "updated_at": "2026-12-16T05:53:03.214+00:00"},
    {"name": "setup", "status": "completed", "updated_at": "2026-12-16T05:53:03.214+00:00"},
    {"name": "audience", "status": "completed", "updated_at": "2026-12-16T05:53:03.214+00:00"},
    {"name": "content", "status": "completed", "updated_at": "2026-12-16T05:53:03.214+00:00"},
    {"name": "schedule", "status": "completed", "updated_at": "2026-12-16T05:53:03.214+00:00"},
    {"name": "preview_verified", "status": "completed", "updated_at": "2026-12-16T05:53:03.214+00:00"},
    {"name": "draft_completed", "status": "completed", "updated_at": "2026-12-16T05:53:03.215+00:00"}
  ],
  "attempts": [
    {"attempt": 1, "phase": "campaign", "engine": "script", "status": "failed", "stage_reporting": "live", "reason": null, "started_at": "2026-12-16T05:53:02.802+00:00", "finished_at": "2026-12-16T05:53:03.007+00:00", "last_verified_stage": "setup"},
    {"attempt": 2, "phase": "campaign", "engine": "agent", "status": "succeeded", "stage_reporting": "on_completion", "reason": "script_failed_before_saving", "started_at": "2026-12-16T05:53:03.011+00:00", "finished_at": "2026-12-16T05:53:03.214+00:00", "last_verified_stage": "preview_verified"}
  ],
  "updated_at": "2026-12-16T05:53:03.215+00:00"
}
```

A combined job whose segment was created and whose campaign failed in Audience with nothing saved (`status: "partial"`;
no fallback enabled):

```json
{
  "state": "partial", "draft_ready": false, "published": false, "phase": "campaign",
  "current_stage": null, "last_verified_stage": "setup", "engine": "script", "attempt": 2,
  "stage_reporting": "live", "fallback": {"invoked": false, "reason": null},
  "stages": [
    {"name": "validation", "status": "completed", "updated_at": "2026-12-16T05:53:02.044+00:00"},
    {"name": "segment", "status": "completed", "updated_at": "2026-12-16T05:53:02.250+00:00"},
    {"name": "segment_upload_accepted", "status": "completed", "updated_at": "2026-12-16T05:53:02.251+00:00"},
    {"name": "login", "status": "completed", "updated_at": "2026-12-16T05:53:02.458+00:00"},
    {"name": "setup", "status": "completed", "updated_at": "2026-12-16T05:53:02.459+00:00"},
    {"name": "audience", "status": "failed", "updated_at": "2026-12-16T05:53:02.460+00:00"},
    {"name": "content", "status": "skipped", "updated_at": "2026-12-16T05:53:02.044+00:00"},
    {"name": "schedule", "status": "skipped", "updated_at": "2026-12-16T05:53:02.044+00:00"},
    {"name": "preview_verified", "status": "skipped", "updated_at": "2026-12-16T05:53:02.044+00:00"},
    {"name": "draft_completed", "status": "skipped", "updated_at": "2026-12-16T05:53:02.044+00:00"}
  ],
  "attempts": [
    {"attempt": 1, "phase": "segment", "engine": "script", "status": "succeeded", "stage_reporting": "live", "reason": null, "started_at": "2026-12-16T05:53:02.047+00:00", "finished_at": "2026-12-16T05:53:02.251+00:00", "last_verified_stage": "segment_upload_accepted"},
    {"attempt": 2, "phase": "campaign", "engine": "script", "status": "failed", "stage_reporting": "live", "reason": null, "started_at": "2026-12-16T05:53:02.256+00:00", "finished_at": "2026-12-16T05:53:02.460+00:00", "last_verified_stage": "setup"}
  ],
  "updated_at": "2026-12-16T05:53:02.462+00:00"
}
```

An SMS campaign that failed in Audience after something may have been saved (`status: "needs_reconciliation"`):

```json
{
  "state": "reconciliation_required", "draft_ready": false, "published": false, "phase": "campaign",
  "current_stage": null, "last_verified_stage": "setup", "engine": "script", "attempt": 1,
  "stage_reporting": "live", "fallback": {"invoked": false, "reason": null},
  "stages": [
    {"name": "validation", "status": "completed", "updated_at": "2026-12-16T05:53:02.528+00:00"},
    {"name": "login", "status": "completed", "updated_at": "2026-12-16T05:53:02.732+00:00"},
    {"name": "setup", "status": "completed", "updated_at": "2026-12-16T05:53:02.732+00:00"},
    {"name": "audience", "status": "uncertain", "updated_at": "2026-12-16T05:53:02.733+00:00"},
    {"name": "content", "status": "skipped", "updated_at": "2026-12-16T05:53:02.528+00:00"},
    {"name": "schedule", "status": "skipped", "updated_at": "2026-12-16T05:53:02.528+00:00"},
    {"name": "preview_verified", "status": "skipped", "updated_at": "2026-12-16T05:53:02.528+00:00"},
    {"name": "draft_completed", "status": "skipped", "updated_at": "2026-12-16T05:53:02.528+00:00"}
  ],
  "attempts": [
    {"attempt": 1, "phase": "campaign", "engine": "script", "status": "needs_reconciliation", "stage_reporting": "live", "reason": null, "started_at": "2026-12-16T05:53:02.529+00:00", "finished_at": "2026-12-16T05:53:02.733+00:00", "last_verified_stage": "setup"}
  ],
  "updated_at": "2026-12-16T05:53:02.734+00:00"
}
```

If the service stops in the middle of a job, the job becomes `needs_reconciliation` and its progress keeps every stage
verified before the stop. The stage that was running becomes `uncertain` (`failed` in validate mode), later stages
become `skipped`, and the attempt's `status` becomes `interrupted`.

**Building the display**

1. Draw `progress.stages` in order. Do not hard-code the list: it depends on the job kind.
2. While `state` is `in_progress`, highlight `current_stage` and show `engine` ("Automation" or "AI agent").
   When `fallback.invoked` is true, say that the AI agent took over and that the campaign steps restart. Treat both
   engines the same way otherwise; when `current_stage` is null, show "working".
3. Show success only when `draft_ready` is `true`. A completed `schedule` or `preview_verified` stage is not success
   by itself.
4. Decide what the user may do from `state` (the table above), never from stage names or `error.message`.
5. Stop polling when `finished` is `true`, except for `reconciliation_required`: poll that every few minutes, or show it
   as open.

### `result` when it succeeded

- Campaigns: `outcome: "preview_verified"`, `published: false`. `campaign_id` is set only when two sources agree;
  otherwise the ID seen is in `observed_campaign_id`. `name_matched_at_preview` says whether Preview showed the exact
  name. The campaign is a **draft** in Netcore: publishing it is done by a person in Netcore.
- Segment: `outcome: "upload_submitted"`, `list_id`, `upload_request_id`, `csv_rows`, `warnings`, `segment_id` (to reuse
  the list in a combined request; live mode only), and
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
| 409 | `name_already_submitted` | another job uses this campaign or list name (`error.message` names the field), or a list of that name was already made; `error.job_id` is that job |
| 413 | `body_too_large` | over 64 KiB |
| 422 | `invalid_payload` | `error.details` lists each field and what is wrong (including a disallowed `s3_uri`) |
| 503 | `queue_full`, `validator_unavailable` | try again later, with the same Idempotency-Key |
| 500 | `internal_error` | try again with the same Idempotency-Key |

`GET /health` (no key) answers 200 `{"status": "ok", "worker": "running", "execution_mode": "live"}` while the worker
runs, and 503 otherwise.

## Rules for the website

- Never send a request again with a new Idempotency-Key just because a job is slow; poll the existing job.
- Never resubmit a `needs_reconciliation` job.
- After a `partial` combined job, reuse its segment; do not create the list again.
- Do not let two requests create the same campaign or list name; the service refuses the second (409).
- Show `error.message` and `error.stage` to users as diagnostic text; do not parse `message` for logic. Use `status`,
  `finished`, `progress.state`, `progress.draft_ready`, `result.outcome` and `result.execution.category`.
- `progress` is for display. A draft exists and is verified only when `progress.draft_ready` is `true`.
- The service never publishes, sends or activates anything; a person does that in Netcore.
- The API returns no customer data, credentials or file paths, but campaign names and IDs are business data: keep the
  responses on the internal site.
