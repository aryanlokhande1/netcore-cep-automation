# Netcore Agent architecture

## Core intelligence architecture, 3 December 2026 (locally verified; no live retest)

The lifecycle and every safety boundary are unchanged. The order is: Controller → fresh Login → Doer → MCP → Observer → sealed evidence → cleanup → Teacher → validated updates → next Doer. Three layers were added around it, shared by SMS, RCS and WhatsApp:
- **Evidence ledger** (`learning/evidence_ledger.py`). It is computed from the sealed trace without a model. It gives every field's Observer status, approaches, refusals, uncertain dispatches and findings with proven, suspected or informational confidence. It is authoritative for the Teacher, and only proven findings force `CODE_FIX_REQUIRED`.
- **Layered knowledge** (`knowledge/*.json`, `learning/knowledge.py`):
  - four layers: browser, Netcore, campaign workflow and channel;
  - per-channel status and evidence;
  - deterministic scope retrieval;
  - a Git-tracked base, with Teacher and Observer updates in a private, versioned, rollback-capable overlay (`.runtime-state/knowledge`).
- **Doer context** (`learning/doer_context.py`):
  - a stage view of the validated strategy plus stage knowledge replaces the full strategy text in the system message, with its exact bytes and digest recorded per stage;
  - a block-stable history window with the state message last;
  - run metrics in every attempt's evidence (`learning/run_metrics.py`).

Teacher reviews are checked deterministically against the ledger (`learning/teacher_checks.py`) and corrected through the existing bounded loop. Details, measurements and alternatives are in [the plan](AGENT_INTELLIGENCE_PLAN.md#9-core-intelligence-architecture-3-december-2026-implemented-and-locally-verified-no-live-retest).

## WhatsApp on the shared runtime, 2 December 2026

WhatsApp campaign creation uses the same continuous Campaign Doer, Observer, transition and claim guards, LangGraph iteration lifecycle and shared Teacher as RCS. These are bound through a channel profile (`modules/rcs/channel_profile.py`). WhatsApp has its own payload grant, private state and learning lineage. The legacy WhatsApp graphs remain for their separately authorized routes. On this runtime, reaching Preview and verifying Preview values are separate recorded outcomes.

This is the approved target for Phase 2. See [implementation status](IMPLEMENTATION_STATUS.md) for the current behavior and saved evidence, and [MCP contract](MCP_CONTRACT.md) for capability boundaries. Phase 1 changes storage and documentation only.

## Autonomous SMS and RCS amendment, 30 November 2026

The second engineering assignment authorizes a separately selected autonomous normal path. An explicit exact-byte payload grant, live/inference authorization, test-draft acceptance and fresh independent attempt identity replace routine terminal Login/payload confirmations. The owned Login Doer submits credentials once. A separate independent capability checks the protected origin, exact tenant dashboard route, complete current owned document, stable rendered application navigation, and absence of security/authentication negatives. Campaign interface readiness is checked separately during campaign execution. Missing Login evidence within the readiness window produces a named authentication verification stop. The existing reviewed-resource authentication capability remains separate.

The grant is expiring, binds the protected browser and tenant/attempt/channel, and permits only the exact approved campaign through independently verified Preview. Channel dispatch retains current target ownership, fixed payload/readback, claims and uncertain-write gates. Autonomous recovery cannot open an operator assistance console; exhaustion stops with captured predicates for post-cleanup Teacher. Supervised/diagnostic mode retains its explicit operator checkpoints below. WhatsApp retains its existing independently selected pathways.

## Supervised campaign execution

1. LangGraph owns the authorized iteration loop, lifecycle, approval, failure routing and cleanup. Each iteration opens fresh owned headed Chromium, invokes the existing Login Doer and checks the protected origin, session, tenant and security signals. The operator confirms Login and tenant in that session. Report `OPERATOR_CONFIRMED` and retain the independent `authentication_verified` gate. The supervised route works with `NETCORE_EVIDENCE_FILE` unset.
2. After exact payload approval, one continuous Deep Agents Campaign Doer loads the active stable channel `SKILL.md` and latest eligible `strategy.md`. Record the exact bytes, versions and hashes. The Doer composes current-reference MCP tools across Setup, Audience, Content, Schedule and Preview. Observer independently checks actual selected and entered state and transitions. Stop at verified Preview.
3. Permit bounded Doer recovery using distinct supported approaches. A safe incomplete Doer return can continue once in its own graph thread with current readback and failed predicates. Repeated unchanged observations are bounded. Confirmed implementation defects, security, authorization and uncertain writes have separate terminal routes.
4. Terminate the Doer, revoke its MCP scope and seal the sanitized trace, independent readbacks, stage catalog, protected DOM and accessibility evidence and any authorized redacted crop. Verify owned browser cleanup before Teacher analysis. Teacher receives the captured evidence, actual skill and strategy, lineage and stage provider schemas. It can correct a rejected response within its independent budget. The next fresh authorized iteration loads a validated update. Independent repeatability runs may continue after verified Preview while authorized slots remain.
5. For a new supervised SMS attempt with no prior mutation claim, human Login confirmation leads directly to payload approval and the continuous Campaign Doer. There is no Campaigns name search or operator name-availability attestation. A confirmed duplicate-name validation from Netcore stops the attempt. Separate proven picker preparation from selected-value changes and transition dispatches. Keep a claim before any persistence-capable dispatch or unverified field event. A browser readback proves the field value only. A prior unsettled claim stops before Login and automated Campaigns search. Eligible settled claims require independent reconciliation before another write. Never retry uncertain writes, invent replacement names, create tags, or click Save & Publish, Activate or Send.

## Responsibilities

| Component | Ownership |
| --- | --- |
| LangGraph | Lifecycle, finite attempts, authorization, failure routing, reconciliation policy, cleanup and reporting. Enforce independent bounded Doer and Teacher request/token budgets. Doer must never consume Teacher's reserved diagnostic capacity. Normal campaign navigation and interactions belong to the Campaign Doer. |
| Login Doer | Existing protected Login capabilities and one credential submission per fresh session. The trusted credential broker retains credentials. Independent verification routes may continue to enforce their stronger evidence gate. |
| Campaign Doer | One Deep Agents context, MCP tool selection, navigation and approved campaign interactions. Uses current target evidence and reports unresolved predicates. |
| Observer | Deterministic field and destination readback over the protected session. Uses actual entered/selected values. No campaign writes or reliance on Doer completion claims. |
| Teacher | Analysis of captured browser evidence after cleanup and validated updates to working strategy guidance. Separate strategy, deterministic executor, orchestration, evidence and authorization failures. Report `CODE_FIX_REQUIRED` for implementation defects. On every channel, the model-free evidence ledger (`learning/evidence_ledger.py`) supplies authoritative Observer field outcomes and deterministic findings. A proven finding classifies the review `CODE_FIX_REQUIRED` regardless of the model's answer; suspected findings stay evidence. Reviews are checked against the ledger, name a root cause and may propose layered knowledge entries, which are validated, versioned and channel-scoped ([plan](AGENT_INTELLIGENCE_PLAN.md)). Guidance may cite failed actions. No campaign actions, payload changes, permission expansion, security-boundary changes or source edits. |
| MCP | One browser capability layer shared by Login, WhatsApp, SMS and RCS. Registration, provider visibility, dispatcher, executor and independent verification agree on each role, field, action and allowed argument. |

## Skills and strategy

Stable skills live at `skills/login/SKILL.md`, `skills/whatsapp/SKILL.md` and `skills/sms/SKILL.md`. The intended working paths are `skills/whatsapp/strategy.md` and `skills/sms/strategy.md`, backed by the existing private version store. Keep runtime working bytes out of Git. RCS uses `skills/rcs/SKILL.md` and the approved seed at `skills/rcs/strategy.seed.md`. The readable `skills/rcs/strategy.md` is an atomic projection of the validated active strategy under `.runtime-state/rcs/strategies`. The runtime verifies the projection against the active version before loading it.

Lifecycle is **PROPOSED → validated for use → LOADED → TESTED → VERIFIED or REJECTED**. Validate evidence, payload scope, supported capabilities and retry safety before advancing the working version. Guidance-only updates require no additional human approval and cannot change the payload, permissions or security boundaries. Teacher may propose a recovery hypothesis based on failed actions. Prior successful execution is not a prerequisite to test it. Verification of the hypothesis requires subsequent Observer evidence. Stable skill promotion requires separately reviewed approval of the exact strategy digest. Count three distinct live Preview runs with fresh owned Login, identical authorized payload and strategy bytes, observed procedure exercise, independent field and transition evidence, and confirmed cleanup. Keep byte-level provenance and rollback for every working version. Reuse the existing skill registry and preserve current approved bundles.

## Isolation

Preserve the Stagehand, Chromium, MCP, LangGraph and Deep Agents stack. Keep the existing Login and WhatsApp behavior, navigation guard, endpoint checks and protected browser ownership. Independent authentication routes retain their reviewed evidence requirements. Keep private state out of Git and image build contexts. Follow [retention and migration](IMPLEMENTATION_STATUS.md#storage-and-retention).
