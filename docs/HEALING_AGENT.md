# Healing agent: integration proposal

**Superseded in part (2026-12-11; status 2026-12-14 in [HANDOVER.md](HANDOVER.md)):** the fallback is now implemented and
its orchestration verified live; script repair is roadmap item 6 there. [FALLBACK.md](FALLBACK.md) is the reference for when
it runs and for the evidence files a healing agent can read. Repairing the script is still not implemented. The rest of
this page is the original proposal.

For the developer who takes over the agent; new here? Start with
[ONBOARDING.md](ONBOARDING.md). The deterministic script, the segment module and
the API are a frozen, working baseline; agent work must not change them without approval.

## Goal

When the deterministic script fails, let the Doer, Observer and Teacher agent (`engines/agent`) finish the same job. It
starts in a fresh browser, from Login, and only after it is known that no draft is at risk. Handing over the script's own
open browser was tried and abandoned.

## Where it plugs in

```text
POST ─▶ job (SQLite) ─▶ Worker.run_one ─▶ ExecutionAdapter.execute(job, directory, stopping) ─▶ Outcome
                                              │
                       today: ScriptAdapter ──┘
                       proposed: FallbackAdapter = ScriptAdapter, then AgentAdapter when the rules below allow it
```

- The interface is `ExecutionAdapter` in `service/adapters.py`; `service/__main__.py` chooses the adapter. One new adapter
  that wraps `ScriptAdapter` needs no change to the worker, the job store or the public endpoints.
- Run the agent as a subprocess in its own Python environment, as `ScriptAdapter` runs the script. `service/` never
  imports an engine.
- It stays **one job**: same job ID, idempotency key and payload.
- Poll `stopping()` at least once a second, and on interruption report what is known.

## When it may run

`Outcome.status` from the script decides. The rule is in `service/results.py`.

| Script outcome | Meaning | Agent |
|---|---|---|
| `succeeded` | done | never |
| `failed` | the engine proved that nothing was saved | may run, except as below |
| `needs_reconciliation` | something was, or may have been, saved | **never**, until a person has checked Netcore |

Even after `failed`, do not run it when the payload was invalid, the list name is taken, the sign-in was rejected or not
verified, a CAPTCHA or MFA appeared, or the job was interrupted. Another browser cannot fix those.

The agent's result must follow the same rule: anything it cannot prove unsaved is `needs_reconciliation`.

## What it can learn from a failed run

In the job's folder: `payload.json` (the exact request) and `result.json` ([EXECUTION_RESULT.md](EXECUTION_RESULT.md)):
`failure` (classification, stage, operation), `draft.state`, `browser_attempts` and the run's folder, which holds
`events.jsonl` and `trace.zip`. These contain campaign values: keep them out of Git, logs and model prompts.

**How little this allows today:** the script saves a campaign draft when it leaves Setup. Under this rule a campaign
fallback can only help with failures in Setup; after that, drafts must be settled first. For lists, the agent can already
continue one that the script created but did not fill (`import-result`, [SEGMENT_AGENT.md](SEGMENT_AGENT.md)); using that
needs a decision to relax the rule.

## What is missing

Details, causes and the order of work: [AGENT_AUDIT.md](AGENT_AUDIT.md).

| | SMS, RCS, WhatsApp agent | Segment agent |
|---|---|---|
| Accepts a new payload for each job | **no**, fixed in code | yes |
| Machine-readable result and exit codes | **no** | yes (`netcore.segment.result`) |
| Can settle or continue something half done | **no** | yes |
| Has run live | yes, until 4 December 2026 | **no** |

Missing for both: the adapter, an image with the agent and its state volumes, and the owner's decisions on a second
sign-in and on drafts.

Repairing the *script* with the Teacher is a later step: versioned candidates, validation and rollback, never an edit of
the live source.
