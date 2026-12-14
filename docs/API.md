# Automation API

Accepts requests to create Netcore lists and campaigns, and runs them one at a time with the deterministic script engine.

Status on 2026-12-11: **deployed and accepted live** on all four POST endpoints ([acceptance](#live-acceptance-2026-12-11)).
The script engine, the segment module and this API are frozen as the working baseline. Google Analytics fields and the
agent fallback ([FALLBACK.md](FALLBACK.md)) were added after that. The fallback's orchestration is verified live in an
isolated test project (2026-12-14); it is not deployed, and no agent run has yet succeeded. Status:
[HANDOVER.md](HANDOVER.md).

## How it works

```text
request ─▶ api container ─▶ job in SQLite ─▶ worker container ─▶ run.py / run_segment.py ─▶ result ─▶ GET /jobs/{id}
           checks key and payload            one job at a time     headed Chromium under Xvfb
```

Two containers from one image share one data volume. `api` has no Netcore credentials and no browser. `worker` has no
open port, which the viewer also requires: it refuses to start where a TCP port is open. A lock on the data volume
keeps a second worker from running.

The worker talks to the engine through `ExecutionAdapter` (`service/adapters.py`). With the fallback enabled, the adapter
may run the agent after the script ([FALLBACK.md](FALLBACK.md)); the endpoints stay the same, and a live job's result gains
`execution`.

## Endpoints

| Endpoint | Does | Key |
|---|---|---|
| `POST /make_segment` | Creates a list and uploads a CSV from S3 | yes |
| `POST /make_campaign_sms`, `_whatsapp`, `_rcs` | Configures a campaign up to Preview | yes |
| `GET /jobs/{job_id}` | Status and result | yes |
| `GET /health` | 200 while a worker is running, else 503 | no |
| `GET /docs` | Swagger. The page loads its scripts from a public CDN, in your browser. | no |

Headers: `Authorization: Bearer <API key>`, and on every POST an `Idempotency-Key` of your choice (8 to 128 letters,
digits or `. _ : -`). A POST answers **202** with a `job_id`, then poll the job.

| Error | Meaning |
|---|---|
| 400 | Not JSON, or no valid `Idempotency-Key` |
| 401 | Missing or wrong API key |
| 409 | The key was used for another request, or the name is taken by another job (`error.job_id`) |
| 413, 422 | Body over 64 KiB; payload not valid (`error.details` names the fields) |
| 503 | Queue full, or the payload check is unavailable |

## Execution modes

`NETCORE_EXECUTION=validate` is the default: jobs only check the payload, and end with `validated_only`. `live` runs them
against Netcore. Jobs still queued when the mode changes are cancelled. A validate job does not use up its name or its
key for live.

## Job status

| `status` | Meaning | Submit again? |
|---|---|---|
| `queued`, `running` | In progress | no |
| `succeeded` | See below | no; the name is taken |
| `failed` | The engine proved that it saved nothing in Netcore | yes, with a new `Idempotency-Key` |
| `needs_reconciliation` | Something was, or may have been, saved | **no**; a person must look |
| `cancelled` | Never started | yes, with a new `Idempotency-Key` |

Success means exactly this, and no more:

- Campaign: `outcome: preview_verified`, `published: false`. The Preview page was compared with the payload. `campaign_id`
  is set only when two sources agree; otherwise the ID seen is in `observed_campaign_id`.
- Segment: `outcome: upload_submitted`, `contact_processing: not_verified`. Netcore accepted the upload. Whether it
  processed the contacts is not checked.

A campaign result lists `browser_attempts`: each browser's sanitized landing URL, outcome, reason and duration. When
Netcore signs in but shows another page than Campaigns, the engine opens Campaigns by its URL. If that fails it may sign
in again in a fresh browser, inside the same job, up to `NETCORE_MAX_BROWSER_ATTEMPTS` (default 3) and
`NETCORE_MAX_CREDENTIAL_SUBMISSIONS` (default 1, so no fresh browser unless it is raised). A failed sign-in, an unproven
session, CAPTCHA, MFA, another tenant or anything after a campaign action is never retried.

The service itself never runs a job again. A worker that stops, crashes or restarts in the middle of a job leaves it as
`needs_reconciliation`; jobs still queued then run normally.

**Reconciling.** Check Netcore for the list or draft, then close the job:

```bash
$API exec worker netcore-service admin list needs_reconciliation
$API exec worker netcore-service admin resolve <job_id> failed "no draft in Netcore"      # frees the name
$API exec worker netcore-service admin resolve <job_id> succeeded "draft is complete"     # keeps it taken
```

## Payloads

Exactly the engines' own contracts; Swagger shows every field. Examples: `service/examples/`. Their `<placeholders>` are
refused until replaced. Names of tags, lists, templates, senders and accounts must already exist in Netcore.

**Google Analytics** (campaigns, optional): with `google_analytics_tracking: true`, send `utm_source` and `use_case_name`
together. Netcore's form then gets Source = `utm_source`, Campaign = `campaign_name`, Term = `use_case_name` and an empty
Content. Medium keeps the value Netcore shows. If it is still blank on RCS after the bot is selected, `RCS` is filled in when the
field can be edited. Any other blank Medium fails the job in Setup with nothing saved. All five are
verified before leaving Setup. Whether Preview shows them is not confirmed yet; a field it does not show is reported as
not displayed, never as verified there.

Not supported, because the scripts do not support it:

- Campaigns: sending now or recurring, audiences other than lists and segments, creating or editing templates, filling in
  template variables, changing the RCS time to live, other channels, publishing.
- Segments: CSV columns other than `CUSTID, EMAIL, MOBILE, FIRSTNAME`, anonymous contacts, changing the attribute mapping
  (it is checked, not set), adding to an existing list, files over 10 MiB.
- The Netcore tenant is fixed in `engines/script/netcore.py`.

## Deploying

From `/srv/netcore/Netcore_service`. Steps 1 and 2 are needed once.

```bash
# 1. API key
sudo sh -c 'set -e; f=/srv/netcore-private/api-key; test ! -e $f; umask 077; openssl rand -hex 32 > $f; chown 10001:10001 $f; chmod 0400 $f'

# 2. Settings, used by every command below. Replace the prefix with the approved one.
sudo sh -c 'set -e; f=/srv/netcore-private/service.env; test ! -e $f; umask 077
  printf "%s\n" NETCORE_EXECUTION=validate NETCORE_SEGMENT_S3_PREFIXES=s3://bucket/prefix/ > $f'

# 3. Build. It runs the service tests and fails if one fails.
sudo DOCKER_BUILDKIT=1 docker build -t netcore-service:api -f docker/service.Dockerfile .

# 4. Start, in validate mode
API="sudo docker compose --env-file /srv/netcore-private/service.env -f compose.service.yaml"
$API up -d
$API ps
curl -s http://127.0.0.1:8090/health

# 5. Switch to live, after approval
sudo sed -i 's/^NETCORE_EXECUTION=.*/NETCORE_EXECUTION=live/' /srv/netcore-private/service.env
$API up -d
```

Settings are listed at the top of `compose.service.yaml`. Compose refuses to run without
`NETCORE_SEGMENT_S3_PREFIXES`, and the service refuses to start in live mode without a valid one. `$API logs -f worker` follows the worker. `$API down` stops the service and
keeps its data; never add `-v`, which deletes the job store.

**From a laptop:** `ssh -N -L 8090:127.0.0.1:8090 <user>@<host>`, then open <http://127.0.0.1:8090/docs>.

**Watching the browser** (optional, view-only): `tools/netcore-viewer start`, then
`sudo env NETCORE_DISPLAY_DIR=/home/programmer1/browser-runtime/netcore-display docker compose --env-file /srv/netcore-private/service.env -f compose.service.yaml -f compose.service-viewer.yaml up -d`.

## Calling it

```bash
KEY=$(sudo cat /srv/netcore-private/api-key)
curl -s http://127.0.0.1:8090/make_campaign_sms -H "Authorization: Bearer $KEY" -H "Idempotency-Key: sms-diwali-001" \
  -H "Content-Type: application/json" --data-binary @payload.json
curl -s http://127.0.0.1:8090/jobs/<job_id> -H "Authorization: Bearer $KEY"
```

## Live acceptance (2026-12-11)

As reported by the operator. Times are for the whole job. Record IDs are kept out of the repository.

| Endpoint | Result | Time | Evidence |
|---|---|---|---|
| `POST /make_segment` | succeeded | 53.28 s | List created, upload request accepted |
| `POST /make_campaign_sms` | succeeded | 89.46 s | Preview verified, `published: false` |
| `POST /make_campaign_rcs` | succeeded | 88.89 s | Preview verified, `published: false` |
| `POST /make_campaign_whatsapp` | succeeded | 101.08 s | Campaign creation checked by hand in Netcore |

- The segment and SMS runs came before the sign-in recovery image; the segment sign-in did not change with it. The RCS run
  used the recovery image and reached Campaigns in its first browser (15.084 s). It followed a failed RCS job
  (run `20261211-055542`, wrong page after sign-in, nothing saved), which is why recovery exists.
- Also accepted: authentication, idempotency, refusal of invalid payloads, completed jobs surviving restarts, S3 prefix
  restriction.
- In the recovery image, with no network: 102 script and 37 segment tests passed. The image build runs the API tests.
- Script engine source at this checkpoint. A job's result file shows what actually ran, as `engine.source_sha256`:
  `27b2278a6f76933a0e62dd05cda33aff8f6c677e71614185ea0b18d3da13bb29`.

## Limitations

- **Sign-in recovery has not run live.** Opening Campaigns by its URL, and the fresh browser after it, are tested only
  against a fake tenant. The page that caused the failure on 2026-12-11 was not recorded, so its cause is unproven.
- At the default of one credential submission, recovery is only that one navigation; no fresh browser is started.
- `POST /make_segment` signs in without recovery. A wrong page after sign-in fails the job before anything is saved.
- One live run per endpoint says little about reliability. Not tried live: a job interrupted by a restart or timeout, and
  reconciliation.
- What happens to contacts after a segment upload is not checked.
- The S3 prefix restriction applies to `s3_uri` in a request. A request without it uses `NETCORE_SEGMENT_S3_URI` from the
  private settings, unchecked.

- The worker lock covers API jobs only. Do not run `netcore-script`, `netcore-segment` or the agent against Netcore by hand
  while the API is live.
- There is no endpoint to list or cancel jobs.
- Job folders and Playwright traces accumulate on the volumes; traces can hold campaign content. Nothing deletes them yet.
- The API key is shared by all callers, and there is no TLS: keep the port on localhost.
- The worker sees the whole `/srv/netcore-private/.env`, which also holds the agent's OpenAI key.
