# Agent intelligence and efficiency plan, 3 December 2026

Checkpoint `2e4ba66`. This is an offline assessment of retained live evidence: no live Netcore run or paid inference took place. Milestone 1 (below) is implemented and locally verified only.

Evidence base:
- WhatsApp `cefbef90` (attempt `dd964b08`), the run in question.
- RCS `36ddb6c2`, `801a1bde`, `e7f2a87b`, `9453a84f` and `c009388e`.
- SMS `b9d2165b`, `37642105` and 17 earlier SMS runs.
- Their Teacher reviews, the WhatsApp strategy lineage (`whatsapp-generic-seed-v1` → `c3b662eb`) and the engineering corrections in [implementation status](IMPLEMENTATION_STATUS.md).

## 1. Teacher: limitations and causes

In `cefbef90` the Teacher classified the run `MODEL_STRATEGY` with no capability defects. It missed three implementation defects and reported Audience exclusion as unverified.

| Observed error | Cause in the code path |
| --- | --- |
| Exclusion reported unverified | Exclusion was preset: the first Audience readback (event 1845) already showed `exclude: true` and `exclude_enabled: true`, so no Doer action was needed. Its procedure was therefore listed under `not_exercised`, and the Teacher read *not exercised* as *not verified*. The packet held only the terminal stage's readback (`observations = {stage: field_readback}`), not `verified_stages`. Earlier readbacks reached it only as compacted chronological rows (30 duplicate readbacks and 88 context events were removed). Nothing in the packet stated the Observer's final per-field outcome. |
| TTL leakage missed | Every WhatsApp Schedule readback carried `ttl: false` (`ttl_diagnostics: SECTION_MISSING`). The packet's approved payload omits TTL, so the contradiction was in the packet, but detecting it needs the rule "the Observer requires a field the contract does not have". The model was never given that rule, and code can check it exactly. |
| Schedule flip missed | Schedule verified at 4203 and read unverified at 5665. Between them were only observations, inspections, scrolls and a hover, with no dispatch. A value cannot change without a write, so this is an Observer fault. This also needs a causal rule over the event order, which a model reading 54 compacted rows does not reliably apply. |
| Contact limit missed | Contact limit stayed `CONTROL_UNRECOGNIZED` (absent from `bound_controls`) through 23 observations. The Teacher saw repeated reads, attributed them to the Doer and replaced a parent rule with generic advice. |

Structural causes shared by the RCS reviews:
- `36ddb6c2` classified a heading-only Preview recognition defect as `NO_CHANGE`.
- `e7f2a87b` again treated "not exercised" as evidence about fields.
- **No model-free facts.** The Teacher must infer the Observer outcome and contract violations from a budgeted narrative. Classification is forced only from `failure.owner`.
- **Compaction favors the failing operation.** `teacher_packet` and `generic_campaign_evidence` keep the last failed tool, transitions and readbacks, and drop read-only context first. A repetition pattern becomes counts in `evidence_omissions`.
- **`doer_tool_usage` was empty on RCS and WhatsApp.** It counted only phase `task_doer`, and the shared runtime's phase is `<channel>_campaign`.
- **Teacher's knowledge is only the channel strategy.** Engineering corrections live in `IMPLEMENTATION_STATUS.md` and commits. The Teacher has no systematic access to what has been learned about browser, Netcore, shared-workflow or other-channel behavior.

What worked:
- The seven `verified` promotions are assigned by the system from Observer procedure exercises (`merge_statuses`), not by the model. That separation is sound and stays.
- Replacing the parent rule "on unchanged, switch evidence source (inspect, accessibility, screenshot)" was right. That rule produced the observe → inspect → accessibility → observe cycle.

## 2. Doer: limitations and causes

`cefbef90` spent 88 of its 120 requests (801k of 1.12M input tokens) on Schedule. The 76 requests after the schedule first verified (readback 4203, 05:38:35) mostly cycled through four distinct reads: a DOM query, an inspect, an accessibility query and a full DOM observation, ending in budget exhaustion. Setup, Audience and Content took 31 requests, about two per field.

| Cause | Evidence |
| --- | --- |
| **No memory beyond three tool exchanges.** `CampaignCompletion.awrap_model_call` sends the system prompt, the state message and only the last three tool-call windows, with the model's own reasoning stripped. A four-step read cycle is invisible inside a three-exchange window. | The SMS middleware solved this by adding `capabilities.progress_summary()` to its state ("without it the Doer cannot tell which observations, inspections and methods it already tried"). The shared RCS and WhatsApp runtime never ported it, although `BrowserCapabilities` already keeps the ledger (`history`, `tried`). |
| **The state recommended the loop.** For any remaining field, `execution_state.next` said "browser_observe owned_targets and target_conditions for this field". When the Observer recognizes no control (Contact limit, and TTL before the fix), no read can produce an owned target, yet that was the recommendation on every request. | `capability_field_status` already distinguished `CONTROL_UNRECOGNIZED` from `VALUE_NOT_VERIFIED`, but the state did not expose it. |
| Two of the three blockers were code defects (TTL outside the contract, the readiness flip). | Better Doer reasoning cannot fix these. They need deterministic detection and code repair, as the WhatsApp fixes in `2e4ba66` show. |

How the Doer receives its inputs today:
- Stage, verified and remaining fields, conflicts, picker state, the last failure and a recommendation come in the per-request state message (~200 tokens).
- The payload, `SKILL.md` and the whole working strategy are in the system prompt, unchanged for the whole run.
- Browser capabilities are in the 12 tool schemas (~2k tokens).
- Previous actions are visible only as the last three exchanges. Nothing says why a field is unresolved or which approaches remain.

### The six-result no-evidence bound (`2e4ba66`)

It counts `unchanged` and `did_not_move` results within an epoch. An epoch resets on a change in verified fields or a `changed`, `moved`, `captured` or `met` outcome.
- **Premature termination: low risk.** Six identical read-only results with no page-changing action or verification in between is not legitimate exploration. Genuinely new observations and inspections are neither counted nor reset the epoch, and any page change resets it.
- **Its progress semantics are incomplete.** It counts identical repeats, not absence of new evidence. Rephrasing the query each time (`observation` 22 to 35 in `cefbef90` used new queries) produces "new" observations that told the Doer nothing new about the unresolved field, so a Doer that varies its reads never trips it. A screenshot (`captured`) resets the count.
- **A more meaningful existing signal:** for each unresolved field, did the last read change its Observer status, its owned targets, its `target_conditions` or `target_gaps`, or the page digest? Every one of these is already computed. It measures progress on the objective rather than repetition of calls.
- **Recommendation.** Keep the bound as a budget backstop for now, and give the Doer the field-level information in its state (Milestone 1). Replacing the counter with a field-evidence novelty signal is Phase 2. It touches SMS too, so it needs a replay over all retained runs first.

## 3. Token consumption, measured

Sources: `model-usage.json` (provider-reported) and `provider_dispatch_ready.components` (local o200k estimate per request) in the retained traces. Per-stage figures for `cefbef90` are reconstructed from readback order, because the runtime recorded every Campaign Doer request as stage `login`. That is fixed now.

| Run | Outcome | Doer requests | Input | Cached | Uncached | Output | Reasoning | Elapsed |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| WhatsApp `cefbef90` | budget exhausted at Schedule | 120 | 1,118,492 | 823,461 (74%) | 295,031 | 7,290 | 3,551 | 299 s |
| RCS `36ddb6c2` | Preview reached, dispatch unverified | 43 | 477,573 | 291,737 | 185,836 | 1,885 | 519 | 154 s |
| RCS `801a1bde` | dispatch unverified | 52 | 502,369 | 353,219 | 149,150 | 1,879 | 250 | 160 s |
| RCS `e7f2a87b` | dispatch unverified | 64 | 664,952 | 436,569 | 228,383 | 3,542 | 1,567 | 157 s |
| SMS `b9d2165b` | Preview readback unverified | 63 | 659,988 | 447,165 | 212,823 | 3,062 | 983 | 215 s |

- Login Doer: 4 requests and about 11.7k input tokens per run.
- Teacher (`cefbef90`): 1 request, 16,793 input, 1,101 output and 446 reasoning tokens. The Teacher is about 1.5% of the run, so token work belongs on the Doer.
- Browser actions in `cefbef90`: 120 tool calls, of which 65 were `browser_observe`, 21 `browser_inspect`, 16 `browser_click`, and the rest type, select, scroll, hover and the channel tools. There were 20 field dispatches and 3 transitions.

Average composition of a `cefbef90` Doer request (~10.1k local estimate):

| Component | Tokens | Share | Cacheable |
| --- | --- | --- | --- |
| System prompt (contract, payload, `SKILL.md`, working strategy) | 5,428 | 54% | yes (stable all run) |
| Tool schemas | 1,965 | 19% | yes |
| Last three tool exchanges | 2,494 | 25% | no: the window slides, so its prefix changes every request |
| State message | 208 | 2% | no |

The measured bottlenecks, in order:
1. **Request count.** About 70% of `cefbef90`'s tokens went on the Schedule loop. Every request re-sends the ~7.4k prefix, so removing wasted requests is the largest lever. This is a reasoning and information problem (section 2), not a budget problem.
2. **The stable prefix.**
   - Of the strategy's 3,287 tokens, sections 1 and 3 (~690) repeat the contract render and the tool schemas.
   - Section 4 (1,910) holds the procedures of all five stages, but only one stage's procedures apply at a time.
   - Caching hides much of the cost (74% cached), but every token is still processed on every request.
3. **Uncached history.** About 2.5k tokens per request can never be cached under the sliding window. The alternative is an append-only history within a stage, compacted when the stage completes. Its prefix stays cacheable and it keeps the Doer's memory, but it changes model behavior, so it belongs to Phase 2 with measurement.

The Teacher packet (~15k of 24k) is within budget. Its problem is causal completeness, not size.

## 4. Knowledge and intelligence architecture (proposal)

Principle: **separate facts the system can prove from judgments the model makes**, and make proven facts authoritative for both Doer and Teacher.

1. **Evidence ledger (deterministic, per run).** Derived from the sealed trace: per-field Observer outcomes, the actions and outcomes for each field, page-state novelty and contract-violation findings. It feeds the Doer's state during execution and the Teacher's packet afterwards. Milestone 1 builds its first version.
2. **Layered knowledge base (versioned files, no vector store).** The corpus is small (hundreds of entries) and its keys are structured (channel, stage, field, widget kind, failure code), so retrieval is a deterministic filter on scope. Proposed layout:

   | Layer | Location | Examples |
   | --- | --- | --- |
   | L1 browser interaction | `knowledge/browser.json` | An Angular `mat-select` renders its options in an overlay container; unlabeled switches beside a heading; scrolling never changes an applied value |
   | L2 Netcore application | `knowledge/netcore.json` | Fixed create routes; Next Step and Save and Preview semantics; overlay popups covering Next Step; the shared `email_campaign/preview` page; a Preview without a heading |
   | L3 shared campaign workflow | `knowledge/campaign.json` | Stage order and prerequisites; commit and transition safety; "a click or typed search is not a selection" |
   | L4 channel | the existing `skills/<channel>/` `SKILL.md` and working-strategy lineage | Unchanged |

   Each entry has an `id`, a `layer`, a `scope` (channels, stages, fields), a `kind` (fact, procedure, pitfall, capability limit or defect signature) and a `statement`. Its `evidence` holds run IDs with event IDs and commit IDs. Its `source` is `observer`, `teacher` or `engineering_correction`. It also carries a per-channel `status` (untested, verified, failed or retired), a `version` and `supersedes`. Entries stay under Git review. Private run data stays in `.runtime-state`.
3. **Engineering corrections become executable knowledge.** Each confirmed code fix recorded in `IMPLEMENTATION_STATUS.md` adds either a deterministic detector to the evidence ledger, or a `defect_signature` entry the Teacher sees. The regression-without-write and outside-contract detectors are the first two. This is how Claude and Codex corrections reach the Teacher systematically rather than through prose.
4. **Teacher role.**
   - It diagnoses strategy with the ledger as ground truth, so a finding that contradicts a final Observer outcome can be rejected structurally.
   - It proposes L4 revisions, as it does today, and candidate L1 to L3 entries.
   - A candidate needs verification in a second channel, or engineering review, before it applies beyond its source channel.
   - Rollback and provenance work as in the existing strategy store.
5. **Doer role: adaptive execution.**
   - Known verified procedures for the current stage are retrieved into context.
   - When a procedure does not fit, the state says why each field is unresolved and what was already tried, so the Doer adapts instead of repeating itself.
   - Exploration is reserved for fields with a recognized but unresolved control.
   - A field with no recognized control after the page-changing options are exhausted ends in an evidence-backed STUCK and goes to the Teacher.
   - The Observer stays the only source of verification.

## 5. Milestone 1 (implemented, locally verified, no live retest)

| Change | Files |
| --- | --- |
| Evidence ledger: `field_outcomes` (final Observer value, first verifying readback, whether an action was needed) and `deterministic_findings`. The findings are `OBSERVER_PREDICATE_OUTSIDE_CONTRACT` (confirmed), `VERIFIED_FIELD_REGRESSED_WITHOUT_WRITE` (confirmed, only when nothing but reads happened between) and `REQUIRED_CONTROL_UNRECOGNIZED_AT_STOP` (a candidate). | `learning/evidence_ledger.py` |
| The shared-runtime Teacher packet carries `observer_field_outcomes` and `deterministic_findings`, aliased to citable `E` references. References compacted out of the packet are dropped. The prompt makes the facts authoritative: "not exercised" is not "unverified", and confirmed findings are capability defects. A confirmed finding forces `CODE_FIX_REQUIRED`; the model's own answer is kept as `teacher_classification`, and its strategy revision is still validated and saved. `doer_tool_usage` now counts channel campaign phases. | `modules/rcs/workflow.py` (`Attempt.review`), `modules/sms/review.py` |
| The shared-runtime Doer state adds `completed_stages`, `unresolved` (Observer status and unmet prerequisites per remaining field) and `progress` (the existing stage-scoped `progress_summary`). The recommendation prefers the earliest field the Doer can act on. For a field whose control is unrecognized it says that re-reading cannot help: reveal the control with a page-changing action or report the field unresolved. The state message points to `progress`. | `modules/rcs/tools.py` (`execution_state`), `modules/rcs/workflow.py` (`CampaignCompletion`) |
| Doer requests and tool calls are attributed to the campaign stage (`trace.agent_stage`), not `login`. | `modules/rcs/workflow.py` |

Unchanged:
- Payloads and grants, commit guards, claims, the Observer's verification rules, the six-result bound, the system prompt and strategy bytes, and the SMS runtime.
- RCS and WhatsApp result codes. A confirmed finding now blocks a further iteration through the existing `CODE_FIX_REQUIRED` retry blocker. That is the intended routing for implementation defects.

Expected effect, which needs live confirmation:
- On `cefbef90`, the Doer would have seen `contact_limit: CONTROL_UNRECOGNIZED` with its last 12 reads and a recommendation not to re-read, instead of 76 requests spent mostly looping.
- The Teacher would have received `audience.exclude: final true, action_needed false` and two confirmed defects, so the review classifies as `CODE_FIX_REQUIRED`.
- Cost: about 318 uncached tokens per request for the added state, measured on rows reconstructed from `cefbef90`.

Replay over the retained traces (19 SMS, 8 RCS, 1 WhatsApp):
- `cefbef90`: all three missed defects, two of them confirmed.
- No confirmed finding on any other run.
- Two RCS runs (`9453a84f`, `e7f2a87b`) get a TTL `REQUIRED_CONTROL_UNRECOGNIZED_AT_STOP` candidate. Both match TTL recognition gaps that engineering later fixed.

## 6. Measurable targets

Compare against equivalent fresh starts with the same channel, payload and strategy lineage.

| Metric | Current | Target |
| --- | --- | --- |
| Doer requests to reach Preview | RCS 43 (`36ddb6c2`); WhatsApp did not reach Preview in 120 | ≤ 40 RCS, ≤ 45 WhatsApp |
| Requests after the last newly verified field with no new verification (no-progress tail) | 76 after the schedule first verified (`cefbef90`) | ≤ 6, then a STUCK stop or a transition |
| Read-only results with an `unchanged` outcome per stage | 40 (`cefbef90` Schedule) | ≤ 2 |
| Stable prefix per request | ~7.4k tokens | ≤ 5.3k (Phase 2) |
| Doer input per Preview run | 477k to 665k | ≤ 350k, of which ≤ 120k uncached |
| Teacher statements that contradict Observer outcomes | 1 in `cefbef90` | 0 |
| Confirmed deterministic findings reported as defects | 0 of 2 | all |

## 7. Next phases (prioritized)

> Status, 3 December 2026: phases 2 to 4 and the explicit STUCK outcome of phase 5 are implemented and locally verified (section 9). An append-only within-stage history became a block-stable window. Efficient execution of verified procedures and every live validation remain open.

1. **Live validation of Milestone 1** (separately authorized). Run one WhatsApp iteration on the fixed code and measure the targets above.
2. **Phase 2: Doer context.**
   - A stage-scoped strategy view in the system prompt: the current stage's procedures plus shared notes, and none of the duplicated sections 1 and 3. Record the exact bytes and hash of the view as well as the stored strategy.
   - An append-only history within a stage, compacted at stage completion.
   - A field-evidence novelty signal in place of the identical-result counter, after a replay over all retained runs, including SMS.
3. **Phase 3: knowledge base.**
   - Seed L1 to L3 from `IMPLEMENTATION_STATUS.md`, `learning/DOER_FAILURES.md` and the fixed defects, with provenance.
   - Retrieve entries by scope into the Teacher packet and the Doer's stage view.
   - Keep a defect-signature registry that each new engineering fix extends.
4. **Phase 4: Teacher.**
   - Add a `field` to `Finding` so the validator can reject failures that contradict `observer_field_outcomes`.
   - Let the Teacher propose candidate L1 to L3 entries, with cross-channel verification before wider use.
   - Wire the same ledger into the SMS Teacher.
5. **Phase 5: Doer exits and efficiency.**
   - Record an explicit `<CH>_STUCK_FIELD_CONTROL_UNRECOGNIZED` when the Doer ends with only unrecognized fields remaining. It currently ends as `PREVIEW_UNREACHED` with owner `unknown`.
   - Run verified procedures efficiently: still model-chosen, with each step verified, but without re-observing between steps whose targets are already current.

## 8. Decisions for review

- Should a confirmed deterministic finding force `CODE_FIX_REQUIRED`, and so block further iterations? It is implemented: AGENTS.md classifies deterministic defects as code fixes, and retrying them wastes the attempt. Withdrawing it is a one-line change.
- The knowledge-base location and schema (section 4), and whether L1 to L3 entries need human review before the Doer sees them. The proposal is review for engineering-sourced entries, and cross-channel verification for Teacher-proposed ones.
- The Phase 2 prompt restructuring changes what the Doer sees. It needs an equivalent-start live comparison before it becomes the default.

## 9. Core intelligence architecture, 3 December 2026 (implemented and locally verified; no live retest)

Sections 4, 7 and 8 above were the proposal. This section records what was built, in six local commits on `checkpoint/codex-2026-11-30`. No live Netcore run and no paid runtime inference took place. Nothing here is live-verified.

| Milestone | Commit | What changed |
| --- | --- | --- |
| A, B | `16963eb` | One evidence ledger for SMS, RCS and WhatsApp; four-layer knowledge base seeded with 62 entries |
| C | `213cc81` | Teacher checks against the ledger, root-cause taxonomy, knowledge proposals and Observer-driven knowledge status |
| D | `79f280b` | Stage-scoped strategy and knowledge in the Doer prompt; richer progress memory |
| E | `cd6d53b` | Evidence-novelty read bound; `STUCK_REQUIRED_CONTROL_UNRECOGNIZED` |
| F | `bb361d4` | Block-stable history window, state message last, run metrics in every attempt's evidence |

### Lifecycle (unchanged order)

Controller → fresh owned Chromium and autonomous Login → Doer (stage view of the validated strategy plus stage knowledge) → MCP → Observer → sealed evidence → cleanup → ledger → Teacher (ledger, knowledge, checks) → validated strategy revision and knowledge overlay → next Doer. Graduation still needs three independent verified live runs of the same strategy bytes.

### Evidence ledger (`learning/evidence_ledger.py`)

One ledger for every channel, configured by `LedgerSpec` (`sms_spec()`, `spec_for_channel(profile)`). SMS no longer has a separate path. For each stage field it records one status:
- `VERIFIED`: verified after a write.
- `VERIFIED_WITHOUT_INTERACTION`: the application already showed the approved value.
- `PREVIOUSLY_VERIFIED`: verified earlier, not at the end.
- `UNRESOLVED`: read and never verified.
- `NOT_READ`: never read.

Each field row also carries the verifying readback reference, exercise counts, regressions and failed approaches. The ledger also lists recognized and unrecognized controls, approaches (dispatched, refused, verified, uncertain), pre-dispatch refusals, dispatches with uncertain ones, verified mutations, stage progression, contradictions, findings and missing evidence.

Findings carry a confidence, and only proven ones are defects:
- **Proven:** `OBSERVER_PREDICATE_OUTSIDE_CONTRACT`, and a verified field that regresses with nothing but reads in between and is re-verified with no write.
- **Informational, not a defect:** a regression that happens alongside other field changes or a route or navigation event (`VERIFIED_FIELD_CHANGED_WITH_APPLICATION_STATE`).
- **Suspected:** any other regression, and `REQUIRED_CONTROL_UNRECOGNIZED_AT_STOP`.

Only proven findings force `CODE_FIX_REQUIRED`. The Teacher's own classification is kept as `teacher_classification`. `engineering_diagnosis` gives the component, the expected behavior and a suggested correction for each implementation finding. It never feeds a Doer workaround.

Replaying the retained traces leaves one proven finding: the `cefbef90` TTL outside the WhatsApp contract. Before this change, the `cefbef90` schedule regression was classed as confirmed. It is now suspected, because it happened alongside other application state changes.

### Knowledge (`learning/knowledge.py`, `knowledge/*.json`)

| Layer | File | Entries | Scope |
| --- | --- | --- | --- |
| L1 browser | `knowledge/browser.json` | 25 | Every channel (`*`); names no application field |
| L2 Netcore | `knowledge/netcore.json` | 12 | Application behavior |
| L3 campaign workflow | `knowledge/campaign.json` | 12 | Shared stage and safety workflow |
| L4 channel | `knowledge/channels.json` | 13 | One or more named channels; never `*` |

**Entry schema.** Each entry has:
- identity and scope: `id`, `layer`, `kind`, `channels`, `stages`, `fields`, `widgets` and `failure_codes`;
- content: `preconditions`, `procedure`, `expected`, `alternatives`, `failure_signatures`, `recovery` and `limitations`;
- `audience` and a per-channel `status`;
- `evidence` (run, commit, doc, strategy or trace event, each with its channel);
- history: `source`, `procedure_ids`, `version`, `history` and `supersedes`.

**Status.** Status is per channel:
- `engineering_confirmed` (established by code and tests);
- `live_verified` (needs same-channel run, strategy or trace evidence);
- `transferred_untested`;
- `hypothesis`;
- `failed`.

The seed is 47 entries `engineering_confirmed` for all channels, and per-channel `live_verified`: SMS 6, RCS 8, WhatsApp 6. These come from the live procedure statuses of the active strategies (SMS `8797bb9d`, RCS `e32df44f`, WhatsApp `c3b662eb`).

**Validation.** Validation rejects:
- final actions that are not negated;
- weakened verification;
- payload changes;
- code, URLs and browser refs;
- secrets;
- an L1 entry that is not `*`, or an L4 entry that is `*`;
- a field outside its channel;
- `live_verified` without same-channel evidence.

**Base and overlay.** The base is Git-tracked and its digest is LF-normalized, so it is stable across checkouts. `knowledge/KNOWLEDGE.md` is the generated human projection (`python -m learning.knowledge --project`); a test fails when it is stale. Learned knowledge is a private overlay in `.runtime-state/knowledge` (or `NETCORE_KNOWLEDGE_STATE`): `versions/<sha>.json`, `active.json` and `journal.jsonl`, with `rollback(sha|'empty')`. Teacher entries never overwrite engineering entries.

**Retrieval.** Retrieval is a deterministic scope filter: channel, stage, field, widget, failure code and audience. A Doer entry must match specifically (`require_scope`). There is no vector store, because the corpus is small and its keys are structured.

### Teacher (`modules/sms/review.py`, `learning/teacher_checks.py`, `learning/procedural.py`)

**Packet.** The packet now carries:
- the ledger: field rows with their status, and `execution_ledger`;
- findings with their confidence, and `engineering_diagnosis`;
- up to 10 scoped knowledge entries, with knowledge provenance;
- known defect signatures and `success_observations` (already correct, recoveries, verified procedures).

**Review schema.** The review adds a `root_cause` from a taxonomy of 11 values:
- `DOER_REASONING`, `PROCEDURAL_GUIDANCE`;
- `BROWSER_INTERACTION`, `CONTROL_RECOGNITION`, `OBSERVER_VERIFICATION`, `EXECUTOR_IMPLEMENTATION`, `ORCHESTRATION`;
- `APPLICATION_INSTABILITY`, `INSUFFICIENT_EVIDENCE`, `AUTHORIZATION_SECURITY`, `UNCERTAIN_PERSISTENCE`.

It also adds `Finding.field` and up to three `knowledge_proposals`.

**Deterministic checks.** A review is rejected and returned through the existing bounded correction loop when it:
- claims a failure on a finally verified field;
- claims a success the Observer never verified;
- omits a proven defect;
- names a root cause the ledger disproves (uncertain persistence without an uncertain dispatch, authorization against the failure owner, or an implementation cause with a strategy classification);
- replaces a verified procedure with read-only advice;
- re-proposes an approach already dispatched without verification;
- makes an invalid knowledge proposal: no evidence, a duplicate, an L1 entry naming application fields, a cross-channel assumption, or a field outside the channel.

There is no separate model evaluator.

**Learned knowledge.** Valid proposals activate automatically into the overlay. They are `hypothesis` on the source channel, and `transferred_untested` on channels named in `also_applies_to`. A proposal is guidance only: it can never change a payload, a permission or a safety boundary.

**Learning from outcomes, without a model.** Each attempt passes its Observer exercise outcomes, whatever the attempt's result, to `observe_exercises`:
- a verified procedure promotes linked entries to `live_verified` on that channel;
- a failed exercise of a learned hypothesis marks it `failed`.

A knowledge failure never blocks the Teacher or the Doer.

### Doer (`learning/doer_context.py`, `browser/capabilities.py`)

**Stage guidance.** `StageGuidance` middleware is used by both runtimes. It replaces the full strategy text in the system message with `stage_view`, a deterministic projection of the same validated document for the current stage, plus at most six stage knowledge entries:
- **Kept:** the stage's procedures of every kind, field guidance, prerequisites, expected observations, recovery and every do and don't.
- **Omitted:** the objective and the tool list, which the fixed contract and tool schemas already carry.

The stored strategy and its digest are unchanged. Each stage view is written as `loaded-strategy-<stage>.md` and recorded in `<channel>_doer_stage_guidance` with its sha256, bytes, knowledge ids and knowledge provenance. If the strategy source cannot be re-read, the Doer keeps the full text, and `FULL_STRATEGY_SUPPLIED` is recorded.

**Progress memory.** `progress_summary` adds:
- attempted approaches per unverified field, with the distinct dispatched approaches remaining before STUCK;
- refusals in the stage;
- `page_changed_since_last_observation` (stale refs);
- `unchanged_reads_before_stuck`.

The shared state already carried the completed stages, the verified and remaining fields, the Observer status and the prerequisites.

**Novelty bound.** A `browser_observe` whose content was already seen counts as unchanged, even when it came through another query, mode or scope. Content means the rows without refs, the owned targets, conditions, gaps and field status on the same page. Such a read gets a compact reply. The six-result bound, its reset on page change and progress, bounded waiting and the two-distinct-approaches STUCK rule are unchanged. Refusals, waits and reads are not approaches. When the bound fires and every unresolved field is `CONTROL_UNRECOGNIZED`, the stop is `<CH>_STUCK_REQUIRED_CONTROL_UNRECOGNIZED`: retry-safe, owned by recognition, with the field status recorded.

**History window.** The window is block-stable: two to four exchanges on RCS and WhatsApp (previously the last three), two to three on SMS (previously two). The start moves only at block boundaries, and the per-request state message now comes after the history. Each request records `window_start`, `prefix_stable` and the state and history sizes.

### Telemetry (`learning/run_metrics.py`)

`campaign_metrics(trace.events)` is stored as `campaign_metrics` in each attempt's evidence. `python -m learning.run_metrics <run dir>` produces the same figures for a retained run. It reports:
- requests and provider-reported tokens by role (Login Doer, task Doer, Teacher) and by Doer stage: input, cached, uncached, output and reasoning, with cached and reasoning as subsets and missing usage counted separately, never as zero;
- the locally estimated prompt composition;
- browser calls by tool, channel operations, dispatches and uncertain dispatches;
- Observer readbacks by stage and observation repetition;
- stage-guidance sizes and history-window reuse.

It reproduces the recorded baselines exactly: WhatsApp `cefbef90` 120 Doer requests, 1,118,492 input, 823,461 cached, 295,031 uncached and 7,290 output; `36ddb6c2` 43 requests, 477,573 input, 291,737 cached and 185,836 uncached.

### Offline context measurement (not a live saving)

The table re-renders the exact strategy each retained run loaded as stage views. Token counts use `o200k_base`; the views include stage knowledge.

| Run | Full strategy per request | Stage view per request (setup, audience, content, schedule, preview) | Strategy text over that run's request mix |
| --- | --- | --- | --- |
| WhatsApp `cefbef90` | 3,287 | 1,653, 952, 759, 1,286, 656 | 394,440 → 153,356 |
| `36ddb6c2` | 3,003 | 1,562, 1,034, 841, 1,215, 776 | 129,129 → 53,897 |

These figures are static text at an unchanged request count. Most of that text was cache-read on the provider. A stage change now also invalidates the cached prefix once per stage. Actual uncached-token, cost and request effects are unknown until a live equivalent-start run. The ~45-request and ≤ 350k-input targets in section 6 are not yet measured.

### Per-channel status

| Channel | Ledger | Teacher checks and knowledge | Stage guidance and window | Novelty bound and metrics |
| --- | --- | --- | --- | --- |
| SMS (generic runtime) | Implemented, tested | Implemented, tested | Implemented, tested | Implemented, tested with local Chromium |
| RCS | Implemented, tested | Implemented, tested | Implemented, tested | Implemented, tested with local Chromium |
| WhatsApp (shared runtime) | Implemented, tested, replayed on `cefbef90` | Implemented, tested | Implemented, tested | Implemented, tested with local Chromium |

None of these is live-verified.

### Alternatives considered

- **A vector store or embeddings for knowledge retrieval.** Rejected. There are 62 structured entries with exact keys, so deterministic filters are reproducible and auditable.
- **A separate LLM evaluator for Teacher output.** Rejected. Deterministic checks on ledger facts reuse the existing correction loop, cost no extra inference and cannot hallucinate.
- **Rewriting the stored strategy per stage.** Rejected. A projection keeps one validated lineage, one digest and its rollback.
- **Summarizing old history with a model.** Rejected. It adds inference and loses exact evidence. A block-stable window keeps raw tool pairs and lets the provider cache them.
- **A second exploration limit on novel-but-unproductive reads.** Rejected as an arbitrary guardrail. The existing bound now counts repeated content, and a distinct stop names unrecognized controls.
- **Forcing `CODE_FIX_REQUIRED` on suspected findings.** Rejected. It would block learning on application state changes; suspected findings stay evidence.

### Remaining limitations

- No live run validates any of this. Stage views change what the Doer sees and need an equivalent-start live comparison.
- The per-stage prefix invalidation could offset part of the gain.
- Teacher-proposed knowledge is activated without human review, under the existing guidance-only rule. Wrong hypotheses are corrected only by later Observer outcomes or rollback.
- The novelty bound covers `browser_observe`. `browser_inspect` keeps its per-element rule.
- The legacy SMS (non-generic) Doer path does not use stage views.
