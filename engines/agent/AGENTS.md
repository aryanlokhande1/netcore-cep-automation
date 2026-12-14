# Netcore Agent repository engineering rules

These instructions apply to all work under this project root. Preserve compatible
repository policies and more specific instructions. Follow the user's authorized
scope and higher-priority instructions. Do not replace established policies when
adding guidance for later sessions.

## Architecture review workflow

- Before editing, read `docs/ARCHITECTURE.md`, `docs/IMPLEMENTATION_PLAN.md`,
  `docs/IMPLEMENTATION_STATUS.md`, `docs/MCP_CONTRACT.md` and `docs/DECISIONS.md`.
- Identify and stay inside the currently authorized phase. Re-read architecture
  and implementation status after context compaction or interrupted work.
- Trace existing execution paths, reuse working components, cite source
  evidence, and record implementation changes and unresolved blockers.
- Distinguish proposed, implemented, locally checked and live-verified
  behavior. Preserve acceptance criteria and review architecture compliance
  before declaring a phase complete.

## Root-cause debugging

- Diagnose before editing. Trace the failure through the real call path or
  reproduce it with the smallest relevant local test. Separate confirmed causes
  from hypotheses; historical run IDs are regression evidence, not assumptions
  about future failures.
- Examine affected callers, declared tool schemas, dispatchers, deterministic
  executors and verification paths together. Do not make an isolated tool fix.
- For tool-contract defects, first report the existing inconsistencies and the
  minimal correction plan. Make the smallest architectural correction justified
  by the evidence. Freeze unrelated application behavior.
- Do not add duplicate browser adapters, classifiers, fallback frameworks,
  orchestration frameworks or global scanners. Reuse existing components.
- If Superpowers or Context7 is available and relevant, follow its applicable
  instructions. Otherwise apply systematic root-cause debugging and verification
  before completion without adding dependencies merely to obtain those tools.

## One consistent browser capability contract

- Maintain one authoritative field-to-capability registry. Derive exposed tool
  schemas and dispatcher validation from that contract; the executor and verifier
  must support exactly the same advertised field/action combinations.
- For each action, specify supported fields, allowed arguments, authorization,
  prerequisites, deterministic execution and independent verification. Scope
  special flags, including dependency initialization, to their supported actions
  and fields.
- Reject unsupported combinations explicitly at the action boundary, before
  invoking an unrelated executor or performing a browser interaction. Never
  advertise a combination that only fails later in another widget's implementation.
- Tool descriptions and observations must accurately describe capabilities,
  current evidence, unresolved predicates and permitted next operations.
- Keep read-only Doer observation independent of complete form recognition,
  legacy heading matches and global DOM/shadow inventory certification. An empty
  initial observation must remain observable and diagnosable; it must not silently
  prevent genuine Doer invocation.
- Read-only observation still requires authorized origin, correct protected
  session/tab and healthy browser transport. Apply field-specific restrictions at
  the action boundary rather than using them as global observation blockers.
- Before writes, retain required current-target identity, ownership, visibility,
  enabled-state, authorization and authentication/security checks. Verify actual
  entered/selected state independently; a click, typed search string or model
  success report is not sufficient.

## Ownership, authentication and authorized scope

- For the Phase 2 target, LangGraph automatically orchestrates up to three
  authorized learning iterations and owns authorization, lifecycle, and failure
  routing. Each iteration starts with fresh owned headed Chromium, the Login
  Doer, and independent verification of authenticated access to the correct
  tenant. Preserve protected tabs, session continuity within each iteration,
  the navigation guard, credential broker, one-credential-submission limit,
  and established working Login/Campaign behavior.
- Autonomous execution is the normal path. The operator's explicit launch
  authorization (live and inference authorization, the exact approved payload
  digest, channel, tenant, single-use attempt identity, acceptance of possible
  test drafts and an expiry) replaces routine terminal confirmations. The
  normal path requires zero routine terminal prompts: no Login "y"
  confirmation, no separate payload confirmation and no per-stage approvals.
  Each iteration validates its own grant and binds it to that iteration's
  owned browser and protected tab. Expiry must be enforced without turning an
  ordinary pre-dispatch stop into an uncertain write.
- Autonomous Login success requires independent evidence: the protected
  origin and tenant route, the current owned document, actual DOM and/or
  accessibility application state, and the absence of authentication
  rejection, restriction or security challenges. Screenshots may corroborate.
  A URL transition, elapsed settling time or new screen alone is not proof.
  Do not invent account indicators, selectors or authenticated endpoints;
  derive landmarks from captured live evidence. Record `authentication_verified`
  only when these gates pass. A wrong tenant, rejected or unverifiable
  authentication, lost authorization or an expired grant stops precisely with
  its failed predicates recorded. MFA, CAPTCHA and other challenges are never
  bypassed; they stop autonomous execution and may route to a separately
  selected human workflow.
- Never retry rejected credentials or uncertain writes. Security failures, lost
  authorization, uncertain target identity and irrecoverable transport failures
  remain fail-closed.
- Supervised, diagnostic and Login-only modes remain selectable capabilities.
  They must work without `NETCORE_EVIDENCE_FILE`, require the owned-session and
  security checks, and report their session-bound human checkpoint as
  `OPERATOR_CONFIRMED`, which is distinct from `authentication_verified`.
  Eligibility, retry and reconciliation gates must accept both autonomous
  verified and operator-confirmed Login receipts where each is applicable;
  they must not require an operator receipt from an autonomous run.
- One continuous Campaign Doer per iteration owns all normal campaign navigation
  and interactions through MCP across Setup, Audience, Content, Schedule and
  Preview. LangGraph handles orchestration and does not perform normal campaign
  navigation or interactions. Require a reviewed implementation and applicable
  payload authorization. After that authorization, require no operator coaching
  or individual stage approvals for operations within scope.
  Preserve all authentication, authorization, uncertain-write and privacy gates.
  Stop at independently verified Preview. Save and Finish Later remain outside
  this scope. Never click Save & Publish, Publish, Activate or Send.
  Existing separately authorized draft routes retain their safeguards.
  A Teacher recommendation or nominal audience never grants authorization.
- For new SMS creation, proceed from verified (autonomous) or confirmed
  (supervised) Login to the authorized payload and the continuous Campaign Doer without a Campaigns search or
  operator name-availability attestation. Possible name reuse alone does not
  block creation. Stop on an explicit Netcore duplicate-name rejection.
  Proven non-persisting picker preparation does not require a claim. Claim
  before any persistence-capable dispatch or field event whose server effects
  are unverified. Field readback and browser cleanup do not prove absence of
  persistence. Preserve independent reconciliation and cleanup requirements
  for any prior claim. Unsettled claims stop before automated Campaigns search. WhatsApp and separately
  authorized draft routes retain their established rules.
- An explicitly authorized independent supervised SMS test may use one durable,
  single-use execution UUID even when the display name matches a historical
  claim. Keep the same-name concurrency lock and the exact payload grant,
  including acceptance of possible additional drafts. Use the fresh creation
  route without Campaigns lookup. Preserve historical claims and evidence, and
  stop on explicit duplicate rejection or an uncertain write.
- Keep approved fixed field values and existing-tag-only restrictions within the
  authorized task. Do not create tags or change unrelated account settings.
- Do not access or export cookies, JWTs, session storage or authentication artifacts.
  Credential values remain within the existing trusted credential handler; never
  expose them in prompts, tool arguments/results, logs, screenshots or skills.

## Doer–Teacher learning and evidence

- A deterministic Python, schema, dispatch or executor defect is
  `CODE_FIX_REQUIRED`, not a model reasoning failure. Teacher may analyze it, but
  must not issue executable skill corrections as a substitute for code repair.
- Classify the responsible component from evidence. A controller blocking Doer
  startup is not a model reasoning failure. Record unknown ownership honestly.
- Capture meaningful sanitized failure evidence whenever technically possible:
  actual attempted/successful actions, tool results, failed verification predicates,
  browser/session health, iteration, strategy version and retry safety. Record
  capture/transport gaps explicitly rather than fabricating observations.
- Teacher automatically updates the channel's versioned working `strategy.md`
  with evidence-backed recovery instructions after validation. Guidance-only
  updates require no additional human approval and cannot alter payloads,
  permissions or security boundaries. A hypothesis can cite failed actions and
  be tested without prior successful execution. Validate citations, supported
  tools, scope and retry safety before use. Reject unsupported, contradictory,
  duplicate or unsafe guidance.
- Each subsequent Campaign Doer automatically loads the latest validated
  working strategy and records its exact bytes and hash. Retain prior versions,
  provenance, journals and rollback paths. Stable `SKILL.md` promotion is a
  separate explicit approval path. Preserve original traces and failure records
  and archive important evidence before deletion.
- Keep Doer and Teacher request and token budgets independent and bounded.
  Doer must never consume Teacher's reserved diagnostic capacity. Exhausted
  attempts do not authorize another Doer attempt. Stop unsafe retries even
  when a Teacher proposes continuing.
- After success, preserve evidence-backed optimization candidates for review.
  Compare only equivalent starting states; an already-filled live form is not a
  fresh optimization trial or proof of improvement.

## Focused verification before completion or further live execution

- When a tool changes, test every affected supported field/action combination
  and explicit rejection of unsupported combinations, including argument flags,
  prerequisites, readback, authorization and uncertain-write handling.
- Run focused local tests before further live execution. Use actual local Chromium
  when the change concerns browser interaction or lifecycle; model doubles do not
  establish actual provider or tenant compatibility. Avoid unrelated broad suites.
- Do not delete tests, rebase historical integrity manifests, weaken security or
  modify unrelated code merely to make checks pass. Report pre-existing failures
  separately from regressions introduced by the change.
- Before declaring completion, verify the actual diff, affected contracts and
  appropriate test results. Report the confirmed root cause, files changed,
  tool-contract impact, tests executed and remaining uncertainty.
- Distinguish implemented, locally verified, live Netcore-verified and unverified
  capabilities. A fixture pass alone does not establish that a live defect is
  repaired. State the exact validation level and whether a live retest occurred.
- Report actual provider requests and input/output/total tokens across the whole
  session, separated by Login Doer, task Doer, Teacher and iteration where available.
  Include cached/reasoning tokens as subsets, without double counting. Missing
  usage is unavailable/null, not zero; configured limits are not actual usage.
- Report verified fields, outcome, elapsed time, failure owner and cleanup status.
  Do not claim cleanup without confirmation or kill/adopt unrelated browsers.
- Live execution and paid inference require applicable explicit authorization;
  permission for an engineering-rules or documentation task does not grant either.

## Repository guidance

### Campaign runtime as of 2026-12-14 (start here)

- One campaign runtime serves WhatsApp, SMS and RCS: `modules/campaign_job.py` (fallback entry) →
  `modules/rcs/job.py` (`job_channel`: the payload-narrowed channel) → `modules/rcs/workflow.py` (LangGraph
  lifecycle, Doer, Teacher) with `modules/rcs/tools.py` (tools), `modules/rcs/observer.py` and
  `modules/rcs/surface.py` (the Observer's page facts). WhatsApp and SMS supply only their channel tables
  (`modules/whatsapp/campaign_channel.py`, `modules/sms/campaign_channel.py`).
- Every channel has one field procedure (`set_whatsapp_field`, `set_sms_field`, `set_rcs_field`, implemented once as
  `set_field`). The Doer calls it first per field; the generic browser tools are its recovery. A safe recognition
  miss before any dispatch is returned to the Doer from both; unsafe and uncertain stops end it.
- Shared page knowledge with evidence labels: `skills/campaign/KNOWLEDGE.md`, loaded into every Doer prompt and
  recorded by hash. Channel rules: `skills/whatsapp/campaign/SKILL.md`, `modules/sms/campaign_skill/SKILL.md`,
  `skills/rcs/SKILL.md` (hash-pinned operator baseline; the payload governs where it differs).
- A seed `strategy.generic.md` is a render of its pinned `strategy.generic.json`: after a change to a channel's tool
  summary, re-render it with `learning.procedural.render` and keep the JSON (and its SHA-256) unchanged.
- Live findings, corrections and open items: `../../docs/AGENT_AUDIT.md`; status and roadmap:
  `../../docs/HANDOVER.md`.

### Development tooling ownership

- `.agents/skills/` contains project-specific Codex development references.
  For a browser schema/dispatch/target/readback audit, read
  `.agents/skills/browser-tool-contract-audit/SKILL.md`. For execution evidence,
  Teacher/candidate evaluation or token accounting, read
  `.agents/skills/doer-teacher-evaluation/SKILL.md`.
- `skills/` remains the existing Python/runtime task-skill package and versioned
  store used by the Doer–Teacher. Do not move it into `.agents/skills/`, load Codex
  development references as runtime guidance, or promote runtime candidates while
  installing development tooling.
- Superpowers is globally installed. Use the available global skills; do not copy
  them into the project. Project references supply source maps, not replacement
  methodology or duplicate engineering policies.
- Context7 documentation access and optional GitHub access are supplied by global
  MCP configuration or connected apps. Do not duplicate their configuration or
  credentials in this repository. Use GitHub repository tools only when remote
  access is needed; it is not a prerequisite for local work.

Use the existing package boundaries and operational guidance in `README.md`,
`docs/ARCHITECTURE.md`, `docs/operations.md` and `docs/known_limitations.md`.
Consult `learning/DOER_FAILURES.md` and saved sanitized traces for historical
evidence. Treat historical repair reports and Teacher proposals as evidence with
their original validation limits, not as automatically approved runtime policy.

Prefer correct, observable, bounded execution over speculative fixes or extra
guardrails. Do not weaken established protections merely to improve success rates.
