# Architecture decisions

## Channel reliability, 4 December 2026

- A published working strategy is identified by its stored bytes and digest, not by re-rendering it with current
  code. A version that cannot be verified falls back to its nearest verifiable ancestor or the seed, and the skip
  is recorded. Strategies are guidance only, so an older validated version is always a safe substitute; a Teacher
  update can no longer make a channel unusable.
- One Preview rule for SMS, RCS and WhatsApp. Identity is the exact campaign name. A value read at Preview must
  match. A field the Preview does not display as a readable value rests on its independent stage readback, which is
  required before Save and Preview, and is reported as not confirmed at Preview. This replaces the RCS-only
  requirement that schedule, timezone and TTL be re-read at Preview ("nothing undisplayed is taken from earlier
  pages"), which the live Preview could not satisfy.
- A document change during a read-only observation is re-read within a bound, never an unsafe stop. Ownership,
  tenant, origin and route checks still run on every read.
- A reservation that stopped before the Campaign Doer started may precede a fresh attempt when the hash-bound trace
  proves that no campaign interaction was possible.

## Core intelligence architecture, 3 December 2026

- Facts the system can prove (the evidence ledger) are authoritative over model judgment for both Doer and Teacher. Only proven contract violations force `CODE_FIX_REQUIRED`. Suspected findings and application state changes stay evidence and do not block learning.
- Teacher quality control is deterministic: reviews contradicting the ledger go back through the existing bounded correction loop. A separate LLM evaluator was rejected because it adds cost and non-determinism.
- Knowledge is four layers of structured, Git-reviewed files with per-channel status and deterministic retrieval. Vector stores were rejected for a corpus of tens of keyed entries. Learned entries live in a private, versioned overlay with rollback, and never overwrite engineering entries. Cross-channel transfer is `transferred_untested` until that channel's Observer verifies it.
- The Doer receives a deterministic stage view of the one validated strategy, not a rewritten strategy, so lineage, digest, rollback and graduation stay tied to the stored bytes. The view's exact bytes and digest are recorded per stage.
- History stays raw tool pairs in a block-stable window for prompt-prefix reuse. Model summarization of history was rejected.
- No new exploration limit was added. The existing read bound counts repeated content, and a distinct stop names unrecognized required controls.
- Token or cost savings are claimed only from live provider-reported usage. Offline figures are context-size measurements.

## Autonomous normal execution amendment, 30 November 2026

- The operator explicitly replaces routine Login/tenant and redundant payload terminal confirmation in selected autonomous SMS/RCS launches with an exact, expiring payload/attempt/tenant/channel grant and independent protected DOM/AX Login verification. The original supervised and diagnostic capabilities remain selectable; WhatsApp is kept compatible without migrating its campaign architecture.
- Positive independent verification requires actual current semantic application, tenant and navigation evidence with protected origin/route/ownership and security checks. Sanitized historical runs lacking those observations are not promoted to authenticated proof. Do not invent selectors, endpoints or reviewed evidence files. Missing proof stops precisely.
- Autonomous mode never falls back to individual field assistance. Recovery exhaustion seals useful evidence, cleans up owned resources and routes to the existing Teacher; it does not authorize new attempts or uncertain retries.
- This assignment permits local engineering checks only. Delivery actions remain prohibited. Both exact approved payloads retain 1 December 2026, 16:00 Asia/Kolkata, with no automatic renewal.

- Phase 1 migrates persistent state and records the target. Phase 2 implements it. Phase 3 supplies live SMS evidence under separate authorization.
- Preserve the existing browser stack, trusted Login, and approved WhatsApp execution behavior. Reuse the existing graph and version registry when consolidating SMS execution.
- LangGraph automatically conducts up to three authorized iterations and owns orchestration, authorization, lifecycle and failure routing. A single continuous Campaign Doer per iteration owns all normal navigation and interactions through MCP. Observer verifies independently.
- Require fresh owned headed Chromium, the Login Doer, and human Login and tenant confirmation every iteration. The supervised pathway works without `NETCORE_EVIDENCE_FILE`. Record the checkpoint as `OPERATOR_CONFIRMED`. Report independent authentication only when the separate verification capability establishes it.
- Applicable payload authorization bounds progress through verified Preview. No coaching or individual stage approvals are required afterward within that scope. Save & Publish, Activate and Send stay prohibited. Existing separately authorized draft operations retain their current safeguards. Prior possible persistence requires reconciliation before a new write.
- Supervised SMS has no name-availability gate for a new creation attempt. Operator confirmation of Login and payload authorization precede the continuous Campaign Doer. An explicit Netcore duplicate-name rejection stops the attempt. Durable claims distinguish proven picker preparation, field events with unverified persistence, and persistence-capable transitions. Prior unsettled claims stop before Login or automated lookup. Settled prior claims still require independent absence evidence. WhatsApp retains its existing reconciliation policies.
- Teacher automatically updates the channel's working `strategy.md` with validated, evidence-backed recovery guidance. Failed actions can support a hypothesis and prior successful execution is unnecessary to test it. Guidance-only updates require no additional human approval and cannot affect payloads, permissions or security boundaries. Stable `SKILL.md` promotion remains separate.
- Each subsequent Doer automatically loads the latest validated working strategy and records the exact bytes and hash. Preserve evidence lineage and rollback. Keep bounded Doer and Teacher budgets independent. Doer cannot consume Teacher's reserved diagnostic capacity.
- Store private safety state outside rotatable outputs. Historical reports, dependency maps, prompts and test results are evidence tied to their original code and scope. This decision record, the architecture and implementation status supersede conflicting historical instructions.


## RCS campaign, 29 November 2026

- Apply the operator-approved RCS scope from confirmed Login through independently verified Preview. Save and Preview is the final authorized persistence action. Separate live and inference authorization and one unused attempt UUID per accepted test draft govern execution.
- Use the regular headed browser profile. Preserve the stronger supervised Login checks and the existing independent verification capability.
- Use the exact approved payload digest, and check schedule eligibility at preparation, iteration start, campaign entry and final progression. Preserve the application TTL. If its validity cannot be established, stop before Save and Preview.
- Retain per-attempt persistence claims, evidence, and verified outcome receipts. A same-name lock prevents concurrent runs. An explicitly authorized independent RCS test draft may use a fresh UUID while a prior uncertain-write claim remains unresolved, provided the exact payload grant, linked claim and outcome, sealed evidence integrity, and confirmed prior cleanup are established. The reservation records the preserved historical claim and outcome hashes. Ordinary execution still requires reconciliation. Each independent execution starts a fresh campaign creation session.

### RCS schedule-only renewal, 30 November 2026

- The operator approved changing only the send date from 30 November to 1 December 2026, retaining 16:00 Asia/Kolkata and every other payload value. The new exact-byte grant is `d1d6290894497a74f7e370d327a5a2a9146344f056e1583c133362e7f49cc72d`. Only independent attempts may link historical grant `fa4fe9b1a96c2923d403650781298dff717570792169d06070da9083cc54d89f` to this exact replacement. Original claim/outcome digest and identity agreement, sealed-evidence integrity and identity, confirmed cleanup, fresh UUIDs and the same-name lock remain mandatory. Historical records are not rewritten. No general payload-revision exception is authorized.
- TTL discovery uses the owned Time to live section, selected mode and associated expiry control, independently of the send calendar. Preserve the original mode and actual expiry. Missing or ambiguous sections/controls, unverified mode, unreadable values, unsupported formats, invalid expiry and changed defaults block calendar dispatch. A bounded read-only recovery captures section/control diagnostics without clicking, changing TTL, inferring duration from help text or clearing pending writes.

### RCS scoped Schedule recovery, 30 November 2026

- The operator explicitly authorized scoped Schedule assistance after two distinct safe autonomous approaches fail before dispatch. It may select Send later and apply only the approved payload date/time. Capture and independently verify the actual complete default TTL before the date phase; December 30 alone is not expiry evidence. Keep the owned protected document, mutation claim, guarded input scope and independent readback. Block Save, Save and Preview, Publish, Activate, Send and unrelated changes during assistance. Any uncertain manual outcome stops. The continuous Campaign Doer resumes normal MCP progression afterward. Mark assistance and do not represent it as autonomous composed-procedure success or graduation. No budget or shared MCP timeout increase is authorized.

## P0 supervised SMS learning

- The owned attempt closes before Teacher analysis. Preserve captured evidence and apply new strategy bytes in a fresh authorized execution.
- Reserve independent Teacher capacity for structured diagnosis and bounded corrections. Return validation errors and aliases to Teacher for revision. Keep citations and proposed procedures subject to the original validation.
- Tie graduation to the exact strategy and approved payload across three distinct eligible live runs. Stable promotion requires explicit approval. Preserve prior stable and working versions in the existing private SMS namespace.
