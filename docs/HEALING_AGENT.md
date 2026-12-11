# Healing agent: integration proposal

**Status: not implemented.** For the developer who takes over the agent. The deterministic script, the segment module and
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

## What is missing

1. **Payloads.** The agent accepts only fixed, pre-approved payloads: approval digests and literal values in
   `engines/agent/modules/*/contract.py`. A live job's payload will be refused. This is the first thing to solve, by a
   per-job approval and not by loosening the check.
2. **Result.** The agent has no machine-readable result like the script's. The adapter needs one to apply the rule above.
3. **Sign-ins.** The fallback is a second sign-in for the job. The approved limit is one per run. Needs a decision.
4. **Drafts.** What to do with a draft that the script left behind (complete, delete or rename) is undecided.
5. **Image.** The API image holds no agent, and the API worker does not mount the agent's state volumes.
6. **Evidence.** The agent's old run outputs were not brought to this host. Its SMS and RCS checks read them and will
   refuse live runs ([PRIVATE_PROVISIONING.md](PRIVATE_PROVISIONING.md)).
7. **Tests.** 172 agent tests fail in the container, all known. Compare failures by name before and after a change.

## Suggested order

1. Read `engines/agent/AGENTS.md` (its rules), then `docs/ARCHITECTURE.md` and `docs/MCP_CONTRACT.md` beside it.
2. Reproduce the test baseline, offline (commands in the root README).
3. Solve items 1 and 2 offline, one channel first.
4. Build `AgentAdapter` and `FallbackAdapter` against fake engines, as `service/tests` does.
5. Get decisions on items 3 and 4, then a first authorized live run.

Repairing the *script* with the Teacher is a later step: versioned candidates, validation and rollback, never an edit of
the live source.
