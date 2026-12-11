# Script execution result (`run.py --result-file`), schema version 1

Status: in production use by the API; successful live runs on 2026-12-11 ([API.md](API.md#live-acceptance-2026-12-11)).
The uncertain and interrupted outcomes and the sign-in recovery outcomes are tested offline only.

The deterministic script engine writes one JSON document per run when it is given
`--result-file <path>`. The future service controller reads this document. It never parses console
output or `events.jsonl` to decide what happened.

Without `--result-file` the command line behaves exactly as before: same output, same exit codes,
no signal handler.

## Guarantees and limits

- **Atomic.** The document goes to a temporary file in the same directory, is `fsync`ed and renamed
  into place. A reader sees the previous file or the complete new one, never part of one.
- **Written on every path Python handles:** success, invalid input, stage failure, uncertain
  outcome, SIGINT, SIGTERM (only with `--result-file`; handled like Ctrl+C, exit 130) and
  unexpected internal errors (written, then the error is re-raised).
- **Not guaranteed after SIGKILL, OOM kill, container or host failure.** Also not written when the
  `--result-file` directory is missing or unwritable: that is checked before any browser work and
  gives exit 2. The controller must treat a missing or unparsable result as **outcome unknown** and
  reconcile before any other write.
- **Controller signalling:** send SIGTERM to the `run.py` process itself, wait for a grace period
  (at least 30 s), then kill the process group. Killing the group first makes Chromium die before
  Python can record the interruption. SIGTERM is ignored while the result is being written.
- **No payload values or credentials.** The document holds identities (payload SHA-256, campaign
  id), operation and field names, verdicts and the engine's own sanitized reasons.

## Document

```json
{
  "schema": "netcore.script.result",
  "schema_version": 1,
  "engine": {"name": "script", "derived_from": "Scripts_automation@4ee7908",
             "source_sha256": "<digest over files>", "files": {"run.py": "<sha256>", "...": "..."}},
  "run": {"mode": "configure | verify-setup | validate-only", "stop_after": "preview", "entry": "direct",
          "started_at": "<UTC ISO-8601>", "finished_at": "<UTC ISO-8601>"},
  "status": "verified | validated | failed | invalid_input | uncertain | interrupted | internal_error",
  "exit_code": 0,
  "channel": "whatsapp | rcs | sms | null",
  "payload_sha256": "<SHA-256 of the exact payload file bytes> | null",
  "campaign": {
    "id": "<only when verification is 'verified'> | null",
    "verification": "verified | observed | unverified | conflict | unavailable",
    "observed_id": "<seen value when 'observed' or 'unverified'> | null",
    "name_matched_at_preview": true,
    "sources": {
      "after_first_save": {"status": "observed | not_exposed | ambiguous | invalid", "id": null, "query_keys": []},
      "preview_route":    {"status": "...", "id": "...", "query_keys": ["channel", "id"]},
      "preview_row":      {"status": "...", "id": "..."}
    }
  },
  "draft": {"state": "none | saved | possible", "unverified_server_writes": 0,
            "server_writes": [{"op": "setup.next_step", "action": "next_step_click",
                               "dispatch": "dispatched", "verified": true, "boundary_seq": 41}]},
  "progress": {"last_verified_stage": "setup | audience | content | schedule | preview | null",
               "last_verified_op": "schedule.readback", "last_verified_step": "<console step name>",
               "completed_ops": 23},
  "browser_attempts": [{"attempt": 1, "outcome": "landing_unavailable", "reason": "unexpected_landing_page",
                        "landing_url": "<host/path, no query>", "direct_navigation": "failed",
                        "duration_ms": 61000}],
  "failure": null,
  "action_outcome": {"op": "...", "stage": "...", "action": "...", "persistence": "server | form | navigation",
                     "dispatch": "dispatched | uncertain", "verified": true,
                     "boundary_seq": 0, "outcome_seq": 0, "error": null},
  "preview": {"matched": [], "mismatched": [], "unreadable": [], "not_displayed": []},
  "evidence": {"run_id": "20261209-101500", "run_dir": "/opt/netcore/script/runs/20261209-101500",
               "events": "events.jsonl", "trace": "trace.zip | null", "last_seq": 87}
}
```

When the run fails, `failure` is:

```json
{"classification": "before_dispatch | after_dispatch | dispatch_uncertain | outcome_uncertain | interrupted | invalid_input | internal_error",
 "reason": "<sanitized engine text>", "error_type": "StageError", "stage": "audience",
 "op": "audience.include", "step": "<console step name>", "interrupted_by": "SIGINT | SIGTERM (interrupts only)"}
```

## Status and exit code

| `exit_code` | `status` | Meaning |
|---|---|---|
| 0 | `verified` | Configured and verified through `run.stop_after`. For `preview`, the Preview page was compared with the payload. |
| 0 | `validated` | `--validate-only`: payload valid; no browser. |
| 1 | `failed` | A step failed. See `failure.classification` and `draft.state` before any rerun. |
| 2 | `invalid_input` | Payload, `.env` or `--result-file` destination invalid; nothing started. |
| 3 | `uncertain` | A server write (Next Step, Save and Preview) was or may have been dispatched and its result was not verified, or Preview showed conflicting campaign ids. Never retry; reconcile. |
| 130 | `interrupted` | SIGINT or SIGTERM. Check `action_outcome` and `draft`. |
| 1 | `internal_error` | Unexpected engine error (the traceback goes to stderr). Treat as unknown. |

**Exit code change:** a Next Step or Save and Preview click that *raises* now exits 3, not 1. Before
Phase 2B the Playwright timeout escaped and was reported as "browser operation timed out" (exit 1,
"safe to rerun"), although the click may have reached Netcore and saved the draft. Every other exit
code is unchanged.

## Sign-in recovery (`browser_attempts`)

A campaign run verifies the Campaigns page after sign-in by its URL (`.../campaign/unified`), heading and CREATE button.
If only that fails:

1. It requires positive proof of a signed-in session: the application header with its controls, in the approved tenant,
   with no sign-in form or challenge. A blank page is not proof.
2. It opens the Campaigns URL once (a read). `direct_navigation` is `succeeded` or `failed`.
3. If that fails, it closes the browser and signs in again in a fresh one, within two limits:
   `NETCORE_MAX_BROWSER_ATTEMPTS` (default 3) and `NETCORE_MAX_CREDENTIAL_SUBMISSIONS` (default 1). With one submission
   there is no fresh browser.

- `outcome`: `landing_verified`; `landing_unavailable` (signed in, Campaigns not shown); `authentication_not_verified`
  (no proof of a session); `failed` (an error during the sign-in; `reason` is the operation); or `interrupted`.
- `landing_url` and `reason` describe the first landing, also when direct navigation then succeeded. `duration_ms` ends
  with the landing check; later campaign failures are in `failure`.
- Landing `reason`: `unexpected_landing_page`, `campaigns_heading_missing`, `create_button_missing`.
- Authentication `reason`, never retried: `left_approved_tenant`, `page_unreadable`, `login_page_shown`,
  `security_challenge`, `no_authenticated_session_shown`. Neither is a failed sign-in, or a run that has recorded any action.
- `events.jsonl` gets `browser_attempt_started`, `landing_evidence` (flags and counts, no page text) and
  `browser_attempt_finished`.

The segment module, the exploration browser and `--mode verify-setup` still sign in once.

## Failure classification

The classification comes from the action boundaries of the failing operation:

| Classification | Meaning | Controller implication |
|---|---|---|
| `before_dispatch` | No mutating action of the failing operation was dispatched (for example a cover that never cleared, a missing option, a failed login). | This operation changed nothing. Earlier verified operations may have saved a draft: see `draft`. |
| `after_dispatch` | The operation's action was dispatched without error, but its readback or verification failed. | The page state is known not to be the intended state. For form actions nothing is saved until the next server write. |
| `dispatch_uncertain` | A form action raised while being dispatched (`ActionUncertain`). The input may or may not have reached the page. | Unsaved form state is unknown. Not retried. |
| `outcome_uncertain` | A server write was dispatched and not verified, or raised while being dispatched (`UncertainOutcome`, exit 3). | Netcore may hold a draft in an unknown state. Reconcile by campaign identity before any fallback. |
| `interrupted` | SIGINT or SIGTERM. | Same as the last action's `dispatch` and `draft` state. |

Persistence of actions:
- `server`: Next Step and Save and Preview. Netcore saves the draft on each (live evidence, all three channels).
- `form`: fill, option, tag, radio, switch, calendar and template Use. Unsaved until the next server write.
- `navigation`: opening the create route. No evidence that it persists anything.

An exception from Playwright's `click`, `fill` or `select_option` is always recorded as
`uncertain`, never as not dispatched: Playwright can deliver the input and then time out waiting
for its effects. Only failures before the boundary (trial clicks, binding, actionability probes)
are `before_dispatch`.

## Draft state

| `draft.state` | Meaning |
|---|---|
| `none` | No server write was dispatched. This run created no draft. |
| `saved` | At least one server write was dispatched and verified, so a draft exists. `campaign` says whether its id is known. |
| `possible` | A server write was or may have been dispatched, and none was verified. A draft may exist, with an unknown id. |

The partial-draft policy (complete, delete, or rename and recreate) is **not decided**. The engine
never deletes, renames or re-submits a draft.

## Campaign identity

The engine records ids only from application evidence:

| Source | Evidence | Status of evidence |
|---|---|---|
| `preview_route` | The `id` query value of the verified Preview URL (`…/preview?channel=…&id=…`) | Live-verified for WhatsApp, RCS and SMS (the route itself). |
| `preview_row` | A `Campaign ID:` row on Preview | Read by the agent engine; **not confirmed on the script's live Preview captures**. |
| `after_first_save` | The `id` query value after the first Next Step (the first draft save) | **No live evidence** that Netcore exposes it. Only `id` is read, and the query key names are recorded so a live run can show what exists. |

Verification:
- `verified`: two or more sources agree and the Preview campaign name matched. Only this sets `campaign.id`.
- `observed`: exactly one source (in practice `preview_route`) and the name matched. The value is in `observed_id`, not `id`.
- `unverified`: an id was seen but the Preview name check failed or did not run.
- `conflict`: the sources disagree, or a source shows several ids. A conflict between the two Preview-page sources stops the run (exit 3). A conflict involving `after_first_save` is reported but does not fail the run, because the meaning of that URL value is unproven.
- `unavailable`: no id seen.

Ids must match `[A-Za-z0-9_-]{1,80}`. Anything else is recorded as `invalid` and never used.

**Open item (needs live evidence):** until a live run shows either a Preview `Campaign ID:` row or an
id after the first save, a successful run is expected to report `observed`, not `verified`. The
controller policy for `observed` ids is part of the partial-draft decision.

## Trace (`events.jsonl`)

New fields and events, added to the existing lines:
- `seq` on every line, monotonic from 1 within a run. Result fields `*_seq` refer to it.
- `stage` on operation events (`setup`, `audience`, `content`, `schedule`, `preview`, `entry`, `login`, `browser`).
- `last_verified_op` on `op_failed` and `run_failed`. `run_failed` also carries `stage`, `op` and `classification`.
- `action_boundary` (before every mutating dispatch: `op`, `stage`, `action`, `persistence`) and `action_outcome` (`dispatch`, `error` type).
- `campaign_identity_observed` (`source`, `status`, `query_keys`, `campaign_id`) and `campaign_identity` (at Preview).
- `run_finished` also carries `campaign_identity` and `last_verified_op`.

## Intended controller use

1. Write the received payload bytes to the job directory. Run
   `netcore-script --payload <job>/payload.json --result-file <job>/script-result.json` with a
   wall-clock limit, signalling as above.
2. Check that `schema` is `netcore.script.result` and `schema_version` is `1`, and that
   `payload_sha256` equals the job's payload digest. Record `engine.source_sha256` with the job.
3. `verified` with `campaign.verification` `verified` (or `observed`, subject to policy): done; Preview only.
4. Otherwise decide from `failure.classification`, `draft.state` and `campaign`. Never re-run the script
   or start the agent fallback while `draft.state` is `possible`, or while a draft is `saved` without a
   known id, until the partial-draft policy and reconciliation exist.
5. Keep `evidence.run_dir` (events and trace) with the job. The trace contains page content: treat it as private.

## Open items for the controller

Carry these into the controller design; none is resolved by schema version 1.

- **Uncertain field edits are not retryable.** A form action with dispatch `uncertain` (exit 1,
  classification `dispatch_uncertain`) must not be treated as an automatic retry case, even though
  it is not a server write.
- **Netcore autosave is unverified.** The schema assumes form edits persist only at Next Step or Save
  and Preview. If Netcore autosaves, `draft.state` `none` can be wrong.
- **Identity after the first save must be reconciled with Preview identity.** An `after_first_save`
  id is recorded but has no live evidence; a later controller must reconcile it with the Preview
  identity before using it (for example to find a partial draft).
- **Only successes and one sign-in failure are verified live** (2026-12-11). Every other outcome is verified
  offline (102 tests in the container).

## Tests

`engines/script/tests/test_execution_contract.py` (offline, temporary files only) covers the trace,
action boundaries, the classification rules, the Next Step click regression, campaign identity,
draft state, atomic writing, every status through `run.main` (including a real SIGTERM) and
unchanged behaviour without `--result-file`.
