# Implementation plan

Each prompt is a separate authorization boundary. Phase 1 authorized local engineering only. The 29 November 2026 RCS request activates RCS engineering, suspends further SMS work and requires a separate live grant.

The second 30 November assignment reauthorizes targeted SMS engineering alongside RCS TTL/Schedule and shared autonomous Login/launch authorization. It supersedes the routine confirmation requirement only in explicitly selected autonomous SMS/RCS mode. Its scope includes focused tests and local Chromium checks, but prohibits live Netcore execution and runtime paid inference through Codex. See [scoped implementation plan](superpowers/plans/2026-11-30-autonomous-rcs-sms.md). Existing phase acceptance and historical supervision criteria below remain historical baselines; no live autonomous or Preview acceptance follows from local tests.

| Work package | Scope and exit criteria |
| --- | --- |
| Prompt 1 | Checkpoint and dependency audit, private state migration, bounded output retention, current configuration audit, authoritative documents and focused offline verification. |
| Prompt 2 | Implement the supervised authentication pathway, continuous Campaign Doer, MCP transition contract, validated working-strategy updates and automatic loading, independent budgets, and fresh-session orchestration below. Preserve working Login and WhatsApp. |
| Prompt 3 | Separately authorize three genuine live SMS iterations. Record fresh sessions, Login and tenant confirmations, exact strategy hashes and transfer, actual attempts and recovery, Observer readbacks, token usage, and cleanup. Equivalent starts are required for comparison. Stop when authorization, retry safety or budget requires it. |

## Supervised SMS name policy

Validate that new supervised SMS attempts reach the payload prompt without a Campaigns search or name attestation. Keep the existing durable claim check for any prior mutation and verify that an explicit duplicate-name validation stops the current attempt. Preserve existing WhatsApp policy.

## Prompt 2 implementation and acceptance

| Existing source | Change and deterministic acceptance |
| --- | --- |
| `app/cli.py:run`, `modules/sms/preflight.py:Preflight`, `modules/whatsapp/workflow.py:run_human_assisted` and `build_human_assisted_graph` | Wire the supervised path to the existing Login Doer, protected-session checks and explicit session-bound human confirmation of Login and tenant. With `NETCORE_EVIDENCE_FILE` unset, test a valid supervised run reporting `OPERATOR_CONFIRMED` with `authentication_verified=false` when independent evidence is absent. Reject absent, stale or cross-session confirmation and negative security/authentication signals. Test that the independent capability still enforces its reviewed evidence gate. |
| `modules/sms/workflow.py:run_stage_doer`, `execute_workflow`, `finish_preview_workflow`, and `modules/whatsapp/workflow.py:run_v2` | Replace stage-level Doers with one continuous Campaign Doer per iteration. Assert that the same Doer owns MCP navigation and interactions across Setup, Audience, Content, Schedule and Preview. Keep authorization in LangGraph. Test no normal navigation or interaction from LangGraph, no mutation before applicable payload authorization, and no operator coaching or individual stage approvals once that grant applies. |
| `modules/whatsapp/workflow.py:build_human_assisted_graph,run_v2`, `browser/lifecycle.py` and `modules/sms/workflow.py:finish_preview_workflow` | Wire LangGraph lifecycle and failure routing so it automatically starts the next authorized iteration after eligible recovery and confirmed cleanup. Test a maximum of three attempts, a fresh owned headed Chromium session, Login Doer and explicit human Login/tenant confirmation on every iteration, and Teacher diagnosis before cleanup on recoverable failure. Test stopping at verified Preview, exhaustion, missing authorization or unsafe failure. |
| `app/browser_mcp.py:BrowserRouter`, `app/browser_mcp_client.py:open_step`, `modules/sms/executor.py:SMSExecutor,SMSObserver`, `modules/sms/tags.py:inspect_tag_region`, `deep_agents/permissions.py:PermissionMiddleware` | Compare registry, advertised schema, provider allowlist, dispatch, deterministic execution and readback for every affected capability. Reject invalid roles, arguments, fields, flags and stale references before browser interaction. Independently check combobox binding, popup ownership, exact existing option, selected chip, and destination identity. Test no persistence, publishing or unauthorized campaign progression. |
| `modules/sms/review.py:ordered_evidence,validate_lessons,save_candidate,review_preflight`, `learning/skill_storage/registry.py` and `modules/whatsapp/mcp_steps.py` | Automatically update the channel's working `strategy.md` with validated, versioned recovery guidance. Test a hypothesis supported by failed actions without a successful readback or additional human approval. Reject changes to payloads, permissions or security boundaries, and reject duplicate, unsafe and unsupported guidance. Route code defects separately and keep Teacher input bounded. Stable `SKILL.md` promotion retains its separate approval and evidence gates. |
| `modules/sms/skill.py:load_skill`, `learning/skill_storage/registry.py` and the supervised Doer entry point | Automatically resolve the latest validated working strategy at each subsequent startup. Record exact loaded bytes, version and SHA-256. Test that the next Doer uses the new version without a manual pin, rejects ineligible versions, preserves lineage and rollback, and reports hypothesis verification only from Observer evidence. |
| `modules/sms/workflow.py:finish_preview_workflow`, `deep_agents/permissions.py` and `app/model_settings.py:ModelSettings` | Enforce independent bounded Doer and Teacher request and token budgets. Drive Doer to each limit and assert none of Teacher's reserved diagnostic requests or input/output tokens can be consumed. Keep role usage separate and report missing usage as unavailable. |
| `modules/sms/preflight.py:preflight`, `modules/sms/workflow.py:preview_claim,preview_claim_path`, `modules/whatsapp/reconciliation.py:prior_save_source,reconcile_campaign` | Reuse current read-only reconciliation and exclusive claims. Simulate a previous uncertain result and assert no duplicate write, generated replacement name or unsafe retry. Verify cleanup after every terminal route. |

Run contract checks locally in Prompt 2, including Chromium only under that prompt's authorization. A deterministic test can establish contract behavior. Tenant compatibility requires Prompt 3.


## P0 learning architecture correction

- Use the existing supervised SMS route and private registry. Remove Campaign Doer calls to Teacher between model turns.
- Seal scoped DOM and accessibility, readbacks, action traces, provider schemas and authorized visual evidence before cleanup. Validate Teacher responses after cleanup and permit bounded correction.
- Load the latest eligible version automatically. Record procedures actually exercised with independent readback references. Retain strategy provenance.
- Count original live Preview receipts. Promote the exact strategy only after three eligible fresh runs and explicit approval.
- Use syntax, import, schema and diff checks for engineering integrity. Live acceptance requires genuine cross-iteration transfer, autonomous progress through Preview and three eligible live runs for graduation. Live Netcore and paid inference require separate authorization.
