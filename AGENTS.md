# Instructions for coding agents

Read `CLAUDE.md` first: its hard rules apply to every agent and developer. Then `README.md` for the structure, and the
document for the part you are changing: `docs/API.md` (`service/`), `docs/SEGMENT_MODULE.md` (`segment/`),
`docs/SEGMENT_AGENT.md` and `docs/PRIVATE_PROVISIONING.md` (`engines/agent/`), `docs/BROWSER_VIEWER.md` (`viewer/`).

Rules that are easy to break:

- `service/` runs the engines as subprocesses. It never imports them, and everything but `api.py` is standard library only.
- A job is `failed` only when the engine proves that it saved nothing (`service/results.py`). In doubt it is
  `needs_reconciliation`. Never add an automatic retry of either.
- Payload rules live in the engines. `service/contracts.py` only documents them; `service/tests/test_contracts.py` fails when
  the two differ.
- The worker container must have no open TCP port: the viewer refuses to start otherwise.
- The agent fallback belongs behind `ExecutionAdapter` (`service/adapters.py`), without changes to the public API.

The agent engine has its own, longer rules: `engines/agent/AGENTS.md`. Healing agent work: `docs/HEALING_AGENT.md`.
