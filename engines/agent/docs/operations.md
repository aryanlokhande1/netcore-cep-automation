# Setup and operation

These procedures describe existing V2 commands. See [implementation status](IMPLEMENTATION_STATUS.md) for current configuration and storage paths and [architecture](ARCHITECTURE.md) for the future supervised pathway.

Status: IMPLEMENTED — NOT LIVE VERIFIED. No command below was executed during the
implementation assignment. Separate live/provider authorization is required.

## Environment

Use the existing Windows source checkout, Python 3.11+ and installed headed
Chromium. pyproject.toml and requirements.lock.txt retain the existing stack.
tzdata==2026.6 is pinned for Windows ZoneInfo support; the active environment resolves
Asia/Kolkata. Login still uses its private broker and existing independent evidence
verifier. A writable checkout remains required.

Do not run synthetic, mocked, fixture or simulated browser tests. Static review
means AST parsing, import/path/CLI inspection and hash comparison. Focused environment
checks may validate ZoneInfo and the actual approved payload; do not execute workflows.

## Before an authorized V2 run

1. Preserve the approved private schedule: 17 November 2026, 16:00 Asia/Kolkata.
2. Approve the exact payload SHA-256; if the schedule expires, stop for a new value.
3. UI evidence is incremental and optional at startup. When supplying a document,
   approve its exact SHA-256. No future selectors or record endpoints are invented.
4. Supply existing Login evidence, or use --review-login-evidence in an interactive
   terminal. The existing passive discovery and D/P/A digest review operate in the
   same owned Login session. Missing proof never counts as authenticated.
5. Only after independent authentication can the task inspect actual current UI.
   Without reviewed campaign identity/record proof it stays read-only on the observed
   authenticated view; it does not enter creation or edit campaign values.
6. Before creation/edits, establish exact no-existing-campaign proof. Before each
   save require current-stage field/control identity and independent saved-field
   mappings; final draft verification requires every requested saved value.
7. Review browser/provider/request/token limits and the unapproved skill.
8. Authorize the intended execution separately from this engineering assignment.

Template only, after those prerequisites:

    python -m app.cli whatsapp --payload credentials/whatsapp-v2-payload.json --approve-payload-sha256 <REVIEWED_PAYLOAD_SHA256> --review-login-evidence --login-review-seconds 120 --authorized-live --authorized-inference --authorized-edits --authorized-persistence --authorized-candidate-evaluation --iterations 1

Optional --login-evidence-file reuses an existing Login evidence document. Otherwise
review mode reserves a private per-run output destination; no placeholder is created.
Add --ui-evidence <ACTUAL_REVIEWED_PARTIAL_UI_FILE> --approve-ui-sha256 <EXACT_DIGEST>
when real evidence is available. No UI file means discovery only after verified Login.
For a read-only discovery review phase, omit --authorized-edits and
--authorized-persistence; startup requires only live/inference authorization, while
creation and persistence remain prohibited independently of supplied UI evidence.

Add --authorized-vision only for reviewed image transmission. Learning additionally
requires --authorized-learning. Fresh trials additionally require
--authorized-fresh-iterations --iterations 3 and sufficient configured total budget.
--candidate selects one exact existing candidate version under evaluation.
The initial private UI document is intentionally absent; selectors and endpoints
must come from actual reviewed evidence. These placeholders are not runnable values.

Default total API cap is 24 across the task invocation, also bounded by existing
model settings and shared token limits. Login is capped separately within that
budget. Reserve Teacher capacity; exhausted capacity does not authorize a retry.
Three full executions may need separately reviewed budgets; count limits are not
a promise that three task attempts will run.

## One-run human-assisted diagnostic

P0 repair update (19 November): use the bounded manual-form/Teacher command and
validation limits in [WhatsApp execution repair](whatsapp-p0-execution-repair.md).
From the repository root, launch the approved Setup test with `.\run-whatsapp.ps1`.
It uses an existing reviewed Login evidence document from private configuration or
`credentials/login-evidence-reviewed.json`. After independently verifying Login
and the intended tenant, the launcher asks once whether to write the approved
Setup fields. The terminal reports the missing proof before Chromium starts if
the evidence document cannot be loaded.
To obtain reviewed evidence, use the existing standalone Login review from the
same interactive terminal. Choose a private path and follow its D/P/A
discovery, preview, and digest approval steps:

    python -m app.cli live --login-only --authorized-live --api-request-budget 6 --hold-seconds 300 --review-evidence --evidence-review-file <PRIVATE_FILE>

The independently verified Login result and the protected Setup tenant route
are required for manual entry. Read-only diagnostics remain available through
a separate invocation. `--authorized-learning` reserves one Teacher review and
permits an unapproved candidate after an eligible browser-strategy failure.
Success and technical stops can be reviewed without creating a candidate.
Every evaluation requires a separate operator launch. Select the baseline with
`--baseline-sha256`, or provide both `--candidate` and `--candidate-sha256`.
Each run records the selected bytes and digest and writes any candidate diff
into its local run directory. The full V2 command now accepts
one iteration per operator launch. The older multi-iteration example above is
historical and is not an instruction to retry automatically.

The payload-free Login/WhatsApp diagnostic is separate from the V2 campaign workflow.
Run it only from an interactive VS Code terminal with the approved live, inference and
candidate-evaluation permissions:

    python -m app.cli whatsapp-human-assisted --authorized-live --authorized-inference --authorized-candidate-evaluation --operator-review-seconds 300 --session-seconds 900

It forces headed Chromium, uses the existing Login credential broker and verifier,
and does not accept or modify a campaign payload. A consented unverified-session
route is diagnostic-only; it does not mark authentication verified or enter the
production authenticated route. By default, the task Doer is restricted to
read-only observation, readback, bounded scrolling and fresh observed-link
navigation. Screenshots are not captured by default.

For the separately authorized manual form test, add `--manual-form-test`. This
loads the pinned private payload and permits field entry only into freshly
observed Setup controls, with independent readback. It does not authorize
Next Step, Save, Schedule, Publish, Activate or Send, and it does not certify
authentication. The current implementation does not prove that the application
will not automatically persist a field change; do not treat readback as proof
that no server-side campaign state was created.

The per-run record is under
`outputs/human-assisted/login-whatsapp-<run-id>/`. Review `report.md` and the evidence
manifest; missing observations, stage reachability, source-diff baseline and provider
usage must remain `NOT_CAPTURED`/unavailable rather than inferred. The supplied
18 November 2026, 18:00 Asia/Kolkata schedule is not read by the payload-free
diagnostic and is not entered by the manual Setup test.

## Stops and recovery

Missing time/authorization blocks before browser startup. Authentication evidence is
established through the existing verifier/review before task discovery; missing
current-field/record evidence blocks its state-changing action. Existing campaigns
block automatic creation/resume. Uncertain writes block replay through a persistent
journal. A controller lock prevents concurrent canonical task runs; a stale lock
requires operator review, not automatic removal. Only owned cleanup is performed.
Review result predicates and actual usage; never infer success from a toast or URL.

New evidence is under outputs/whatsapp-v2/<session ID>/, with a result, structural
trace and selected skill bytes. Cleanup must report CLOSED_AND_PROFILE_REMOVED.
Unexpected process/profile uncertainty remains visible and stops further trials.

## Login and retired commands

Existing app.cli live and --login-only retain Login semantics and authorization.
app.cli whatsapp-contract reports the public V2 contract without task values.
whatsapp-setup and --doer-only are no longer normal CLI choices.
app.whatsapp_baseline and old WhatsApp schedulers fail explicitly.

## Source recovery

The source snapshot and original-output hash manifest are under
outputs/v2-implementation-20261116T111107Z/. Extract source-before.zip into a separate
staging directory, verify member hashes against manifest.json, and restore only
reviewed paths. Private payloads/credentials/profiles are excluded. Do not overwrite
later work or historical outputs. No Git repository was initialized and no commit
was made.
## Unattended WhatsApp draft runbook

### Login and session handoff

Run `app.cli whatsapp-human-assisted` with `--unattended-config`,
`--unattended-payload`, `--login-evidence-file`, `--authorized-live`, and
`--authorized-inference`. Use the approved Login bundle. The existing Login
Doer calls `read_approved_skill`, `navigate_approved`, `inspect_page`, and
`submit_login` through the broker. Allow one credential submission. The
controller checks the approved HTTPS origin and tenant boundary, then runs
`stable_authentication` on the current protected Login document. It requires
the reviewed dashboard marker, exact tenant, and authenticated read-only
access, then binds the current owned tab and browser session. A missing or
unreviewed contract stops before Chromium. A failed live predicate, challenge,
redirect to sign-in, or changed tab/session stops before campaign edits.

### WhatsApp draft and verification

For `READ_DRAFT`, use the exact ID and payload name. `reconcile_campaign`
reads a current authorized record view or first checks the visible Drafts or
Campaigns table. It prefers the visible matching ID and name, otherwise it
waits for a usable Search control and exact result. It opens only an observed
read-only Preview link. `DETAIL` reads visible identity, explicit Draft
status, and the Send later date, time, and timezone. A same-record Draft badge
counts. A toast or a route alone is insufficient. `Asia/Calcutta` and
`Asia/Kolkata` are equivalent for matching.

For `SAVE_AND_PREVIEW`, the controller first requires a completed exact-name
search with an explicit zero-result state. A blank, busy, inaccessible, or
ambiguous list blocks Setup. The launch grant replaces the terminal write
approval. `run_page1_fields` and `run_campaign_fields` reuse deterministic
readbacks for Setup, Audience, and Content. `ScheduleDraft.apply` verifies
Send later and the applied form and summary. `ScheduleDraft.save_and_preview`
claims the single attempt in the mounted output directory before clicking.
Use the rendered exact name, campaign ID, explicit Draft status, and persisted
Send later date, time, and timezone to verify success. If Preview lacks a
required value, use the existing read-only list fallback. Leave an uncertain
save unconfirmed and retain the claim for read-only reconciliation. Do not
repeat the save or schedule delivery, activate, publish, or send.

Unattended runs skip tenant, name, draft, and review-hold prompts. The process
exits successfully only after the required draft readback and owned-browser
cleanup. The interactive entry points continue to use terminal confirmation.
See [Local Docker](local-docker.md) for the exact launch.


## Supervised SMS Preview

Run this command directly in an interactive Windows PowerShell terminal with stdin available and separate live Netcore and inference authorization. The reviewed payload must match its SHA-256 and its approved send time must still be in the future. The terminal shows role-based progress and collects all operator confirmations. Detailed JSON stays in the per-run evidence directory.

```powershell
python -m app.cli sms-preflight --authorized-live --authorized-inference --through-preview --iterations 3 --payload "<PRIVATE_SMS_PAYLOAD_JSON>" --approve-payload-sha256 "<APPROVED_SHA256>"
```

Set the private Login credentials, installed Chromium path, API key, and `NETCORE_LIVE_LOGIN_ENABLED=true`. Use the reviewed Login URL and host in `.env.example`. The launcher owns a fresh headed Chromium per attempt. `NETCORE_EVIDENCE_FILE` can be empty for this route. Confirm Login and the correct tenant in each owned window, then approve the exact SMS payload through Preview. The result records `OPERATOR_CONFIRMED`. After the trusted single submission, the supervised Login Doer yields before another model call. The controller checks the active protected document, approved origin, exact tenant route, and security signals before and after the operator response. Independent authentication has its own reviewed evidence route.

Start with the existing `--login-api-budget 6` default. The flag accepts 1 through 8 requests and applies independently to Login in each iteration. The observed sign-in used four model requests through the completed submission. Six leaves two requests for variation while maintaining the existing per-request output and total Login token limits. Campaign Doer and Teacher use their own budgets. The run records the exact supplied Login skill bytes in `loaded-login-skill.md`, their SHA-256, the approved bundle digest, and whether the Doer read them.

`--iterations 3` authorizes a maximum of three attempts. The loop stops at the first independently verified Preview or when cleanup, reconciliation, authorization, budget or validated recovery guidance prevents continuing. A new attempt with no prior mutation claim proceeds from Login confirmation to payload approval. Omit `--operator-confirmed-unused-name`; a Campaigns search is only used to reconcile an existing claim. If Netcore explicitly rejects the name as a duplicate, the run stops with `SMS_DUPLICATE_CAMPAIGN_NAME` and retains any prior mutation claim. Confirmed picker opening and search preparation alone do not create a claim. Field interactions with unverified server effects and persistence-capable transitions retain the pre-dispatch claim. Automatic release requires an eligible cleanup receipt and independently verified exact-name absence. An unsettled claim stops the automatic batch before Login or Campaigns search. For the existing 25nov_testing claim, the separate operator-driven reconciliation launcher can record a read-only settlement receipt from verified exact absence and confirmed cleanup of both sessions. The receipt links the original claim, prior outcome, and new readback by SHA-256. The original claim is archived and the prior outcome is retained. Per-attempt passive network metadata is investigative evidence and never releases a claim. The route does not save, publish, activate or send.

The Campaign Doer uses the `SMS_DOER_MAX_*` limits and Teacher uses the separate `TEACHER_*` limits in `.env.example`. An incomplete safe return permits one continuation in the same thread, carrying the latest independent readback and remaining work. A DOM transition binding miss permits the scoped accessibility binding. Two distinct binding misses stop the stage. A bound Next Step outside Setup is scrolled into view and checked for an unobstructed hit target before dispatch. A pre-dispatch obstruction permits recovery with shared observations and fresh target binding. An uncertain dispatch stops without retry. After confirmed owned cleanup, Teacher receives captured evidence and the complete serialized request is checked before dispatch. Teacher can revise a rejected response within its separate budget. The newest usable working strategy and the stable channel skill are loaded automatically and saved with each attempt's artifacts. Live tenant compatibility and equivalent-start validation require Phase 3 evidence.

For an explicitly authorized independent SMS batch, supply one distinct `--independent-attempt-id UUID` per `--iterations` slot, up to five. The CLI checks the approved schedule and reserves each UUID before its own fresh Login. A reserved UUID is consumed even if its run stops early. The payload checkpoint asks the operator to accept a possible additional draft. The same-name lock prevents concurrent creation. Each UUID owns its mutation claim and the old claims retain their reconciliation status. The independent route opens Create SMS directly. A verified Preview can be followed by another authorized repeatability attempt. Cleanup, authorization, security or uncertain-write failures can stop the batch. The independent batch can use its remaining UUIDs after an ordinary iteration stop or a Teacher review with no update. A prior uncertain mutation requires verified retention of its own claim and sealed evidence, along with confirmed cleanup and the scoped operator grant. Each next attempt uses a fresh session and a new UUID. The original claim is retained.


### Focused SMS Template diagnostic awaiting approval

Use one fresh owned headed Chromium session and the existing supervised Login, tenant confirmation and exact payload grant. The proposed scope is one unused independent UUID, the exact payload hash `7b5ab2c23460577d74b8351629ce1a42f1dffecb466bbb115ea1c90b932fc22f` while its schedule is valid, the possibility of an additional same-name draft, bounded paid inference for the existing path to Content, and privacy-checked image capture. Check the schedule in IST immediately before any execution. The known payload expires on 27 November 2026 at 16:00 IST.

1. Continue the reviewed path until independent Content readbacks establish Channel, Sender ID and Custom domain. Pause at the unresolved Template field. Take a baseline capture of the Content form, candidate scroll surfaces, protected document identity and viewport. Run bounded shared read-only discovery before asking for help.
2. If the interface remains unresolved, pause the Campaign Doer and offer the operator a timed console checkpoint in the same protected tab. Reuse the existing operator demonstration pattern in `modules/whatsapp/interactive_widgets.py`. The operator may scroll to the interface and open its picker to show the search control. Leave the picker open. Selection, Use, Next Step, changes to approved values, saving, publishing, activation and sending are outside the diagnostic scope. Record the operator action as a demonstration with before-and-after evidence.
3. At the demonstrated control, sample its ancestors and neighboring stage regions, the scrolling element and ancestor offsets, clipped and unclipped geometry, DOM and AX relationships, popup and search roles, and exact name/ID match predicates. Compare the trigger and popup with the original form using containment and explicit ownership relationships. Record why any disconnected overlay remains unowned. Use the protected visual capture only where privacy checks pass. Keep selectors and node identities private and save sanitized structure.
4. Seal the autonomous and operator-assisted evidence with distinct attribution. Close the owned browser and confirm profile removal before any Teacher review. End at Content. Treat the demonstration as diagnostic evidence and keep it out of autonomous success and graduation receipts.

This is the proposed scope for separate approval. The existing supervised Preview command does not provide this Content handoff. Wire the reviewed checkpoint using the current executor and Observer before launching the diagnostic. The previous UUID is consumed, and this plan has reserved no replacement UUID.

### P0 independent SMS learning batch

The private manifest `.runtime-state/sms-preview/content-discovery-one-preview-attempt.json` records one unused execution UUID, the confirmed Channel payload digest and the expected eligible strategy. Obtain explicit authorization for that UUID, live Netcore, paid inference, privacy-checked Teacher images if enabled, and the possibility of an additional same-name draft. In an interactive PowerShell terminal, verify that the manifest's strategy is still eligible and that the schedule remains in the future. The schedule is **27 November 2026 at 16:00 IST**.

```powershell
$manifest = Get-Content -Raw '.\.runtime-state\sms-preview\content-discovery-one-preview-attempt.json' | ConvertFrom-Json
python -m app.cli sms-preflight --authorized-live --authorized-inference --through-preview --iterations 1 `
  --authorized-teacher-screenshots `
  --payload $manifest.payload `
  --approve-payload-sha256 $manifest.payload_sha256 `
  --independent-attempt-id $manifest.independent_attempt_ids[0]
```

The single UUID is reserved only at launch. After the operator confirms Login and tenant, the operator approves the exact payload and possible additional draft. The Doer opens Create SMS directly and stops at independently verified Preview or a terminal failure. An ordinary safe failure can leave a further authorized learning slot available. A recurrent unchanged blocker or diagnosed executable defect pauses the learning batch. Use `--independent-repeatability` only for separately authorized repeated attempts with at least two independent UUIDs. A successful first Preview can count toward the three-run requirement when it satisfies the exact candidate's eligibility checks.

Inspect each attempt's `sms-result.json`, `sms-attempt-evidence.json`, exact loaded guidance, and `sms-teacher-review.json`. The attempt package records the tool catalog, trace, readbacks, crops and capture gaps. The result records cleanup, provider usage by role, strategy exercise and the count of eligible runs.

When three eligible runs qualify and the exact candidate has been reviewed, explicitly promote it using

```powershell
python -m app.cli skill promote-sms --version '<READY_STRATEGY_VERSION>' --approve-digest '<EXACT_STRATEGY_SHA256>' --approved
```

The private SMS registry writes a versioned graduated `SKILL.md` and records the original live run IDs. Later Doers load the approved version automatically. The checked-in baseline and prior approved bytes are retained.

### Guarded Template-to-Preview attempt

The manifest `.runtime-state/sms-preview/guarded-template-to-preview-one-attempt.json` identifies one fresh, unreserved UUID for the approved payload. Launch only after explicit authorization for that UUID, live Netcore, paid inference, possible additional same-name draft and privacy-checked Teacher imagery. Check the exact payload and currently eligible strategy against the manifest and recheck the future schedule before launch. Use the one-attempt command above with this manifest.

After supervised Login and the exact payload grant, the Campaign Doer uses current Content evidence to attempt the guarded Template opener and, if available, its owned search. It advances only after exact Template name and ID are independently verified. Schedule and Preview remain in scope. A missing or ambiguous opener, picker owner, result or verification predicate is grounds to stop and capture evidence. The owned browser closes before any Teacher review. The run cannot save, publish, activate or send.

## WhatsApp campaign through Preview

Run `scripts/run-whatsapp-campaign.ps1`. It is the shared continuous runtime with the WhatsApp channel. Without `-Run` it is a read-only check of the grant, schedule, eligibility and loaded strategy. A live autonomous run needs `-Run -Autonomous -IndependentAttempts -AcceptTestDrafts -AttemptId <fresh UUID>`. Evidence lands in `outputs/human-assisted/login-whatsapp-<run>/` as `whatsapp-attempt-evidence.json` and `whatsapp-result.json`. The run stops at Preview and never clicks Save & Publish.

## RCS campaign through Preview

From PowerShell, `./scripts/run-rcs.ps1 -AttemptId ([guid]::NewGuid())` checks the exact payload and digest, creation URL, startup configuration, schedule and supplied UUID without creating a browser. For autonomous check-only, add `-Autonomous -IndependentAttempts`. SMS check-only uses `./scripts/run-sms.ps1 -Autonomous -AttemptId ([guid]::NewGuid())`. Both approved campaign payloads are scheduled for 2 December 2026 at 16:00 Asia/Kolkata.

After explicit live, inference and test-draft authorization, the interactive launcher is `./scripts/run-rcs.ps1 -Run -AcceptTestDrafts -AttemptId ([guid]::NewGuid())`. Confirm the signed-in tenant in the fresh owned headed Incognito Chromium window. The launcher retains the dashboard and admits a separate protected RCS tab in that same context. The Campaign Doer opens the approved Setup route in the new tab and handles all normal stage interactions through Preview. Supply additional distinct UUIDs with `-AttemptId` only under the corresponding additional test-draft authorization. The launcher validates the schedule again and aborts on expiry.

With explicit authorization for possible additional same-name drafts, supply fresh UUIDs and use `-IndependentAttempts` in both preflight and live execution. This keeps the same-name lock and preserves the earlier claims. An uncertain dispatched write stops the batch. Use `-FirstIteration 2` to preserve the iteration labels when resuming slots 2 and 3. After repeated Schedule rejection or autonomous recovery exhaustion, the next authorized iteration requires a validated active strategy update for the blocked field or stage, along with confirmed cleanup and a retry-safe outcome.

The authorized autonomous Login-only command is `./scripts/run-rcs.ps1 -Run -LoginOnly -Autonomous`. It waits for stable dashboard evidence in the owned tenant tab and records `login-dashboard-diagnostic.json` when a protected sample is available. The screenshot receipt records whether the existing privacy checks permitted redacted pixels. Autonomous Login and campaign launch do not require routine terminal confirmation.

PowerShell defaults to `-ConsoleVerbosity Normal`. Use `Compact` for stage progress and summaries or `Verbose` for detailed diagnostics. Normal displays model-selected MCP calls, internal browser operations, Observer readbacks and Teacher validation. Each iteration prints its usage and cleanup result after Teacher review. Batches also print aggregate usage and outcomes.

The RCS reports retain the exact loaded guidance, independent field and Preview readbacks, provider usage when available, cleanup and any sealed Teacher evidence. An unresolved persistence claim blocks ordinary execution pending independent reconciliation. Separately authorized independent RCS attempts can retain that uncertainty with a fresh UUID and the exact payload grant when the prior claim, outcome, sealed evidence and cleanup are verified. Use `-IndependentAttempts -AttemptId UUID` with the live authorization and test-draft acceptance flags. Historical claims remain unresolved and the fresh run opens the creation URL in its own authenticated session.
