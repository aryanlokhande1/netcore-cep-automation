# Implementation status

## Channel reliability after the third set of 4 December runs (locally verified; no live retest)

Runs on 3d7e4bf: WhatsApp `f0b60549` (stopped at campaign entry, `WHATSAPP_OBSERVATION_DOCUMENT_CHANGED`), SMS
`3610874e` (`SMS_GENERIC_WORKING_STRATEGY_UNVERIFIED`, Doer never started), RCS `fa0a8f92` (all four stages verified,
Save and Preview dispatched once, Preview identified, `RCS_PREVIEW_FIELDS_UNVERIFIED`).

Confirmed root causes (reproduced from retained evidence and the live private store, read-only):
- **SMS: a code change invalidated a published strategy.** The loader required a version's stored, hash-verified
  bytes to equal a fresh re-render by the current code. 3d7e4bf changed the empty-Preview line of `render()`, so the
  active Teacher version `90828aaa` stopped loading. A load failure was a fatal `authorization` stop. Any later
  renderer change would break every published version the same way.
- **SMS: that stop then blocked every later SMS launch.** Its reservation had payload-approved handoff evidence but
  no sealed attempt evidence (nothing in the campaign ran). `unclaimed_reservation_link` accepted neither shape, so
  `run-sms.ps1` check-only failed: "SMS historical claim/outcome/sealed evidence/cleanup agreement unverified" (the
  reservation `ec672088`).
- **WhatsApp: a read-only observation was treated as an unsafe stop.** About 1.4 s after Setup navigation, the
  application swapped the owned tab's frame (blocked document request, `FRAME_DETACHED SWAPPED`). The first
  `Observer.sample()` (Important Update banner check) saw two different protected documents around one read and
  raised `OBSERVATION_DOCUMENT_CHANGED` (unsafe, terminal). 8c800f3a failed on the same swap one call later;
  3d7e4bf only made that one caller retry.
- **RCS (and SMS): a contradictory Preview predicate.** RCS hard-required `send_later`, `schedule`, `timezone` and
  `ttl` at Preview. The live RCS Preview shows "Send later" and "Time to live:" with no readable value and no
  schedule or timezone row. Every one of those fields had been verified by the Observer at Schedule, which
  `advance()` requires before Save and Preview. WhatsApp already used the consistent rule. SMS treated a displayed
  label with an unreadable value (a3d65904 "When to send:") as a mismatch.

Corrections:
- **Strategy load** (`learning/procedural.py`). Stored bytes are authoritative when they hash to the pointer and
  provenance digest, with a valid document, revision source and run and payload identity. They are no longer
  re-rendered. The Doer's stage view still comes from the validated document with the current code, including the
  fixed `PREVIEW_BOUNDARY`. A version that cannot be verified never blocks the channel: the nearest verifiable
  ancestor, else the hash-pinned seed, loads and the skipped versions are recorded (`metadata.skipped_versions`,
  RCS/WhatsApp `strategy_loaded` event, SMS `loaded_strategy`). Nothing is deleted or rewritten, and an
  unverifiable seed (a source defect) still stops. The live SMS store now loads `90828aaa` again.
- **SMS eligibility** (`modules/sms/eligibility.py`). An unclaimed reservation without sealed evidence is accepted
  only through the manifest-hash-bound trace proof. That proof requires: payload-approved handoff evidence for this
  attempt and grant; zero mutations, no possible persistence and no Preview dispatch; every event in the Login
  phase; no MCP scope, Doer or mutation event; no task Doer request; and confirmed cleanup. The `verified_doer`
  node is admitted only with that handoff. The manifest's `BLOCKED_SECURITY_OR_SCOPE` classification of an
  unsafe or authorization stop is accepted. The read-only `prerequisites(..., accept_test_drafts=True)` now passes
  on the live private state without reserving anything (169 records before and after).
- **Read-only Observer sample** (`modules/rcs/observer.py`, shared by RCS and WhatsApp). When the protected document
  changes during a read, or its execution context is lost, the read is repeated on the newly protected document,
  at most 4 times (`RESAMPLE` coherence events). Every attempt still passes `protect()`: owned tab, tenant, origin,
  route and coherent frame and loader. A document that keeps changing still stops. Callers that compare documents
  after an action still see the change.
- **Setup entry** (`modules/rcs/tools.py:open`). If the commit-guard installation fails because the newly opened
  Setup document was swapped, the settled document is bound and the guard installed there (at most 3 times,
  `setup_document_rebound`). This is before any campaign write. A guard failure on an unchanged document still
  stops.
- **One Preview rule for all channels.** Identity requires exactly the approved campaign name. Any value read at
  Preview that is not the approved one fails. A field the Preview does not display as a readable value rests on
  its independent stage readback and is reported separately. RCS `preview_required` is now `campaign_name`, like
  WhatsApp.
  - Text under a schedule or TTL label that is not a date and time is unreadable (`unreadable_at_preview`), not a
    mismatch: the "Schedule" section heading matches the schedule label and its inline row returns the section's
    text.
  - A displayed TTL must equal the default retained at Schedule.
  - SMS Preview rows gain `readable` and `mismatched`; `matched` stays strict. `verified_stage` fails on a
    mismatch and otherwise uses the prior stage readback.
- **Accurate Preview outcome.** On success RCS/WhatsApp `preview_field_verification` and the SMS
  `sms_preview_outcome` record separately: route and page, identity, `confirmed_at_preview`, the stage-readback-only
  fields, `persistence: DRAFT_SAVED_UNRECONCILED` and `human_acceptance: PENDING_HUMAN_REVIEW`. The owned browser
  is still closed after the run. A person reviews the saved draft in their own Netcore session; publishing stays
  outside the agent.

Applied to the sealed `fa0a8f92` readback (display MATCH for name, bot, tags, exclusion and template; no readable
value for the rest), the new rule verifies that Preview. This is a replay of the decision rule, not live evidence.
RCS `6c7a8572` and WhatsApp `6e05eb64` load unchanged. RCS and WhatsApp check-only launchers pass.

Removed complexity: the re-render coupling between stored strategies and the renderer; the RCS-only Preview
required list; the per-caller retry for document swaps (the sample itself is coherent); and the rule that turned an
unreadable label into a mismatch.

Tests: `tests/test_channel_reliability_m10.py` (resample, entry re-bind, shared Preview rule, SMS Preview rule, the
live 3610874e eligibility proof with fail-closed copies). `test_sms_procedural_learning.py` has a renderer-change
test, and its tamper test now expects fallback with the skip recorded. The m8, live-preview-shapes and
WhatsApp-channel Preview assertions follow the shared rule. Remaining unverified live: the RCS/WhatsApp Preview
outcome under the new rule, whether the WhatsApp Setup document swap settles within the bound, and the SMS run
from Setup to Preview on `90828aaa`.

## Stage navigation recognized from the URL, 4 December 2026, second set of runs (locally verified; no live retest)

Live runs on 43cb4ec: WhatsApp 8c800f3a (stopped at campaign entry, MCP_BROWSER_DISPATCH_FAILED), RCS 969993ee
(Setup, Audience and Content verified; RCS_SEND_LATER_READBACK_UNVERIFIED, an uncertain write) and SMS a3d65904
(six procedures verified; Preview reached and identified; SMS_PREVIEW_READBACK_UNVERIFIED).

Observed URL progression (retained traces): every channel's create route advances by fragment on one path,
`#setup`, `#audience`, `#content`, `#schedule` (SMS records it explicitly; RCS/WhatsApp admit each stage through
`campaign_route`). Save and Preview leaves the create path for a Preview path with a new query (`channel`, `id`):
SMS `campaign/email_campaign/preview` (a3d65904, 9ccdebfc), WhatsApp `campaign/whatsapp_campaign/preview`
(d7961fc8), RCS `campaign/campaign/preview` (0e50131c). The paths differ by channel; the protected checks keep them
apart.

Stage recognition. No new navigation system: the RCS/WhatsApp `Observer.protect()` and the SMS executor `protect()`
already read the owned document's URL (SDK and CDP top frame agreeing, same frame and loader), check the tenant,
policy and the channel's stage route. That outcome is now recorded as its own fact after every Next Step and Save
and Preview (`destination_route()` in `modules/whatsapp/destination.py`: fragment, Preview path, query keys, never
values): `<channel>_browser_operation` `destination_route_reached` and `sms_destination_route`. Recorded apart:
route reached; page ready (final action rendered without Save and Preview); campaign identity (the identified
Preview shows exactly the approved name); field values; persistence (claimed, unsettled until reconciled); human
acceptance (`NOT_REQUESTED`). After Save and Preview no campaign action follows; the rest is read-only. Route arrival
never verifies or graduates anything, and Preview is never navigated to directly.

Outcomes. RCS/WhatsApp: Preview route reached and page identified, values short: `PREVIEW_FIELDS_UNVERIFIED`
(unchanged, retry-safe). Route reached, identity unverified: `PREVIEW_IDENTITY_UNVERIFIED`, the dispatch outcome is
known (not pending, never replayed) and persistence stays claimed (unsafe, no automatic retry); before this it was
`DESTINATION_READBACK_UNVERIFIED`, an uncertain dispatch (0e50131c). Route not reached: unchanged uncertain stop.
SMS: a reached Preview route whose page was not recognized is `SMS_PREVIEW_PAGE_UNVERIFIED` instead of
`SMS_DESTINATION_STAGE_UNVERIFIED`. The ledger `preview` section carries `route_reached`, `page_ready` and
`identity_verified`.

Root causes and corrections.
- WhatsApp 8c800f3a: at entry a document request was blocked by policy and the frame was swapped; the Observer
  stabilized the document and its next read raised (category OBSERVER_HANDLER_ERROR; the exception class was not
  recorded). The Setup surface still evaluates in local Chromium at 43cb4ec, and RCS passed Setup on the same commit:
  not a regression of 43cb4ec. The defect: the Setup readiness loop stopped on a read-only Observer failure that
  the post-transition loop has always retried on the owned tab. Both loops now share `observer_read_retryable`
  (within the Setup deadline), and `mcp_observer_failure` records the exception class. Teacher's
  TRANSIENT_PROVIDER_ERROR was wrong: no provider request failed.
- RCS 969993ee: the generic `browser_click` on Send later was refused before dispatch (RCS_TARGET_OBSTRUCTED: a
  fixed, textless, non-interactive layer over 98% of the viewport). One second later the composed `set_rcs_field`
  clicked the same bound target through a locator click without any hit test; the click reached the layer, the
  radio never selected and 8 s of readback ended in an uncertain write. Composed target clicks now run the
  capability PRECHECK first: a passive page layer is waited out read-only within the existing obstruction bound,
  anything else is refused before any claim or dispatch (`<CHANNEL>_TARGET_OBSTRUCTED`, retry-safe).
- SMS a3d65904: 43cb4ec worked: campaign_name, tag, sender_id, custom_domain and template_id matched (READ_ALTERNATING)
  and the campaign id was read. send_type ("When to send:") stayed SHARED_CONTAINER: two labels in its row and
  unlabeled text after the value. Six fields have no Preview label (NOT_DISPLAYED). The evidence does not show what
  the trailing text is, so no parser change; the pairing now counts `trailing_unlabeled` nodes for the next run.
- SMS strategy 90828aaa: the first review was correctly rejected (a "reached Preview" success without an Observer
  readback). The accepted revision removed the Preview read-only note and two evidence-backed template stop notes
  ("did not occur in this execution"). The empty Preview section then rendered "discover, act and verify". The
  renderer now prints a fixed `PREVIEW_BOUNDARY` for an empty Preview section. Stored versions are unchanged
  (history preserved); the stop is enforced by code either way. RCS 903ea176 is an evidence-only refresh.

Tests: `tests/test_stage_route_m9.py` (15; Chromium ones need RUN_RCS_TTL_FIXTURE=1); m8 ledger expectations gain
the three predicates. Remaining: whether RCS displays its schedule/TTL rows at Preview, the SMS send_type row
structure, and every route predicate are unverified live.

## Preview verification after the 4 December live runs (locally verified; no live retest)

Runs: WhatsApp `d7961fc8`, RCS `0e50131c`, SMS `9ccdebfc`. In all three, every stage field verified, Save and
Preview was dispatched once, and the Preview route was reached. No channel verified its Preview fields.

| | WhatsApp `d7961fc8` | RCS `0e50131c` | SMS `9ccdebfc` |
| --- | --- | --- | --- |
| Destination identified | yes ("Campaign details" + name scope) | **no** (`RCS_DESTINATION_READBACK_UNVERIFIED`, then `DISPATCH_OUTCOME_UNVERIFIED`) | yes |
| Preview fields | `campaign_name` unresolved, all others not displayed | not read | 6 displayed fields unmatched |
| Persistence | claimed, unsettled | uncertain write | `UNCERTAIN_CAMPAIGN_PERSISTENCE` |
| Teacher | invoked; first review rejected, then `CODE_FIX_REQUIRED` | invoked; `NO_CHANGE` / `UNCERTAIN_PERSISTENCE` | **skipped** |

- **Common root cause: Preview pairing.**
  - The captures show each label followed by its correct value ("Campaign name:" then the approved name).
  - SMS `pair_diagnostics` put 2–3 labels in one container (`SHARED_CONTAINER`). Several "Label:" / value pairs render as alternating cells of one row.
  - The SMS rule (one label per container) and the RCS/WhatsApp sibling/parent pairing (at most 3 children) cannot read that layout. The inline pattern reads the concatenated row.
  - On RCS this also defeated the `nameAnchored` identity from `36ddb6c2`, because it depends on the same pairing. So the Preview was never identified.
- **Correction: shared `PREVIEW_PAIR_HELPERS`** (`modules/whatsapp/observation.py`), used by the SMS executor and by the RCS/WhatsApp surface at Preview.
  - Pairs are read in document order and take the next text node only.
  - New reason `READ_ALTERNATING`: inside a multi-label container, the preceding node must not be a label and the node after the value must be a label or outside the container.
  - A labels-column/values-column layout stays unreadable.
  - Label-shaped values are discarded at Preview.
  - Approved-value matching is unchanged.
  - The RCS/WhatsApp readback now records per-field `display` (`MATCH`, `MISMATCH`, `UNREADABLE`, `NOT_DISPLAYED`) and `preview_diagnostics`: the identification basis plus per contract key the label count, pairing reasons and distinct-value count. Values are never exported.
  - Contract rules are unchanged: RCS still requires `schedule`, `timezone` and `ttl` at Preview, and nothing undisplayed is taken from earlier pages.
- **Unverified on live.** The exact DOM nesting was not retained (the captures keep accessibility order). The fixtures are the layouts consistent with the diagnostics. RCS `schedule`/`ttl` display at Preview is unknown: the redacted capture shows "Time to live:" with no value. If it stays that way, RCS now stops as `PREVIEW_FIELDS_UNVERIFIED` (identified, `retry_safe`) with display reasons recorded, instead of as an uncertain write.
- **Teacher stage semantics.**
  - The WhatsApp rejection (`TEACHER_FAILURE_CONTRADICTS_OBSERVER`) was invalid. Its claim ("Preview did not verify campaign_name") was true; the check compared it with the Setup outcome.
  - The ledger now has a `preview` section built from the Observer's own Preview readback (SMS: `sms_preview_outcome`), and Preview claims are judged by it.
  - New check `TEACHER_PREVIEW_VERIFICATION_IS_NOT_STRATEGY`: when every stage field verified and the identified Preview did not, `MODEL_STRATEGY` is rejected. That review's real faults were a `MODEL_STRATEGY` classification and an unsupported overlay note.
  - Replayed on the sealed `d7961fc8` evidence: the first review is now rejected for the right reason, and the final `CODE_FIX_REQUIRED` review is accepted.
- **Strategy revisions.**
  - WhatsApp `6e05eb64` (parent `8a52f43d`) and RCS `40ef4c0c` (parent `e32df44f`) are evidence-only: identical procedures and notes, unchanged statuses, new live evidence refs appended (RCS keeps the latest four).
  - The rejected overlay note was never applied. No knowledge was learned from these runs.
  - The only overlay change is SMS `2a7668cf`: an Observer status update (`schedule-send-later-and-time`, `live_verified` for SMS).
  - The RCS `NO_CHANGE` review was consistent with its evidence. The unidentified Preview was the recognizer defect above, which the review could not see.
- **SMS terminal handling.** For an identified, unverified Preview (same protected route and document, Observer-visible, no capture gap), SMS now runs the read-only Teacher on the sealed evidence after cleanup, as RCS/WhatsApp do (`sms_preview_read_only_diagnosis`). It makes no new DOM read and takes no browser action. Category, claim, eligibility and retry blockers are unchanged. An unidentified destination is still not diagnosed (`NOT_INVOKED_PREVIEW_RECONCILIATION_REQUIRED`).
- **RCS Schedule efficiency.**
  - Schedule took 40 requests; 66 s passed from Send later to the first date-field click (18 `browser_scroll`).
  - Every observation listed the owned, in-viewport date field ("click once to open the calendar"), while `field_status` said `CONTROL_UNRECOGNIZED`: the stage readback binds that field only once the calendar is open. The Doer state then recommended "scroll the page … to reveal it".
  - Correction: `BrowserCapabilities.field_status` reports a field whose own control (part `widget`) the latest observation owned as `VALUE_NOT_VERIFIED`, and the RCS Doer state uses that one status. Verification is unchanged.
- **SMS Schedule.** The 17 requests are recovery from a fixed, text-less, non-interactive 98%-viewport layer at arrival. The Send later click was correctly refused before dispatch (`SMS_TARGET_OBSTRUCTED`); recovery took four requests and 22 s. This is an optimization candidate only, not changed.
- **Human approval boundary (not implemented; publishing stays disabled).**
  - Every run stops at Preview and never clicks Save & Publish.
  - After the stop, the owned Chromium closes and its profile is removed (`CLOSED_AND_PROFILE_REMOVED`), so no session remains for a person to accept the verified Preview.
  - Save and Preview persists a draft server-side (claimed), so a person can open it in their own Netcore session.
  - Remaining work:
    1. Record the draft's campaign id (SMS reads it at Preview; RCS/WhatsApp carry it in the protected route's `id`) in the result as the acceptance handle.
    2. Optionally, a separately authorized bounded hold that keeps the headed browser on the protected Preview tab with the commit guard installed, then confirms cleanup.
    3. A receipt that distinguishes "Preview verified by the Observer" from "accepted by a person".
  - Any publish remains the person's own action outside the agent.
- **Tests.**
  - New: `tests/test_preview_pairing_m8.py` (11 tests). Local Chromium covers pairing layouts, WhatsApp/RCS/SMS Preview in alternating and columnar layouts, and identity with a wrong name. The rest cover the Teacher checks, the sealed replay, the SMS Teacher routing and the owned-widget status.
  - `tests/test_agent_intelligence_m7.py`: the fixture now copies only the parent's ancestry. The live store gained `8a52f43d`/`6e05eb64`, which made the re-save collide.
  - Focused set of 33 files with `RUN_RCS_TTL_FIXTURE=1`: the same 28 pre-existing failures before and after (`test_capability_contract`, `test_teacher_live_repair`, `test_whatsapp_phase1`, `test_phase1_launch_readiness`, `test_whatsapp_teacher_saved_native_validation`); no new failure.

## Pre-live corrections, 3 December 2026 (locally verified; no live retest)

- **WhatsApp strategy without TTL.** The active WhatsApp version is now `8a52f43d` (`OPERATOR_EVIDENCE_REVISION`, parent `c3b662eb`, bytes kept). The verified procedure `schedule-send-later-and-time` no longer tells the Doer to confirm `ttl`, which is an RCS-only field (evidence: `cefbef90:4203`). The patch is `skills/whatsapp/operator/schedule-ttl-contract-2026-12-03.json`, applied by `python -m learning.operator_revision`, which is the channel-generic form of the SMS operator tool.
- **Contract alignment rule.** `learning.procedural.contract_aligned`: deleting one run of at most three words that names a field outside the channel's contract keeps the procedure's identity, so it keeps its Observer status and evidence. Any other change to a verified procedure is still refused.
- **SMS knowledge.** `cw.audience.include-then-exclude` now applies only to RCS and WhatsApp, since SMS has no exclusion field. The base sha256 is now `08c485d9…`.
- **Learned-knowledge lifecycle.** A Teacher-learned entry is linked by evidence: the Doer must have received it in that iteration's stage guidance, and a procedure must have exercised one of its fields. The Observer's verdict then marks it `live_verified`, or `failed` when the field never verified in that run. Entries without fields stay `hypothesis`, and the Teacher is told so.
- **Checks.**
  - The contradiction scan is clean for all three active strategies and their retrieved knowledge.
  - `tests/test_agent_intelligence_m7.py`: 20 tests.
  - The focused suites have the same pre-existing failures before and after.

## Core intelligence architecture, milestones A to F, 3 December 2026 (locally verified; no live retest)

The full design, measurements and alternatives are in [the plan, section 9](AGENT_INTELLIGENCE_PLAN.md#9-core-intelligence-architecture-3-december-2026-implemented-and-locally-verified-no-live-retest). No live Netcore run and no paid runtime inference took place.

| Milestone | Commit | Implemented | Locally verified by |
| --- | --- | --- | --- |
| A, B: shared ledger and seeded knowledge | `16963eb` | SMS uses the same ledger as RCS and WhatsApp. Field statuses, approaches, refusals, uncertain dispatches and findings carry confidence (proven, suspected or informational). Four-layer knowledge has 62 entries, validation, retrieval, a private overlay, rollback and a generated `knowledge/KNOWLEDGE.md`. | `tests/test_agent_intelligence_m1.py`, `tests/test_agent_intelligence_m2.py`; retained-trace replay |
| C: Teacher | `213cc81` | Ledger and knowledge in the packet; root-cause taxonomy; `Finding.field`; deterministic review checks with correction; knowledge proposals activated as `hypothesis` or `transferred_untested`; Observer exercises promote linked knowledge on every channel | `tests/test_agent_intelligence_m3.py` |
| D: Doer guidance | `79f280b` | Stage view and stage knowledge in place of the full strategy (bytes and sha recorded per stage); progress memory of approaches, refusals, ref freshness and the remaining read budget | `tests/test_agent_intelligence_m4.py`, local Chromium capability suite |
| E: novelty bound | `cd6d53b` | Repeated observation content counts as unchanged across queries, modes and scopes; `<CH>_STUCK_REQUIRED_CONTROL_UNRECOGNIZED` | `tests/test_agent_intelligence_m5.py`, including local Chromium |
| F: context and telemetry | `bb361d4` | Block-stable history window with the state message last; `campaign_metrics` in each attempt's evidence; `python -m learning.run_metrics` | `tests/test_agent_intelligence_m6.py`; reproduces the `cefbef90` and `36ddb6c2` baselines exactly |

**Behavior changes to watch live:**
- Reviews contradicting the Observer are corrected rather than accepted.
- Suspected findings no longer force `CODE_FIX_REQUIRED`. Only the `cefbef90` TTL finding remains proven on replay.
- The Doer sees a stage view rather than the whole strategy.
- The history window holds two to four exchanges, with the state message last.
- A differently queried repeat read counts toward the six-result bound.
- A new stop code: `STUCK_REQUIRED_CONTROL_UNRECOGNIZED`.

**Unchanged:** payloads, grants, Login, commit and transition guards, claims, Observer verification rules, Preview-only authorization, strategy lineages and digests, graduation rules and budgets.

**Regression check.** The full suite was compared with the `69cb1d1` baseline (144 failed, 1513 passed, 165 skipped, 2 errors); see the final report for this checkpoint's counts. Pre-existing failures are listed separately from any new one.

## Agent intelligence milestone 1, 3 December 2026 (locally verified; no live retest)

This milestone comes from the offline assessment in [the agent intelligence plan](AGENT_INTELLIGENCE_PLAN.md), which covers retained SMS, RCS and WhatsApp evidence. No live run or provider inference took place.
- **Teacher (cause).** In `cefbef90` the Teacher had to infer Observer outcomes and contract violations from a compacted narrative.
  - It read the preset Audience exclusion (verified at readback 1845, with no action needed) as unverified, because its procedure was "not exercised".
  - It missed the TTL outside the WhatsApp contract, the schedule regression across read-only calls, and the unrecognized Contact limit.
  - `doer_tool_usage` was empty on the shared runtime, because it counted only phase `task_doer`.
- **Teacher (change).** `learning/evidence_ledger.py` derives, without a model:
  - per-field Observer outcomes (final value, first verifying readback, whether an action was needed);
  - deterministic findings: `OBSERVER_PREDICATE_OUTSIDE_CONTRACT` and `VERIFIED_FIELD_REGRESSED_WITHOUT_WRITE` (both confirmed), and `REQUIRED_CONTROL_UNRECOGNIZED_AT_STOP` (a candidate).

  `Attempt.review` passes both to `review_generic_campaign`. The packet carries them with citable `E` aliases, and the prompt makes them authoritative. A confirmed finding sets `classification` to `CODE_FIX_REQUIRED` and keeps the model's answer as `teacher_classification`. The strategy revision is still validated and saved. Usage now counts `<channel>_campaign` phases.
- **Doer (cause).** The shared runtime keeps only the last three tool exchanges and never ported SMS's `progress_summary`. Its recommendation for a remaining field was always "browser_observe owned_targets", even when the Observer recognized no control. `cefbef90` spent 76 requests after the schedule first verified, mostly in a four-read cycle.
- **Doer (change).**
  - `execution_state` adds `completed_stages`, `unresolved` (the Observer status and unmet prerequisites of each remaining field) and `progress`.
  - The recommendation prefers the earliest field the Doer can act on now. For an unrecognized control it says to reveal it with a page-changing action or report it unresolved.
  - Doer requests are attributed to the campaign stage instead of `login`.
  - The added state costs about 318 tokens per request.
- **Unchanged:** payloads, grants, guards, claims, Observer rules, the six-result bound, the system prompt, the strategy bytes, the SMS runtime and the result codes.
- **Replay:** the 28 retained traces produce the three `cefbef90` defects (two confirmed) and no confirmed finding elsewhere.
- **Checks.**
  - `tests/test_agent_intelligence_m1.py`: 12 passed.
  - Focused WhatsApp, RCS, capability, Teacher and SMS procedural suites with local Chromium: 375 passed, including the 12 above.
  - 9 failures in `test_capability_contract.py` and `test_whatsapp_teacher_saved_native_validation.py` are identical at `2e4ba66` without these changes.

## WhatsApp Schedule and Doer observation bound, 3 December 2026 (locally verified; no live retest)

Run `cefbef90` (attempt `dd964b08`) was the first live WhatsApp run to get past Setup. Login, Setup, Audience and Content verified, popup recovery and the calendar worked, and the schedule was applied. The run ended `MODEL_BUDGET_EXHAUSTED` after 120 Doer requests and 1,125,782 tokens. It was retry-safe, and a claim exists.
- **TTL leakage (code).** `ObserverMCP.inspect` added `ttl` to every channel's Schedule readback. WhatsApp therefore always showed `ttl` unresolved. The calendar shortcut and the operator schedule handoff also required TTL unconditionally. All three are now gated on `channel.ttl`; RCS TTL verification is unchanged.
- **Schedule flip (code).** `schedule_readiness` keyed stability on the Send later control's position. The Doer's container scroll (05:39:15) moved it, so the next single read was "unstable". Schedule verification was skipped, and an applied, verified schedule was reported unresolved. The Doer then reopened the picker. Readiness now keys on the control's identity, state and size; scrolling no longer resets it.
- **Contact limit (recognition).** The control exists and is enabled. Live it is a `role=heading` "Contact limit" followed by an unlabeled `role=switch` with no checked state. Frequency cap's switch carries its own label. The approved state is Off. Previously, nearby-label binding searched only `label`, `mat-label`, `span` and `div`. Headings now anchor too, but only when exactly one switch is nearby. The live DOM nesting was not retained, so this is unconfirmed; `switch_diagnostics` now records anchors and nearby switch counts for any unbound switch.
- **Observation loop (code).** Read-only results that add no evidence (an identical observation or inspection, or a scroll that moved nothing) were unbounded. Six of them within one page-state epoch now end the attempt as `<CH>_STUCK_REPEATED_READ_ONLY_WITHOUT_EVIDENCE`. The owner is recognition, the stop is retry-safe and nothing was dispatched. An epoch resets on a page change or a verified-field change; new distinct observations are not counted. A pending dispatch still converts to an uncertain write. Replay of the retained runs: this would have stopped `cefbef90` at 05:39:01 instead of budget exhaustion, and it never triggers on SMS `b9d2165b`/`37642105` or RCS `36ddb6c2`. The limit is shared by all channels.
- **Teacher.** It analyzed the run as `MODEL_STRATEGY` with no capability defects, missing all three code defects above. It also wrongly reported Exclude as unverified. Revision `c3b662eb` is validated and active, and the next Doer loads it. It promotes seven procedures to `verified` with evidence and replaces the "unchanged observation: switch evidence source or act" rule with generic advice.
- **Checks.**
  - Focused WhatsApp, Preview-shape, RCS and capability suites with local Chromium: 206 passed.
  - SMS suites: the same 23 failures as before.
  - All three check-only launchers exit 0, and every active strategy hash verifies.

## Live-run corrections, 3 December 2026 (locally verified; no live retest)

- **WhatsApp startup (run `8f90fac8`, attempt `98916649`).** `WHATSAPP_COMMIT_GUARD_UNAVAILABLE` came from `CampaignTools.guard_writes`. It compared the full protected-document tuple, including the URL, before and after guard installation. The WhatsApp create route has no fragment (RCS's ends in `#setup`), and its URL settled within the same document while the guard was being installed. Both coherence events show generation 1 and document generation 2, and no top-level navigation occurred between them, so only the URL differed. The check now compares the document identity (target, session, generations, frame, loader). `protect()` still re-validates the approved route, and a different document still fails closed.
  - No field mutation occurred: there were no claims, no dispatch, and empty readback.
  - Doer tool trace events now carry public tool names.
- **RCS Preview (run `36ddb6c2`).** Recognition was heading-only. The live `campaign/campaign/preview?channel&id` page names no heading and has no "Campaign details" text, so Preview was never visible. The run ended as a destination and dispatch uncertainty instead of reaching Preview.
  - Preview identity no longer requires a named heading. When none exists, it requires all of: the Observer-protected preview route, the final action, no Save and Preview, and exactly one "Campaign name" row equal to the approved name.
  - Include and Google Analytics were not displayed on that Preview, so each keeps its stage readback. The displayed "Time to live:" label had no readable value, so TTL still fails closed. The expected outcome is `RCS_PREVIEW_FIELDS_UNVERIFIED` until the TTL row's value is captured.
- **SMS Preview (run `b9d2165b`).** The Preview was recognized and 13 label rows were found, but only 3 values could be read, so every displayed field was unmatched. No Preview structure was retained to show the nesting. The Observer now:
  - records why each fixed label was or was not read (`pair_diagnostics`);
  - records `sms_preview_outcome` with Preview reached, fields unverified and persistence uncertain until reconciled;
  - captures the destination.

  Matching rules are unchanged.

## WhatsApp migrated to the shared continuous runtime, 2 December 2026

Implemented and locally checked only. No live run and no provider inference took place.

- **Architecture.** WhatsApp now runs on the RCS continuous runtime (`modules/rcs`), which is the Netcore regular-campaign shell and was originally built from WhatsApp's own recognition helpers. There is no third parallel stack. A `RegularChannel` profile (`modules/rcs/channel_profile.py`) supplies everything channel-specific:
  - fields and labels, route, approved values and prerequisites;
  - Preview requirements;
  - the result-code prefix (`channel.c`), the trace namespace (`channel.kind`) and the public tool names (`channel.public`);
  - state, the learning lineage, the contract, the grant and the stable skill.

  RCS is the default profile and an identity mapping, so its codes, tools, events and files are unchanged.
- **WhatsApp binding:**
  - `modules/whatsapp/campaign_contract.py`: fields, route, Preview routes, exact payload grant.
  - `campaign_channel.py`: `ChannelContract`, Doer prompt, `WHATSAPP` profile.
  - `campaign_learning.py`: `LearningChannel` with an isolated lineage under `.runtime-state/whatsapp/strategies/generic`.
  - `campaign_workflow.py`: state under `.runtime-state/whatsapp/campaign`.
  - Stable skill and seed in `skills/whatsapp/campaign/`.
  - CLI `whatsapp-campaign` and launcher `scripts/run-whatsapp-campaign.ps1`.
- **Doer tools.** `open_whatsapp_campaign`, `observe_whatsapp` (DOM or accessibility), `advance_whatsapp`, and the shared generic `browser_*` capabilities. The RCS composed shortcuts, visual and pointer tools and TTL are not advertised. Unsupported combinations are rejected at the schema boundary, for example `approach=visual` or `focus`.
- **Recognition evidence.**
  - Setup comes from live WhatsApp `d51093cd386243ee8599067d80e55fc6`: campaign-name input, WABA and Business number `mat-select`, tag combobox, GA switch. The Setup identity uses the campaign name only, because the live WABA control exposed no label.
  - Audience, Content and Schedule use the RCS live-verified shell labels. This includes the exclusion switch, so the WhatsApp payload approves `exclude_enabled: true` with its exclude list.
  - The Frequency cap and Contact limit labels come from the WhatsApp contract vocabulary and are **unverified live**.
  - Preview admits `whatsapp_campaign/preview` and Netcore's shared `email_campaign/preview?channel,id` page (SMS live `37642105`). Rows are scoped to the `Campaign details` heading ancestor that shows the exact campaign name. The campaign name is required; every other displayed value must match; an undisplayed value keeps its earlier stage readback.
- **Common Preview rule (all channels on this runtime, including RCS).** An Observer-identified Preview whose displayed values do not all verify now ends as `<CHANNEL>_PREVIEW_FIELDS_UNVERIFIED`. The owner is `observer`, the outcome is not an uncertain write, and the capture is recorded. Before this change it ended as `DESTINATION_READBACK_UNVERIFIED`. Evidence records `preview_reached` separately from `preview_field_verification`. Save & Publish has no capability, and the commit guard blocks it. A production publish needs separate human approval outside this workflow.
- **Payload.** `credentials/whatsapp-campaign-payload.json` (private), SHA-256 `c8980aaadc38eef6e634f166579c029f705c0118da5b2b31c4076abc7e455481`. It carries the values of `whatsapp-v2-payload.json` unchanged, in the shared structure, with the schedule renewed to 2026-12-04 16:00 Asia/Kolkata. **This needs operator approval before a live run.** No legacy V2 claim exists for `test_campaign`.
- **Learning.** Seed `whatsapp-generic-seed-v1` (SHA `304af590...`) was adapted from the RCS seed, which was itself SMS-derived. It adds procedures for Business number after WABA, Frequency cap and Contact limit. All procedures are `untested` for WhatsApp. The shared Teacher reviews after cleanup, and the next Doer loads the latest validated version.
- **Legacy.** The page-by-page WhatsApp graphs (`modules/whatsapp/workflow.py`) and the V2 `skills/whatsapp/SKILL.md` remain only for their separately authorized diagnostic and draft routes.
- **Verification.**
  - `tests/test_whatsapp_campaign_channel.py`: 9 tests, including the WhatsApp surface on a live-shaped Setup and the shared Preview page in actual local Chromium.
  - RCS suites, including Chromium fixtures: no new failure identities.
  - Full suite: 105 failed, the same identities as HEAD. Two exceptions: the grant test was updated for the intentional WhatsApp channel, and one flaky Login Chromium identity flipped.
  - WhatsApp and RCS `--check-only` both pass.

## Live-evidence corrections: SMS Preview recognizer, RCS Schedule Summary/timezone, Teacher evidence, 2 December 2026

Locally checked only (real local Chromium on the live-captured structures). No live run, no provider inference.

- **SMS live `37642105354d4ca085fe107af0414dea`** (all six procedures verified again; `SMS_DESTINATION_STAGE_UNVERIFIED`):
  - The shared destination capture **succeeded**: route `/…/campaign/email_campaign/preview` with query keys `channel,id` (the live-observed Preview path digest); no `main` landmark, form or `dt/dd`; a `Campaign details` heading; `Back` and `SAVE & PUBLISH`; Audience/Content/Schedule sections with EDIT; `Label:` text followed by value text for Campaign name, Tags, Sender ID, Custom domain and `Template ID::`, each matching the approved payload, plus `Send later` and the template name.
  - **Root cause:** the Preview recognizer required `dt/dd` pairs and a landmark or stage container (`stage_anchor_count 0`, `candidate_scope_count 0`, `visible_landmarks 0`). It was never derived from live evidence.
  - **Correction (`modules/sms/executor.py` SURFACE):** Preview pairs are now `Label:` text with the next text in the same row (a row holding another label is unreadable and fails closed); `dt/dd` remains supported. Identity needs the admitted Preview path, one `Campaign details` heading containing scope with the exact campaign name, and one visible `SAVE & PUBLISH` (never clicked). `verified_stage` is unchanged: every displayed value must match; undisplayed fields need prior independent readback. Filling procedures are unchanged.
- **RCS live `e7f2a87bcb7b4e21a3f84a3bea3fafb0`** (strategy `f5754fc9`; `RCS_WRITE_READBACK_CONTROL_UNRECOGNIZED` → `RCS_DISPATCH_OUTCOME_UNVERIFIED`):
  - Executed path: `browser_click` APPLY (generic capability, commit) → `capability_readback(settle_field)` → `inspect` → `ttl_check` + `Calendar.verify(summary_rows=…)` → predicates failed for 4 s → field status `CONTROL_UNRECOGNIZED` → uncertain stop. The af09146 code did run.
  - Predicates after APPLY: `picker_closed`, `field_display_recognized`, `field_matches`, `send_later` **true**; `single_timezone`/`timezone_matches` **false** (`timezone_count 0`); `summary_matches` **false** (`summary_regions 1`). The Summary region displayed `Dec 04, 2026 04:00 PM` and TTL `Jan 01, 2027 05:18 PM` (unchanged; also in 9453a84f). The date parser was not at fault.
  - **Root causes:** (1) af09146's labeled Summary pairing used assumed labels and read nothing live, so TTL had no row and stayed unresolved; (2) the WhatsApp same-line rule needs exactly one date plus `Time zone:` text, but the RCS Summary also shows the TTL date; (3) the RCS Schedule page has no timezone control in any retained run, so the timezone predicate was unsatisfiable.
  - **Corrections:** the surface reads the Summary region located by the shared view (`When to send:`) when labeled pairing fails: TTL = the date owned by the `Time to live` row (else the first date after it), schedule = the region's single other date; ambiguity reads nothing. No displayed timezone defers the timezone to Preview (which still requires a matched timezone row); one displayed must match. `Calendar.verify` reads the Observer Summary rows itself on the deterministic path. A read-but-unmatched schedule is `VALUE_NOT_VERIFIED`, not `CONTROL_UNRECOGNIZED`.
  - Content's two `RCS_SOURCE_PREDICATES_UNVERIFIED` refusals were the RCS message-preview gate (`message_populated` became true ~23 s after template verification); pre-dispatch and retry-safe. Not a shared settling defect; Content unchanged.
- **Teacher:** `f5754fc9` (CODE_FIX_REQUIRED) → `9cf8226a` (UI_EVIDENCE_GAP). Same sealed owner (`uncertain_write`), so neither was forced; the model saw `CONTROL_UNRECOGNIZED` and TTL `CONTROL_MISSING` but never the failed predicates, which were trace-only and absent from the sealed evidence. `9cf8226a` changes only procedure-status evidence (rendered strategy identical except its header): a status update. **Fix:** failed schedule predicates are recorded once per distinct set through the RCS event stream (sealed, and kept by the Teacher evidence filter).
- **Eligibility (check-only):** SMS `SMS_CHECK_PASSED` with `-AcceptTestDrafts`; RCS passes, loads `9cf8226a`. Nothing reserved.
- **Remaining live uncertainty:** RCS Preview recognition (finalHeading `Preview`) is unverified live; the SMS capture suggests Netcore's shared `campaign/email_campaign/preview?channel=` page headed `Campaign details`. On failure RCS records the same shared capture.

## RCS committed-schedule and TTL readback, shared destination capture, 2 December 2026

- **RCS live `9453a84fb2004e64860132bdc3e82603`** (strategy `28baefb3`): the obstruction recovery, Setup, Audience and Content were all verified live. In Schedule (11:15:28–11:15:44 UTC) the Doer clicked Send later (verified), opened the calendar (Dec 2026, showing 17:05), clicked day 4 (selected), selected 16 and 00, then clicked APPLY. Afterwards the page displayed `Dec 04, 2026 04:00 PM`, so the value was committed, and the default TTL display `Jan 01, 2027 04:45 PM` was unchanged. The Observer failed regardless: `schedule_check RCS_SCHEDULE_READBACK_UNVERIFIED`, and TTL `CONTROL_MISSING` both before and after Apply (the TTL section showed its selected default mode but bound no expiry control). The result was `RCS_WRITE_READBACK_CONTROL_UNRECOGNIZED` → `RCS_DISPATCH_OUTCOME_UNVERIFIED`.
  - **Correction (readback only; procedures unchanged):**
    - The RCS surface now reads the labeled Summary rows (scheduled date and time, timezone, TTL).
    - `Calendar.verify` uses the SMS-proven tolerant display parser (`browser/calendar_targets.schedule_display`, moved from SMS) and accepts the labeled Summary row or the older same-line form.
    - Failures record each predicate (`rcs_schedule_readback_predicates`).
    - TTL falls back to the labeled Summary row only when there is exactly one configuration with the "Specific date and time" default selected. It must equal the value remembered at Schedule readiness and lie after the schedule.
  - A Preview destination that cannot be recognized now records the shared masked capture.
- **Shared:** `browser/capabilities.capture_unrecognized_destination` is used by both SMS and RCS. For a long page it uses a higher element limit and bypasses the "unchanged" cache, and it records payload-matching elements and their scope.
- **SMS Preview:** existing evidence is still insufficient. The next run's failure will now capture the decisive structure. No SMS procedure was changed.
- **Eligibility:** RCS accepts a retained uncertain write only when its sealed `failed_predicate` cause kept containment (no document, route, tenant, guard, transport or authorization loss), which matches the SMS containment principle. Both real RCS histories qualify (readback causes).
- **Teacher (`f5754fc9`, content `f7d00d99…`):** correctly classified `CODE_FIX_REQUIRED`, left the schedule procedure unchanged, and verified the Audience and Content procedures. The retry was correctly blocked.
- **Tests:** Chromium calendar fixtures that reproduce the historical 2 December grids are pinned to that schedule (left over from the renewal). With Chromium enabled, only the 32 pre-existing failures remain.

## RCS transition obstruction, shared learning loop and SMS Preview evidence, 2 December 2026

- **RCS live `c009388e6777402cb592c402598e7819`** (attempt `c0e64e5d-4193-4e00-948a-aec40097bc4f`, strategy `rcs-generic-seed-v1`): first migrated run. The generic tools independently verified all four Setup fields (bot, tags and GA via `browser_click`/`browser_type`; campaign name via `set_rcs_field`). Next Step was covered by a fixed, opaque-origin notification iframe (top 0–100 px, header button at y=11; non-security title). `advance_rcs` went `action_hit_blocked` → `handoff_obstruction`, which in autonomous mode raised the terminal `RCS_AUTONOMOUS_RECOVERY_EXHAUSTED` immediately (0.45 s, `NOT_DISPATCHED`).
  - **Correction:** a covered, undispatched transition at any stage now waits passively. It polls the control's hit test for up to 20 s and stops early once clear (no click, no hit-test bypass), then rebinds and retries, at most twice per call. A cover that stays returns the retry-safe `RCS_NEXT_STEP_OBSTRUCTED` (with `transition_obstruction`) to the Doer, which can inspect, dismiss or wait and then advance again. Security-titled frames stop at once.
- **Teacher (`28baefb3…`, content `8741fb7f…`):** it correctly preserved and verified the bot, tags and GA procedures and classified `ORCHESTRATION_DEFECT`. Its only note (react to `RCS_AUTONOMOUS_RECOVERY_EXHAUSTED`) is not actionable, because the Doer had already stopped. The cause was missing evidence: RCS transition outcomes (`rcs_browser_operation`) were filtered out of the Teacher packet; they are now included (outcome rows only).
  - **Load defect:** the revision validated against the live catalog (which includes `set_rcs_field`) but was rejected at load by the static RCS tool set, so the launcher failed closed (`RCS_GENERIC_WORKING_STRATEGY_UNVERIFIED`). `LearningChannel.shortcut_tools` now equals the registered RCS catalog, and the version loads. The rendered bytes and the seed are unchanged.
- **RCS learning loop:** `iteration_retry_blockers` uses SMS semantics (`teacher_guidance`: a validated Teacher-authored revision of the exact loaded strategy, safe stop, verified Login, confirmed cleanup, no code-fix classification). The next iteration must load exactly that revision. `rcs-result.json` is now written beside `rcs-attempt-evidence.json`.
- **SMS live `a84c4bf89962479baaa2637685ccd365`:** all six procedures were verified again. After the single Preview dispatch, the admitted route was the established read-only `.../sms_campaign/preview?…` (same document, query changed; path digest `fa8b3f0b…`, which differs from 3aa002bf's). The Observer found 0 landmarks, forms or stage anchors over about 17 s, giving `SMS_DESTINATION_STAGE_UNVERIFIED`. Preview page recognition is the open defect, and no destination DOM, accessibility tree or image was retained. An unrecognized destination now records the path template (digits masked), query keys and masked DOM/accessibility inventories (`sms_unrecognized_destination_capture`). A recognizer fix awaits that evidence.
- **Eligibility:** SMS and RCS check-only pass with fresh UUIDs (both new histories contained, nothing reserved). Validation is local only.

## Schedule renewal and contained-uncertainty SMS eligibility, 2 December 2026

- **Operator-approved schedule-only renewal** to `2026-12-04T16:00:00+05:30`. SMS payload SHA-256 `fee6581370e03caff978c3f2c3120ea2c0a2748f684f99e6d4daf5426a41ab65` (renewed from `2d7e720e…`); RCS `a63d849b70e80213a657686cf2e3b7652891a66ec99ad9edca755b2f2d7dbf3f` (renewed from `6b102144…`, TTL `preserve_default`). All other values byte-identical. Prior grants stay in the lineage (`PRIOR_APPROVED_DIGESTS`, `SCHEDULE_RENEWAL_FROM`), so their claims and reservations are still linked and checked. Launchers `scripts/run-sms.ps1` and `scripts/run-rcs.ps1` carry the new digests.
- **SMS eligibility policy** (`modules/sms/eligibility._contained_uncertainty`; operator-approved): a fresh, separately authorized test attempt may follow an uncertain dispatched stop when the operator accepts test drafts and the sealed evidence proves containment. There must be no authentication, authorization or security stop. After a dispatched Preview, or a route, document or transport change, there must be a coherent top-level document on the expected host in the same protected session, target and guard generation as before the last dispatch. This replaces the fixed code exclusion list. Attempt `09f5b768-c38d-4ff1-b857-b431060a56f8` (run `3aa002bf`) qualifies: its claim, reservation, seal and cleanup are verified and left byte-identical. It is **not reconciled** (no settled receipt); its possible draft is accepted as a test draft. Without test-draft acceptance it still blocks.
- **Verification**: SMS and RCS `--check-only` pass (`SMS_CHECK_PASSED`, RCS strategy `rcs-generic-seed-v1`) with no reservation, browser or inference. Focused suites: no new failure identities; the seven expiry-driven renewal failures are resolved. Security review of `05e0c78`: no findings. No live execution.

## Shared campaign runtime and RCS migration, 2 December 2026

Commits `05e0c78`, `1239bb2`, `d545998` (branch `checkpoint/codex-2026-11-30`, local only).

- **Shared learning engine** `learning/procedural.py`: validation, rendering, lineage store, exercises, rollback and graduation are channel-agnostic behind a `LearningChannel` (seed, store, tool catalog, contract, event kinds, evidence files). `modules/sms/learning.py` and `modules/rcs/learning.py` bind it. The live SMS lineage still resolves to `8797bb9d` / SHA-256 `770efd56…` (every version re-rendered byte-identically).
- **Shared Teacher**: `modules/sms/review.review_generic_campaign` takes a channel binding (SMS unchanged by default); per-channel evidence kinds via `evidence_kinds()`.
- **Shared calendar ownership**: `browser/calendar_targets.py` (moved from the SMS executor, unchanged behaviour).
- **RCS**: `modules/rcs/capability_adapter.py` adapts `browser/capabilities.py` to the existing RCS surface and Observer. The RCS Doer gets the generic tools (`browser_observe/inspect/scroll/wait/click/type/select/hover/key`) with a role prompt; `set_rcs_field`/`rcs_picker` are optional shortcuts. TTL is never writable; `browser_screenshot`/`browser_pointer` are not advertised for RCS (visual stays on `observe_rcs approach=visual`). RCS strategy lineage is isolated under `PRIVATE_STATE/rcs/strategies/generic`, seeded `rcs-generic-seed-v1` with SMS-derived procedures (provenance recorded, all `untested` for RCS) and the retained RCS prompt guidance. `Attempt.review` uses the shared Teacher; verified Preview records an Observer status-only version without inference. The fixed-approach RCS Teacher and its store (`13c30daf…`) are preserved as `legacy_review` and evidence.
- **Validation level**: locally engineering-verified only (10 focused tests incl. the adapter on the actual RCS surface in loopback Chromium; no new failure identities in SMS/RCS/capability suites). Not live-verified. The launcher `--check-only` runs and stops at `RCS_SCHEDULE_NOT_IN_FUTURE`.
- **SMS Preview**: still awaiting live verification. Attempt `09f5b768-c38d-4ff1-b857-b431060a56f8` cannot be settled by the existing reconciliation (`scripts/sms-reconcile-25nov.py` settles only on exact-name absence; `25nov_sms_final_testing` is reused and the 09:10:51 save returned HTTP 200). `modules/sms/eligibility.historical_link` excludes fresh creation after a dispatched Preview with `SMS_STAGE_ROUTE_UNVERIFIED`. Unblocking needs an explicit operator policy decision plus a renewed payload.
- **Schedules**: the approved SMS and RCS schedules (16:00 IST, 2 December 2026) have expired; seven `tests/test_sms_schedule_renewal.py` tests now fail identically at HEAD for that reason. Live attempts need renewed, approved payloads.
- **WhatsApp**: not yet migrated (assessment only: `modules/whatsapp/workflow.py` two page-by-page graphs, `tools.py` V2 tool layer). Next step follows the RCS pattern: WhatsApp contract, adapter over `observation.py`, learning binding and seed, continuous Doer in the attempt path.

## SMS filling complete and Preview verification open, 2 December 2026

Run `3aa002bf4c0b468d9b6339be79dabd9e` loaded active working version `8797bb9ddb396a33ba8aac79c7e6492b9518fecc90fd5cea183fb66dd3a2f43f`, SHA-256 `770efd5634515f0c22bfbc26cfb2e5f19311316e48970d5c7c99dc8cafdcb908`. The sealed application journal records six verified procedure exercises: campaign name (`:1314`), tag (`:1314`), audience mode and inclusion (`:2430`), Content pickers (`:4446` for Channel, with separate Sender ID and domain readbacks), template (`:5652`), and Send later and schedule time (`:6851`). Setup, Audience, Content and Schedule are independently live verified for this run.

- At 09:10:50.831 UTC the Schedule Observer reconfirmed both fields (`:7640`). The bound header Preview passed its hit test (`:7720`), and the authorized mutation dispatched once at 09:10:51.077 UTC (`:7759`). The passive recorder shows a subsequent `POST /sms/sms_campaign/save_campaign` response of 200 and four completed `get_details` reads. These record server traffic and leave draft identity and persistence unresolved.
- The first Preview read was still on the source route and returned no bound fields (`:7768`, `:7781`). At 09:10:51.518 UTC the coherent top-level SDK/CDP page showed path SHA-256 `89322532bfb6971f93c3f23debe5e50489d0ecc7a74f74212e1001f36bdbb85b`, with the same protected target alias 2, session alias 1, guard generation 1 and document generation 4 (`:7790`). The retained trace omits plaintext path, query and fragment. The previous allowlist accepted the creation route/step fragment or the older `/preview` form and rejected this path before reading its DOM (`:7791`). The destination layout, selected summary and campaign ID remain unobserved.
- The patch admits the observed pathname digest only after an owned Preview dispatch, with the same document, approved origin and tenant, and paired SDK/CDP agreement. A read spanning the path change is discarded and sampled again. The destination still needs recognized Preview DOM, the exact displayed campaign name, matching displayed fields and independent prior readbacks for omitted fields. Unknown paths and changed documents stop.
- The controller skipped Teacher and the live terminal DOM capture because the stop was browser-owned. Future dispatched Preview failures seal the existing sanitized route, identity and DOM predicates with any capture gaps. The capture neither reopens the browser nor schedules Teacher guidance. The batch and historical eligibility gates retain reconciliation for uncertain Preview dispatches. Attempt `09f5b768-c38d-4ff1-b857-b431060a56f8` has a claim, reservation and matching seal, with no settled receipt. The actual read-only eligibility check returned that reconciliation is required even with test-draft acceptance.

The historical run stopped after 148.25 seconds with owner `browser`, outcome `SMS_STAGE_ROUTE_UNVERIFIED` / `UNCERTAIN_CAMPAIGN_PERSISTENCE`, and confirmed owned browser cleanup. Login Doer issued 4 requests (11,694 input, 177 output, 11,871 total; 0 cached input, 0 reasoning output). Campaign Doer issued 58 (592,513 input, 2,889 output, 595,402 total; 410,535 cached input, 992 reasoning output). Teacher issued zero requests and reported no token usage. Campaign filling is complete in the recorded run. Independent live Preview and three-run skill graduation remain pending. The existing strategy and sealed evidence were preserved. Focused local checks passed (21), including loopback Chromium tests for destination recognition, a route change during sampling, a displayed conflict and changed document rejection. The positive DOM fixture uses the existing semantic Preview contract. The actual destination markup and any run-specific URL components still need live evidence. This correction used zero live calls and zero runtime provider requests or tokens.

## Workstation migration checkpoint, 2 December 2026

At the workstation migration checkpoint, live SMS run `eb174a557a05427d93edd0f793cc2310`, iteration 1, ended at `SMS_STUCK_NO_FIELD_PROGRESS` after 191.234 seconds. Failure owner was `recognition`, with `unsafe=false`. The saved result records `AUTHENTICATED_AND_VERIFIED` and `CLOSED_AND_PROFILE_REMOVED`. Repeated independent evidence covers Login, Setup, Audience, Channel, Sender ID and Custom domain. The gallery search, exact approved card discovery and hover were demonstrated. The operator visually confirmed the three-dot menu. The menu click, Use, independent Template readback, Schedule and Preview are pending. The reservation and mutation claim remain in the private checkpoint.

Teacher analyzed the retained evidence in one request and activated validated working version `231b0271d2adebfdaaff7af8235d18d533613f190ffdc09f3d59a2468e19fda4`, SHA-256 `e2884d15acf345ec63dffeaea71a3d6124ecc9c6d865dac6a6e5336431d4d1c2`, parent `731b0444c1abed223b34573f8e5b4cce98f24ff79336fbb0f4343d29df3c0b53`. The saved diff limits search to an available control in the owned gallery, replaces the failed primary gallery-search procedure with untested scroll and rediscovery, and requires an exact-card Use action followed by independent Template readback. The registry, provenance, journal, diff, source seal, Teacher review and privacy-checked terminal image are private.

| Role | Requests | Input | Output | Total | Cached input | Reasoning output |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Login Doer | 4 | 11,694 | 177 | 11,871 | 8,544 | 0 |
| Campaign Doer | 69 | 630,864 | 4,224 | 635,088 | 454,338 | 2,019 |
| Teacher | 1 | 17,208 | 1,450 | 18,658 | 1,740 | 360 |
| Total | 74 | 659,766 | 5,851 | 665,617 | 464,622 | 2,379 |

Counts come from the role-level saved usage for that live iteration. Cached input and reasoning output are already included in total tokens. This migration used zero Netcore launches and zero runtime provider requests.

RCS retains validated working strategy `13c30dafd0d746acb6da2ebe240212c1` and Schedule progress evidence. Live full TTL readback, applied Schedule and final Preview remain pending. WhatsApp retains its independently verified historical GA result and existing draft safeguards. End-to-end WhatsApp campaign validation remains pending. The first office-laptop assignment is the authorized S3 CSV-to-Netcore segment module. Campaign investigation resumes separately. See [Workstation migration](WORKSTATION_MIGRATION.md) for restoration and evidence verification.

## SMS claimed-history identity and mutation checks, 2 December 2026

Run `c5e9faee3fa649a6ba978627e5f3892c` retained its full attempt UUID in the claim, reservation and outcome. Standard trace redaction masked the numeric first segment of the UUID in the approval and campaign seal, causing the identity check to fail. The gate now verifies those sanitized copies against the exact standard redaction of the full UUID. The seal records 21 mutation dispatches, possible persistence, and a safe stop before Preview. When mutation evidence is available, a safe historical stop with matching records and cleanup can precede an explicitly authorized independent test without relying on a terminal-code list. The original claim remains unreconciled.

## SMS post-Apply schedule readback and header PREVIEW, 2 December 2026

What happened in live `506134513f714166b778bc6dabc382a8` (strategy `2b19a714`):
- **Send later verified** at 08:31:47. The Schedule readback matched the displayed timezone (`Asia/Calcutta`, from the `Timezone:` label).
- **One click opened the calendar** at 08:31:51. Its state was December, day 2 selected, 14:20, Apply bound.
- **The Doer then:**
  - selected hour `16` (08:31:55) and minute `00` (08:31:57), both dispatched, with conditions updating accordingly;
  - clicked the owned `APPLY` at 08:32:01, after the condition said `APPROVED_DATE_TIME_SET_CLICK_APPLY`.
- **The readback failed.** Seven settled readbacks through 08:32:04 kept `schedule_datetime: false`, and the attempt stopped as `SMS_WRITE_READBACK_CONTROL_UNRECOGNIZED` / `UNCERTAIN_FIELD_MUTATION`.

The terminal screenshot shows:
- the calendar closed, and the date field showing a value;
- a summary card on the right;
- FINISH LATER and PREVIEW in the campaign header.

So the failing predicate was the displayed date/summary comparison: the strict shared date and summary formats. As with the Content template, the post-commit shape differed from the pre-commit assumption. The status read `CONTROL_UNRECOGNIZED` because the field had no native date input.

Two further gaps:
- **Unknown predicate:** the run recorded no value shape, so it cannot say which part failed.
- **PREVIEW unbound:** Schedule bound its transition only inside the form, and the header binding was limited to "next step". PREVIEW would not have been bound.

The Teacher (`8797bb9d`, CODE_FIX_REQUIRED) correctly named an Observer readback defect and left the procedure unchanged.

Correction:
- **Display parser:** `sms_schedule_display` accepts the shared formats plus their variants (comma after the year, seconds, trailing zone) and day-first numeric dates.
- **Summary:** a displayed summary that names a time must contain a rendering of the approved one.
- **Recognition:** the date field is the field's recognized control.
- **Evidence:** an `sms_schedule_readback_check` event records the value's format shape (digits and letters masked) and each predicate.
- **Transition:** the Schedule transition binds the header PREVIEW paired with FINISH LATER, exactly as earlier stages bind Next Step.

Apply is never repeated after an uncertain mutation. Preview verification is unchanged: its existing final-field rules apply, and the timezone is proven by the Schedule readback.

Validation:
- **Local Chromium:** the live-structured calendar with a header and summary card fails before the change (3 cases) and passes after it. The cases cover month-name and day-first numeric displays and matched, deferred and `Asia/Calcutta` timezones. PREVIEW binds from the header.
- **Focused suites** (`test_browser_capabilities`, `test_sms_schedule_contract`, `test_sms_workflow`, `test_sms_procedural_learning`): 76 passed, 10 known baseline failures, nothing new.
- **Live:** not run. The real post-Apply value and the Preview page layout are not yet observed.

## SMS open calendar: day, hour, minute and Apply as owned targets, 2 December 2026

What happened in live `464952473127400cb9078f404692f38f` (strategy `1ed50cf1`, picker evidence):
- **The calendar opened.** Send later verified at 08:08:07. One click on the owned date field opened the calendar at 08:08:13 (6377).
- **What the shared calendar view bound:**
  - the open calendar, with month and year native selects showing `Dec` and `2026`;
  - a `td` day grid;
  - native hour and minute selects (owned, but listed with no current value: 6637);
  - Apply and Discard. Its root recognition requires both; the Apply button was never seen directly.
- **Day not offered:** the day count was not 1. December's grid repeats `2` in an adjacent-month cell.
- **Apply not offered:** Apply needs the selected day plus matching hour and minute.
- **Trigger still offered:** the date field stayed offered while the calendar was open. The only condition was `SET_APPROVED_DATE_AND_TIME`.
- **Purposes lost on refusal:** the refused click returned owned targets without purposes, so the Doer saw two anonymous selects.

What the Doer did with its six `schedule_datetime` clicks:

| Event | Target | Result |
|---|---|---|
| 6773 | day `2` | refused, not owned |
| 7051, 8404 | date field | dispatched, no page change |
| 7902, 8959 | same date field | refused, identical operation had no effect |
| 8232 | another unowned cell | refused, not owned |

It never selected the hour or minute: its strategy step said to type into hour and minute inputs, which are selects. It stopped at `SMS_STUCK_NO_FIELD_PROGRESS`.

Accessibility (7706) shows a `Timezone:` text label on the Schedule page, not a control.

The Teacher (`b2ddabf2`, CODE_FIX_REQUIRED) was right that recognition was at fault. It was wrong that the selects were not owned; the day and Apply were the missing targets. Its revision only marked the procedure failed.

Correction:
- **Day:** in the SMS copy of the shared calendar view, the approved day is the first matching cell after the shown month's `1` when numbers repeat. The view also gets RCS's wider date pattern and the calendar root. WhatsApp and RCS code is unchanged.
- **Targets carry state:**
  - the approved day, selected or not;
  - the hour and minute selects with their displayed values;
  - Apply, only when day, hour and minute all match;
  - next and previous month, only when the month differs.
- **No trigger while open:** the date field is not offered while the calendar is open.
- **Conditions name each unmet part:** `CLICK_APPROVED_DAY_2`, `HOUR_SHOWS_10_SELECT_16`, `MINUTE_SHOWS_30_SELECT_00`, `CALENDAR_SHOWS_…_NAVIGATE_TO_…`, then `APPROVED_DATE_TIME_SET_CLICK_APPLY`.
- **Recorded facts:** an `sms_schedule_picker_state` event records month, year, day count, selection, hour and minute values and control types.
- **Refusals** keep purposes.
- **Timezone:** the readback reads an IANA zone after a `Timezone:` text label. Otherwise it defers the timezone to Preview.
- **Operator revision** `skills/sms/operator/schedule-live-picker-2026-12-02.json` → active `2b19a7147e5f7b1f6572ee3012b09b4a6dc9cd9b094369e6ff7cd5a2ace7e835` (backup `generic-backup-before-operator-live-picker-20261202`): open once, follow the conditions, select hour and minute, Apply once, verify, advance.

Validation:
- **Local Chromium, live-structured calendar:** fails before the change with only `SET_APPROVED_DATE_AND_TIME`. After it, the whole chain passes: open once, day 2 of December (not January), hour 16, minute 00, Apply, readback. An unapproved minute is refused. With `Timezone: Asia/Kolkata` the timezone is matched; with an unparsable label it is deferred.
- **Shared calendar test:** updated to the new conditions.
- **Suites:** 41 known failures (unchanged) and 293 passed.
- **Live:** not run.

Unverified (assumed in the fixture):
- the displayed date format after Apply;
- 24-hour hour options;
- the exact text of the timezone label's value;
- the Preview layout.

## SMS Schedule targets without a timezone control; located Teacher id errors, 2 December 2026

### What happened in live `9a86e94611884385bd553b76630a11e8`
Strategy `e288884b` verified every Content field, template included. The Doer then advanced to Schedule and verified Send later at 07:42:11 (event 6801).

After that, every observation listed **zero owned targets** and no conditions. The gap was `target_gaps: {schedule_datetime: SMS_BROWSER_SCHEDULE_TIMEZONE_UNVERIFIED}` (6919).

What the page actually held:
- **Form:** a Material radio group (Send now / Send later) and one date/time text input in a form field. The input had a click handler, was enabled and passed the hit test (7031).
- **Picker:** its controls were present but hidden: four textboxes, Cancel and buttons.
- **No timezone control.** Schedule readbacks report `labeled_control_count: 0`. No retained SMS run has ever shown one on Schedule.

Why the Doer could not act:
- **Discovery gate:** discovery inherited the WhatsApp/RCS rule (one timezone combobox with an exact label) and raised it before offering any target.
- **Result:** the Doer had nothing it could act on. It observed, inspected, took screenshots and scrolled (37 Schedule calls, 12 of them `observe_sms_stage`) until `SMS_STUCK_NO_FIELD_PROGRESS`.
- **Failure owner:** code, not Doer reasoning.

### Correction
- **Discovery:** the timezone no longer withholds targets. `SMS_SCHEDULE_FORM` (shape-based) recognizes the form's single date/time input (purpose "date and time field: click it to open the date/time picker").
- **Picker:** the open picker becomes an owned browse region. Clicks and approved hour/minute text are allowed inside it.
- **Confirm action:** the picker's single Apply/Set/OK/Done/Confirm action is the owned commit. A hidden picker counts as closed (ancestor opacity is checked).
- **Conditions:** `OPEN_THE_SCHEDULE_DATE_FIELD` → `PICKER_OPEN_SET_APPROVED_DAY_HOUR_MINUTE_THEN_CONFIRM`.
- **Readback:**
  - Send later selected, picker closed, and the field's displayed value parses to the approved date and time.
  - A displayed summary must agree.
  - A displayed timezone must match. With no timezone control, `deferred_to_preview` is recorded, and Preview's existing `verified_stage` rule requires a displayed, matched timezone.
- **Unchanged:** the WhatsApp/RCS-shaped calendar keeps its existing targets.

### Teacher
**The rejected first request** (`SMS_STRATEGY_PROCEDURE_ID_INVALID_OR_DUPLICATE`, location `revision`):
- **Cause:** the id `schedule-datetime-visible-control-discovery` has 43 characters, but the validator allows 3 to 41. The schema said only "Stable slug", and the error carried no location or rule.
- **Fix:** the schema states the rule. The error now names `revision.add_procedures[i] <id>`, the rule and the length.

**Accepted revision `3fbb1958`:**
- **Classification:** MODEL_STRATEGY, with no capability defect, although the packet held the target gap.
- **What it taught:** a generic observe/inspect/type/select recovery that told the Doer to confirm a displayed Asia/Kolkata timezone, which this page does not have.
- **Correct part:** the Observer status update that marked `content-template-gallery-search` verified, from live readback 5968.

**Fixes:**
- `target_gaps` is now a decisive fact in compacted rows.
- The prompt says a target gap is a capability_defect, not something to teach exploration for.

**Operator revision** `skills/sms/operator/schedule-picker-2026-12-02.json` → active `1ed50cf184683fcf7aa9da66b391141ec8f18fdc1197205f3d4a19781301a4f2` (backup `generic-backup-before-operator-schedule-20261202`):
- Replaces both Schedule procedures: picker primary, plus an accessibility/screenshot/pointer recovery.
- Replaces the Schedule timezone note.
- Both procedures are untested.

### Knowledge audit (SMS working strategy)
**Verified by independent Observer readback in fresh live Doers:**
- `setup-campaign-name-fill`
- `setup-tag-owned-option`
- `audience-mode-and-include`
- `content-owned-picker`
- `content-template-gallery-search`

**Where the useful knowledge came from:**
- **Template:** search, menu and Use came from operator revisions (`28441301`, `2dfa2419`, `f68e8f70`, `e288884b`) plus code (purposes and conditions).
- **Schedule:** operator revision `1ed50cf1` plus code.
- **Teacher revisions since `780d78c6`:** `231b0271`, `e0632ce5` and `3fbb1958` each misdiagnosed a code or recognition defect as strategy. The first two removed working steps.
- **Still useful from the Teacher:** the early Setup and Audience procedures and status bookkeeping.

**Remaining low-value items:**
- `content-template-target-diagnosis` and `content-template-gallery-scroll-discovery` (observe/inspect/stop).
- Recovery notes that repeat the stop rules.

### Self-healing: available now vs planned
**Available now:**
- Doer refusals carry `owned_targets` and `target_conditions`.
- Two distinct failed approaches end STUCK.
- The Teacher compares with procedure statuses, must classify, and cites events.
- Validation rejects:
  - unsupported tools;
  - unlocated or duplicate items;
  - dropped verified procedures;
  - rewrites of procedures whose commit awaits a readback fix.
- Revisions activate automatically, every version keeps a rollback path, and exercises are recorded per procedure.

**Planned, after all three channels work:**
- The Teacher compares each failure with the last verified trajectory of the same procedure to name the changed step.
- A structured code-repair recommendation, proposed only, never applied.
- Automatic rollback when a revision's first exercise fails and the parent was verified.

### Cross-channel knowledge (plan; storage already exists)
| Layer | Where |
|---|---|
| General browser patterns | `learning.py` field guidance and expected observations |
| Netcore-wide navigation | contract-derived notes |
| Shared campaign procedures | tag chip, audience picker, stage transition, calendar (WhatsApp/RCS calendar recognition is already reused by SMS) |
| Channel procedures | per-channel working strategy |
| Payload | never in strategy |

Next step: a per-channel strategy store under `.runtime-state/skill_history/<channel>/generic`. Shared candidates are imported as `untested` with provenance `inherited_from: sms@<version>`, so another channel's verified status is never copied or overwritten.

### Token evidence (`9a86e946`, failed run)
| Role | Requests | Input | Cached | Uncached | Output |
|---|---|---|---|---|---|
| Login Doer | 4 | 11,702 | 8,544 | 3,158 | 185 |
| Campaign Doer | 88 | 791,656 | 589,723 | 201,933 | 4,466 (1,730 reasoning) |
| Teacher | 2 | 25,612 | 1,801 | 23,811 | 1,983 |

- **Doer input per request:** 5,739 at first, mean 8,996, max 12,935.
- **Strategy size:** about 22 kB is resent with every request (cached).
- **Calls per stage:** Setup 10, Audience 16, Content 24, Schedule 37 (all wasted on the code defect above).
- **Cost:** unavailable; no model pricing is configured.

Optimization plan, ordered by evidence:
1. Load only the current stage's procedures and notes.
2. Return only the changes since the last observation.
3. Drop `observe_sms_stage` repeats when the last readback of the same document is unchanged (12 in Schedule).
4. Summarize completed stages.
5. Advance immediately (the `next_action` hint already exists).

Compare successful runs only.

### Graduation
Graduation is unchanged: three fresh-login live iterations of one candidate strategy through independently verified Preview. Strategy validation, live success, demonstrated recovery, graduation and efficiency are tracked separately.

### Validation
- **Local Chromium, SMS shape:** the live-shaped form passes the whole chain: Send later, date field, picker, day, hour, minute, confirm, readback with a deferred timezone. An unapproved hour is refused. Preview needs a displayed, matched timezone.
- **Local Chromium, shared calendar:** still passes.
- **Teacher replay:** the actual rejected Teacher revision is located with its rule.
- **Suites:** 41 known failures (unchanged) and 291 passed.
- **Live:** not run. The SMS picker's internals and its displayed date format have not been observed live.

## Post-selection template readback; Teacher keeps procedures with unresolved readback, 2 December 2026

What happened in live `c943cd34988a4e36868ec8b6f0311c04` (strategy `f68e8f70`):
- **The whole template chain dispatched:** search icon (07:21:16, event 5105), fill of the exact name (5271), Enter (5390), and the exact card's menu (07:21:25–26, 5556). The Observer then offered Use (5604, `USE_AVAILABLE_CLICK_USE_TARGET`).
- **Use was clicked** at 07:21:28 (5692 mutation, 5846).
- **The readback failed for about 2 seconds.** Six settled readbacks reported `template: false`, with the template absent from `bound_controls`. The attempt stopped at 07:21:30 with `SMS_WRITE_READBACK_CONTROL_UNRECOGNIZED` (`UNCERTAIN_FIELD_MUTATION`, owner observer).

The terminal observation (5999) gives the actual post-selection facts:
- **Gallery gone, summary bound:** zero gallery cards and zero gallery ID labels. The Change Template summary was bound and `selected_id_matches` was true.
- **Name rejected:** `selected_name_matches` was false, although exactly one element held the approved name as its own text.
- **Layout:** retained geometry places that name element, a custom tag two lines high, below the Change Template button.
- **Cause:** the readback required a name element that does not contain the Template ID, in a fixed document order. It also derived the template's control from the clicked card, which no longer exists after Use.

This is the same class of defect as the Audience post-commit binding. The control changes after a successful interaction, and the readback still looked for the pre-commit shape.

Correction:
- **Name binding:** the name and Template ID bind within the smallest Change Template block that holds exactly one of each, with no gallery card IDs and no ordering requirement.
- **Template control:** a bound summary is the template's control after Use, so the field status reads `VALUE_NOT_VERIFIED` instead of `CONTROL_UNRECOGNIZED`.
- **Advance hint:** once the Observer verifies every field of a stage, the Doer state includes `next_action` (call `advance_sms_stage`).
- **Schedule condition:** fixed a condition bug of mine (`OPEN_THE_SCHEDULE_DATE_FIELD` never appeared).
- **Teacher:** an exercise whose commit ended `OUTCOME_UNVERIFIED` is now `READBACK_UNRESOLVED`. It no longer marks the procedure failed, and a revision that rewrites that procedure is rejected (`SMS_TEACHER_REWROTE_PROCEDURE_AWAITING_READBACK`). The Teacher prompt says so.
- **Strategy:** Teacher `e0632ce5` had replaced the working procedure with inspect/screenshot exploration. Operator revision `skills/sms/operator/gallery-restore-after-readback-2026-12-02.json` restores it, citing 5105, 5271, 5390, 5556 and 5604 → active `e288884be02cbfb2705d242964d741644c40c693049b874607a3059a5daae1d8`. Backup: `generic-backup-before-operator-restore-20261202`.

Validation (local Chromium, focused suites):
- **Summary shapes:** the live-shaped summary fails before the change and passes after it. Wrong ID, other name and an ambiguous summary still fail.
- **Schedule walkthrough:** on the shared calendar shape, the generic tools reach every step: Send later, date field, next month, day, hour select, Apply. The Observer then verifies date, time and timezone, and Publish is never clicked.
- **Teacher rule:** replaying the actual `e0632ce5` document against `f68e8f70` is now rejected at `procedures content-template-gallery-search`.
- **Suites:** 41 known failures (baseline unchanged) and 289 passed.
- **Live:** not run.
- **Eligibility:** `run-sms.ps1` check-only passed for a fresh independent UUID without reserving it. Same-run retry stays blocked (`RETRY_SAFETY_UNESTABLISHED`).

## Template menu click after search; transient chrome obstruction, 2 December 2026

What happened in live `eb174a557a05427d93edd0f793cc2310`:
- **Search worked.** The approved name was filled at 06:07:32 (event 6900) and Enter was pressed at 06:07:35 (7019).
- **The Observer found the card.** From 06:07:36 it reported `EXACT_CARD_FOUND_CLICK_ITS_THREE_DOT_MENU_TARGET`. It listed the card's menu button (`e805`/`e815`, purpose "three-dot menu …; hover it first if concealed") as a visible, in-viewport owned widget.
- **The Doer hovered instead of clicking.** At 06:07:43 it hovered `e815`; the hover was performed, but the page did not change. Inspect (7403) showed the button enabled, `hit_test_ok` true, not expanded, with click handlers.
- **It never clicked.** The Doer observed (unchanged; the note pointed only at exploration), inspected, took a screenshot and scrolled. `SMS_STUCK_NO_FIELD_PROGRESS` then fired at 30 calls, only 7 of them after the hover.
- **Nothing blocked the click.** No ownership, visibility, freshness or hit-test restriction was present. After the scroll the button was still listed (`e826`, in viewport, not concealed).

Earlier typing refusal: at 06:06:57, `browser_type` was refused before dispatch as `SMS_TARGET_OBSTRUCTED` (event 5325).
- **The cover:** a fixed, non-interactive text layer in application chrome, covering 7% of the viewport. The page digest excludes chrome, so later inspects reported the stale obstruction as "unchanged".
- **The retry:** at 06:07:32 it succeeded on the same input. The layer had gone without any Doer action, so it was most likely a transient notification. That is an inference: the run recorded no description of the layer.
- **The cost:** 11 of the 30 calls.

Teacher revision `231b0271` misread the run. It said "no visible card", "toggle unbound", and steered away from search. Its replacement `content-template-gallery-search` recovery went hover → Use and omitted the menu click.

Correction:
- **Menu purpose:** "click it with field=template to open the menu (hover first only when it is listed concealed)".
- **Unchanged-observation note:** when `target_conditions` exist, it says to take the listed action.
- **Chrome obstruction:** inspect rechecks a failed hit test instead of caching it. An obstruction refusal from app chrome says `browser_wait, then retry`, and is not marked as a repeated refusal that cannot differ.
- **Operator evidence revision** `skills/sms/operator/gallery-menu-click-2026-12-02.json` → active strategy `f68e8f70884a2b38417b0903735350e755bdfa908e5b81b07b32a4e6c13607f4`. It cites `eb174a55` events 6900, 7019, 7227, 7291, 7403 and 7433. It restores search-first, adds an explicit menu-click step and note, and leaves the procedure untested. Backup: `generic-backup-before-operator-menu-20261202`.

Validation:
- **Local Chromium:** passes.
- **Focused suites:** 41 failed (the known baseline, unchanged) and 278 passed.
- **Live:** not run.

## Post-search gallery and Schedule state guidance; Teacher readback validation, 2 December 2026

In live `c5e9faee3fa649a6ba978627e5f3892c`, search worked:
- **Search:** the Doer opened search (05:43:34) and filled the exact approved name (`entered_text: exact_approved`, 05:43:38). Enter (05:43:41) filtered the gallery to one card.
- **Observer:** it bound that card. Name and ID 16683 were in the same card: `exact_name_and_id_count` 1, `rendered_id_label_count` 1.
- **Menu:** from 05:43:45, the card's three-dot menu button was an owned template target (part widget, role button, visible after one scroll).

The break: the button had no name and no purpose, it sat beside the also-unnamed Category span, and the only condition was `TEMPLATE_USE_AWAITS_EXACT_CARD_MENU`. The Doer inspected, observed, took screenshots and pressed Enter again (05:44:24) until `SMS_STUCK_NO_FIELD_PROGRESS`, and never clicked the menu.

Correction:
- **Owned targets** carry a `purpose`. For the template: search toggle, category filter, gallery search input, three-dot menu of the exact approved card, Use, gallery region and page. For the schedule: Send later option, date and time inputs, calendar date field, month navigation, hour and minute, approved day, Apply.
- **`target_conditions`** describe the observed state and the next available action:
  - Template: `EXACT_APPROVED_TEMPLATE_CARD_NOT_VISIBLE` → `TEMPLATE_SEARCH_OPEN_TYPE_APPROVED_NAME` → `APPROVED_NAME_ENTERED_PRESS_ENTER_THEN_OBSERVE_RESULTS` → `EXACT_CARD_FOUND_CLICK_ITS_THREE_DOT_MENU_TARGET` (or `…_HOVER_ITS_TOP_RIGHT_TO_REVEAL_MENU`) → `USE_AVAILABLE_CLICK_USE_TARGET`.
  - Schedule: `SEND_LATER_NOT_SELECTED_CLICK_SEND_LATER_TARGET`, `OPEN_THE_SCHEDULE_DATE_FIELD`, `CALENDAR_OPEN_NAVIGATE_TO_APPROVED_MONTH`, `SET_APPROVED_DATE_AND_TIME`, `APPROVED_DATE_TIME_SET_CLICK_APPLY`.
  - These are observations, not success claims. Field verification is still the independent readback.
- **Teacher:** all three rounds cited genuine Observer readbacks for Setup, Audience and Content fields. They were rejected because the 0cfe83b compaction dropped the readback `role`. Compaction now keeps `role`, and a rejected success claim names its `verified_successes[i]` and the evidence it needs.

Local verification only: a Chromium fixture covers search, Enter, the exact card condition, the purposed menu, Use and readback; a Teacher replay uses the retained c5e9faee evidence. Schedule has still not been reached live.

## SMS zero-mutation reservation history, 2 December 2026

Run `393c714df9d349ae929ee1687fbfeeb3` stopped in Login navigation before credential submission or campaign entry and confirmed owned-browser cleanup. Its reservation was unclaimed, and the campaign handoff and seal never existed. Eligibility now validates the manifest-bound workflow trace and cleanup for pre-campaign stops. Attempts that reached campaign execution still require a matching campaign seal that proves zero mutations. Both paths retain the original reservation and prevent UUID reuse. The SMS launcher generates one fresh UUID when `-AttemptId` is omitted.

## Gallery search input, Enter, hover menu and Teacher packet, 2 December 2026

Live `9e7ddaaa13dd4fab944628bd07124fa8` loaded `28441301…` and ran `content-template-gallery-search`. It stopped at `SMS_SCHEDULE_PREVIEW_REQUEST_RESERVE` after 84 Doer requests. The Teacher made no request (`TEACHER_INPUT_BOUND_EXCEEDS_CAP`), so `822c2be4…` is only an Observer status update.

Cause:
- **The five glyph clicks toggled the search.** Each click dispatched in the browse region with `effective_target` empty: the glyph, handled by its parent container.
  - Click 1 (05:01:24) opened the search; observation 16 shows the `close` icon of the open input.
  - Click 2 (05:01:28) closed it, click 3 (05:01:33) opened it, click 4 (05:02:03) closed it, and click 5 (05:02:51) opened it again, reported as `page_state_revisited`.
- **The opened input was never offered.** It was not an owned target, and the Doer always observed with `query=<template name>`, which hides an empty input. So `browser_type`, Enter and hover never followed.
- **Teacher was refused at the model call boundary.** The local estimate was 23,980 tokens, but the boundary measured about 1,100 more evidence tokens and refused before any request. Compaction could not shrink causal rows.
- **The no-progress counter never fired.** Every scroll or toggle produced a new page digest, which resets the unchanged-call count.

Changes:
- **SMS adapter:** a visible text input inside the template browse region is an owned `search` target, listed regardless of the observation query. Its condition reads `TEMPLATE_SEARCH_OPEN_TYPE_APPROVED_NAME`, or `…_PRESS_ENTER_OR_AWAIT_RESULTS` once the approved name is typed.
- **Capabilities:**
  - `browser_key` Enter is allowed on an owned search input that holds exactly approved text. Any form submission it would trigger is blocked for that keypress.
  - `browser_hover` may aim at a concealed (hover-painted) control's box.
- **Workflow:** 30 Doer calls in a stage without a newly verified field end the run as `SMS_STUCK_NO_FIELD_PROGRESS`.
- **Teacher:**
  - **Smaller packet:** evidence targets 85% of the remaining allowance, and duplicate Observer readbacks are dropped.
  - **Causal rows:** older causal rows are reduced to their decisive facts.
  - **Retry:** after a boundary refusal, one tighter packet is rebuilt and sent.
- **Strategy:** operator revision `2dfa24198f8ccfd1de397a70488eba6c8bf2fe6f52673365cd1d7f483f1af878` (parent `822c2be4…`) replaces `content-template-gallery-search` (untested). The steps: open the search once, fill the approved name, press Enter, confirm name and ID, hover the card's top-right menu, open it, click Use, verify, advance. It cites `9e7ddaaa:5266` and `:5384`.

Local verification only: a Chromium fixture reproduces the toggle, the Enter-only filtering, the Material menu and Use, Edit and Duplicate. A Teacher replay uses the retained 9e7ddaaa evidence. No live retest.

## Operator-evidenced template gallery procedure, 2 December 2026

Live `b685a35b452b4473b73b8b3073bca39a` verified Login, Setup, Audience, Channel, Sender ID and Custom domain, then stopped at `SMS_STUCK_NO_MEANINGFUL_PROGRESS` on the template.

Cause:
- **Targets and authorization were not the problem.** From Content observation 13 (`:4556`), the template browse region was owned and listed two `icon_hint: search` icon candidates in the viewport. A browse-region click on them would have been authorized.
- **Guidance and Doer choices were the problem.** The active strategy `780d78c6…` taught only scroll, observe, inspect, screenshot and stop, and it said not to repeat clicks on unrecognized template elements. The Doer scrolled 6 times, took 5 screenshots and inspected the region containers, but never clicked, typed, hovered or used the pointer.

Correction:
- The operator's gallery procedure is stored through the existing strategy mechanism as `content-template-gallery-search` (primary, untested). Its steps: locate the search icon candidate, click it (its clickable parent handles the click), fill the approved name, confirm the exact name and ID in one card, hover the card, open its menu, click the owned Use, and verify independently.
- The patch is `skills/sms/operator/gallery-search-2026-12-02.json`, applied by `python -m modules.sms.operator_strategy`. It passes the same patch validation as a Teacher revision and cites `b685…:4556` and `:8896`.
- Provenance uses the new source `OPERATOR_EVIDENCE_REVISION` and records the SHA-256 digests of the operator's two DevTools screenshots.
- The patch replaces the discouraging Don't and the Content discovery note, and removes two restatements.
- The active version is now `28441301cbc896d84a1f7ea89cadb42d3edb247253eaced3e294aa3f3a8e5019` (SHA-256 `78e92da6…`), with parent `780d78c6…`. A backup of the store before the change is at `.runtime-state/skill_history/sms/generic-backup-before-operator-20261202`.

Schedule and Preview:
- **Schedule:** the Observer owns `send_type` (Send later) and the calendar date, month, hour, minute and Apply targets. The strategy's Schedule procedure assumes Send later is already selected, and Schedule has never been reached live, so no procedure is added without live evidence.
- **Preview:** read-only.
- **Payload:** the schedule `2026-12-02T16:00+05:30` is valid only until 16:00 IST today; a later run needs a payload renewal.

## Independent SMS eligibility follow-up, 1 December 2026

Run `c4bde459f39549d09fb852b2a0023d79` had a matching reservation, claim, outcome and evidence seal, plus confirmed cleanup. The controller stopped at the Schedule and Preview request reserve with `unsafe=false`. Eligibility excluded controller-owned stops despite the matching evidence. Claimed controller and provider stops in the supported safe categories now require explicit acceptance of another test draft. An unclaimed stop still requires sealed proof of zero mutations. Historical claims, possible persistence and reconciliation records are retained. Autonomous check-only passed against the retained history with a fresh UUID.

## Browse icon discovery follow-up, 1 December 2026

In live `c4bde459f39549d09fb852b2a0023d79`, Content observation 14 found a visible search icon and two owned template browse regions, but the icon row did not identify its region. Subsequent filtered observations returned the region refs without the icon, and no search control, exact card or commit target was bound. The page moved on all three scrolls. Five screenshots passed capture checks, and the first four reached Doer requests before the request reserve stopped the attempt. Strategy `6dba676f…` adds an untested scroll, inspect and hover recovery, but does not cover discovering or opening icon-only search.

The shared `browser_observe` now reports visible icon candidates under each owned browse region, including with an empty text search result. The local Chromium gallery fixture exercises the returned search ref through the existing generic click, text entry, exact card selection and independent readback. Live search activation and binding remain unverified. The strategy version and provenance were preserved.

## Focused checkpoint follow-up, 1 December 2026

Local Chromium reproduced a pre-dispatch typing defect in `2a46460`. A textless, focusable custom cover was classified as passive, and the approved fill dispatched through it. Shared obstruction checks now recognize focusable and semantic controls, content editing, pointer affordances and click handler properties on the hit element and its ancestors. They also recognize native modal dialogs. The focus exception applies to passive page layers, and pointer actions retain their hit tests. The local gallery tests did not reproduce the reported intermittency. The active strategy and its evidence remain intact pending a live run through the existing Teacher patch flow.

## Browser exploration and Teacher learning-quality corrections, 1 December 2026

Status: implemented and locally verified, including actual local Chromium. There has been no live retest and no paid inference. The evidence is the batch `5b28d3a16b7e4da194a37f05d62bc4c7` (iteration 1), `d81978dde3b64f87b1a2bd2462d1e77a` (iteration 2) and `eb1b5fe4b2514651af00baf5c0bfc9aa` (iteration 3), plus two operator DevTools screenshots of the live gallery.

Root causes:
1. **The template browse region was never offered live.**
   - In both Content attempts, the only owned template target was the Category span.
   - The region was the common container of the gallery heading and the card IDs. Live, the heading row and the card list are sibling rows of the Content column that also holds Channel, Sender ID and Custom domain, so the region contained another field's control and was dropped.
2. **The Doer could not see what it needed to explore.**
   - **Card text:** `browser_observe` listed only interactive elements, headings and messages. Plain card names and IDs never appeared, so a `query` for the approved name returned nothing.
   - **Icon-only search:** the search control is a bordered div around `i.nxticon-search::before`, a private-use glyph with no accessible name and only a JavaScript click listener.
   - **Card menu:** an Angular Material icon button (`span.mat-mdc-button-touch-target` inside the button) painted only on hover.
3. **Screenshots never worked for the Doer.** All 6 attempts in this batch were refused, as `SMS_CROP_PRIVACY_UNVERIFIED`, `animations: true`, and 9–10 generated-content boxes: Netcore's icon font. The Teacher's terminal crop already had a paint-isolation fallback; the Doer path did not.
4. **The Doer forgot what it had tried.** Its context keeps only the last two tool exchanges. In both Content attempts it alternated `browser_observe` (with `query`, with `within`, accessibility mode) and `browser_inspect` until the no-progress stop. `browser_scroll`, `browser_hover`, `browser_pointer` and `browser_screenshot` were registered but never called.
5. **The Teacher had to rewrite the whole strategy every time.**
   - **Iteration 1:** a 461-character note (limit 400); then twice a historical citation that is not in the parent (`30eb013e…:4173`). The resulting version `13e2e5b3…` is a status-only Observer update.
   - **Iteration 3:** the rewrite was cut off at the 6,000 output tokens (`StructuredOutputValidationError`, incomplete reason `max_output_tokens`).
   - **The valid version `61732304…` (iteration 2)** added only restatements: rendered IDs aren't a match; seek different evidence, otherwise stop. It added nothing executable.
6. **Setup regression (iteration 3).**
   - Every Campaign name `fill` was refused before dispatch as `SMS_TARGET_OBSTRUCTED`. The layer was a full-viewport fixed div: no text, not interactive, not modal, page scope. The page digest was unchanged for the whole stage.
   - It is the same predicate as `b7bf9faa`. The layer's identity was not captured.
   - Text entry is delivered by focusing the element, but the pre-check required a pointer hit test.

Changes:
- **Generic browser capabilities** (`browser/capabilities.py`).
  - **New observation facts:**
    - `icon_hint`: a fixed vocabulary taken from icon class tokens, ligatures, `data-icon` attributes and sprites.
    - `concealed`: a control that is laid out but painted only on hover; owned concealed targets also get refs.
    - Plain `text` rows when `query` or `within` is used.
    - `kind: scrollable` containers with `scroll.top/max`, plus `page_scroll`.
  - **`browser_inspect`:** reports `event_handlers`, meaning which ancestor actually listens for clicks.
  - **`browser_scroll`:**
    - It distinguishes the page from a container and reports `moved`, `position`, `max` and `remaining_down/up`.
    - Without a ref, it scrolls the page's single main container when the document itself does not scroll.
  - **Text entry:** `fill` and `type` are delivered by focus through a passive layer. Pointer actions, modal covers, popups and interactive covers still refuse.
  - **Progress ledger:** a bounded per-call ledger feeds `untried_on_this_page` and the Doer's per-turn `progress` state.
  - **First use of a DOM ref:** the ref binds when its observed path still has the observed signature.
- **SMS adapter** (`modules/sms/executor.py`):
  - **Browse region:** it is the set of largest sub-containers from the gallery heading onward that hold no other field's control.
  - **Doer screenshots:** they use temporary paint isolation, pausing animations first and then hiding generated content. Every mask, inventory and stability check is unchanged.
- **Screenshot privacy rule** (`browser/diagnostics.py`): one Private Use Area codepoint is an icon glyph in any font, not only in Material Icons or Font Awesome.
- **Teacher revisions are patches** (`modules/sms/learning.py`, `modules/sms/review.py`).
  - **Patch operations:** add or replace procedures, and add, replace or remove notes by handle.
  - **Inherited items:** they keep their citations and are never re-sent.
  - **Validation:** the complete result is still validated with the existing rules, and errors name the offending patch item.
  - **Teacher input:** the packet adds `doer_tool_usage`, meaning calls per tool per stage and registered tools never called.
  - **Prompt:** it asks for executable procedures, including untested evidence-supported alternatives, and for removing stop-only guidance.
  - **Unchanged:** rendering and the strategy store.
- **Live strategy:** `61732304…` stays active. The next Teacher can now remove its stop-only notes through a patch.

## Content template browsing and settling corrections, 1 December 2026

Status: implemented and locally verified, including actual local Chromium. There has been no live retest and no paid inference. The evidence is live runs `30eb013e0e8f49fcba1e2cfb6787cf54` (verified through Content except template; Teacher activated `4c3ab825…`) and `b24c7dc0757d4243a1486776053ad482` (loaded `4c3ab825…`, stopped in Setup).

Root causes:
1. **Template selection was blocked at the action boundary; procedural knowledge was not missing.**
   - All five template clicks went to the one owned template target: an unnamed, accessibility-ignored `span` that `galleryCategory` binds as the Category control. Each click toggled the list between two states (43 and 90 inventory rows, overlays unchanged).
   - At the stop, the Observer saw 10 rendered template IDs: no exact name, no exact ID, no recognized gallery search toggle and no recognized pagination. Numbered page links 1–4 were visible on the page but are not a recognized cue.
   - Every generic write must target an Observer-owned element, so the Doer had no permitted way to reach the approved card.
   - Teacher's revision correctly recorded diagnostic guidance only (`content-template-target-diagnosis`). No executable write path existed.
   - The legacy composed path had bound the exact card's menu through `template_menu_context`; generic dispatch never set it.
2. **The Setup document change was a fragment settle, and it was mislabelled unsafe.**
   - During iteration 2's read-only `browser_wait`, the protected document identity stayed the same (session, target, document generation 4, path hash). There was no navigation after the route opened. Only the URL fragment or query changed while Setup initialized, as with create → `#setup`.
   - Same-document navigations are not recorded, so this is established by elimination.
   - The capability layer compared full URLs and labelled the stop `unsafe=True` although nothing had been dispatched, which caused `FAILURE_SAFETY_UNESTABLISHED`.

Changes:
- **Field browse regions** (`browser/capabilities.py`).
  - Channels may name a region owned by a field. Inside it, field writes may browse: pages, filters, menus, hover, keys and approved search text.
  - Controls named like a commit (use, select, apply, …) need the exact owned commit target. Forbidden, transition, navigation and scope checks are unchanged.
  - The innermost owned target decides the part. Browse actions never count as failed approaches.
  - SMS supplies the template gallery region (heading, IDs and pagination) only when it contains no other field's control. It also reports `EXACT_APPROVED_TEMPLATE_CARD_NOT_VISIBLE` or `TEMPLATE_USE_AWAITS_EXACT_CARD_MENU`.
- **Observer context retention:** generic template writes set the exact card-menu context so the card's Use action can be bound, as in the audience fix.
- **Same-document tolerance and safety labelling.**
  - Read-only capability tools accept a fragment-only change of the same protected document; refs stay bound to the document.
  - A write pre-check returns a recoverable re-observe result instead.
  - Any other change still stops. A stop with nothing dispatched is not marked unsafe.
- **Progress feedback:** an action that returns the page to an earlier state of the stage reports `page_state_revisited` (it toggles).
- **Eligibility:** an unclaimed reservation with proven zero dispatch may end in a browser-owned stop. Security, authorization, payload and uncertain outcomes still fail closed.
- **Strategy store:** the strategy renderer is unchanged, so the seed and the live Teacher version `4c3ab825…` remain valid and active.

## Live learning continuity correction, 1 December 2026

Status: implemented and locally verified, including actual local Chromium. There has been no live retest and no paid inference. The evidence is live run `b7bf9faafaa74918a312feb6589d1f29`. In that run a real-provider Teacher revision validated and activated for the first time (`2d0ff36c…`).

Root causes:
1. **The campaign-name failure was a page-state obstruction, not a regression.** All three fills were refused before dispatch with `SMS_TARGET_OBSTRUCTED`. The input failed its hit test at every probe point because an unnamed `div` covered it. Nothing was dispatched, so no exercise was recorded. The obstructing element cannot be identified: the refusal kept only `{tag: div}` and the image is privacy-masked. The Doer repeated the identical refused fill three times. Fix: refusals and inspections now carry structural obstruction facts (scope, same field container, modal, fixed layer, viewport coverage, text, interactivity), and an identical refusal on an unchanged page is flagged `repeated_refusal`.
2. **Test contamination of the live strategy store.** Version `dcc1c563…` (`OBSERVER_STATUS_UPDATE`, source run `f852d390…`, task digest `t`) was written by a Claude engineering test. The test redirected loading but not the store's default write root. Live run `b7bf9faa` loaded it, and the genuine Teacher version `2d0ff36…` names it as parent. The document of `dcc1c563…` equals the seed, so no synthetic procedure content leaked; only the lineage was invalid. The loader also checked only the returned version, not its ancestors.
3. **Iteration 2 was blocked by a reservation that never claimed.** Iteration 1's reservation `7735774b…` had no claim because zero mutations were dispatched. The historical check required a claim for every reservation and reported "agreement unverified". The not-started record also labelled this pre-browser eligibility error as `SECURITY_OR_AUTHORIZATION`.

Changes:
- **Test isolation:** a `tests/conftest.py` fixture isolates the strategy store, and production refuses live-store writes under pytest.
- **Provenance validation:** versions and all their active ancestors need a 32-hex source run and a 64-hex payload digest.
- **Operator recovery tools:** `quarantine` makes a version and its descendants unloadable without deleting anything. `rederive` revalidates an exact Teacher document onto the clean active version, with statuses only from sealed live exercises, and records `rederived_from`.
- **Live store recovery:** backed up to `generic-backup-before-quarantine-20261201`; quarantined `dcc1c563…`; re-derived `2d0ff36…` as active `e7f661a8…` (parent seed). Its statuses: campaign name verified and tag verified (run `8f38db73`), audience include failed.
- **Eligibility:** a reservation without a claim is accepted only when its unique sealed outcome proves zero dispatched mutations, no possible persistence, a settled retry-safe stop and confirmed cleanup. Otherwise it fails closed.
- **Not-started iterations:** these are reported as `PRE_START_ELIGIBILITY` before reservation and browser start.

## Live Audience and Teacher integration correction, 1 December 2026

Status: implemented and locally verified, including actual local Chromium. There has been no live retest and no paid inference. The evidence is live run `8f38db7323be4e3fa00ba9672d290ba4` (Setup verified; Audience type verified; stopped on `include_audience`).

Root causes established from the retained evidence:
1. **Audience selection was an Observer recognition loss after a correct interaction.** Before the click, the Observer bound the picker trigger (`trigger_bound`, `search_exact`, exact owned option). The click went to that owned commit option. The readback 300 ms later no longer bound the trigger (`checked_form_exact_list_count` went from 1 to 0, `bound_controls` dropped `include_audience`). The trigger is bound by its "Lists/Segments" placeholder cue, which a selection replaces. The composed audience path retains the Observer-bound trigger before selection (`audience_readback_target`); generic dispatch did not.
2. **The Teacher note rejection came from the validator.** The rejected note was `stage_notes.audience[0]`, an uncited paraphrase (similarity 0.88) of an uncited seed note. The proposal also restated the fixed contract boundary in `donts`. Only exact text counted as inherited. One further note appended a genuinely uncited sentence (`expected_observations[0]`), which still requires evidence. The stored proposal had also lost its `content` stage notes, because key-based redaction treats `content` as a secret key.
3. **The correction round exceeded the input cap.** Round two re-sent the full 17,576-token packet plus the full rejected proposal: 20,626 tokens, and 24,539 at the model boundary against a 24,000 cap.
4. **The retry gate treated a Teacher failure as a code defect.** The boundary failure was recorded as `classification: CODE_FIX_REQUIRED`, which blocked the batch. Exercise outcomes (tag verified) were kept only in the seed journal.

Changes:
- **Generic dispatch.** Generic `include_audience` dispatch retains the Observer-bound trigger, using the existing mechanism.
- **Readback after a commit.** An unverified commit gets one bounded, read-only, settled Observer readback; nothing is re-dispatched. If it is still unverified, the attempt stops with `SMS_WRITE_READBACK_CONTROL_UNRECOGNIZED` or `SMS_WRITE_READBACK_MISMATCH`.
- **Note validation.** An uncited note is accepted only when it restates inherited guidance of the same section or the fixed rendered contract. Errors name the exact location. Proposals are stored with value-only redaction.
- **Teacher corrections.** Corrections are compact and stateless: the rejected answer, error and location, a one-line evidence index, the parent strategy and the stage tool names. Every request is estimated against the input limit before it is sent.
- **Teacher integration failures.** These are reported as `teacher_integration_failure` and never as a campaign classification.
- **Status continuity.** Observer-established procedure statuses are saved as an `OBSERVER_STATUS_UPDATE` version when no Teacher revision is activated. That version does not count as Teacher guidance for retries.

## Observer and Teacher procedural learning loop, 1 December 2026

Status: implemented and locally verified. There has been no live retest and no paid inference. The evidence is live run `921fef8af27a4641831c54f76976c943`.

Root causes established from the retained evidence:
1. **The refusal of a tag click came from a hidden boundary target.** The Doer clicked an accessibility option ref (`a447`). The action boundary accepts only the channel-bound targets for that field. For the chip combobox, the owned commit target is the add control of the exact option, and only once the query equals the approved tag. Observation never said which refs were owned, and the refusal listed none. So this was a legitimate scope restriction, aggravated by a capability contract gap; it was not a recognition failure. The Observer correctly reported `tag` bound and unselected.
2. **Teacher evidence was empty by construction.** `safe_tool_arguments` recorded only 32-hex references, so every generic ref, mode and query became `unrecorded_arguments`. `safe_tool_result` drops every result. The Teacher therefore saw no refs, no options and no targets.
3. **Teacher could only emit legacy step types.** The generic seed strategy was a static file pinned by hash. Nothing could revise it.

Changes:
- **Capability layer (`browser/capabilities.py`).**
  - `browser_observe` and `browser_inspect` report `owned_targets` (fresh ref, field, part) and `target_conditions`, using the channel adapter `capability_field_targets`.
  - A `TARGET_NOT_OWNED_BY_PAYLOAD_FIELD` refusal lists the field's owned targets.
  - An equivalent observation of an unchanged page returns `unchanged=true` instead of re-sending the inventory.
  - Results carry `field_status`: VERIFIED, VALUE_NOT_VERIFIED or CONTROL_UNRECOGNIZED.
  - Events carry sanitized samples, inspection facts, refusal targets and the relation of entered text (`exact_approved` or `approved_part`), never the value.
- **Trace.** Generic refs, enums and text lengths are recorded.
- **Learning (`modules/sms/learning.py`).**
  - A versioned lineage starting from seed `generic-seed-v2` (`skills/sms/strategy.generic.json`, rendered to `strategy.generic.md`).
  - `strategy.md` is a complete working skill in 11 sections. Python renders the fixed sections and assigns procedure statuses (verified, failed or untested) from execution evidence.
  - A Teacher revision is validated against the registered tools per stage. The validation rejects expired refs, selectors, URLs, final actions, weakened safety and payload changes. It requires current evidence for new items and preserves verified procedures. A valid revision is activated automatically.
  - The journal records LOADED, EXERCISED (approach=<procedure id> plus an independent Observer readback), ROLLED_BACK and live Preview receipts.
  - Promotion to `SKILL.md` stays explicit and requires three live receipts.
- **Teacher (`review_generic_campaign`).**
  - Evidence selection never drops causal actions, refusals, readbacks or stops, and counts every omission.
  - The Teacher returns findings, separates capability defects, and returns a complete revised document.
  - A success claim without Observer readback is rejected.
  - The output is bounded by `SMS_TEACHER_MAX_OUTPUT_TOKENS` (default 6000, maximum 8000).

Unchanged: Login, payload, authorization, uncertain-write handling, Preview-only termination, the legacy strategy lineage, RCS and WhatsApp.

**Phase 1 complete and accepted. Phase 2 complete and locally verified.** Base commit `0d18567dce7d5f7cc6e4240228ab4302b2477463` plus the Phase 1 working tree is the recovery baseline.

## Explicitly accepted same-name SMS test creation, 1 December 2026

The operator authorized separate same-name test campaigns. A fresh independent UUID and explicit test-draft acceptance permit a new attempt alongside a sealed, identity-matched prior write uncertainty with confirmed cleanup. Eligibility still blocks reused UUIDs, concurrent same-name runs, invalid evidence and unresolved security or ownership failures. The existing SMS entry uses the pinned create route and its own reservation and claim. A failed create-route check or explicit Netcore duplicate rejection stops the attempt. No campaign-name absence check is required under this authorization. Prior claims, outcomes and reconciliation evidence remain retained, and an unresolved claim remains unreconciled.

## Autonomous SMS generic integration correction, 1 December 2026

Live run `d9944dda33904c7986a087929fc07500` independently verified Login, opened Setup and verified the campaign name. The provider catalog included legacy tag shortcuts. The Doer used `inspect_sms_tag` and `set_sms_field` and invoked zero generic browser tools. Sealed pre-dispatch evidence showed an owned popup and one exact bound option, with a `mat-icon` target. After dispatch, the popup closed and all 21 chip readbacks returned zero chips. The native click history was empty and the privacy-checked terminal crop could not establish selection. The write is uncertain. Teacher classified the attempt as `CODE_FIX_REQUIRED` and produced no correction or new procedure. Cleanup succeeded.

The autonomous Doer now receives the existing SMS entry, stage observation and advance tools plus the shared generic browser catalog. The mode loads the exact locally validated generic guidance at `skills/sms/strategy.generic.md`, SHA-256 `aec165b4bd86c8048b7946a5ced09eb09a91dbeced7e24fc315eaa65276de277`. The loader validates its bytes and tool names and preserves the approved baseline skill and legacy working pointer. Guidance makes no claims of live generic procedures or graduation. The candidate is selected by autonomous mode and requires no additional strategy activation.

The shared write boundary uses the current SMS field binding, final receiver, and approved value or owned search scope. It rejects stale or ambiguous references, unrelated controls and unauthorized final actions before dispatch. Generic observations retain reviewed labels, approved values and structured state. The write latch spans independent readback. Successful picker preparation does not consume a failed approach, and a changed commit result without readback is terminal. These changes are local engineering verification only.

The latest independent claim `c5cbcb6f-47b4-4b21-a6cd-07b845c11656` requires independent read-only reconciliation before the next same-name attempt. Check-only exited before startup with that blocker and left the fresh UUID unused. The existing operator reconciliation script can link a fresh exact-name absence receipt to the independent claim while retaining the original claim, reservation and sealed evidence. A found draft or uncertain readback leaves the claim blocked. Eighty-one focused tests passed, including the headed Chromium action boundary, owned tag preparation and selection, terminal readback uncertainty and reconciliation fixtures. Seventeen Login regression tests also passed. No additional live execution or provider inference was performed.

## Shared generic browser capabilities and autonomous SMS Doer, 1 December 2026

Local engineering only, from baseline `a55b05d`. No live Netcore execution and no runtime provider inference.

- **Shared layer.** `browser/capabilities.py:BrowserCapabilities` is one channel-agnostic layer with 11 tools: `browser_observe` (DOM or accessibility discovery with refs, overlays, chips, messages, `query`/`within`), `browser_inspect`, `browser_screenshot`, `browser_scroll`, `browser_wait`, `browser_click`, `browser_type`, `browser_select`, `browser_hover`, `browser_key` and `browser_pointer`. It reuses the protected-document identity (`observed_node`), the guard's CDP transport, `sms_screenshot` privacy masking and the channel's claimed `write()`. Refs are bound to the owned document. A stale DOM ref is rebound only by a unique signature; otherwise the tool returns a retry-safe `ok=false`.
- **Action boundary.** Writes require the payload grant and the protected document. Text and native options must be an approved payload rendering or part of one. Policy applies to the element that actually receives the event, so a decorative `aria-hidden` icon inside a button is allowed. App chrome, off-route links, file/password inputs and commit or out-of-scope controls (publish, send, save, draft, create, edit, delete and similar) are refused before dispatch. Stage transitions go only through `advance_sms_stage`. After each dispatch the channel rechecks the same document and campaign route. An identical operation that previously had no effect is not repeated.
- **Evidence.** Every call records `browser_capability` with tool, field, approach, dispatch status, effective target, page digest and Observer result. Writes attributed to a field return the independent Observer readback. Two distinct approaches with dispatched actions that fail on one field, shortcuts included, record `browser_approaches_exhausted` and stop with `SMS_STUCK_AFTER_TWO_VALID_APPROACHES`. Invalid arguments, rejections and observations are not approaches. The Teacher packet now retains these events, and Teacher procedure steps may name the generic tools.
- **SMS integration.** The continuous Campaign Doer receives `open_sms_campaign`, `observe_sms_stage`, `advance_sms_stage`, the generic tools and the optional proven shortcuts `set_sms_field`, `select_sms_audience_label`, `use_sms_template`, `apply_sms_schedule` and `select_sms_tag_dom`. The provider no longer sees the step-wise V2 projections (`browser_dom`, `browser_options`, `browser_search`, `browser_verify`, the Audience picker step tools, `view_sms_tag_popup`, `click_sms_tag_add`). The V2 helper remains private to the composed shortcuts. The controller no longer forces tool choices. The coaching prompt is replaced by a role prompt with the channel contract (`modules/sms/channel_contract.py`). Generic Schedule writes keep the five-second settle, measured on the rendered page instead of field recognition.
- **Budgets.** Campaign Doer: 90 requests (cap 150), 1.6M input tokens (cap 2.5M), 220 tool calls, 10 calls without new state, recursion limit 600. The SMS session has 1,000 browser actions. Teacher budgets are unchanged and independent.
- **Verification.** New `tests/test_browser_capabilities.py`: 9 tests, including two in actual headed local Chromium. They cover the action boundary, readback, the `aria-hidden` glyph, overlay discovery, rebinding, accessibility refs, the private MCP router and client, a privacy-checked screenshot and pointer, and the nested Observer readback. The focused suites show no new failures against the baseline's 31 pre-existing failures and 10 pre-existing SMS DOM full-workflow fixture failures. Those 10 need `CHROMIUM_EXECUTABLE_PATH` in the process environment and stop identically before and after this change. Login, RCS and WhatsApp launch paths are unchanged. Live tenant compatibility, Observer recognition of every live field, and Preview success are unverified.

## Autonomous Login application navigation, 1 December 2026

Login-only run `6624e5bc59b74036b0c961b6f01dc3de` reached the owned unified dashboard with all route and document-identity checks passing. Across 53 completed samples, indexed 0–52, the document-rendered predicate passed and the four Campaigns-dependent predicates stayed false. Screenshot capture was skipped because privacy scope was unavailable. The same run’s post-submit readiness trace recorded a rendered `NAVIGATION_LANDMARK` before the independent verification began.

The existing verifier now reobserves that application navigation on the exact protected dashboard and requires a complete document. It uses the existing bounded route settling, ownership and security checks. Login proof is independent of Campaigns rendering or data. The operator’s expected `?_smt_c=1` dashboard URL is accepted, and the route diagnostic records a boolean query match. Seventy-seven focused tests passed, including headed Chromium with application navigation and no campaign list.

### Live Login-only verification

Run `18842437a2794b0388992ae9d9085d7f` finished with `AUTONOMOUS_LOGIN_VERIFIED`, an independent `AUTHENTICATED_AND_VERIFIED` receipt and `CLOSED_AND_PROFILE_REMOVED` cleanup. The active owned tab matched the approved tenant’s unified dashboard and expected query. By sample 2, the rendered document and application navigation were stable. The run submitted credentials once and performed zero campaign actions. The operator reported 26.391 seconds overall, and the workflow receipt recorded 26.360 seconds. Four Login Doer requests used 11,690 input and 173 output tokens for 11,863 total, including 8,544 cached input tokens and zero reasoning tokens. The Campaign Doer and Teacher did not run. The retained receipts are in `outputs/human-assisted/login-whatsapp-18842437a2794b0388992ae9d9085d7f/`.

This is one live verification of autonomous Login-only. Formal three-run graduation remains pending and requires three distinct eligible live campaign runs through independently verified Preview with fresh owned Login, matching approved payload and strategy bytes, observed procedure use, and confirmed cleanup. This Login-only receipt contributes zero qualifying Preview runs.

## Autonomous Login tenant landing, 1 December 2026

Login-only run `98821c09a4e44cc2b5fa862a5eb30bd6` submitted credentials once. The first coherent Login context on the protected host recorded a path SHA-256 that matches `/bajajfinservmarket/admin/index.php/`. The immediate exact-dashboard prerequisite stopped sample 0 with only `tenant_dashboard_route` false. The run captured no subsequent route or authenticated application evidence and confirmed browser cleanup.

The existing verifier now uses the same deadline to observe the authorized admin landing and then verify stable DOM and accessibility evidence on the exact unified dashboard. Expiry, ownership, authorization and security failures still stop immediately. Login-only records changes in allowlisted routes and failed predicates. If the browser stays on the landing route, the result records a readiness timeout and omits dashboard pixels. Whether the live tenant advances from that landing within the window remains unverified.

The focused suite passed 94 tests, including headed Chromium with a coherent same-tab landing-to-dashboard transition. A broader Login check reproduced a pre-existing `mcp_mode` NameError in the isolated WhatsApp v2 gate fixture. This work used local fixtures and no runtime provider requests.

## Final Phase 1 integration, 1 December 2026

Login-only run `0a910955be0a42c292b410820d9a3c75` retained one submission and `APPLICATION_READY_AUTH_UNVERIFIED` with a navigation landmark. The autonomous verifier sampled the coherent dashboard 136 ms after the submit tool returned and stopped on all seven legacy predicates. Its single sample cannot distinguish later rendering from a markup mismatch. Four earlier sanitized Campaigns diagnostics on the exact dashboard route recorded a Campaigns link, a Campaign name column and ten visible rows after an initial sample without those landmarks. They also recorded no recognized Campaigns heading. The new verifier polls for the observed list indicators and corroborating accessibility evidence while repeatedly checking the owned exact tenant document and security negatives. Login-only saves sanitized predicate and route evidence and requests a redacted screenshot through the existing privacy checks. The live accessibility shape and new Login receipt remain unverified.

The approved SMS and RCS schedule is 2 December 2026 at 16:00 Asia/Kolkata. The payloads changed only at the scheduled date. The exact SMS SHA-256 is `2d7e720e9c458edaf12307e7edbce6c2583037b89cc1acee03c00bc68e2c0c7c` and the RCS SHA-256 is `6b102144ec2a7bb208b488504880dc662b5ce0f22016d2f59f9477d5f1af38fe`. Eligibility still checks prior grants against their original evidence and cleanup. Both autonomous campaign check-only launchers exited successfully with fresh UUIDs and recorded no reservation or claim.

RCS run `e818141199da41ba889c92f57621b618` stopped safely after repeated rejected Schedule calls. Teacher rejected the proposal and the strategy hash stayed the same. For repeated Schedule rejection or autonomous recovery exhaustion, another authorized slot now requires a validated, active strategy change for the blocked field or stage. Safety checks, claim retention and authorized Preview repeatability continue to apply. No live Netcore execution or paid inference was performed for this integration.

The focused run passed 183 tests with 11 opt-in cases skipped. The supervised Login case also passed in a separate headed Chromium run. Ten optional SMS full-workflow fixtures failed both on the renewed schedule and with the pre-renewal SMS contract restored in memory. The stops concern Audience destination readback or continuous Doer progress. The focused browser tests passed for Login DOM and accessibility observation, tag actionability, calendar application, RCS TTL and pre-dispatch recovery. All 958 retained records included in the integrity comparison were byte-identical.

## Phase 1 launch-readiness corrections, 1 December 2026

Local engineering only; no live Netcore execution or runtime provider inference. Each SMS/RCS iteration now creates its own browser-bound grant before reserving its UUID, bounded by the operator's single `--launch-expires-at` ceiling (never renewed); a grant or schedule failure is recorded as `*_ITERATION_NOT_STARTED` inside the batch, leaving the UUID unused. Launchers default the ceiling to 15 minutes per supplied UUID and print it. RCS budget-stop eligibility accepts autonomous `AUTHENTICATED_AND_VERIFIED` receipts. RCS autonomous recovery exhaustion with `NOT_DISPATCHED` is terminal for the Doer but retry-safe; a pending dispatch remains `uncertain_write`. SMS history accepts verified Preview and sealed retry-safe model/recognition/observer stops without reconciling claims; security, authorization and uncertain outcomes still block. The SMS launcher accepts one to three distinct UUIDs; RCS no longer defaults to a fixed UUID. Autonomous Login stops retain sanitized named predicate booleans; `run-rcs.ps1 -LoginOnly -Autonomous` stops at the independently verified dashboard with a payload-free grant that cannot authorize campaign entry.

SMS tag: local Chromium confirmed that an `aria-hidden` `mat-icon` add glyph was found by `chipParts` but rejected by accessibility visibility (`SMS_TAG_OWNED_EXISTING_OPTION_UNVERIFIED`). A contained glyph now needs visual actionability only, while the owned row keeps accessibility visibility; inert, disabled, invisible and out-of-row targets stay rejected. Whether the live tenant's glyph is `aria-hidden` is unverified. Twenty-three pre-existing failures in `test_sms_phase2_contract.py`, `test_sms_preflight.py` and `test_sms_working_strategy.py` are unchanged from baseline.

## SMS tag target and evidence repair, 30 November 2026

The new SMS mission authorizes this scoped engineering work after the preceding RCS assignments. Latest failure `6a0bcbab10c24f3699b19190d2ca6233` opened/searched the owned tag picker and dispatched selection, but retained postfailure state had no chip. The same option-row/plus representation also succeeded in `031361e34d684b5a9cab37caa13d782f`; the actual native hit target and transient chip history were absent. The live cause therefore remains unresolved.

SMS selection now aligns with the existing DOM procedure's distinct plus target. Protected, bounded before-dispatch/native-click/chip-history diagnostics survive unsafe readback failure and Teacher packet compaction. Actual failed tag operation remains separate from earliest terminal unresolved field. Safe pre-dispatch rebinding is bounded; selected-chip readback remains exact and now requires two successive matching samples within an elapsed five-second window. Security failures and uncertain mutations remain terminal. No shared Login, WhatsApp or RCS implementation, payload, stable skill, strategy or runtime budget changed.

The final focused run passed 68 tests with two skips; additional actual MCP and visual tag checks exercise the changed dispatch hooks. Actual PowerShell check-only passed without reservation; an immediate pre/post comparison of 144 historical records retained their hashes. The full snapshot was not persisted for a later whole-session comparison; final eligibility and the named predecessor's reported hashes were checked again. Payload remains `aeebe367b8c3ab4ea5e0b304725886ddfb5abc67ef32c4374cbe0aee46f72b7a`, scheduled 1 December 2026 at 16:00 Asia/Kolkata. No Netcore or runtime provider execution occurred. See [investigation, verification and operator command](sms-tag-resolution-2026-11-30.md) for exact evidence limits and the identical 24 pre-existing failures in baseline/current focused checks. This is local engineering verification, not live Preview completion.

## RCS Schedule pre-dispatch recovery contract, 30 November 2026

Run `2039fe13211e4ec08ae42257d3a554d5` reached five-second Schedule readiness but failed Send later at `e167` with `RCS_TARGET_STALE`, before claim/dispatch for that field. The binding window contains three native-node observations (initial identity and the locator's two checks), followed by the refresh sample's two frame reads, with no subsequent document/native-identity check. This identifies the refreshed-target equality branch. The old trace did not retain whether the refreshed selector was missing or different, nor the readiness/selection subpredicate. New named binding and refresh diagnostics retain these distinctions. The sealed hash and confirmed cleanup were checked; historical outcomes were not rewritten.

Confirmed executor/contract defects were the failure-cache veto on a proven pre-dispatch stale operation and visual-only focus validation applied to legitimate Schedule DOM/accessibility observations. Send later now composes one bounded DOM rebind and an independently matched accessibility/native-node approach, always rechecking protected document, readiness and actual state. It never retries pending or uncertain dispatches. Legitimate Schedule focus works without images. Repeated rejected calls stop; genuine field progress resets that rejection counter. Existing screenshot privacy restrictions are unchanged.

After safe autonomous exhaustion, a scoped handoff can select only Send later, then apply the approved date/time after independently reading the actual complete default TTL. An event guard blocks other fields, TTL changes, unapproved picker values and all save/publish actions. APPLY requires the approved calendar values and an owned send-date opener. Manual events are claimed and recorded; independent readback, not confirmation alone, establishes success. The same Doer then owns Save and Preview. Timeout, lost ownership, unexpected changes or uncertain writes remain fail-closed. The handoff fits inside the existing 60-second MCP call window with verification margin; if necessary it defers before manual interaction to a fresh call without rerunning exhausted approaches. Assistance is not recorded as autonomous composed success and remains excluded from graduation.

Twenty-four focused recovery/preservation tests and the additional assisted-evidence regression passed. Actual headed local Chromium covered a stale rebind with exactly one native click, the mode handoff and independent selected-state readback, guarded APPLY and approved date events, blocked TTL/save actions, and the existing payload-derived calendar path. Five-second readiness and TTL recognition remain unchanged. Python/MCP signature/schema checks and the actual PowerShell check-only launcher passed with unused UUID `a6d77b7c-1ad4-475d-85c2-bd0e3636ca06`. The approved digest remains `d1d6290894497a74f7e370d327a5a2a9146344f056e1583c133362e7f49cc72d`; Teacher strategy `13c30dafd0d746acb6da2ebe240212c1` is preserved. No Netcore run or runtime provider inference occurred. Live operator/calendar compatibility, actual complete TTL readback and final Preview remain unverified. Local browser cleanup was confirmed.

## RCS declined initial handoff eligibility, 30 November 2026

Attempt `0da40ca7-0bf3-4a49-b6b2-5aab20de16d5`, run `77285da388804b408c517cbd1823d0f8`, verified Setup fields and recorded an initial overlay handoff at `e68` with `NOT_DISPATCHED`. The operator selected no; `e69` ended with terminal `RCS_OPERATOR_STOP`, authorization ownership and retry_safe=false. No transition dispatched and dispatch_uncertain=false. The sealed evidence hash and confirmed process/profile/transport cleanup receipt were checked. Earlier tenant-declined attempt `a705526d-b631-4990-b9e0-0a90d27a46d4` has a reservation and outcome but no campaign claim; it was not the blocking claim. Setup field persistence remains claimed and is not represented as absent.

Eligibility now permits a separately authorized independent attempt to isolate this exact initial Setup handoff refusal only with linked exact grants, intact sealed evidence, independently verified Setup fields, an explicit no decision, no prior transition or pending-write failure, and confirmed cleanup. The original stop remains terminal and non-retryable. Ordinary execution, other authorization/security stops, uncertain dispatches, used UUIDs and same-name locks retain their checks. Campaign procedures, skills, TTL, calendar and budgets are unchanged.

Eleven targeted decline tests and four existing independent-eligibility checks passed, as did Python compilation and diff whitespace checks. The actual PowerShell launcher passed check-only with fresh unreserved UUID `f3c4cf65-597c-4fde-8b52-23a88acd4ae6` and unchanged approved payload `d1d6290894497a74f7e370d327a5a2a9146344f056e1583c133362e7f49cc72d`. Historical claim, reservation, outcome, sealed evidence, terminal events and cleanup receipt hashes were unchanged across check-only. Teacher strategy `13c30dafd0d746acb6da2ebe240212c1` remains active. No live browser or provider inference ran during this task.

## RCS TTL candidate ambiguity and five-second Schedule readiness, 30 November 2026

Run `a64c6a35a16d460e8e55c8a3d0d671c6` sealed `SECTION_AMBIGUOUS` at `e176`, `e178` and `e180`: two heading-derived sections, with zero mode/control diagnostics because discovery returned before candidate inspection. `e181` stopped calendar access. The sealed hash matches the outcome; cleanup was confirmed. These records do not identify whether the second live scope was Summary or a nested wrapper. No exact DOM identity is inferred from the counts.

TTL discovery now inspects up to eight candidate scopes before deciding ambiguity. Summary-like label scopes without radio controls do not qualify as configuration sections. Nested scopes collapse only when both bind the identical checked Specific date and time radio and identical expiry DOM node; the innermost owned scope is retained. Distinct configuration controls remain ambiguous even with equal displayed values. Every inspected scope records mode/control counts, bounded labels, status and nesting relationships. The original expiry and mode snapshot and calendar prerequisite remain enforced; TTL is never changed.

The minimum Schedule settling period is five seconds, retaining loading, actionability and stability checks. Seven focused tests passed, including actual headed local Chromium for Summary/nested scope ownership, unresolved distinct configurations, unchanged TTL, and the existing calendar procedure from November to December 1, 2026 at 16:00 through APPLY with independent applied-value, timezone and Summary readback. Calendar production code is unchanged; its expected year/month/day/hour/minute derive from the approved payload, also checked with different payload components. Local browser cleanup was confirmed. This does not establish live tenant compatibility or Preview success.

The approved payload digest remains `d1d6290894497a74f7e370d327a5a2a9146344f056e1583c133362e7f49cc72d`. Latest Teacher strategy `13c30dafd0d746acb6da2ebe240212c1`, SHA-256 `879a533da512cecede9993dd932f432c02d313b85c0b3e9a760fb42ee56dff8d`, is preserved. No live execution, inference, historical-record rewrite or graduation occurred during this correction.

## RCS targeted TTL correction and schedule renewal, 30 November 2026

Attempt `49870392-ffa0-4a0e-99d6-0949e1fd55be` independently verified Send later at `e168`, then failed the original TTL prerequisite at `e173` and `e186` before calendar access, APPLY or Save and Preview. Cleanup was confirmed. The supplied Schedule screenshots show separate When to send and Time to live sections; the expiry label is partially obscured. A local headed Chromium fixture reproduced the old label-only lookup returning null for a separately labelled expiry control.

RCS now reads only the owned TTL section's selected mode, unique associated control and displayed value. Named diagnostics distinguish section/control absence or ambiguity, unverified mode, unreadable value, unsupported format, invalid expiry and changed defaults. Unknown binding triggers one section scroll and up to three independent readbacks, preserving input state and pending-write state. DOM diagnostics retain bounded labels, control metadata and date-shaped displayed values. Calendar access and final progression still require the unchanged default expiry. No TTL value or duration is synthesized.

The approved payload send date is now 1 December 2026 at 16:00 Asia/Kolkata. Its digest is `d1d6290894497a74f7e370d327a5a2a9146344f056e1583c133362e7f49cc72d`. The independent route recognizes only the explicitly approved old-to-new exact digest pair and verifies retained claim/outcome agreement, sealed evidence and cleanup. Historical records remain unchanged. The active Teacher Schedule guidance remains version `47423b6dd5ea4936a36435f6b86bc163`, SHA-256 `bb52c2798a5dfb7580fda5b6de52d02ac8f1b1abbe737b32baaa9faed6a4db40`.

The actual PowerShell launcher passed check-only with unused UUID `09c59151-2743-4fc1-9962-db52cc6e960f`; no reservation or live execution occurred. The 28 targeted tests cover owned-section isolation in actual local Chromium, Summary-label exclusion, expiry classification, preservation of TTL and pending state, schedule-only grant restrictions and historical-proof rejection. Local browser cleanup was confirmed. Python compilation, PowerShell parsing and diff whitespace checks passed. These local checks do not establish tenant compatibility. The precise live TTL binding, calendar completion and final independently verified Preview remain unverified. No strategy graduation is claimed.

## RCS implementation integrity review, 30 November 2026

The focused review is recorded in RCS_INTEGRITY_REVIEW.md. The accessibility call now has compatible defaults. Confirmed corrections retain strategy lesson metadata through projection, handle redacted historical stage receipts, communicate Teacher analysis-only restrictions before inference, clear pending state after verified existing schedule readback, and guard unreadable calendar time values. The blocked-transition path can use the existing operator console for a single scoped overlay handoff with independent document and field verification. Operator assistance is recorded and excluded from autonomous graduation.

Local checks passed for 234 direct method-call bindings, all seven Doer/Observer tool handler schemas, actual Deep Agents initialization, startup validation up to the browser constructor, all four stage transitions, local Chromium calendar interactions, Schedule delayed readback, iframe hit-test diagnostics, handoff acceptance and stop paths, registry consistency, Python compilation and PowerShell syntax. These establish implementation compatibility. Netcore iframe ownership, its dismissal, final default TTL and final Preview remain live-unverified. No live attempt or paid inference occurred during this audit.

## RCS blocked Next Step inspection, 30 November 2026

The transition guard now center-scrolls the intended action and records the intercepting element's tag, role, geometry and association with a known popup, banner or dropdown. A dismiss control can close its associated verified overlay when that overlay intercepts the action. Unknown blockers trigger the existing accessibility inspection and return the pre-dispatch failure for distinct recovery. Teacher stage inspection hypotheses require a cited safe transition failure and are rejected if that inspection already ran.

## Independent RCS eligibility, 30 November 2026

RCS previously applied the ordinary prior-claim stop to independent attempts even when a fresh UUID and an additional same-name test draft were explicitly authorized. The independent route now accepts retained uncertain-write claims with the exact payload, linked outcome, intact sealed evidence and confirmed browser cleanup. Historical claim and outcome hashes are captured in the new reservation. Prior records retain their unresolved status. Ordinary execution, used UUIDs and same-name concurrency locks keep their existing checks. The existing fresh Incognito session, protected campaign tab and fixed creation URL remain the entry path.

## RCS Schedule readiness, 30 November 2026

Run 60886a2422cd47cbb4a881e0e49c2e82 verified Setup, Audience, template and message preview. Schedule became visible, but the Send later click was followed by six unchanged readbacks. No Save and Preview dispatch was recorded. The run retains its uncertain persistence claim and blocks a new attempt pending independent reconciliation. Slow Schedule rendering remains the operator's hypothesis.

After coherent Schedule entry, RCS now observes a minimum 2.5-second settling window and checks loading, control enablement and stability. Send later uses bounded passive readback after at most one click. An unverified click still stops as uncertain. The existing calendar, saved date verification and default TTL safeguards remain in force. Teacher accepts a Schedule readiness lesson only from staged live evidence, and verified Preview triggers a readable strategy version export without changing the stable baseline.

## RCS transition recovery, 30 November 2026

Run a81e6731ef314038b67c8d42e5915e50 verified Setup and reported RCS_TRANSITION_TARGET_STALE before any transition dispatch. The old guard merged multiple predicates into one result. The retry cache and model fallback then treated the failed request as an attempt that could not be recovered. Three preceding runs recorded Setup-to-Audience dispatch and independent verification.

RCS now uses the same control predicate in Observer binding and dispatch, logs individual pre-dispatch failures, and performs bounded fresh binding with independent source readback. A popup-only click receives a fresh binding after verified closure and safe network observation. The controller can recover after a proven pre-dispatch failure. A dispatched or uncertain transition remains non-retriable. Teacher prioritizes the causal transition evidence and can validate a stage-level lesson when recovery, dispatch and destination verification are all cited.

Focused Python checks exercised retry safety and replayed the latest sealed evidence into the Teacher packet. A local Chromium probe verified stale-target rejection, popup-only handling, rebinding and Preview grant scoping. Netcore behavior and final Preview remain pending live verification.

## RCS startup configuration correction, 30 November 2026

The previously authorized run `a9f13e2d8a2a4c69b8918c1e7fdced10` reserved attempt `e7838373-c5e5-4c9d-b347-cf64b92f0940` and stopped before opening Chromium because the RCS runtime requested 1,500 browser actions and the shared startup validator accepts 30 through 1,000. The RCS limit is now 1,000. RCS invokes the existing startup configuration, authorization and budget validators before reserving an attempt. Startup failure summaries include elapsed time and per-role usage in the terminal, with sanitized summaries saved for live launcher failures.

The actual shared startup path accepted the effective configuration up to the Chromium constructor. The check stopped before browser creation and blocked network access. The reservation and original evidence remain available. Live verification through Preview is pending.

## RCS progression and execution visibility, 30 November 2026

Runs `5a4ee4e8fa45424fbfc369ad39b6385f`, `03bd74bd7cd641c9a199427a2672b6f6`, and `1aa05420e5db484f81b0d28e1756d406` all independently verified Audience, then reached the 46-request Campaign Doer cap without requesting Audience Next Step. The current Doer retains verified fields and readiness across model turns, recommends immediate progression, and uses a once-per-stage fallback through the same guarded MCP transition if the Doer continues without requesting it. The next run permits 120 Campaign Doer requests with independent Login and Teacher budgets.

RCS binds the in-page Important Update / RCS Price Revision banner and independently verifies its dismissal. Teacher records sanitized proposals and validator decisions and can apply supported efficiency and recovery guidance. The old reviews retained generic rejection statuses and usage, so individual historical validator reasons are unavailable. The new shared console renders actual decisions, browser operations, readbacks, strategy changes and usage. Confirmation of Content, Schedule, preserved default TTL and Preview requires a newly authorized live attempt.

## RCS campaign preparation, 29 November 2026

RCS is the active local engineering scope. See [RCS run instructions](operations.md#rcs-campaign-through-preview). The dedicated module connects supervised Login to a continuous Campaign Doer with a private MCP catalog and deterministic Observer. It uses the WhatsApp picker, calendar, transition guard and route primitives where applicable. The complete RCS route has no live result yet.

The approved payload SHA-256 is `fa4fe9b1a96c2923d403650781298dff717570792169d06070da9083cc54d89f`. The first prepared attempt UUID is `0c197905-ea25-44f4-9785-715074ff7db7`. Launcher preflight confirmed the UUID was unused and that the 30 November 2026 16:00 Asia/Kolkata schedule was in the future when checked. The launcher rechecks eligibility before any run.

Python compilation, generated browser JavaScript syntax, the launcher preflight, RCS grant and stage-contract probes, private MCP Observer/Doer catalog and image transport probes, and 23 focused existing MCP, Login handoff, and Teacher tests passed. The request included written UI instructions. The referenced screenshots were absent from the attachment. Netcore field bindings, transition persistence, final Preview readback, the actual default TTL, visual recovery, Teacher transfer and cleanup in the RCS path need live validation. No supervised field recovery or independent reconciliation action is active in this launcher. No live RCS browser, provider request or token usage occurred during preparation.

## RCS Incognito campaign tab, 29 November 2026

Live run `2e04d1f575af403d8da8d995a19ddb9f` recorded an allowed top-level request and a document commit after operator-confirmed Login. Its post-navigation checks confirmed the active SDK page and expected host. The saved coherence result combined URL, frame, loader, and document stability comparisons, so the exact live mismatch remains unconfirmed. The run ended before Setup verification or any campaign write. Both previous RCS attempt reservations are preserved.

A headed loopback probe reproduced Stagehand `page.url()` omitting the fragment while Stagehand and CDP document reads returned it. RCS now uses the existing native Incognito startup and admits an exact new tab opened from the protected dashboard in the same context. The dashboard remains primary for Login ownership. The RCS Doer and Observer use the exact new tab through MCP. The navigation readback checks live document URLs, frame, loader, stage route, and target ownership. It records individual failed predicates during the bounded read-only stabilization window.

The focused headed loopback probe verified same-context tab creation, the retained source tab, fresh document binding, actual Doer and Observer MCP Setup readiness, wrong-tab refusal and owned-browser cleanup. Live Netcore Setup and Preview remain pending. Fresh attempt UUID `4d470755-2412-48ff-8688-c2f7c14ccb67` is prepared for separate authorization.

## RCS independent learning batch, 29 November 2026

The RCS setup path now reuses the WhatsApp GA ownership helpers, records missing versus conflicting tag Summary evidence, and tries an explicitly owned popup dismissal before Next Step. The popup procedure comes from the operator's observation and still needs live verification. Visual recovery records individual privacy predicates and permits scoped wheel scrolling when an image cannot be released. The independent launch path keeps historical claims and the same-name lock under the exact payload and explicit fresh UUID grant.

Run `d9ecbc62e9664dfc8d24486e3493ddf5` verified Setup and campaign name. The new GA binder found one anchor and one nearby switch, but no GA write or Off readback occurred. Bot picker opening dispatched once and its popup ownership could not be established. Screenshot privacy checks recorded an inventory change and a closed host whose inability to paint could not be established. The Doer could not select the bot, advance, or reach Preview. Cleanup completed. Teacher analyzed the sealed evidence without validating a new strategy. The batch stopped with two fresh UUIDs unused and both the new and historical persistence claims retained.

## RCS continuity and resumed iterations, 29 November 2026

The independent batch proceeds after confirmed cleanup and a retry-safe failure regardless of whether Teacher changes working guidance. The controller still stops for an operator decline, unresolved dispatch, authorization or session failure, unconfirmed cleanup, or a terminal execution defect. The picker supports inspection and a bounded alternative keyboard opener using a freshly verified closed control with independent selection readback. Visual recovery accepts an approved field crop and retries transient capture changes once under the privacy checks.

Iteration 2, `e907c246e0774412988a0a88830bbdbe`, recovered the Bot popup with the keyboard and verified all four Setup fields. Setup Summary verification stopped Next Step before dispatch, and the model exhausted its input-token reservation. Teacher's initial evidence submission exceeded the local input cap. The bounded post-cleanup review made two provider requests and published no strategy update. Both the original outcome and review and the follow-up review were retained. The subsequent correction limits the active model history and distinguishes unreadable Summary values from explicit conflicts when the form values are independently established.

Iteration 3, `3c4d47ece6fd46039ebdcd3c699ff5d6`, ended when the operator declined tenant confirmation. It performed no campaign actions. Both browsers closed and their profiles were removed. No resumed attempt reached Preview, and both authorized UUIDs remain reserved. The stable and working skill bytes did not change.

## RCS Setup progression and budget correction, 29 November 2026

Run `e907c246e0774412988a0a88830bbdbe` verified all four Setup controls, then stopped before Next Step because tag and GA Summary extraction did not corroborate the form. The Observer now reports MATCH, UNREADABLE, or MISMATCH. Readable conflicts stop progression. Independently verified source fields remain sufficient when Summary is unreadable. The request included the operator's screenshot description, and the attached file contained only text.

Next Step uses a current hit test. A popup-only action must target an owned passive affordance with no transition grant. A fresh dispatch is allowed once closure, retained source state, and no observed write-like request are confirmed. Any granted or uncertain dispatch awaits independent destination verification. The one-off Chromium check verified the three Summary outcomes and the guarded popup-only then Next Step split. Live Netcore progression remains unverified.

The run reported 64,651 Campaign Doer input tokens while conservative reservations accumulated to 591,818. RCS now settles each request once against complete provider-reported usage. Missing usage keeps its reservation. The existing compact message window remains in place. A transport-isolated check passed the actual metering callback and serialized the bounded Teacher request at 5,695 of 8,000 input tokens.

The versioned RCS working strategy records the successful Bot keyboard recovery from events `e40`, `e41`, `e46`, `e50`, and `e51` in that run. The stable skill and historical strategy versions are retained. Three fresh UUIDs are prepared for a separate explicit live authorization.

## P0 review of the single live Content attempt

Run `173c96c4899f443bbdef87d01013dae3` verified Setup, Audience, Channel, Sender ID and Custom domain. The Content recognizer reported two visible forms, five candidate roots, no visible main landmark, and two field anchors in the selected stage container at event 5852. The nine discovered rows came from the selected Content form. They comprised the form, three comboboxes, three labels, one custom element and the Clear link. The separate Next Step candidate came from the transition binder. The discovery traversal and AX query excluded the second form and page siblings. Unowned overlays, other frames, shadow-only DOM, and subtrees excluded by the visibility and privacy predicates were outside this inventory. The trace cannot establish whether Template was in any excluded region.

| Event | Target | Protected document and geometry |
| --- | --- | --- |
| 11611 | Reference-free `delta_y=500`. The form was not scrollable and the handler called `window.scrollBy`. | Page Y 0 to 500. Form origin (81, 171) to (81, -329). |
| 12084 | `DOM.scrollIntoViewIfNeeded` on the unbound in-form label linked to event 11858. | Page Y 500 to 20. Label origin (83, -164) to (83, 316). No nested scroll offset was sampled. |

The scrolls did not identify a Template target or establish movement toward it. The terminal PNG is a paint-isolated, masked crop of the same Content form. Both Doer image deliveries were transient and their pixels are absent from the archive. Within the inspected form there were zero visible cards or matches for the exact Template name and ID. No discovery candidate matched either approved identifier and no Template-owned action was dispatched. The candidate filter can omit generic elements without semantic cues, and the label allowlist suppresses unfamiliar names. The archived data does not establish whether either filter removed a Template control specifically.

The original Teacher packet admitted only channel events 8250, 8361, 8404, 8405 and 8429 as citable events. Compaction prioritized verified earlier procedures and budgeted bulky repeated observations ahead of recovery. The compiler now links the first blockage, scoped observations around each scroll, accessibility, screenshot checkpoint and the final outcome before adding earlier verified procedures. Stage and candidate facts preserve the original sealed event IDs through the alias map. The bounded replay uses the same Teacher cap.

Request 40 failed after a 30-second OpenAI read timeout. The trace recorded 44 responses and 45 dispatch-ready requests. The reported subtotal was 252,133 tokens. Usage for request 40 is unavailable. The Campaign Doer now classifies the typed timeout as `PROVIDER_READ_TIMEOUT`. It can retry the model call once per attempt under the existing per-role limits, after checking the same protected document, campaign stage and mutation count. The retry stays inside model middleware and does not replay a tool call. Reports retain known usage subtotals and represent an incomplete total as unavailable. Verification used the saved evidence and local model stubs. No fresh live diagnostic, browser launch, inference request or batch was performed for this review.

See the [focused diagnostic plan](operations.md#focused-sms-template-diagnostic-awaiting-approval) for the observation needed before changing discovery or Template binding.

## P0 SMS discovery and recovery correction, 26 November 2026

The sealed runs `d020ef8abe804d548debd9f26967a810`, `46959f1d0f044333a9165161fa592b7d`, `b5a28faf308e41129d309296df56930c`, `89684fd21bef497799f8cb4a78471a21` and `6374d08980da4f7687ab5f5b8d1cbba9` independently verified Setup, Audience, Channel, Sender ID and Custom domain. Template blocked before dispatch in each run. The five runs made 13 Template shortcut calls and zero scroll calls. They stopped with `SMS_STUCK_NO_MEANINGFUL_PROGRESS` and confirmed owned cleanup. The shared scope only issued field references for text, radio and select bindings. The Template shortcut depended on an exact card shape, and the scroll tool required a reference. Terminal capture retained no relevant Template hierarchy or AX node. All five Teacher reviews returned `UI_EVIDENCE_GAP`. No strategy update was installed.

Saved model usage and elapsed time

| Run prefix | Login Doer requests / tokens | Campaign Doer requests / tokens | Teacher requests / tokens | Elapsed |
| --- | ---: | ---: | ---: | ---: |
| `d020ef8a` | 4 / 11,911 | 38 / 183,452 | 1 / 12,800 | 128.688 s |
| `46959f1d` | 4 / 11,927 | 34 / 162,576 | 1 / 12,885 | 135.281 s |
| `b5a28faf` | 4 / 11,903 | 40 / 195,770 | 2 / 25,781 | 148.500 s |
| `89684fd2` | 4 / 11,911 | 37 / 178,474 | 1 / 12,718 | 145.047 s |
| `6374d089` | 4 / 11,911 | 37 / 176,499 | 1 / 12,606 | 154.640 s |

The Teacher's first response in `b5a28faf308e41129d309296df56930c` cited four Audience preparation events by raw ID. None survived the chronological evidence budget's alias map. The old compactor could leave a preparation candidate pointing to discarded events. The packet now carries a complete aliased preparation candidate only when all four events survived compaction. History remains contextual. Citation validation still requires the supplied aliases and the original evidence predicates.

The existing shared adapter now exposes bounded protected-stage DOM and AX discovery, candidate inspection, page and container scrolling, and diagnostic reference screenshots for SMS. Discovery does not grant field ownership. The executor records recognition predicates and suppresses unchanged shortcut retries. Terminal evidence includes candidate geometry and structural facts when available. Teacher can propose an untested scoped scroll when an offscreen candidate and the actual provider catalog support it. Working strategy loading and report readbacks retain their existing verification rules. A learning batch pauses after an unchanged safe blocker recurs with the same strategy and no eligible update. Explicit repeatability consumes independent slots under the existing safety gates.

The active supervised execution path uses `app/cli.py`, `modules/sms/workflow.py`, `app/browser_mcp.py` and the shared `V2BrowserTools`. The older Page 1 source maps and any historical shortcut descriptions do not establish SMS capability. WhatsApp's reviewed template combobox uses a bound trigger, owned popup and existing option readback. The SMS contract currently has an exact card/menu Template shortcut with name and ID readback. A Template picker inside the live SMS UI has not been identified, so a Template search or select operation has no field-bound shared capability. The Schedule shortcut requires native date and time fields, a separately verified Send later state and timezone, an Apply control and an exact schedule summary. Preview requires protected destination recognition, exact campaign name and agreement across the values displayed. Earlier stage readbacks establish the remaining configured fields. The live Template representation, Schedule controls and Preview display coverage await the first fresh run.

Static schema checks, isolated local Chromium DOM/scroll checks and saved-artifact analysis were used. The five saved outcomes replayed as a two-attempt learning batch and a five-attempt repeatability batch. No live Netcore or provider requests were made. The private one-run manifest awaits explicit authorization, and its UUID is unreserved. See [the prepared execution](operations.md#p0-independent-sms-learning-batch).

## P0 supervised SMS learning correction, 26 November 2026

**Implemented for the existing SMS Preview path. Static engineering verification only.** The prior controller injected Teacher guidance during the active Doer attempt. Saved runs showed a target argument rejected for a target-free DOM tool, followed by an accepted procedure that clicked an already-open Channel picker. Teacher validation ended at the first rejection. Protected crop capture reached the privacy audit and returned an unsupported paint predicate in recent evidence. Other denials included inaccessible shadow ownership and invisible crop geometry.

The continuous Doer now stops before Teacher analysis. The controller seals a protected, sanitized attempt package and confirms owned Chromium and profile cleanup before Teacher receives the evidence, working lineage, loaded guidance and stage provider schemas. The post-cleanup Teacher can make up to two independently budgeted revisions. It receives available privacy-checked image bytes as provider image input. The paint audit now records denial counts for generated content, filters and text shadows.

The engineering check loaded strategy SHA-256 `b71f9f8366a15173bb78f42c647a6c0f3b6fce2f49d686433c61df2f26c31e1c`, which retains the live-verified Audience procedures. Each later run records exact loaded bytes and procedure readbacks. Graduation tracks independent Preview receipts per exact version and requires explicit promotion. Shared SMS schema projection and dispatch use the same stage field calculation. Content observation retains safe Channel result identity evidence where available. The exact approved Channel, later Content work, Schedule, Preview, Teacher image delivery and learning transfer still require live validation.

The pre-edit source checkpoint is `.runtime-state/rollback/p0-learning-architecture`. This change made no live Netcore or provider requests, reserved no UUIDs, and loaded the existing guidance without updating its files. See [the next authorized launch](operations.md#p0-independent-sms-learning-batch).

### Post-dispatch destination readback correction

Run faef578148ea4e09aae4e30ba963d1cd independently verified Setup, dispatched Next Step once at event 1437, and failed the first Audience read at event 1461. The paired SDK/CDP checks at 1446, 1452 and 1460 each passed with the same protected session, document generation and create path. The terminal capture showed the Audience fragment. The read failed because the two protected samples around DOM evaluation differed. The prior successful trace 2ec0114975f24aa98b3352b695dbfc25 recorded the Setup-to-Audience same-document fragment and unchanged query at event 1446. Run 20249837d56540668f906e9341bd9841 also recorded the Audience-to-Content equivalent at event 5486. The old resampling rule already appears in the pre-P0 checkpoint and only covered initial entry into Setup.

All four SMS transitions share the same post-dispatch Observer read. It can now discard one sample spanning the exact authorized source-to-destination fragment on the same protected target, session, generation, frame, loader, origin, path and query. A second read must use the same destination identity and establish the existing readback predicates. Different documents and routes fail closed. A read taken at the source remains incomplete. The SMS Observer MCP client propagates the specific allowlisted route/document error and its unsafe flag. The correction does not dispatch a second click or reconcile a claim. The historical claim remains open.

Focused local checks passed for all four fragment changes, identity mismatch, query changes, rollback and specific MCP error propagation. No offline campaign suite was run.

Live retest e718f3f9ac9d4ddcb88e0292ae187e4b reproduced the fragment change inside the destination read at event 1566. A fresh Observer sample verified Audience at 1581 after one Setup Next Step dispatch. Audience selection and dismissal were independently verified, and event 5805 verified Content arrival. The Doer reached its request limit at Content. After cleanup, Teacher validated an experimental Sender ID sequence in working strategy b878e87e9d780c385bb5af5e9979bd7ae90c0afdd9c88566b354840976a559d5.

The separately authorized final UUID was launched in a fresh interactive session after the first retest's confirmed cleanup and safe stop. Run 08fceff48889439cb6dc51b5dbd967ea loaded that digest, independently verified Setup and Audience, and reached Content at event 5483. It opened and searched the owned Sender ID picker. The selection was not independently verified. Teacher reported a disabled result and no viable selection procedure for the observed state. The single Channel search result displayed bajajfinservmarket_bajajfinservdirect, while the payload approved bajajfinservmarket_bajajfinservdir. No matching identifier was observed. Teacher had no privacy-approved images in either run. Both owned profiles were removed. Schedule and Preview were not reached, and no publishing or sending occurred.

### Content prerequisites and exact Channel mismatch

Run e718f3f9ac9d4ddcb88e0292ae187e4b observed one result for the approved Channel search. The result displayed bajajfinservmarket_bajajfinservdirect, while the approved payload contained bajajfinservmarket_bajajfinservdir. The retained DOM evidence found no exact display or identifier match. Teacher received a terminal field chosen from the latest failed operation. It validated a Sender ID hypothesis against a bound control without independently establishing Channel. The following run opened and searched Sender ID, with selection still unverified. Neither run provided a verified Sender ID procedure.

The shared Content action boundary now requires independently verified current Channel before Sender ID or custom domain mutations. The Doer and sealed Teacher evidence carry the earliest unresolved field and its dependent fields. The Teacher validator rejects guidance for a later field or a dependent field without prerequisite evidence. The older experimental Sender ID strategy remains in history. The loader resolves its eligible Audience parent because the experiment has no prerequisite proof.

Progress compares actual field, control and picker state. New opaque references and revisiting already-seen states do not reset the stall counter. Two corroborating samples around an owned options read can establish an approved-query mismatch. The failure is classified as a payload/option mismatch and does not permit recovery guidance for downstream fields. Executable failures retain their own classification. After a stop, the existing capture, cleanup and Teacher lifecycle remains in use.

The operator confirmed bajajfinservmarket_bajajfinservdirect. A new private payload changes only Channel, with SHA-256 7b5ab2c23460577d74b8351629ce1a42f1dffecb466bbb115ea1c90b932fc22f. It retains 27 November 2026 at 16:00 Asia/Kolkata. The three UUIDs in the private launch manifest await separate authorization. Focused local checks covered the prerequisite boundary, unchanged-state stop, mismatch classification, Teacher validation, strategy reload and payload hash. No offline campaign suite or live attempt was run for this correction.

### Verified Content procedures and post-selection evidence

Run 99deb6bc49f142c9b1e1beb8c588b98c proved the owned Channel path using DOM ownership at 6254, picker opening at 7098, approved search at 7634, the exact existing option at 7942, selection at 8551 and linked Observer verification at 8526. Sender ID moved from unmatched at 8416 to matched at 8527, with no Sender ID dispatch. The earlier Teacher compiler retained a tail and Audience prefix that omitted the Channel trajectory. Its unsafe-attempt gate also blocked retaining earlier independently verified procedures. The current compiler scans the full trace for completed procedures and retains their citations under the Teacher evidence budget. The storage gate accepts verified prior procedures independently of a later uncertain action. The working strategy was backfilled from the sealed live evidence and retains the previous Audience procedures.

The historical Custom domain dispatch at 10124 was followed by an unmatched readback at 10148. The terminal DOM and accessibility evidence established a uniquely associated combobox with the picker closed. The archive did not retain the exact selected option text or identifier, post-click readable value, or repeated post-click samples. The original cause remains unproven. Shared Content selection now bounds read-only settling to two seconds on the exact same protected owner and records safe option/display representations. An absolute root URL with the same scheme and authority may compare equal with an implicit root slash. Different schemes, hosts, paths, query strings, fragments and ambiguous bare hostnames remain disallowed. The historical claim is retained.

The earlier Content screenshot denial recorded nine unsupported generated-content elements and running animations. The privacy audit now recognizes a fixed allowlist of Material UI ligatures, admits opacity-only animation where geometry stays stable, and waits longer for motion to settle. The document, shadow-root, geometry and mask checks still gate every crop. Live PNG delivery remains an independent acceptance check.

Live run 6ad1de11377f4c2e9bd82596302b128b loaded working strategy 4cadcfde53f9f7af40bc7638ea26ea70dc0da9118e8cf2481d9f5487a983917a and independently exercised both Audience inclusion and the retained Channel procedure. Sender ID again matched after Channel. At event 9630 the owned Custom domain option displayed the exact approved absolute URL with a trailing slash and provided no identifier in the audited attributes. Observer then sampled the same protected control five times. Every sample showed one 24-character different representation with the same digest. Neither an observer ownership error nor a transient read was observed within the bounded window. The actual displayed string and application persistence remain unknown. The attempt stopped before Template and retained its claim. The last UUID remains unreserved.

Teacher reviewed after cleanup and received no PNG. The renewed Content privacy audit still recorded nine unsupported generated-content elements and active animations. The Teacher narrative misidentified the terminal Custom domain action as a second Channel selection. The captured Teacher packet now prioritizes an explicit field-level unsafe dispatch summary and post-selection samples. A focused saved-trace check established the correct Custom domain attribution and retained Channel evidence. No additional live retest of that Teacher packet occurred.

### Independent batch continuation and scoped live evidence

The independent batch now separates attempt outcomes from batch blockers. A fresh UUID can proceed after an attempt-level budget stop, unresolved UI, or a Teacher review that produces no validated update. An unsafe terminal mutation permits independent continuation only after confirmed cleanup, verified operator grant, and exact checks of the prior UUID claim and sealed attempt evidence. Security, authorization, executable and unclassified unsafe failures still stop the batch. The schedule is checked before each UUID reservation. The ordinary same-name path retains its existing history checks.

Custom domain evidence retains bounded diagnostic display segments around the approved host, audited selected attributes, accessibility value from the exact bound control, and safe option identifiers. Unapproved URLs with sensitive components and opaque values retain redacted fingerprints. These fields describe actual readings and do not change the exact semantic verification gate.

For authorized terminal screenshots, the capture path can temporarily suppress generated decorations and pause CSS animation with a Chromium inspector stylesheet. It restores the stylesheet after the screenshot and still applies the protected-document, node identity, shadow inventory, geometry and pixel masking checks. This fallback affects only capture after the Campaign Doer stops. Production provider image receipt must be confirmed from live review telemetry.

### Completed five-run audit and Custom domain Observer correction

The five-run batch completed with owned cleanup after every attempt. Each run dispatched the exact existing Custom domain option displaying http://m.bmkts.in/ and then failed the Observer comparison. The same bound combobox returned http://m.bmkts.in/ Clear in both its DOM display and accessibility value throughout all five readback windows. The archive has no underlying selected identifier. The shared selected-value fallback treated the full trigger's text as the selected value. It now excludes one structurally identified, visible Clear action within the owned selected display and keeps the exact value/URL comparison. This change does not infer equivalence from a text suffix, change the payload, or replay a selection. Its live applicability to the tenant's actual button structure remains unverified.

Eight Teacher corrections across eleven returned responses carried the same generic lesson rejection. None of the five archived alias maps exposed a lesson pair accepted by the old canonical validator. It required a legacy capability/action pair or a separately retained Audience dismissal pair, and excluded a linked successful browser action even when its independent readback was present. Rejected response bodies and per-predicate details were not persisted by that version. The compiler now emits typed action/readback pairs from observed events, retains the relevant citations, and includes those pairs in the Teacher packet. Corrections identify the failed linking predicate and retain the sanitized structured proposal. Matching failed procedures are fingerprinted from saved evidence and compared across the authorized payload's cleaned-up history. An untested recovery proposal remains separate from verified procedures.

One privacy-checked PNG was sealed per run. Image checkpoint IDs were 0a7b686df8d746759f21059ae7d5a9a4:10553, c9e332c6b1c4423299a3bc8c2834381b:9595, 740733474436452c9df969ad6e1d7a6b:10317, 5b92182b883e4799ae8a44de14c49bca:10377 and 15c5c4e4fda24f89b8cc122aa38a6f29:10616. Provider telemetry and matching returned invocation IDs confirm PNG input counts of 3, 2, 1, 3 and 2. The available analyses described the outlined control and the image's limitations. The masked PNGs did not establish the selected text. New telemetry binds the admitted image evidence IDs and PNG digest to serialization records.

Python syntax, the browser script syntax, saved-trace linkage, image digests, returned provider invocations and the approved schedule were checked. No offline campaign suite or live retest was run. The working strategy remains 4cadcfde53f9f7af40bc7638ea26ea70dc0da9118e8cf2481d9f5487a983917a. Five fresh UUIDs were generated in the private manifest for separate live authorization.

## SMS Content sibling discovery correction, 26 November 2026

Run `d3664783a3054811bc1093434cf67c9f` reached Content after the operator confirmed Login and tenant. The Observer verified Setup, Audience, Channel, Sender ID and Custom domain. The saved diagnostic shows a template-labeled link and a separate grid beside the recognized form. The normal shared discovery and card binding used only that form. The six redacted crops show the adjacent layout, but the archive has no verified picker open, search input, exact card or selection action. Its guard recorded 22 denied click events and zero allowed opens. It stored neither the target nor the rejection predicates per click.

Protected Content discovery now includes the immediate common parent when a visible sibling supplies a Template cue. The form stays the binding scope for Channel, Sender ID and Custom domain. The existing Template card operation and its independent selected-name-and-ID check can use the adjacent region under the same exact-match and write gates. Unknown candidates remain available to inspect, scroll and capture using existing privacy checks. Diagnostic opener clicks may use a Template cue with one explicit in-stage popup relationship as evidence of purpose. The guard records bounded rejection codes per click and retains the unsafe-action exclusions.

A focused local Chromium reproduction confirmed the scope failure before the change and checked the corrected scope, offscreen card discovery, exact name and ID readback, ambiguous-card refusal and guard outcomes. No live or provider call was made for this correction. Template search and the tenant's actual selection mechanism remain unverified. The existing Schedule executor still requires native date and time controls, a verified timezone and an applied summary. SMS Schedule and protected Preview remain unverified in Netcore.

The previous one-run UUID is consumed. A new unused UUID and the validated payload, strategy, and skill digests are in `.runtime-state/sms-preview/content-discovery-one-preview-attempt.json`. It awaits explicit live and inference authorization for one fresh Preview attempt. See [the supervised launch procedure](operations.md#p0-independent-sms-learning-batch).

## Phase 3 live SMS validation, 25 November 2026

**PHASE_3_BLOCKED — Login Doer exhausted its six-request budget before the supervised Login and tenant checkpoint.**

Preflight verified the installed headed Chromium (Chrome for Testing 156.0.8078.4), private configuration presence, `gpt-6-luna`, the one-submission cap, disabled Teacher live replay, and an empty `NETCORE_EVIDENCE_FILE`. Login, Campaign Doer, and Teacher had separate bounded budgets. The canonical loader validated all 15 fields of the approved `24nov_testing` payload. Its SHA-256 was `46c954fb59c3a18c2b1d2ef3d0b4a82d37556da89cbca2a15ffdcf979c05de9f`, and 25 November 2026 at 16:00 Asia/Kolkata was still in the future at launch.

| Iteration | Live evidence | Campaign and learning | Cleanup |
| --- | --- | --- | --- |
| 1 | `66f7b0a189d340e99dee9b9019e2034f`. Fresh owned headed Chromium. Login Doer made one credential submission. Its dashboard verification returned `UNEXPECTED_PAGE`, and the controller stopped with `MODEL_BUDGET_EXHAUSTED` at Login handoff. Login and tenant confirmation never opened. Last verified checkpoint `NOT_ESTABLISHED`. | No campaign actions, Observer field readbacks, selected tag, or Preview. No campaign strategy loaded. Teacher was never invoked and produced no update. Guidance application and Observer-verified recovery were untested. | `CLOSED_AND_PROFILE_REMOVED` |
| 2 | Unexecuted after the Login stop. | No strategy load, guidance application, Observer recovery, or Preview. | No browser opened. |
| 3 | Unexecuted after the Login stop. | No strategy load, guidance application, Observer recovery, or Preview. | No browser opened. |

Run 1 took **30.031 seconds**. Login Doer received six provider responses across six requests with **20,303 input** and **205 output** tokens, **20,508 total**. The input included **7,246 cached** tokens and the output included **0 reasoning** tokens. Campaign Doer and Teacher made no requests. Their token telemetry is unavailable.

The trace confirms enforcement of the bounded Login stop, one credential submission, and owned cleanup. The controller classified the failure as unsafe. The six returned requests ended with a dashboard verification call, and Login finalization recorded `FINALIZATION_INTERRUPTED`. The evidence establishes budget exhaustion and leaves authentication unestablished. A deterministic implementation defect was not confirmed.

Exact-name reconciliation for `24nov_testing` remains open. Historical run `fc1d341daba7418c8688ea3baf97241f` reached Setup and reported an unverified destination while the exact-name check was unavailable. Phase 3 stopped before it could verify whether that run persisted campaign state. Phase 3 produced no campaign mutation or new Preview claim. A future write still requires reconciliation under the approved scope. If the approved schedule has expired at the next launch, a new schedule and payload digest require approval.

The latest [run result](../outputs/human-assisted/login-whatsapp-66f7b0a189d340e99dee9b9019e2034f/sms-result.json) and its runtime evidence were retained. The live campaign architecture remains unverified past Login. RCS remains deferred pending supervised Login and tenant confirmation, exact-name reconciliation, and live SMS Preview with independent Observer verification, including the selected existing tag. Live Teacher-driven recovery remains separately unverified.

### Supervised Login handoff correction

The saved Phase 3 Login trace shows four model requests through the successful return of the single credential submission tool. The broker recorded `SUBMITTED_ONCE` and `APPLICATION_READY_AUTH_UNVERIFIED`. Requests five and six inspected and independently verified the resulting page. The expected application host was observed with no reported security negatives. The reviewed dashboard, tenant, authenticated read-only resource and evidence configuration predicates did not pass, so the verifier returned `UNEXPECTED_PAGE`. The trace also records `SKILL_READ` before navigation. The previous implementation assigned skill telemetry only after a structured model report, which explains the null fields.

The next model budget claim failed before provider dispatch. The shared dashboard handoff converted that execution error into an unsafe stop before checking the prerequisites for the supervised human prompt. This sequencing was a controller defect. The Phase 3 artifacts and their original outcome remain the historical record.

For the supervised SMS route, the Login agent now yields after the trusted single submission, before another model dispatch. The controller samples the owning protected document and tenant route, checks security signals, obtains the session-bound operator decision, and rechecks the document and security before handing control to Campaign Doer. When a Login resource cap is encountered after a completed submission, the same checks determine prompt eligibility. Before submission, a healthy security state and resource stop report `BLOCKED_LOGIN_RESOURCE_EXHAUSTED`. Security negatives, uncertain submissions, and unresolved browser protection still block the handoff. The runtime records the supplied Login skill bytes and SHA-256 before invocation and records the actual tool read even if the model stops early.

The final focused local run passed 92 checks, including the supervised LangGraph handoff in headed loopback Chromium. A wider run reproduced two existing WhatsApp V2 failures, and both also failed on the pre-correction source while retaining earlier Phase 2 changes. Live Netcore Login handoff, selected tag, Preview, and Teacher recovery remain unverified by this correction. The next live run still requires separate authorization, exact-name reconciliation, and an approved future SMS payload.

### Phase 3 resumed live batch

**PHASE_3_PARTIAL — supervised Login handoff verified live. Exact-name reconciliation blocked SMS execution.**

The canonical supervised command ran with a six-request Login cap, `gpt-6-luna`, headed Chromium, empty `NETCORE_EVIDENCE_FILE`, and independent Campaign Doer and Teacher budgets. Preflight matched the approved payload digest `46c954fb59c3a18c2b1d2ef3d0b4a82d37556da89cbca2a15ffdcf979c05de9f` and confirmed that 25 November 2026 at 16:00 Asia/Kolkata was still in the future.

| Iteration | Run and last checkpoint | Campaign and learning | Cleanup |
| --- | --- | --- | --- |
| 1 | `dc5bb309d0ba48d2a96a6a442dd9a762`. Fresh owned headed Chromium, one credential submission, Login Doer yielded after its fourth request, and the operator confirmed Login and tenant `bajajfinservmarket`. Last checkpoint `OPERATOR_CONFIRMED`. | Exact-name check returned `CAMPAIGN_LIST_READINESS_FAILED`. The payload prompt offered an uncertainty override. Codex declined it under the explicit reconciliation requirement. The runtime recorded `SMS_PAYLOAD_DECLINED`, owner `authorization`, zero campaign mutations, and no Preview dispatch. Campaign Doer, Observer field and tag readbacks, strategy loading, and Teacher were unreached. | `CLOSED_AND_PROFILE_REMOVED` |
| 2 | Unexecuted after the authorization stop. | No Campaign Doer, strategy load, Teacher, recovery, or Preview. | No browser opened. |
| 3 | Unexecuted after the authorization stop. | No Campaign Doer, strategy load, Teacher, recovery, or Preview. | No browser opened. |

Iteration 1 took **204.125 seconds**, including operator wait. The Login Doer made four provider requests with four responses, **11,730 input**, **181 output**, and **11,911 total** tokens. Cached input and reasoning tokens were both zero. The four successful Login tools were `read_approved_skill`, `navigate_approved`, `inspect_page`, and `submit_login`. No extra request was dispatched after submission. Campaign Doer and Teacher made zero requests, with their token telemetry unavailable. The retained Login skill file matched content SHA-256 `b64c130b79db77a462c502b8229acd4fb6f472ed44aef89fd7a47344fc7369c3`. The approved bundle digest was `cf7b1f0ff40f45b9460348d840b3bc1afa141f868b8b116fa275e1853bc7b0e2`. Independent authentication remained unestablished.

The automated check observed a loaded Campaigns route with one visible heading and no recognized table, Search control, or explicit empty state. It established neither presence nor absence of `24nov_testing`. The cause of the unrecognized list surface remains undetermined. The runtime's offered uncertainty override did not satisfy this run's approval. Earlier possible persistence remains unresolved, and the new run left no campaign claim or lock. Live SMS Preview and Teacher-driven recovery remain unverified. RCS remains deferred.

The latest [run result](../outputs/human-assisted/login-whatsapp-dc5bb309d0ba48d2a96a6a442dd9a762/sms-result.json) and its evidence are retained.

### Read-only Campaigns diagnostic

Run `6c674cf57c8e4eab8dfae6088e2aa5db` used one fresh owned headed browser and the frozen Login Doer. The operator confirmed Login and tenant. The original confirmed URL already had `?_smt_c=1`. Five samples of document generation 3 found pointer-active overlays and a layout-visible Campaigns table, navigation and inputs hidden by ancestor state. The usable sidebar controls were unavailable, so no sidebar click was attempted. The allowlisted heading capture redacted the visible heading text.

One protected navigation to the identical URL committed document generation 4. The overlays were absent and the display settled to a recognized Campaign Name table with ten rows and eleven visible inputs. The existing probe found no eligible non-row editable input or recognized Search trigger. No exact-name filter was entered and the presence or absence of `24nov_testing` remains unresolved. The one fresh navigation establishes list rendering in this session and leaves exact-name lookup unverified.

The landing and the fresh navigation both returned HTTP 200 for the Campaigns document and observed Campaigns XHRs. A child document was blocked before and after the fresh navigation. The first phase recorded security, JavaScript and network error categories. The fresh document rendered the table under the same unchanged guard. The exact overlay purpose, reason it appeared on landing and actionable Search control remain unestablished.

Login used four provider requests and four responses with 11,738 input and 189 output tokens, 11,927 total. Cached input was 8,568 and reasoning tokens were zero. Campaign Doer and Teacher made zero requests. The run took 118.203 seconds including operator wait and recorded `CLOSED_AND_PROFILE_REMOVED`. No campaign mutation or Setup entry occurred. [Comparison](../outputs/human-assisted/login-whatsapp-6c674cf57c8e4eab8dfae6088e2aa5db/campaigns-comparison.json) · [Run summary](../outputs/human-assisted/login-whatsapp-6c674cf57c8e4eab8dfae6088e2aa5db/campaigns-run-summary.json)

### Focused reconciliation and PowerShell correction

The additional read-only Search diagnostic `1e426c58a19a4a08a356a2a54da1ea6f` ran in an interactive PowerShell window. The operator confirmed Login and tenant there. Reopening the same Campaigns URL reproduced the transition from the blocked landing to a visible table. The open Search control was a visible enabled text input with role `combobox` and the exact placeholder and accessibility name `Search by Name or ID`. The existing reconciler filled `24nov_testing` and read it back. Ten rows remained, with zero exact matches and no explicit empty result. The result was `CAMPAIGN_SEARCH_RESULTS_NOT_VERIFIED`. The diagnostic did not establish how the closed control is opened or how its result is applied. It produced no exact-name absence evidence.

Supervised SMS now reopens the existing Campaigns URL at most once when a pointer-active overlay hides the list and the primary-frame request monitor recorded an exact matching GET. It preserves the query and requires a new owned document generation and freshly observed list readiness. Recognition includes the exact observed Search label. An unavailable check without applicable operator exact-name attestation stops at `SMS_EXACT_NAME_CHECK_BLOCKED` before the payload prompt. The uncertain-write claim rules still require independent reconciliation. The supervised CLI rejects redirected stdin and emits concise role-based milestones with per-attempt JSON saved to disk.

Focused verification passed 54 checks, including headed loopback Chromium for the overlay and Search predicates. Two checks skipped and five unrelated headed checks were deselected. The updated production reconciliation and end-to-end exact-name lookup remain unverified live. No mutation-enabled batch was launched.

The read-only diagnostic used four Login requests, 11,734 input and 185 output tokens, 11,919 total, with 8,568 cached input and zero reasoning tokens. Campaign Doer and Teacher made zero requests. The run took 121.031 seconds and confirmed `CLOSED_AND_PROFILE_REMOVED`. [Diagnostic result](../outputs/human-assisted/login-whatsapp-1e426c58a19a4a08a356a2a54da1ea6f/campaigns-run-summary.json)

### Supervised SMS name policy update

New supervised SMS creation now proceeds from protected operator-confirmed Login to payload approval without Campaigns search or operator name attestation. The existing reconciliation path runs only when the approved campaign already has a durable mutation claim. A visible, explicit duplicate-name rejection stops further actions with `SMS_DUPLICATE_CAMPAIGN_NAME`. No raw validation text is retained by that check. Historical reconciliation evidence above reflects its original policy. The approved `25nov_testing` payload and digest remain current, and this correction has no live Netcore validation. Seven focused local checks passed, including headed loopback duplicate validation, direct payload approval, existing claim refusal, and supervised CLI routing.

### SMS tag recovery and Teacher evidence correction

Run `b97edb2aba824c24a2e2a6f42fdfe908` verified the campaign name, opened the owned Tags list, and searched for the approved existing tag. The exact selectable option did not bind and no selection click occurred. The run artifacts lack the option row structure, so the specific live layout remains unverified. The durable claim remains present and unsettled.

SMS now reuses the WhatsApp chip label and add-action binder when the owned row supports it, retaining the plain SMS option and native-select branches. The executor records sanitized owned-popup option and AX facts, separates opening and search preparation from selection dispatch, and permits a second tagged attempt only after a distinct valid observation. An unsafe preparation outcome still conservatively preserves a claim. A matching selected chip remains independently required.

Continuous Teacher evidence now uses Observer's Setup readback. The former legacy-only derivation expected `unobserved` in the affected run. The actual rejected proposal was discarded by the earlier implementation and cannot be recovered from the retained trace. Future rejections retain sanitized structured proposals and the failed validation predicates. Validated failed-action guidance can still update the working strategy. Iteration results now record each failed retry predicate, and durable claims still gate mutation replay.

Nineteen focused local checks passed, including headed loopback Chromium with an exact option label and nested add action. Live diagnostic `ebd8fb5daeab416db6a37bb8a17a79d9` produced no exact filter readback for `25nov_testing` and stopped its Setup probe at `SMS_STAGE_ROUTE_UNVERIFIED` before popup capture. Cleanup was `CLOSED_AND_PROFILE_REMOVED`. It took 115.859 seconds and used four Login requests with 11,746 input and 197 output tokens, 11,943 total including 8,568 cached input and zero reasoning tokens. Campaign Doer and Teacher made no requests. The diagnostic neither resolved the claim nor established the live popup layout. [Read-only comparison](../outputs/human-assisted/login-whatsapp-ebd8fb5daeab416db6a37bb8a17a79d9/campaigns-comparison.json)

### SMS persistence lifecycle clarification

Saved run `b97edb2aba824c24a2e2a6f42fdfe908` recorded the name fill, picker open, and search input, with no selected-tag click, Next Step, or Preview dispatch. The retained evidence shows browser interaction and field readback. It lacks evidence sufficient to prove whether the field event persisted server state. The existing `25nov_testing` claim and its lack of a settled receipt remain unchanged.

The supervised launcher now stops an unsettled claim under its exclusive lock before starting Chromium, Login inference, or Campaigns search. A claim eligible for automated reconciliation still requires an independent exact-name absence result. New attempts record the reason for the first claim and distinguish field events with unverified server effects from tag selection and Next Step or Preview dispatch. Confirmed picker preparation alone makes no claim. Per-attempt sanitized network metadata is retained for investigation. Neither UI readback nor gaps in that passive capture release a claim. Eleven focused offline checks passed, including the pre-Login stop, preserved claim, and eligibility for safe learning iterations.

### Operator-driven release of an unsettled SMS claim

The automatic cleanup receipt still requires the original attempt to be retry-safe. The operator-driven path can now establish eligibility in one separate read-only session by combining the retained prior cleanup and payload approval with same-tenant independently verified exact-name absence, no Campaign Doer or Teacher execution, and confirmed cleanup of the reconciliation browser. The receipt records hashes of the original claim, original run result, and new immutable readback. Archival preserves the original claim bytes. Four focused offline checks passed. No live reconciliation was executed for this change.

The separately approved `25nov_sms_testing` payload changes only the campaign name. The strict SMS validator accepts both exact approved names. The canonical loader verified the new digest and future schedule, and the new name had no mutation claim or lock at preparation. The original payload, unresolved claim and historical evidence were retained. Live Preview remains pending.

Run `e9df972a1c6f4a4ebf2f343994c310ed` independently verified the campaign name. At events 1243 and 1873 the DOM binder reported zero owned option rows, while event 1431 recorded 12 accessibility options including the exact approved lowercase label. There was one picker open, one search and no tag selection dispatch. Both failed actions used the same selector after different observations. Teacher returned `ANALYZED` with `UI_EVIDENCE_GAP` and an inspection-only hypothesis. The strategy gate required `MODEL_STRATEGY`, and the batch stopped with `NO_VALIDATED_WORKING_STRATEGY`.

SMS now shares the WhatsApp owned-option traversal and exact child-action binding. The Setup Doer can also locate the exact text and plus independently of option roles or use a privacy-filtered popup crop with live hit testing. A new observation alone does not count as a new selection approach. All three paths require Observer chip readback. Fresh owned Chromium profiles disable password saving. No live tag readback or Preview is established by this change. The `25nov_sms_testing` name-field claim remains active with a cleanup receipt and unverified persistence. The existing operator launcher accepts `--campaign 25nov_sms_testing` for independent read-only settlement.

Eighteen focused checks passed, including headed loopback Chromium for all three selection paths, wrong-case visual rejection, independent chip readback and linked Teacher recovery validation. Live Netcore was not contacted for the correction.

The separately authorized `25nov_sms_final_testing` campaign opts into one supervised engineering iteration. The approved payload changes only the exact campaign name. The mode records the Setup provider catalog and per-interaction timing alongside sanitized network metadata, keeps the protected tab during a bounded 120-second tag recovery, and can load validated Teacher guidance into the same agent thread. Prior claims retain their original state. At preparation the new claim key was absent, and the approved schedule was still in the future. Live behavior and persistence classification remain pending.

Run `62954f9555644db89307dd8f7aaff77d` committed the approved SMS Setup path with HTTP 200. The first post-navigation SDK/CDP sample in event 578 failed document coherence and event 579 terminated `open_sms_campaign` before a form read. The saved sample lacks the individual URL, frame and loader comparisons. The earlier run `e9df972a1c6f4a4ebf2f343994c310ed` passed the same check, initially observed no controls and found them on its next observation. SMS now uses the existing WhatsApp pattern of bounded read-only coherence resampling on the same active authorized document when no write is pending. The failed run dispatched zero campaign mutations and created no claim for the existing payload. Live retest remains pending.

Run `89a300904dcc41ebb51da243d279141b` independently verified the campaign name and selected existing lowercase `test` chip. Its owned-option selection is now recorded in the SMS skill with events 1305 and 1329. Both Setup fields passed. Next Step failed to bind before dispatch twice, at events 1383 and 1625. The final Doer model response completed without another tool request, and Preview was not reached. SMS now reuses the existing WhatsApp header binder when the live DOM exposes a unique actionable Next Step paired with a unique Finish Later. The run did not capture the failed button shape, so that layout remains unverified in SMS.

Teacher was rejected before provider dispatch at 21,556 bounded input tokens against 8,000. Continuous SMS review now compacts and bounds the evidence sent to Teacher while retaining citations and reports the boundary error code if dispatch is rejected. This run had no Teacher output or learned strategy. Passive network evidence contained no requests in the marked campaign-name and tag-selection windows, and does not establish durable absence. The active claim and cleanup receipt remain intact. The existing operator launcher can use `--campaign 25nov_sms_final_testing` to settle only from independently verified absence.

### SMS execution stabilization

- The Doer now gets one safe continuation in the same graph thread and owned browser after a normal return before Preview. The transition tool offers both the existing DOM binder and a separate accessibility binder inside the verified stage scope. Repeated observations or the same failed binder cannot consume the distinct binding allowance. Both paths verify source fields and target identity before dispatch and the destination afterward.
- The passive listener attached before Setup and recorded zero dropped entries and no listener failure. It retained selected request types from the owned page and approved host. The campaign-name and selected-tag windows ended 1.25 seconds after the browser calls returned. This channel did not establish coverage of worker targets, WebSocket frames, delayed activity or server state. The active claims for `25nov_testing`, `25nov_sms_testing`, and `25nov_sms_final_testing` are preserved. The first lacks a cleanup receipt. The other two have cleanup receipts and still require independently verified exact-name absence. New independently authorized names have no Campaigns Search prerequisite.
- Reconciliation run `23eaba8c59cc44a190595496b28f5b27` ended with `PROTECTED_SETUP_TARGET_UNAVAILABLE` in the dashboard handoff. The existing operator launcher now attaches the confirmed owned binding before readback and reports protected-tab or document failures directly. It leaves selection criteria and settlement receipts intact. No claim was archived by the failed run.
- Teacher compaction retains the strategy hash when existing guidance would exhaust the evidence allowance. The provider boundary checks the complete serialized request and enforces the independent Teacher budget. A diagnosis alone does not validate or demonstrate working strategy recovery.

Local verification passed 109 focused checks, including headed loopback Chromium with a model double returning before Preview, resuming on the same checkpoint, and taking the accessibility path after a DOM binding miss. The checks covered exact Setup chip readback, all four destination readbacks, authorization and invalid transition arguments, the operator reconciliation handoff, and the complete offline Teacher request boundary. Live Netcore reconciliation and Preview remain unverified for these corrections.

Independent attempt `b3020a20-2fc2-4878-80a1-ab5c9dfc9bbc` reached Setup in live run `aa055b2b072340f181b61e1c6d39667b` and verified the campaign name. The tag picker open click returned, but the same target was still collapsed with no owned popup at event 1193. No tag search or selection was dispatched. An incomplete provider response then exited the Doer before its continuation branch. Teacher returned `UI_EVIDENCE_GAP` and validated no strategy. The owned browser was closed and its profile was removed. The UUID and its mutation claim remain reserved.

SMS now permits one additional picker open click after verifying the same enabled, collapsed control with an empty query, no selected chip and no owned popup. Selection still requires fresh ownership and exact existing-option evidence. A provider response marked incomplete after a safe blocker can use the existing one-shot Doer continuation in the same thread. Filtered responses, terminal actions and uncertain writes do not qualify. Loopback Chromium exercised both recovery paths through verified Preview. Live behavior remains unverified for these changes.

Run `f97b5901602e4288a0eeb15bf5bc8a76` verified both Setup fields and dispatched Next Step once. The same-time `save_campaign` XHR returned HTTP 200. Eight readbacks over 2.2 seconds failed the visible `main` scope predicate. The saved evidence contains no post-click document commit, exact URL, campaign ID, response body or Audience DOM/AX snapshot. The operator reported seeing the next page. Teacher diagnosed a visibility gap and found no safe retry or supported strategy. The claim and run evidence are retained.

SMS destination verification now permits a uniquely scoped stage panel or form with matching visible stage controls and a heading, active-step marker or exact route fragment. It uses the WhatsApp-style 12-second read-only settling window for each destination and waits for payload readback at Preview. The Observer saves sanitized route and stage-shape predicates. The workflow continues in the same owned browser only after independent verification. A dispatch with an unresolved destination still stops without a second click.

The focused suite passed 42 checks, including headed Chromium with a delayed Audience panel and all four stage transitions. Live run `2ec0114975f24aa98b3352b695dbfc25` verified both Setup fields and then independently verified Audience in the same document on the approved create path, from `#setup` to `#audience` without a query change. The verified stage container contained the exact Audience anchor and had no visible `main`. The Doer proceeded to `audience_type` and stopped before dispatch with `SMS_TARGET_NOT_CURRENTLY_VISIBLE`. Content, Schedule and Preview remain unverified live. The run took 69.578 seconds and confirmed owned browser and profile cleanup. The consumed independent UUID and its mutation claim are retained.

The expanded SMS skill, exact prompt hashes, per-stage model catalog and associated-label action were exercised in three authorized live attempts. Runs `04a4dabb1cbc4bd090d11d6f13fa6493` and `217e4618b4f840a58e66e9789b84165c` independently verified Segments/Lists after a safe input visibility miss using the shared WhatsApp exact-label mechanism. Both stopped before an include-audience dispatch with `SMS_TARGET_NOT_UNIQUE_OR_ACTIONABLE`. DOM and accessibility reads found no actionable include-audience target. The protected crop failed its pixel privacy check. Teacher made two provider requests on each run and retained two evidence-gap diagnoses with no validated hypothesis. All three Doers received the baseline working strategy. The later stable skill provenance edit records the verified label procedure.

Attempt 2 (`f5fb675cadd244239d674ba54f4e78f1`) ended the automatic batch on `SMS_STAGE_DOCUMENT_CHANGED` during the first Setup observation before mutation. The final authorized UUID ran separately after adding a read-only resample limited to the approved same-document move from the base route to `#setup`. The final run recorded that resample and continued to Audience. Its checked-radio form-owner adjustment still did not establish an include-audience target. All owned profiles were removed. No run reached Preview, and all UUID reservations and prior claims remain intact.

The approved 27 November 2026 16:00 Asia/Kolkata payload uses SHA-256 `c3e60650e2a290fd97f5d0522da270f4bcbbaf77bc503bf8865a564977908ba2`. The copy changed only `schedule_datetime`. A three-UUID live batch ran automatically on that payload in `49269a5a25c7482aa67036d4630f7d4f`, `efb36e8c40f247dc8a6735a91af3e61e`, and `21dcf31e6ee5413bb5d006a87476c51f`. All reached Audience and independently verified Segments/Lists. After mode selection, each recorded one scoped listbox-style combobox, zero exact approved semantic names, no native exact label and no WhatsApp include-owner match. The combobox exposed no popup relationship while closed. None dispatched a picker-open, search or selection. The new split picker write tools remain unverified in Netcore. Two visual attempts saw one inaccessible top-frame shadow root with unknown crop intersection. The existing privacy gate denied both.

Teacher made two provider requests per attempt, proposed no executable recovery and produced no working strategy. Attempt 2's diagnosis was rejected for truncated evidence IDs. Exact copies of the same baseline strategy and expanded skill were saved in all runs. Attempt outcomes were `PROVIDER_RESPONSE_INCOMPLETE`, `SMS_CAMPAIGN_STOPPED_BEFORE_PREVIEW`, and `PROVIDER_RESPONSE_INCOMPLETE`. All three owned profiles were removed and UUID claims retained. Preview remains unreached. Static syntax and MCP registration checks ran without an offline campaign suite.

### Shared browser capabilities for supervised SMS

The continuous SMS Doer receives the existing reference-based browser actions through its stage-scoped MCP catalog. SMS supplies approved field bindings, ownership checks and independent Observer readback. The existing stage shortcuts remain available. Teacher can submit ordered shared-action guidance for validation and versioning. Short evidence aliases in the review packet map back to full trace IDs for validation and provenance.

The approved 27 November payload was checked against its recorded digest and future schedule before the headed PowerShell launches. Run `c3ba5a1aa58e43cca6087a608f0d29bc` verified Setup and Audience mode and opened the owned listbox. Its `browser_dom` call stopped before executor dispatch because the router invoked a missing V2 validation callback. The registration now supplies that callback and reuses its action schema at dispatch. Static schema, catalog and syntax checks passed. No offline campaign test suite ran.

Run `6b7cb461e54e4f659ce3ea98573f75fa` independently verified Setup and Audience mode. The Doer used the optional picker shortcuts to open the owned listbox, search and dispatch selection of one exact existing option. The independent Observer still reported `include_audience: false` and no bound inclusion control after the click. The trace cannot establish whether Netcore applied the selection or the control changed shape. The unsafe write result halted the batch. Both owned browser profiles were removed, both consumed UUIDs and claims were preserved, and UUID `f0e5f271-a210-485c-b551-60da67fddf78` remained unreserved.

Both Teacher reviews resolved their short aliases to saved full event IDs. The first classified the missing callback as a code defect. The second reported insufficient evidence for a safe remedy after the selection dispatch. Neither review produced a validated strategy. The actual provider received the shared catalog. Successful shared-action composition, a subsequent strategy application, Content, Schedule and Preview remain unverified in these runs.

### Audience selection and visual review follow-up

The saved trace for `6b7cb461e54e4f659ce3ea98573f75fa` confirms dispatch on the unique exact existing option and the final independent mismatch. It contains no post-click chooser state or image. The trace cannot distinguish a closed or changed chooser from a missed selected-state representation. No Audience Next Step was dispatched.

The same-session selection path now samples DOM, accessibility and independent readback after a single dispatch. It can retain the existing checked-form trigger only while its protected document and node identity agree. Dismissal uses the existing shared click and requires independently verified inclusion before and after the action. The campaign still requires verified inclusion before Content.

With explicit CLI authorization, the protected Audience path attempts masked crops before open, after open, after search, after selection, on failed verification and before cleanup. Teacher requests the actual PNG through its read-only MCP tool and records the supplied image hash and provider image count. Closed roots must be proven nonpainting across capture. Unsupported generated content and animations can be masked only within an independently established paint-containment box. Unsupported effects elsewhere still block capture.

Live run `0308dc119fc44bea99f8ffd8662b35d9` verified Setup and Segments/Lists. Shared DOM, accessibility, inspection, click and search ran successfully. The Doer reached one exact option, then hit its bounded input budget before selection. The last Observer sample showed the picker open, one exact result and zero selected values. The crop passed the prior shadow-root predicate but was denied for running animations and unsupported rendering effects. Teacher requested vision and received the denial, supplied no valid strategy, and received zero image inputs. The owned browser profile was removed. The final authorized UUID was consumed and Preview remained unreached. The later paint-containment masking and narrowed picker-open response have static verification only.

### Bounded context and verified preparation learning

SMS Campaign Doer requests keep the campaign objective, procedure, current independent field state and two recent paired tool exchanges. The complete trace stays available to Teacher. The live batch used 36 requests, 480,000 reserved input tokens, 55,296 reserved output tokens and 72 tool calls per Doer. Teacher retained its own configured five requests, 8,000 input and 2,000 output tokens per request.

The historical trace `0308dc119fc44bea99f8ffd8662b35d9` retained the four citations used by Teacher to validate the successful shared DOM, owned picker open and exact-result search. Teacher published working strategy SHA-256 `b98a1e399770430883ef63f33200505ecdd3c6c86a212b8509a67c137aa70837` from baseline `d0c632768af2b1d85f8c5a25d66745202f92361bf20f65fdc55e3b09ee749c22`. The guidance covers preparation only. The third live Doer loaded those bytes and the later Observer recorded `VERIFIED_PREPARATION` from actual shared browser actions.

The three headed runs `9c609424a9c74fdbaf0bebd4365378da`, `911d9bfb585441088d6153114ace4c2b` and `a4814ece00984c1da932ad9990b2e9ea` independently verified Audience inclusion. The third used the shared select tool. The picker remained open after selection, and verified inclusion persisted after dismissal. All three stopped before Audience Next Step dispatch because the scoped DOM binder returned no target and the scoped AX binder found no exact button. The source now also checks the already-reviewed campaign header pairing for Audience and Content. The batch had already loaded the earlier code, so the header fallback has only static verification.

All three live Teachers requested visual evidence. Bounded settling and rendering masks still could not establish safe capture because running animations and unsupported paint effects remained. The provider traces recorded zero images. The separate historical Teacher review used saved trace evidence. No offline campaign suites, Campaigns Search or reconciliation ran.

### Five independent SMS iterations and Content arrival

Four fresh runs independently confirmed Audience fields, retained exact inclusion after dismissal, and reached the visible Content destination after one Audience Next Step. The header pair bound outside the Audience field scope and the pre-dispatch hit check was clear. The fifth run stopped at the operator tenant checkpoint. All five UUIDs were consumed and all five owned profiles were removed.

The first Content run exhausted the old 300-action browser limit during read-only observation. The independent route now uses the existing bounded browser budget at 800 actions and classifies budget errors separately from protection failures. Subsequent reads established independently labeled Sender ID and Custom domain comboboxes. A third visible Material combobox had an explicit Channel cue but no exact label association. It was offered for read-only inspection. No Content write was dispatched in these runs. A follow-up binder limits the Channel cue to the sole remaining combobox when the same verified scope contains exactly three controls and the other two have distinct exact ownership. It passed static checks and was added after the final process started.

Teacher's archived review of the first live trace validated the shared selection and independent post-dismissal readback. It advanced the strategy from `b98a1e399770430883ef63f33200505ecdd3c6c86a212b8509a67c137aa70837` to `b71f9f8366a15173bb78f42c647a6c0f3b6fce2f49d686433c61df2f26c31e1c`. Runs three and four loaded it and recorded both preparation and inclusion application. No Teacher image passed the live privacy checks. Schedule and Preview remain unreached.

### Active same-session Teacher assistance

The continuous SMS Doer can pause in Content or Schedule for one intervention per stage. Triggers include three unchanged read operations, repeated investigation of the same field, distinct pre-dispatch failures, a safe incomplete return and the recovery-budget reserve. Teacher uses its existing independent budget and read-only scope. An accepted update is loaded back into the same Doer only after the protected document and stage are rechecked.

Runs `6518feab1f524b039b20b77f7add6f60` and `20249837d56540668f906e9341bd9841` verified Audience and Content arrival. Both entered a live Teacher intervention with seven Doer requests remaining. Channel trigger binding, popup ownership and approved search were verified. The observed Channel result had no independently identified exact approved option. No Content value was selected. Live privacy checks rejected all Teacher captures.

The first proposal was rejected because it supplied a target argument for a target-free DOM observation. The second was accepted and loaded in the same protected browser. The guided click targeted an already-open Channel picker. The trace showed the popup close and the opening action returned `DROPDOWN_OPEN_NOT_VERIFIED`. The unresolved dispatch stopped the batch. Both owned profiles were removed and three UUIDs stayed unused.

The working journal records the rejection of strategy SHA-256 `10fdf304b1abbe772b05800f4e532932bdbb0088dd0698ff59bafe0819a621d4` against the guided click trace. Its parent `b71f9f8366a15173bb78f42c647a6c0f3b6fce2f49d686433c61df2f26c31e1c` is eligible again. The validator now rejects a reopen proposal for an observed open popup, and the shared SMS action rejects that click before dispatch. Repeated unchanged search values are read back without another fill. The follow-up has static verification only.

### Content picker state checks and remaining UUID eligibility

Runs `6518feab1f524b039b20b77f7add6f60` and `20249837d56540668f906e9341bd9841` confirmed the approved Channel search text. The retained evidence records an owned result surface without an exact approved option. It does not distinguish option display text, underlying value, filtering behavior or an incidental search row. The second run shows its already-open popup closed on the guided click. The bounded passive window recorded no request at that click. It does not settle the prior uncertain write. The batch record still contains `RETRY_SAFETY_UNESTABLISHED`, and the remaining three UUIDs are unused. The approved payload and schedule remain valid.

Content observation now classifies current picker state and records sanitized exact-match, attribute, whitespace and search-row counts. Shared actions reject an already-open picker and an already-selected Content value before dispatch. Active Teacher receives the live stage's MCP argument contract and records conditional guidance. Intervention now reserves twelve remaining Doer requests, with additional bounds on remaining input and tool calls. Focused local Chromium checks exercised closed, open, obstructed, wrong-query, exact-option and already-selected states, plus the action and Teacher validation checks. The prior verified Audience strategy remains eligible. No new live run exercised these changes.

## Phase 2 implementation milestones

- Baseline preserved at `.runtime-state/rollback/phase2-source-baseline` with base commit, index and working-tree patches, and four untracked architecture documents. The index and working-tree patches checked successfully against a temporary index. The checkpoint excludes private launch inputs and runtime evidence.
- The supervised SMS Preview CLI now enters the existing protected Login graph, runs one continuous Campaign Doer through private MCP, and uses separate Observer scopes for field and destination readback. The existing handoff reports session-bound operator confirmation. Campaign Doer and Teacher use independent budgets.
- The scoped Teacher validates failed-action hypotheses and maintains working strategy versions in the private skill registry. The following Doer loads the latest eligible version and records its bytes and hash. Teacher tag screenshots use the current viewport and existing privacy checks.
- A headed localhost Chromium fixture has verified the continuous entry, stage transitions, custom tag and Preview readback. Teacher strategy and privacy checks have also passed locally. Netcore and provider execution are reserved for Phase 3.

## Phase 2 acceptance

| Criterion | Implementation and validation |
| --- | --- |
| Headed Login without an evidence file | `app/cli.py:run` launches a fresh `run_human_assisted` for each iteration. The existing Login Doer, credential broker, one-submission gate and protected tenant check remain in use. The Phase 2 prompt confirms successful Login and tenant together. `OPERATOR_CONFIRMED` is a separate session-bound grant. The CLI routing test supplies Login and cleanup via a double. Existing Login tests cover reviewed evidence and negative security signals. The combined Login-to-Preview route requires live verification. |
| Authorization and incomplete UI | The executor checks the current protected session and approved payload before mutation. Headed Chromium verifies failure on a cross-session grant, refusal before payload approval and observation of an empty Setup form. Unsupported fields and arguments are rejected. |
| One continuous Campaign Doer | `modules/sms/workflow.py:run_campaign_doer` uses one Deep Agents context and provider allowlist. `SMSExecutor.open_campaign` and `advance_campaign` execute MCP navigation. A headed localhost case checks Doer entry and all four transitions. The context stops at Preview without another model turn. |
| MCP and readback | `BrowserRouter`, `open_step`, the SMS executor and Observer expose stage-scoped capabilities. Headed cases verify campaign name, existing tag, audience mode and inclusion, channel, sender ID, custom domain, template and ID, Send later, date, time and timezone, and Preview identity. Custom tag checks cover initial binding, owned popup, exact option and selected chip. Missing or mismatched timezone prevents Schedule input. |
| Teacher and strategy | `review_preflight` runs with read-only diagnostics after Doer scope revocation and before browser cleanup. Tests exercise acceptance of a safe failed-action hypothesis, rejection of unsupported guidance, automatic strategy update, exact-byte reload, provenance, rollback and Observer-linked verification. Stable skill promotion remains separate. Headed privacy checks cover a permitted crop, an offscreen focus and inaccessible shadow scope. |
| Role budgets and automatically bounded learning | `campaign_budgets` isolates Campaign Doer and Teacher from Login and each other. Tests exhaust Doer limits and establish that Teacher's allowance is still available. `run_learning_iterations` tests establish the cap of three, success stop, authorization and cleanup gates, reasoning-limit stop and retry routing. The fresh Login handoff is invoked once per locally simulated iteration. |
| Reconciliation, uncertain writes and cleanup | The active path claims the campaign before its first mutation. A prior safely settled attempt requires confirmed cleanup and independent exact-name absence before it can reopen. Uncertain writes retain their claim. Headed localhost verifies Preview with no prohibited interaction and confirms owned cleanup for the continuous entry test. Existing WhatsApp MCP, draft, reconciliation and Login contracts remain covered. |
| Legacy code retirement | Removed the superseded `execute_workflow` controller after confirming its only executable reference was the old regression test. The migrated regression checks that a pending operator decision prevents the active handoff from opening an MCP scope or starting the Doer, and that MCP denies `advance_sms_stage` before a payload grant. The canonical supervised Preview command uses the continuous Campaign Doer. The separately reachable read-only tag investigation still uses its existing diagnostic harness. |

The broader Phase 2 suite passed **123 tests in 39.26 seconds** with both SMS and WhatsApp draft loopback Chromium flags enabled. It covered SMS workflow, preflight, Teacher, working strategy, Browser MCP, human-assisted graph, Login handoff, WhatsApp MCP steps and draft reconciliation. `git diff --check` passed. The two previously documented historical digest failures were excluded from this focused run. No new failures remained in the focused suite.

The retirement follow-up passed **47 focused tests in 34.34 seconds**, including headed localhost Chromium, with `tests/test_sms_workflow.py`, `tests/test_sms_phase2_contract.py`, `tests/test_sms_preflight.py` and `tests/test_browser_mcp.py`. `git diff --check` passed. Login, WhatsApp, the existing authorization and Observer gates, screenshot privacy, and uncertain-write code were outside the retirement diff.

The [supervised SMS command](operations.md#supervised-sms-preview) is documented for Phase 3 and was not executed in Phase 2. The local browser used loopback fixtures and model doubles. No live Netcore browser session, runtime provider request, or live recovery occurred. Provider token usage is unavailable.

## Phase 1 baseline record

The following dependency and historical evidence notes describe the original baseline.

## Current paths and dependency audit

| Source | Classification and reason for retention |
| --- | --- |
| `app/cli.py:run,build_parser`, `deep_agents/controller.py:run_live,_execute_doer`, `modules/login`, `browser/lifecycle.py` | Active Login route and shared browser ownership. CLI, V2 and human-assisted flows depend on the existing broker, Stagehand client, navigation guard, protected tabs and Login verification. No Login code removed. |
| `modules/whatsapp/workflow.py:run_v2,run_human_assisted`, `tools.py`, `observer.py`, `mcp_steps.py` | Active canonical or separately authorized legacy paths. Retain working behavior, persistence safety and evidence. Historical success `b6d7e386c6854671bfd9cc2994aa14a9` recorded `MCP_GA_VERIFIED` and closed/profile removed. This is scoped WhatsApp evidence. It does not prove the V2 draft path or all campaign stages. |
| `app/cli.py:sms-preflight`, `modules/sms/preflight.py:Preflight`, `workflow.py`, `executor.py`, `tags.py`, `review.py`, `skill.py` | Active and faulty/incomplete. CLI uses the human-assisted graph and protected operator handoff. See current findings below. |
| `app/browser_mcp.py:BrowserRouter,create_server`, `app/browser_mcp_client.py:open_step`, `deep_agents/permissions.py:PermissionMiddleware` | Active shared tool registration, routing and model permissions. MCP, direct Login tools and channel registries coexist. [MCP contract](MCP_CONTRACT.md) maps responsibilities. |
| `learning/three_run.py:run_three`, `learning/autonomous.py`, `learning/runner.py`, `learning/strategy.md` | Login-oriented experimental learning architecture with public CLI or legacy workflow dependencies and tests. `learn-three` calls `run_three`; the live-comparison flag gates its live path. The tracked strategy is consumed by the legacy Login runner and is not campaign strategy guidance. Retain pending explicit retirement of its consumers. |
| `learning/browser_runtime.py`, `modules/whatsapp/learning_loop.py`, `app/whatsapp_baseline.py`, `workflow.py:run_phase1,continue_setup` | Retired/guarded task execution with overlapping historical design. Imports, diagnostic branches, tests and provenance still use these modules. Retained because deleting whole files would also remove shared helpers or evidence references. |
| `skills/`, `learning/skill_storage`, `deep_agents/prompt_builder.py`, `deep_agents/prompts/` | Canonical skills and metadata, runtime prompt builders, and private lineage are dependencies. Removed the redundant tracked `prompt.txt` preview, which has no runtime reader. `python -B -m deep_agents.prompt_builder` can regenerate an ignored copy. |
| `run-whatsapp.ps1`, `run-whatsapp-drafts.ps1`, `scripts/whatsapp-draft-session.sh`, `evals/`, `tests/` | Active wrappers, diagnostic/regression or uncertain external consumers. Standalone Docker draft wrapper mounts reviewed Login bundles, private launch inputs, existing output tooling and persistent Docker state. CLI imports fixture and legacy commands. Keep active and regression-covered paths. |
| `docs/`, `.agents/skills/` | Existing operations and source maps describe earlier implementations or test evidence. The architecture, plan, contract, decisions and this status govern future phases. Historical audit hashes and manifests retain their original meaning. |

## Gaps and evidence recorded in Phase 1

- The approved Phase 2 target has LangGraph automatically orchestrate up to three authorized iterations with fresh owned headed Chromium, Login Doer and human Login/tenant confirmation each time. One continuous Campaign Doer owns MCP navigation and interactions through verified Preview. Applicable payload authorization is required, after which operations within scope require no coaching or individual stage approvals. LangGraph owns authorization, lifecycle and failure routing. Runtime gaps below remain Phase 2 work.
- The target gives Teacher independent bounded diagnostic capacity that Doer cannot consume. Teacher automatically updates the channel's working `strategy.md` with validated, evidence-backed recovery guidance. Failed actions can support a testable hypothesis. Guidance-only updates require no additional approval and cannot alter payloads, permissions or security boundaries. Stable `SKILL.md` promotion is separate. Each subsequent Doer automatically loads the latest validated working strategy and records its exact bytes and SHA-256.
- `modules/sms/workflow.py:run_stage_doer,execute_workflow` create stage-specific Deep Agents and assign normal transitions to the controller. `finish_preview_workflow` can reduce Teacher's reserve and issues final Teacher review only on paths meeting current authorization/evidence gates. These were the architecture gaps recorded in Phase 1.
- `modules/sms/review.py:validate_lessons,save_candidate` require executed actions and successful independent readbacks for control-specific procedural candidate generation. `modules/sms/skill.py:load_skill` defaults to baseline unless the candidate is explicitly pinned. There is no automatic next-iteration strategy transfer for this route.
- `review_preflight` now wires scoped read-only diagnostics into Teacher's role catalog, and limits repeated evidence using `evidence_index` and the compact prompt. Local tests cover those narrow repairs. Saved latest cases still include `ANALYSIS_UNAVAILABLE`, so successful live invocation and analysis across the batch are unverified. Duplicate payloads or transport/cap failures require classification from actual diagnostics.
- `modules/sms/executor.py:SURFACE` normalizes labels and tests the effective input type in the custom chip combobox branch. The legacy explicit-type predicate remains diagnostic. `SMSExecutor` binds popup and exact existing option separately, while `SMSObserver` checks selected state. Local source and prior fixture evidence do not establish live selected-tag success. The engineering note under `outputs/human-assisted` records an unresolved custom binding after the local change.
- `modules/sms/preflight.py:preflight` gates action on name reconciliation evidence. Saved runs show Campaigns readiness/exact-name reconciliation blocking progression. The earlier `fc1d341daba7418c8688ea3baf97241f` reported an unverified destination stage. No saved evidence checked here establishes verified SMS Preview.
- Retained the latest three SMS attempts `c79ebd61edc44498a3713b87bda6fe7b`, `8e065bdde80d453b9adb18ac4d52ab67`, and `7858eb69efa048fe98369cab4abd120f`. The first two reached Setup for read-only tag investigation and recorded Teacher analysis unavailable. The last stopped at operator tenant decline before campaign action. Saved summaries report closed/profile removed for all three. From earlier runs, retained the sanitized Add tags report and the relevant failure results, Teacher reviews and name-check diagnostics. Selected-tag readback and Preview remain unverified.

## Configuration

- Use private values for `OPENAI_API_KEY`, `NETCORE_ACCOUNT_NAME`, `NETCORE_USERNAME`, `NETCORE_PASSWORD` and the installed `CHROMIUM_EXECUTABLE_PATH`. Use `OPENAI_MODEL=gpt-6-luna`, `HEADLESS=false`, `NETCORE_LOGIN_URL=https://login.netcoresmartech.com/`, `NETCORE_EXPECTED_HOST=tprappin2r.netcoresmartech.com` and `NETCORE_MAX_LOGIN_SUBMISSIONS=1`. Set `NETCORE_LIVE_LOGIN_ENABLED=true` only for authorized live work. The example keeps it off.
- `app/config.py:Config.load` and `app/cli.py:load_evidence,readiness` retain `NETCORE_EVIDENCE_FILE`. Independent Login and V2 still use reviewed evidence via `deep_agents/controller.py:run_live`, `app/whatsapp_baseline.py`, `run_v2`, and the independent or unattended branches of `run_human_assisted`. The PowerShell wrapper also resolves the file for the independent draft route.
- The existing authorized SMS checkpoint can use reviewed-host/session/security checks and `OPERATOR_CONFIRMED` without independent dashboard proof. Phase 2 must make the supervised campaign pathway work with `NETCORE_EVIDENCE_FILE` unset. Report the session-bound operator checkpoint separately and set `authentication_verified` only on proof from the independent verification capability. Keep that capability and its evidence requirements.
- `Config.__post_init__` rejects `TEACHER_LIVE_REPLAY_ENABLED=true`. The separate Teacher replay CLI reads saved evidence and needs explicit inference authorization. Keep live replay disabled. Keep `NETCORE_LIVE_COMPARISON_ENABLED=false` unless separately authorized for the legacy `learn-three` comparison. Both still have consumers. `app/model_settings.py:ModelSettings` enforces Luna and separate role limits plus cycle ceilings. The example documents the existing Login allowance and new default private skill history location. An old default history override maps to the new path. Custom overrides remain supported.

## Storage and retention

`outputs` went from 7,201 files / 867,952,581 bytes to **1,169 files / 30,675,419 bytes**. The final pass deleted 5,809 disposable files (830,289,546 bytes) and moved two skill rollback files (887,083 bytes). The private retention manifest `.runtime-state/phase1-output-retention.json` records deleted categories, the reason and hash for every retained file, and the rollback paths and hashes.

| Remaining files | Count | Dependency |
| --- | ---: | --- |
| Root run artifacts | 924 | Latest SMS and WhatsApp run evidence, explicit saved regression and replay inputs, and trace/result pairs referenced by retained learning histories. |
| Human-assisted evidence | 169 | Latest SMS batch, last verified WhatsApp GA execution, distinct earlier SMS failure evidence, and pinned fixtures. |
| Dated diagnostics and Page 1 artifacts | 42 | Saved test cases and exact integrity targets. |
| V2 and Teacher replay artifacts | 18 | Saved regression fixtures and accepted replay evidence. |
| Root reports and placeholder | 12 | Consumed integrity manifests, other pinned records and `outputs/.gitkeep`. |
| Docker artifacts | 4 | Existing launcher inputs and the report used by the read-only launcher. |

- `.runtime-state/skill_history` contains the original 68 files including approved Login and its version lineage. `.runtime-state/docker-live/skill_history` preserves 2 Docker review files. Existing legacy working strategy histories already outside outputs under ignored `learning/` paths stay there. SMS candidate readers/writers share one private path.
- `.runtime-state/whatsapp-v2` stores 3 migrated draft claims and the new persistence journal and lock locations. SMS Preview claims use `.runtime-state/sms-preview/preview-attempts`; no previous Preview claim or V2 persistence journal was present. Legacy exact claims continue to block reuse. Old V2 journals and locks stop the operation pending migration/review.
- Host and Docker reconciliation roots hold 35 journals projected from the original logs. Approval, dispatch and reconciliation lines were compared byte for byte before obsolete original logs were pruned. `record_reconciliation_event` writes relevant future events, and `prior_save_source` reads the private root. The skill rollback bundle is under `.runtime-state/rollback/`. The previously verified Page 1 archive remains under `.runtime-state/phase1-retired-page1.zip`.
- The private migration manifest records copied SHA-256 values and reconciliation source projections. Before running another existing checkout, stop its workers and migrate those equivalent paths, including Docker's separate volume. Verify bytes and the existing approval manifests before removing originals. Keep the Docker persistent-state mount in addition to its output mount. The actual private environment file was outside the audit.
- Rotate disposable outputs only after the owned run reports terminal cleanup. Keep the latest relevant batch per channel (at most three attempts), latest distinct sanitized failure, and last independently verified live success. Keep exact source records when referenced by a provenance, integrity, replay, launch fixture or reconciliation dependency. Preserve required private state indefinitely while it protects against replay or supports rollback. Escalate unclassified evidence for review before pruning. Rotation must leave active runs, persistent state and `.gitkeep` intact.

## Validation

Phase 1 checks were local. The original focused suite passed 22 tests and deselected its Chromium test. Dependency, CLI, example configuration and PowerShell checks passed. After pruning, all 1,169 retained files matched their pre-prune SHA-256 hashes, all 73 migrated files and 35 journals matched their migration hashes, six dispatched-save records resolved through the reconciliation reader, and both rollback files matched their originals. Skill registry and SMS candidate reader/writer paths resolve to private state.

Six of eight affected saved-evidence tests passed. The two failures below were rerun in an isolated local checkout of `0d18567dce7d5f7cc6e4240228ab4302b2477463` and in the working tree using the same Python environment, Windows checkout line endings, and byte-identical saved fixtures. Both assertions failed with identical digests in both checkouts. Neither failure was introduced by cleanup or migration. Tests, manifests and historical evidence were preserved. The architecture compliance review checked all six authoritative files and the corresponding Phase 2 tasks.

**`tests/test_final_browser_readiness.py::test_teacher_and_accepted_replay_artifacts_are_unchanged`** stopped at `deep_agents/teacher.py`. Comparing all entries in `outputs/final-readiness-preservation.json` found four mismatches. All pinned replay result hashes matched.

| Affected source | Expected SHA-256 | Actual SHA-256 in both checkouts |
| --- | --- | --- |
| `deep_agents/teacher.py` | `9d4c140e5ab1d22b66d863629cd2ae1f95e0efb143ee5cb4a8fe35b0acc91d17` | `668702543d4fdb2cf742d298bc576cca9376f01d9c2107822ceef3af915b2255` |
| `deep_agents/evidence.py` | `b82d0082c53b6000db66677265d913a3147aa49eb3a342980aab809511fa04ee` | `2d299fc4b1383bb57b77353ed44fa6b145be19452e3a54b162ab19d34e39ddb7` |
| `deep_agents/models.py` | `78f08296e70080c62b4d2db0d95d45491d3a3936dedf0cb53edbe805e8504bc3` | `8785e3bd91db57b33adf2e3a0c65154f5b6924f752cad43a8364b168dcce3293` |
| `deep_agents/permissions.py` | `734b5b5c6a7f7edb7d8c7523667c936c0e56bdc9c1b98e248592cab8a788affe` | `b4029ddac0c4391f78b3f733140d03e360cc08eaca2c53c5ee813afc8a76cfdc` |

**`tests/test_whatsapp_teacher_saved_native_validation.py::test_actual_saved_package_recompiles_without_adapter_or_citation_conflict`** recompiles the Teacher package from `outputs/bd3fd9cdf01d4c8e80b5a64c08ee3dd1.json` and its paired `-result.json`. The result stores expected digest `7d68255ea1737396b1120c8e8be1c89617a81554bad17e2cf951b3fea7eca4cb` in `teacher_evidence.digest`. The compiled package digested to `265b28a590fa0e304d16ed491f05bce0249d30e8dd3f6fef95641a5d29674be3` in both checkouts.

No browser session, provider request or provider token usage occurred in Phase 1. There are no Phase 1 live outcomes or cleanup events. See [Prompt 2 scope and required contract checks](IMPLEMENTATION_PLAN.md#prompt-2-implementation-and-acceptance). RCS remains deferred.

## Focused SMS Content diagnostic

The five attempts ending with `36efe549faf142f9aba3d17f1b181489` exposed the shared scroll and screenshot tools to the Content Doer. None called either tool. Each opened an owned Custom domain picker with the exact approved option already bound and no owned search reference. Each selection ended at the same Observer mismatch. The archived terminal DOM evidence describes the combobox but does not identify its selected-value and Clear descendants.

The focused diagnostic adds current viewport data, clearer shared tool descriptions, and a Content screenshot of the owned picker or unresolved control. If temporary paint isolation is required for redaction, the crop has no visual click ID. The Observer can scroll the bound failing control into view for capture and record its sanitized DOM hierarchy, exact-approved-value representations, and scoped accessibility evidence after a terminal mismatch. The protected session and node checks still apply. The existing failure remains terminal for writes. The domain reader, approved values, strategy, and Teacher lesson validator were kept as they were for the diagnostic. A focused local Chromium page verified the DOM evidence projection, off-viewport CDP scrolling and PNG conversion at the MCP adapter. Netcore structure, live visual delivery to the Doer and Preview need the separately authorized live attempt.

Run `0e4b412c8cce4b1caf8b73518f7ea592` delivered a live PNG to each model role and established the defect. The owned Material value display contains a projected `mat-select-trigger` with the exact approved URL as direct text. Its nested `span > a` contributes `Clear`, which Chromium exposes as a link. All five Observer samples failed the existing button-only exclusion. The shared reader now accepts the direct trigger text when excluding the uniquely identified Clear link leaves the same text across the owned display. The existing button path and SMS semantic URL comparison still apply. An isolated Chromium reproduction built from the sealed hierarchy failed before the change and passed afterward, including the button case and URL and ambiguity checks. Corrected live domain readback, Template, Schedule and Preview await the next batch authorization. The diagnostic mutation claim and evidence remain in place.

## P0 guarded SMS Template preparation and Teacher request sizing

Run `f2d932f72da84c25ba50478cb72a0572` exposed and inspected an enabled sibling Template-cued link (events 11771 and 12033). Discovery assigned it no field, and the action dispatcher rejected discovery references for click and search. The shortcut independently found zero supported cards. Run `d3664783a3054811bc1093434cf67c9f` recorded 22 blocked clicks and no opener or overlay. The masked screenshots and saved DOM establish neither the link's exact purpose nor the actual result widget. Discovery expansion alone had left the action contract unchanged.

Shared click can now prepare a currently identified, non-navigating picker opener after independent Content prerequisites. Shared search admits only the fixed approved Template name in one verified owned input. The durable claim precedes unverified field effects, with a single opener and search dispatch and fail-closed readback. The existing final action still requires an exact name-and-ID card and independent selected state. The separate demonstration captures sanitized target geometry, document position and rejection predicates. The existing `set_sms_field` tool composes the guarded shared Audience and Content picker operations with fresh references and normal Observer checks. SMS Schedule preflights both native inputs; its timezone, exact summary and Preview checks remain required. The live Template opener and result representation, SMS Schedule widgets, and Preview remain unverified.

The archived Teacher boundary rejected three submissions at a limit of 8,000. The first bound was 11,714 and no request reached the provider. The SMS review now defaults to 24,000 and measures the complete Responses payload with bounded low-detail image accounting. A local serialization replay rebuilt the sealed packet, retained the initial failure, all linked recovery events, stage catalog and image, and measured a bound of about 20,000. A boundary rejection now ends the review as an implementation/configuration blocker. No Netcore or inference calls were made during this correction. See [the prepared one-run launch](operations.md#guarded-template-to-preview-attempt).

## SMS inline Template gallery and selected summary

In run `7459c99653c24ff1993c5528c17293ae`, the observed anchor beside the gallery heading was classified by the shared prohibited-label rule. Operator screenshots identify it as Create new template. The words Create and new match that rule, and the existing gallery is already on the page. The demonstrated sequence is hover over the template name, open its three-dot menu and choose Use. The post-Use summary has a Change Template control and displays the full selected name and Template ID. The sample in the screenshots is a different template from the approved payload.

The SMS shortcut binds the exact name and ID in the inline gallery, uses its own menu, and independently checks the selected summary. A stale screenshot reference now falls back to a privacy-checked capture of the same protected stage with no visual-click ID. Local Chromium passed 13 DOM binding and readback checks, including mismatched name or ID, ambiguous selections and an unowned Use action. Local adapter checks covered screenshot fallback, changed document, access denial and privacy denial. The operator demonstration and local checks provide no autonomous graduation credit. Template, Schedule and Preview are pending a separately authorized live attempt.

## Bounded Template discovery after the revised-schedule run

Run `f4d63f8200694e96af578894deb25ad8` exposed use_sms_template in the Content catalog and found the inline gallery. No observation bound the approved card. Page scroll moved from 0 to 500 to 956 pixels, then back to 260 to reveal Create new template. The archive does not establish gallery-wide absence, search, pagination or lazy loading. Teacher proposed no Template hypothesis, and the automatically compiled Channel procedure duplicated the eligible strategy.

The Content Doer now requests the exact Template shortcut when a current observation establishes the target, then requests advancement after independent Content readback. A uniquely named, owned gallery search can use the existing approved-value search. The existing no-progress limit ignores unchanged Template binding evidence under new viewport or reference states. Six of the configured 36 requests are reserved for Schedule and Preview. Saved-trace replay stopped at six unchanged Template calls. Local Chromium checked the ID row, search distinction, and pagination evidence. Live Template discovery, Schedule and Preview remain pending. The fresh UUID is in `.runtime-state/sms-preview/bounded-template-to-preview-one-attempt.json`.

## Visual Template exploration following the bounded gallery run

Run `d0b570c70a044d95a178d6eab56609e9` observed ten rendered Template ID labels and no exact match or named search or pagination control in scope. It stopped after three DOM reads and three scrolls during discovery, without requesting a screenshot. The result establishes inspected coverage only.

The Content Doer now requests a protected stage image when structural discovery fails. The MCP adapter uses Stagehand hover, pointer-position wheel and validated coordinate clicks on gallery browse controls, plus bounded keyboard actions. Screenshot crops retain privacy masking and may show only fixed navigation labels and the approved Template identity. Fresh stage identity and viewport geometry are checked before input. The approved Template shortcut and selected-summary Observer still gate Schedule. Terminal diagnostics retain the wider masked stage image when available. Stagehand and local Chromium verified PNG delivery, hover, nested wheel, coordinate click and browser readback, PageDown, owned Escape, stale screenshot rejection and rejection of Send. A local serialization check confirmed PNG model input and independent image accounting. No live provider or Netcore execution took place for this correction. The unreserved next attempt is recorded in `.runtime-state/sms-preview/visual-template-to-preview-one-attempt.json`.

## SMS gallery search and operator diagnostic

Operator diagnostic `5a0a5919eaf24e6388ad6af9cebb76c5` recorded two `EXCLUDED_TARGET` clicks. The original gate grouped visibility, disabled and readonly checks with ancestor exclusions and did not record the matching predicate. The diagnostic now records those conditions individually. The search button beside Category and the menu on an existing Template card can pass through gallery-specific ownership and operation checks even when the buttons have no text label.

Stagehand with local Chromium and the MCP adapter opened an icon-only search, entered the approved query, selected the exact fixture card through hover and Use, and independently read the name and Template ID under Change Template. Operator-mode checks allowed opening search and the card menu and blocked Use and Send. A comparison of raw Chromium pixels with the MCP PNG showed the owned search icon visible and the unrelated SVG masked. Browser cleanup was confirmed. Live gallery availability, Schedule and Preview still require the separate run in `.runtime-state/sms-preview/search-template-to-preview-one-attempt.json`.
