# Combined segment and campaign workflow

One request to a campaign endpoint creates (or reuses) a Netcore list and then configures a campaign for it, up to a
verified Preview. The caller gets one job ID. Status on 2026-12-15: **implemented and tested offline only**. No live
Netcore run has used it, and it is not deployed.

Sources: `service/combined.py` (request to engine payloads), `service/workflow.py` (the phases),
`service/store.py` (the `workflows`, `phases` and `segments` tables), tests in `service/tests/test_workflow.py`.
For callers: [INTEGRATION.md](INTEGRATION.md#combined-request-segment-and-campaign-in-one-job).

## How it runs

```text
POST /make_campaign_<channel>  {channel, segment, campaign}
  │  checked before the job exists: the combined form, the segment payload and the campaign payload, each by its
  │  own engine's validator; a reused segment against the registry; names against all live jobs
  ▼
parent job  workflow_<channel>                                     jobs/<job_id>/
  ├─ segment phase   create: run_segment.py (S3 download, CSV check, list, upload)   segment/   (as /make_segment)
  │                  reuse:  registry check only, no browser
  │      upload not accepted ─▶ stop (failed or needs_reconciliation); the campaign never starts
  ├─ campaign phase  run.py --stop-after preview, then the agent if eligible         campaign/  (as /make_campaign_*)
  └─ one final status and a combined result
```

- Both phases use the adapter the worker already had: the script, and with `NETCORE_AGENT_FALLBACK` the agent
  fallback, by its unchanged rules. Each phase gets an ordinary segment or campaign job with its own payload, its
  own `payload_sha256` and its own folder. The parent's ID is kept, so every engine record names the parent job.
- The campaign payload is the request's `campaign` with `channel` added and `audience.include` set to exactly the
  segment's `list_name`. `audience.type` defaults to the channel's Netcore label. Every other field (tags, exclusions,
  template and content, analytics, WhatsApp delivery controls, schedule, RCS TTL) is passed on unchanged.
- The segment payload is the request's `segment` without `mode`, with `operation: create_list_bulk_upload` added.
- The worker regenerates both payloads from the stored request (`combined.encode` is deterministic), so the engines get
  exactly what was validated.
- Segment and campaign run in separate browsers, as the two engines always have.

## Segment reuse

Only a list in the service's **segment registry** may be reused. A list is registered when Netcore accepted its
upload in live mode, by a combined job or by `POST /make_segment`, whose result now also carries `segment_id`. The registry
records the list name and ID, the upload request ID and state, `contact_processing: not_verified`, the source CSV's
identity (SHA-256 of the `s3_uri`, the object's SHA-256, ETag, version and size, and the row count) and the job that
made it.

A reuse request names the segment by `segment_id` **and** repeats its `list_name` and `list_id`. All three must match the
registry, the upload must have been accepted, and the list ID must be known. Then the campaign runs for that list. A name
alone is never enough, and a list made outside the service cannot be reused yet. In validate mode a reference that the
registry does not know is accepted as `reference_check: "not_checked_in_validate_mode"`, because a validate-mode
service makes no segments.

## Job status

| `status` | When | Names |
|---|---|---|
| `succeeded` | Upload accepted, or segment reused, **and** campaign Preview verified | campaign and list held |
| `failed` | Nothing of this job exists in Netcore: the segment failed before any mutation, or the segment was reused and the campaign proved that it saved nothing | both free |
| `partial` | This job created the segment, and the campaign certainly saved nothing | list held (registry); campaign name free |
| `needs_reconciliation` | Either phase may have saved something that nobody verified | both held |

`partial` is new and appears only on combined jobs. Its segment is reusable: an explicitly authorized new request
reuses it by `segment_id` with a new Idempotency-Key. The service never retries by itself.

## Failure handling

| Case | Segment phase | Campaign phase | Job | `error.code` |
|---|---|---|---|---|
| Invalid combined payload | — | — | refused with 422; no job | `invalid_payload` |
| S3 download failure | `failed` | `skipped` | `failed` | `s3_download_failed` |
| CSV fails validation | `failed` | `skipped` | `failed` | `csv_invalid` |
| List name already in Netcore | `failed` | `skipped` | `failed` | `list_name_in_use` |
| Other segment failure, nothing saved | `failed` | `skipped` | `failed` | `segment_failed_before_mutation` |
| List created, upload not submitted | `needs_reconciliation` | `skipped` | `needs_reconciliation` | `list_created_upload_failed` |
| Upload outcome uncertain | `needs_reconciliation` | `skipped` | `needs_reconciliation` | `segment_outcome_uncertain` |
| Reused segment no longer matches the registry | `failed` | `skipped` | `failed` | `segment_reference_invalid` |
| Segment fine; campaign script fails before saving; fallback off or not eligible | `succeeded` | `failed` | `partial` (reuse: `failed`) | the engine's |
| Same, fallback eligible | `succeeded` | the agent runs in a fresh browser | by the agent's outcome | — |
| Campaign failure after a draft may have been saved | `succeeded` | `needs_reconciliation` | `needs_reconciliation` | the engine's |
| Campaign Preview verified | `succeeded` / `reused` | `succeeded` | `succeeded` | — |
| Service stops between the phases | `succeeded` | `skipped` | `partial` (reuse: `failed`) | `service_stopped` |
| Service stops, or times out, during a phase | as the engine reports | | `needs_reconciliation` | `service_stopped`, `timeout` |
| Worker restarts during a job | running phase becomes `interrupted` | | `needs_reconciliation`; never run again | `service_interrupted` |

`error.phase` names the phase that stopped the job. The engine's own detail (`stage`, `op`, `step`, `classification`)
is kept beside it.

**Fallback eligibility is per phase.** The campaign's fallback decision is made by `service/fallback.py` from the
campaign engine's own result, exactly as for a campaign-only job. A list created earlier in the same job does not make the
campaign ineligible. Likewise, a clean campaign failure never makes the job `failed` when its segment exists: the job is
then `partial`, and `result.mutations.segment` says `created`.

**Sign-ins.** The per-job limit of two credential submissions (`service/config.py` `MAX_SUBMISSIONS`) applies to each
phase. A combined job therefore signs in at least twice (segment and campaign), and at most four times if both phases
use the agent fallback.

## Workflow state

`GET /jobs/{job_id}` of a combined job has `workflow`, read from the store at every poll:

```json
"workflow": {
  "channel": "whatsapp",
  "segment_mode": "create",
  "segment_id": "5f0c…",
  "phase": "campaign",
  "updated_at": "…",
  "phases": {
    "segment":  {"status": "succeeded", "mode": "create", "list_name": "…", "list_id": "…", "upload_request_id": "…",
                 "upload_accepted": true, "contact_processing": "not_verified", "source": {…}, "engine": "script",
                 "saved_in_netcore": "created", "started_at": "…", "finished_at": "…", "error": null, "updated_at": "…"},
    "campaign": {"status": "running", "campaign_name": "…", "list_name": "…", "engine": "script", "started_at": "…",
                 "updated_at": "…"}
  }
}
```

`workflow.phase` moves through `validation`, `segment`, `segment_upload_accepted`, `campaign`, and ends at
`draft_completed` (live success) or `validated_only` (validate mode). After a failure it stays at the phase that stopped.
The stage-by-stage view is `progress` (every job, docs/INTEGRATION.md "progress"): Validation, Segment, Segment upload
accepted, Login, Setup, Audience, Content, Schedule, Preview verified, Draft completed, each `pending`, `running`,
`completed`, `failed`, `uncertain` or `skipped`, written while the job runs (service/progress.py).

Phase `status`: `pending`, `running`, `succeeded`, `reused`, `validated`, `failed`, `needs_reconciliation`, `skipped`,
`interrupted`.

The final `result` of a combined job:

| Field | Meaning |
|---|---|
| `outcome` | `preview_verified`, `validated_only` or `not_completed` |
| `published` | always `false` |
| `segment` | the segment phase record (above), with `segment_id` when registered |
| `campaign` | the campaign record: `engine`, `fallback`, `last_verified_stage`, `campaign_id`, `campaign_id_verification`, `observed_campaign_id`, `name_matched_at_preview`, `draft_state`, `draft_verified`, `published`, `browser_attempts`, `execution` (as for a campaign-only job), timestamps, `error` |
| `mutations` | `{"segment": created \| list_created \| possible \| none, "campaign": draft_saved \| saved \| possible \| none}`: what **this job** saved, per phase |
| `failure` | `{phase, code, message}`, or null |
| `reconciliation` | `{required, phases}`: which phase a person must check |

## Decisions

- **Same endpoints, told apart by shape.** A body with `segment` or `campaign` is combined; any other body is the
  campaign-only payload, handled exactly as before. Combined jobs are stored as `workflow_<channel>`, so they can never
  reach an engine unwrapped, and the fallback setting, which names `campaign_<channel>`, applies to their campaign
  phase only.
- **The engines and their payload contracts are unchanged.** The workflow only generates their payloads.
- **Names are one namespace.** A campaign name is held across `campaign_<channel>` and `workflow_<channel>`, and a
  list name across `/make_segment`, combined create requests and the registry. The checks run in the job insert's
  write transaction.
- **The audience is the segment.** `audience.include` is refused in a combined request so that the audience is exactly
  the list the job made or reused. Exclusions are kept.
- **No automatic replay, deletion or re-upload.** A restarted worker marks the job, and its running phase, for
  reconciliation. Nothing deletes or re-uploads into a list.
- **One parent job, phase rows beside it.** The `jobs` table is unchanged. `workflows` and `phases` hold the
  progress, so tomorrow's live stage reporting only writes to the campaign phase row.

## Limitations

- Offline evidence only. The fake engines prove the orchestration, not Netcore's behaviour.
- **Not verified live:** whether a list is selectable in the campaign's Audience dropdown right after its upload is
  accepted. If it is not, the campaign fails before saving in Audience, and the job ends `partial` with a reusable
  segment.
- Stages are reported live for the script and the AI agent ([API.md](API.md#progress)); agent reporting is tested
  offline only.
- An operator cannot register a list that was made outside the service, or one confirmed during reconciliation.
  Until a command for that exists, such a list cannot be reused.
- The schedule is checked when the request is accepted. If it passes while the segment phase runs, the campaign fails
  cleanly and the job ends `partial`.
- More sign-ins per job than a campaign-only job, as described under Sign-ins above.
