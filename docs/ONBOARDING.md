# Start here

For a developer joining the project. Current status, live evidence and the prioritized roadmap are in
[HANDOVER.md](HANDOVER.md); read this page first.

## The project in one minute

Netcore CEP is a marketing website. This service fills in its forms in a real browser, to create contact lists and SMS,
WhatsApp and RCS campaigns. A campaign stops at **Preview**: publishing or sending is never allowed.

There are two ways to do the same work:

- **Scripts** (`engines/script`, `segment`): fixed steps, no AI. The API runs these, and they work. They are **frozen**.
- **The agent** (`engines/agent`): AI models that look at the page and decide what to do. The fallback runs it after
  a safe script failure ([FALLBACK.md](FALLBACK.md)). Its orchestration is verified live; the agent itself reached
  Preview on RCS but has not yet completed a campaign; it is not deployed.

**The work ahead:** make the agent finish each channel live, show that it learns across runs, then let it repair the
script (the *healing agent*). The order and details: [HANDOVER.md](HANDOVER.md#roadmap).

## Reading order

| | Read | To learn |
|---|---|---|
| 0 | [HANDOVER.md](HANDOVER.md) | status, live evidence, architecture diagrams, deployment, roadmap |
| 1 | [README.md](../README.md) | parts, folders, technology, build and tests |
| 2 | [CLAUDE.md](../CLAUDE.md) | the hard rules: they apply to people too |
| 3 | [API.md](API.md), [EXECUTION_RESULT.md](EXECUTION_RESULT.md) | jobs and their states; what a script reports when it fails |
| 4 | [HEALING_AGENT.md](HEALING_AGENT.md) | where the new code plugs in |
| 5 | [AGENT_AUDIT.md](AGENT_AUDIT.md) | the agent's root causes, live findings and corrections, and open items |
| 6 | [AGENTS.md](../engines/agent/AGENTS.md), then `ARCHITECTURE.md`, `MCP_CONTRACT.md` and `DECISIONS.md` in `engines/agent/docs/` | the agent's rules and design |
| 7 | [SEGMENT_AGENT.md](SEGMENT_AGENT.md) | the best example of how an agent job should work |

`engines/agent/docs/IMPLEMENTATION_STATUS.md` is a 1,500-line diary, newest first: search it, do not read it through.
`learning.md`, `known_limitations.md`, much of `operations.md` and the Windows setup in `engines/agent/README.md` describe
**older versions**. Believe the code over them.

## How an API job runs

```text
POST /make_campaign_rcs
  service/api.py       checks the API key and payload, stores a job in SQLite, answers with a job ID
  service/worker.py    takes one job at a time
  service/script_adapter.py  starts engines/script/run.py as a separate process
      run.py           sign in ─▶ Setup ─▶ Audience ─▶ Content ─▶ Schedule ─▶ Preview
                       each "Next Step" saves a draft in Netcore; each stage is read back from the page
      result.json      what happened, and whether a draft was saved
  service/results.py   turns result.json into: succeeded, failed or needs_reconciliation
GET /jobs/{id}         shows it
```

**The idea to understand first:** `failed` means it is *proved* that nothing was saved, so trying again is safe. Anything
less certain is `needs_reconciliation`, and a person must look in Netcore. Never repeat an action whose result is unknown.

## How an agent run works

| Role | What it does | Uses AI | Code |
|---|---|---|---|
| Controller | starts and ends the run, enforces limits (LangGraph) | no | `modules/rcs/workflow.py` |
| Login Doer | signs in once, in a fresh browser | yes | `modules/login/` |
| Campaign Doer | chooses the next browser action (Deep Agents) | yes | `modules/rcs/workflow.py` |
| Field procedure | `set_<channel>_field`: one field end to end, as the script does it; the Doer's first choice | no | `modules/rcs/tools.py` `set_field` |
| Browser tools | the only actions a Doer has (MCP, Stagehand); the procedure's recovery | no | `app/browser_mcp.py`, `browser/`, `modules/rcs/tools.py` |
| Observer | reads the page and decides whether a field really holds the approved value | no | `modules/rcs/observer.py`, `modules/rcs/surface.py` |
| Teacher | after the browser closes, studies the run and improves the instructions | yes | `modules/rcs/workflow.py`, `learning/` |

All three campaign channels run on `modules/rcs/` (entry: `modules/campaign_job.py`); WhatsApp's and SMS's own parts
are the `campaign_*.py` files in `modules/whatsapp/` and `modules/sms/`. Segments: `modules/segment/`. Shared page
knowledge for every Doer: `skills/campaign/KNOWLEDGE.md`. The command line is `app/cli.py` (`netcore-segment-agent` for segments).

The Doer saying "done" counts for nothing: only the Observer's reading does.

## How it learns

1. The Doer reads a channel's **skill** (stable rules) and **strategy** (current best instructions).
2. During the run the Observer records what worked. An **evidence ledger**, made without AI, sums it up afterwards.
3. The Teacher proposes a new strategy. Python checks it: it cannot change the payload, permissions or safety rules.
4. A valid strategy is used in the next run. Every version is kept, and loading falls back to an older one.

Starting versions are in `skills/` and `knowledge/`. Learned ones are in **Docker volumes**, not Git: a clone does not have
them, and they must never be deleted. The shared code is `learning/procedural.py`.

## What you can run, and where

| | Your computer | The EC2 host |
|---|---|---|
| Read and edit code; API tests (Python 3.11) | yes; tests on Linux, macOS or WSL | yes |
| Agent, script and segment tests | no | yes, in Docker |
| Anything that reaches Netcore or a paid model | **never** | only with permission, each time |

Importing much of the agent needs private files that exist only on the host. Docker there needs `sudo`, so agree with the
project owner how your tests get run. Commands: [README.md](../README.md#tests).

Ask the owner for write access to the GitHub repository and, if needed, an account on the host. Do not ask for, or paste
into a chat or an AI tool, any password, key or private payload.

## Your branch

```bash
git clone -c core.autocrlf=false <repository address> netcore
cd netcore
git switch -c feature/<topic> origin/main
git push -u origin feature/<topic>
```

Keep `core.autocrlf=false`: some files are checked by hash and break with Windows line endings. To pick up later changes to
main: `git fetch origin`, then `git merge origin/main`. Finish through a pull request. Never merge `hard-coded-script`.
**The repository is public:** look at `git diff --staged` before every commit.

## First week

1. Read 1 to 5 above.
2. Run the API tests: `python3.11 -m unittest discover -s service/tests -t .` Then read `service/adapters.py` and
   `service/tests/`.
3. Run the agent suite in Docker ([FALLBACK.md](FALLBACK.md#build-and-test-offline)) and check that its failures
   are the known ones: 170 on empty volumes, 163 expected on the deployed volumes ([AGENT_AUDIT.md](AGENT_AUDIT.md#agent-regression-audit-2026-12-16)).
4. Read the live findings in [AGENT_AUDIT.md](AGENT_AUDIT.md), then start with roadmap item 1 in
   [HANDOVER.md](HANDOVER.md#roadmap), after the owner authorizes the live runs.
