# Netcore_service

Dockerized service that creates Netcore CEP campaigns (WhatsApp, RCS, SMS) through Preview, for the
campaign bundler. Runs on a **shared production EC2 host** (Amazon Linux 2023). The tree contains
tenant identity and approved campaign allowlist values, and the GitHub repository is **public**: never push anything
without the user's explicit approval, and never publish the image.

## Architecture

- **Primary executor:** deterministic Python + Playwright script, `engines/script` (`Scripts_automation@4ee7908`).
  `run.py --payload <json>`; exit codes `0` verified, `1` step failed, `2` invalid input, `3` uncertain, `130` interrupted.
- **Fallback executor:** Doer–Teacher agent, `engines/agent` (`Netcore_agent@afe221a` + approved RCS renewal `6f273785`).
  LangGraph lifecycle, Deep Agents Doer and Teacher, Stagehand plus MCP browser tools, Observer readback, versioned strategies.
  Fallback means a **fresh browser from Login after safe draft reconciliation**. Same-browser handoff (`hybrid-recovery`) is abandoned.
- **Both engines in one image** (root `Dockerfile`; current tags `netcore-service:agent-upgrade-engines` and, with the
  API, `netcore-service:agent-upgrade-candidate`, also tagged `fallback-candidate`; final build of 2026-12-14, identities in
  `docs/HANDOVER.md`), two venvs (`/opt/venv/script`, `/opt/venv/agent`) and two browsers
  (Playwright Chromium for the script; sandboxed Debian Chromium for the agent). Headed under a per-command Xvfb.
- **API service** (`service/`, `docs/API.md`): FastAPI, SQLite job store and a single worker that runs the script engine and
  the segment module as subprocesses. Its image (`docker/service.Dockerfile`, `netcore-service:api`) holds no agent. Agent
  fallback (`service/fallback.py`, `docs/FALLBACK.md`) is in `netcore-service:fallback-candidate`: not deployed; its
  orchestration is verified live on WhatsApp, SMS and RCS. The agent reached a verified-stage RCS Preview (one row
  unverified) but has not yet completed a live campaign; the batch's corrections are tested offline only. Rollback
  candidate: `fallback-candidate-pre-upgrade`. Default mode `validate` never reaches Netcore.
- **Agent Doer (2026-12-14):** every channel has one field procedure (`set_<channel>_field`, `modules/rcs/tools.py`
  `set_field`) that the Doer uses first; the generic browser tools are its recovery. Shared page knowledge with evidence
  labels: `engines/agent/skills/campaign/KNOWLEDGE.md`. Findings and open items: `docs/AGENT_AUDIT.md`; status and
  roadmap: `docs/HANDOVER.md`. Diagnose a test run with `tools/fallback-test/live-test CHANNEL timeline` (names only).
- **Learning:** strategies live in the agent state volume. Deployment shares one volume, so the next job loads the last
  Teacher version. Acceptance runs are isolated: chain them with `live-test CHANNEL preflight FROM`.
- **Frozen baseline (2026-12-11):** `engines/script`, `segment` and `service` passed live acceptance (`docs/API.md`). Do not
  change them during agent work without approval.

## Hard rules

- **Stop at verified Preview.** Never click or implement Save and Publish, Publish, Activate or Send. Publishing
  is a future, separately authorized operation.
- **No live Netcore runs and no paid LLM inference** unless the user explicitly authorizes that run. The user
  launches live runs. A documentation or engineering task never grants either.
- **No `sudo`, no package installs, no infrastructure changes** on this host. Docker runs only through the
  operator (`sudo`). Ask the operator to run container commands and report the output.
- **Do not modify** the browser architecture (container browsers or the host's separate Chrome for
  Testing/noVNC setup), the Dockerfile, the compose files, the seccomp profile or the Docker volumes without
  approval. The manager approved running browsers inside Docker (2026-12-09); the viewer design
  (`docs/BROWSER_VIEWER.md`) is approved. Never weaken its server-side view-only, no-clipboard or no-TCP settings.
- **Engine sources stay unchanged** unless a phase explicitly authorizes an engine change. Changes to
  `engines/agent` follow its own rules: `engines/agent/AGENTS.md` (root-cause first, one
  browser capability contract, `CODE_FIX_REQUIRED` for code defects, focused tests, report validation level).
- **Never read** `secrets/*.env`, `/srv/netcore-private`, `credentials/`, or traces and outputs in volumes,
  and never print or log credential values. Treat run traces as private: they contain campaign values.
- **Git:** no commit or push without approval. Never add a remote. Keep `core.autocrlf=false`: hash-pinned
  files break on CRLF. Export from Git with `-c core.autocrlf=false`.
- Do not weaken safety gates, delete tests or rebase integrity manifests to make checks pass. Never retry
  an uncertain write.
- Future script repair by the Teacher uses versioned candidates (`script/versions`), validation and rollback.
- No Redis, Celery or Kubernetes until the bundler's infrastructure is known.

## Development workflow

Development runs in containers only, on the `offline` service (no network), with private mounts.
The operator runs these:

```bash
cd /srv/netcore/Netcore_service && export NETCORE_PRIVATE_DIR=/srv/netcore-private
P="-f compose.yaml -f compose.private.yaml"
sudo -E docker compose $P run --rm offline netcore-smoke            # environment smoke
sudo -E docker compose $P run --rm offline netcore-verify-state     # agent state, read-only
sudo -E docker compose run --rm -w /opt/netcore/script offline /opt/venv/script/bin/python -m unittest discover -s tests
sudo -E docker compose $P run --rm -w /opt/netcore/agent offline netcore-xvfb /opt/venv/agent/bin/python -m pytest -q -p no:cacheprovider tests/<focused_test>.py
```

- API service tests, on the host: `python3.11 -m unittest discover -s service/tests -t .` (the HTTP tests are skipped
  there; the image build runs them all).
- Baselines: script 119 and segment 37 tests OK (2026-12-14); agent suite on empty volumes 170 known failures, 1,617 passed
  (2026-12-16; on the deployed volumes 163 expected, the former 172 less nine resolved, not re-measured; `docs/AGENT_AUDIT.md`; run it against the image's own skills, `docs/FALLBACK.md`). Windows run: 1,473 passed,
  160 known failures, 306 skipped.
  Report pre-existing failures separately from regressions.
- Script payload validation without a browser: `run.py --payload <file> --validate-only`.
- The source is baked into the image. Testing a source change needs an image rebuild, an
  infrastructure action that needs approval. The `agent-skills` volume shadows `skills/` in the image
  (`docs/PRIVATE_PROVISIONING.md`).
- Host Python is 3.9 (`python3`); 3.11 exists as `python3.11`. Host-side tools must use the standard library only.

## Conventions

- Smallest change that the evidence justifies. Reuse engine mechanisms; do not add parallel frameworks.
- Each engine has its own pinned venv; the controller calls engines as subprocesses and never imports them.
- Distinguish implemented, locally verified (offline container) and live-verified behaviour in every report.
- Write docs in plain English with Linux commands. LF line endings (`.gitattributes`).

## Documentation

- `README.md`: structure, Compose files, build and test; `docs/API.md`: the API, its deployment and job states
- `docs/INTEGRATION.md`: for the website developer: the four operations, calls, polling, errors, the S3 contract
- `docs/WORKFLOW.md`: combined segment + campaign request (one parent job, phases, segment reuse, failure table)
- `docs/ONBOARDING.md`: start here, for a new developer; `docs/HANDOVER.md`: status, live evidence, architecture, roadmap
- `docs/AGENT_AUDIT.md`: agent root causes, live findings and corrections (2026-12-16 regression audit first)
- `docs/FALLBACK.md`: the agent fallback: when it runs, evidence files, build, deploy and acceptance
- `docs/HEALING_AGENT.md`: the original proposal for it
- `docs/archive/`: earlier design records; `docker/history/`: older image recipes
- `docs/EXECUTION_RESULT.md`: script `--result-file` schema, failure classification, campaign identity
- `docs/BROWSER_VIEWER.md`: container browser viewer (TigerVNC + noVNC over SSH), exploratory browser and capture rules
- `docs/SEGMENT_MODULE.md`: segment (CSV upload) configuration, S3 input, test fixture
- `docs/SEGMENT_AGENT.md`: segment agent: jobs and routes, commands, test and live steps, limitations
- `docs/ENV_SETUP.md`: consolidated runtime .env (/srv/netcore-private/.env), compose.runtime.yaml
- `docs/PRIVATE_PROVISIONING.md`: fixtures, volumes, state verification
- `engines/script/README.md` and `engines/script/docs/*-baseline.md`: script engine and live baselines
- `engines/agent/AGENTS.md`, `engines/agent/docs/`: the agent's rules and design (`ARCHITECTURE.md`, `DECISIONS.md`,
  `IMPLEMENTATION_STATUS.md`, `MCP_CONTRACT.md` and others), restored from GitHub `main` (`afe221a`)
