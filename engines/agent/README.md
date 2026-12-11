> **In this repository** the agent lives in `engines/agent` and runs in Docker: start with the [project README](../../README.md)
> and [the healing agent notes](../../docs/HEALING_AGENT.md). This file is the agent's own README, kept from the former
> `main` branch (`afe221a`). Its Windows setup, its `scripts/` launchers and the documents not in `docs/` beside it exist
> only in that commit, and some statements predate later work (the segment agent now exists).

# Netcore AI Agent

A browser-based AI agent for preparing **SMS, RCS and WhatsApp campaigns in Netcore CEP**. The agent signs in through a trusted credential handler, works through the campaign form, independently verifies the application state and stops at Preview.

The project combines **LangGraph orchestration**, **Deep Agents for the Doer and Teacher**, **Stagehand with owned Chromium**, and a protected **Model Context Protocol (MCP)** tool layer. It preserves execution evidence and validated learning between attempts.

> **Execution boundary:** the regular campaign pathways may reach **Save and Preview**, which can create a persistent draft. They do not publish, activate, send or test-send campaigns. Live browser interaction and paid inference require explicit authorization. A successful check-only command is not a successful campaign run.

## Contents

- [Capabilities and current status](#capabilities-and-current-status)
- [Architecture](#architecture)
- [How a run works](#how-a-run-works)
- [Learning and knowledge](#learning-and-knowledge)
- [Code map](#code-map)
- [Windows setup](#windows-setup)
- [Running the agent](#running-the-agent)
- [Execution traces and usage](#execution-traces-and-usage)
- [Development and verification](#development-and-verification)
- [Troubleshooting](#troubleshooting)
- [Documentation](#documentation)

## Capabilities and current status

| Area | Current implementation |
| --- | --- |
| Login | Owned headed Chromium, trusted credential submission, independent tenant/authentication verification, and separately selected supervised/diagnostic modes. |
| SMS | A continuous Campaign Doer with shared browser capabilities, SMS-specific field bindings, Observer readbacks and versioned procedural learning. |
| RCS | The shared regular-campaign runtime, including Bot selection, audience, template, scheduling, default TTL preservation and Preview verification. |
| WhatsApp | The shared regular-campaign runtime with WhatsApp-specific fields, payload and strategy history. Earlier V2/draft routes remain separately selected capabilities. |
| Learning | Deterministic evidence ledger, validated Teacher revisions, stage-scoped strategy guidance and a versioned private knowledge overlay. |
| CSV-to-Segment | Future work. This repository does not yet provide the planned CSV ingestion and segment-creation module. |

**Implemented, locally verified and live verified are different states.** Retained live evidence demonstrates particular fields, stages and failures; it does not establish that every current channel and code revision completes autonomously. Recent strategy-loading, document-change recovery and shared Preview corrections require their own live validation. Use the newest entries in [implementation status](docs/IMPLEMENTATION_STATUS.md) for the actual evidence and unresolved work. Older reports describe their original checkpoints.

Payloads are exact-byte approvals with time-bound schedules. A repository clone does not automatically contain a future schedule, private payloads, approved Login history or the accumulated learned state from another workstation.

## Architecture

```mermaid
flowchart TD
    CLI[CLI and channel launcher] --> Controller[LangGraph controller]
    Controller --> Login[Login Doer and trusted credential broker]
    Login --> Auth[Independent authentication verification]
    Auth --> Doer[Continuous Campaign Doer]
    Guidance[Stable skill, active strategy and stage knowledge] --> Doer
    Doer --> MCP[Protected MCP capabilities]
    MCP --> Browser[Deterministic executor and owned Chromium]
    Browser --> Observer[Independent Observer readback]
    Observer --> Doer
    Doer --> Seal[Seal execution evidence]
    Seal --> Cleanup[Confirm owned browser cleanup]
    Cleanup --> Teacher[Teacher and deterministic review checks]
    Teacher --> Versions[Validated strategy and knowledge versions]
    Versions --> Guidance
    Versions --> Next{Another authorized and retry-safe attempt?}
    Next -->|Yes: fresh owned Login| Controller
    Next -->|No| Report[Result, usage, evidence and stop]
```

| Component | Responsibility |
| --- | --- |
| **Controller / LangGraph** | Authorization, bounded iterations, lifecycle, failure routing, claims, cleanup and reporting. It does not replace the Campaign Doer's normal navigation. |
| **Login Doer** | Signs in once through the existing trusted broker. Credential values stay outside model prompts and tool arguments. |
| **Campaign Doer** | Chooses and composes permitted MCP operations across the campaign stages in one continuous agent context. |
| **MCP layer** | Exposes scoped tools and validates roles, fields, arguments, current references and action prerequisites before dispatch. |
| **Browser executor** | Performs deterministic operations against the owned browser, protected tab and current document, with payload and security checks. |
| **Observer** | Independently reads actual selected/entered values and destination stages. A click or a Doer success claim is not verification. |
| **Teacher** | Analyzes sealed evidence after confirmed cleanup and proposes validated guidance. It cannot change payloads, permissions, code or security boundaries. |

### Browser and authorization boundaries

The current document, tenant, origin, tab ownership and transport health are checked throughout execution. Writes additionally require an actionable current target, field prerequisites and the applicable payload grant. Tool capabilities are constrained by the registered contracts, not arbitrary model-supplied selectors or values.

Autonomous Login requires current application evidence and absence of rejection/security challenges. A changed URL alone is insufficient. Supervised workflows record `OPERATOR_CONFIRMED` separately from `authentication_verified`. MFA and CAPTCHA are not bypassed.

Persistence-capable interactions use durable claims. Rejected credentials, uncertain writes, lost authorization and unconfirmed ownership are not blindly retried. Independent attempts still require their own explicit test-draft acceptance, intact historical evidence, applicable cleanup receipts, fresh UUIDs and same-name locking.

See [architecture](docs/ARCHITECTURE.md), [MCP contract](docs/MCP_CONTRACT.md) and [decisions](docs/DECISIONS.md) for the detailed boundaries.

## How a run works

1. **Preflight:** load the exact payload, verify its digest and future schedule, validate the supplied attempt identity and launch grant, check prior persistence records, and resolve the active skill/strategy.
2. **Login:** allocate a fresh owned headed Chromium session, submit credentials once and independently verify access to the intended tenant. The selected supervised mode uses its own operator checkpoint.
3. **Campaign execution:** one Campaign Doer navigates through the authorized stages using protected MCP tools:

   ```text
   Setup -> Audience -> Content -> Schedule -> Save and Preview -> Preview verification
   ```

4. **Independent readback:** the Observer checks actual field state and stage transitions. RCS preserves and verifies the application's default TTL; it does not invent or edit a TTL value.
5. **Preview:** verify the exact campaign identity and any readable displayed values. Fields not displayed readably at Preview rely on their required earlier independent stage readbacks and are reported separately. A readable mismatch fails verification.
6. **Evidence and cleanup:** record actions, predicates, tool results, loaded guidance, provider usage and outcome; close only the owned browser and confirm profile cleanup.
7. **Learning:** the Teacher reviews captured evidence within its own budget. Eligible validated guidance is saved for a subsequent fresh authorized attempt. Exhausted or unsafe attempts do not authorize more attempts.

The controller supports up to three supplied, authorized campaign iterations. Every iteration has a fresh Login and bounded Doer/Teacher budgets. Doer's budget cannot consume Teacher's reserved diagnostic capacity.

**Preview can represent a saved draft, not a published campaign.** Browser cleanup does not delete that draft or reconcile prior persistence. The owned browser normally closes at the end; later human review happens through the approved acceptance/reconciliation process.

## Learning and knowledge

The system separates **what the Observer can prove** from **what a model recommends**.

### Evidence ledger

[learning/evidence_ledger.py](learning/evidence_ledger.py) derives per-field outcomes, attempted approaches, uncertain dispatches and deterministic findings from the trace. [learning/teacher_checks.py](learning/teacher_checks.py) rejects reviews that contradict those facts. A proven executor/schema/orchestration defect is `CODE_FIX_REQUIRED`, not a model reasoning failure. Suspected defects remain evidence rather than automatic proof.

### Four knowledge layers

| Layer | Tracked source | Purpose |
| --- | --- | --- |
| Browser | [knowledge/browser.json](knowledge/browser.json) | General browser and widget interaction principles. |
| Netcore | [knowledge/netcore.json](knowledge/netcore.json) | Application structure, navigation and observed behavior. |
| Campaign workflow | [knowledge/campaign.json](knowledge/campaign.json) | Shared stages, verification, transitions and workflow constraints. |
| Channel | [knowledge/channels.json](knowledge/channels.json) | Channel-specific facts and links to procedures; executable guidance remains in channel skills/strategies. |

[learning/knowledge.py](learning/knowledge.py) retrieves entries by channel, stage, field and relevant failure context. The tracked base is combined with the private versioned overlay under `.runtime-state/knowledge/`. Learning does not overwrite the tracked engineering base. Cross-channel transfer is explicitly untested until that channel's own evidence verifies it.

[knowledge/KNOWLEDGE.md](knowledge/KNOWLEDGE.md) is the generated readable projection of the tracked base.

### Strategies and the next attempt

- `skills/<channel>/SKILL.md` contains stable runtime guidance; reviewed seeds are tracked with the source.
- [learning/procedural.py](learning/procedural.py) implements shared revision validation, immutable versions, journals, active selection, rollback and promotion boundaries.
- Each channel keeps a separate private strategy lineage. Valid guidance-only Teacher revisions can activate automatically; stable skill promotion requires separate approval and evidence.
- The Doer receives the current stage's strategy view and relevant knowledge through [learning/doer_context.py](learning/doer_context.py), rather than every stage's full guidance on every request.
- Loaded bytes, versions and hashes are recorded. A later Doer loads the latest eligible strategy; unverifiable working versions can fall back to a verified ancestor or the pinned seed, with the skip recorded.
- Retain parent versions, provenance and rollback data. Model-reported improvement is not equivalent-start live evidence.

The source tree's `.agents/skills/` contains **development references for coding agents**. It is separate from the Python/runtime `skills/` package. Read [AGENTS.md](AGENTS.md) before changing the project.

## Code map

| Location | What to read or change there |
| --- | --- |
| [app/cli.py](app/cli.py) | Public command parsing and dispatch: `rcs`, `whatsapp-campaign`, `sms-preflight`, diagnostics and separately selected legacy routes. |
| [app/config.py](app/config.py), [app/model_settings.py](app/model_settings.py) | Browser/runtime configuration, private-state paths and bounded model settings. |
| [app/browser_mcp.py](app/browser_mcp.py), [app/browser_mcp_client.py](app/browser_mcp_client.py) | Protected browser-tool registration, routing and clients. |
| [app/console.py](app/console.py), [app/trace.py](app/trace.py) | Sanitized terminal progress and durable execution events. |
| [browser/](browser/) | Shared capabilities, current-target discovery, navigation guard, protected tabs, Stagehand/Chromium lifecycle and owned-process cleanup. |
| [deep_agents/](deep_agents/) | Model adapters, permissions, inference budgets, telemetry and Teacher support. |
| [modules/login/](modules/login/) | Trusted credentials and independent Login/authentication capabilities. |
| [modules/sms/](modules/sms/) | SMS payload contract, workflow, executor/Observer, learning binding and eligibility. |
| [modules/rcs/](modules/rcs/) | Shared regular-campaign runtime plus RCS fields, scheduling and TTL behavior. Start with `workflow.py`, `channel_profile.py`, `tools.py` and `observer.py`. |
| [modules/whatsapp/campaign_workflow.py](modules/whatsapp/campaign_workflow.py) | WhatsApp binding to the shared runtime; `campaign_contract.py`, `campaign_channel.py` and `campaign_learning.py` supply channel-specific behavior. |
| [modules/whatsapp/workflow.py](modules/whatsapp/workflow.py) | Existing Login handoff reused by campaign orchestration, plus separately selected historical/draft workflows. Not every function here is the current regular WhatsApp campaign path. |
| [learning/](learning/) | Procedural learning, evidence ledger, knowledge, context construction, review validation and run metrics. |
| [learning/skill_storage/](learning/skill_storage/) | Skill bundles, approval, integrity, history and storage infrastructure. |
| [skills/](skills/), [knowledge/](knowledge/) | Runtime skill/seed sources and tracked structured knowledge. |
| [scripts/](scripts/) | Windows launchers, migration verifier and reviewed operational helpers. |
| [tests/](tests/), [evals/](evals/) | Focused regression tests, fixtures and evaluation tooling. Some checks require private retained evidence or explicit local Chromium configuration. |
| [docs/](docs/) | Architecture, contracts, implementation status, decisions and operational context. |

These packages are connected: a browser capability change must agree across schema, dispatcher, executor and independent verification. A learning change must preserve payload/security scope and the evidence chain.

## Windows setup

### 1. Prerequisites and clone

Use Git for Windows, PowerShell, a short writable local checkout, and 64-bit **Python 3.11**. The recorded workstation environment used **3.11.6**. Install an approved local Chrome/Chromium executable. A compatible browser/Stagehand runtime still needs validation on a new workstation.

```powershell
git clone -c core.autocrlf=false --branch main git@github.com:aryanlokhande1/netcore-cep-automation.git
Set-Location netcore-cep-automation
py -3.11 --version
py -3.11 -m venv .venv
```

Provision your approved GitHub SSH/SSO access separately. The developer machine's `github-work` SSH alias is not a portable clone address. `core.autocrlf=false` preserves committed skill and payload bytes used by integrity checks.

### 2. Install the locked environment and MCP support

Run all commands from the repository root. Invoking the venv interpreter directly avoids dependence on shell activation.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt

# Supplemental pins from the reviewed Windows installation.
$mcpPackages = @(
    'mcp==1.30.0'
    'attrs==26.1.0'
    'click==8.5.1'
    'httpx-sse==0.4.3'
    'jsonschema==4.26.0'
    'jsonschema-specifications==2025.9.1'
    'pydantic-settings==2.16.3'
    'pyjwt==2.15.1'
    'python-multipart==0.0.34'
    'pywin32==312'
    'referencing==0.37.0'
    'rpds-py==2026.9.1'
    'sse-starlette==3.7.1'
    'starlette==1.10.0'
    'uvicorn==0.54.0'
)
.\.venv\Scripts\python.exe -m pip install -c requirements.lock.txt @mcpPackages
.\.venv\Scripts\python.exe -m pip check
```

`pyproject.toml` declares the base dependencies and MCP extra. The lock and supplemental pins reproduce the recorded setup more closely than installing unpinned latest packages. If a pin is unavailable, use the approved package index or reviewed wheel source; do not silently loosen versions.

### 3. Configure the private environment

For a fresh checkout:

```powershell
Copy-Item -LiteralPath .env.example -Destination .env
```

Edit `.env` privately using the approved credential source. Do not paste credential values into a terminal transcript, issue, prompt, README or commit.

| Setting | Configuration |
| --- | --- |
| `CHROMIUM_EXECUTABLE_PATH` | Actual installed Chrome/Chromium executable; validate it exists on this machine. |
| `OPENAI_API_KEY` | Provision privately for separately authorized inference. |
| `NETCORE_ACCOUNT_NAME`, `NETCORE_USERNAME`, `NETCORE_PASSWORD` | Provision privately; the existing trusted Login handler owns their use. |
| `OPENAI_MODEL` | Keep the repository's reviewed model configuration from `.env.example` and `app/model_settings.py`. |
| `HEADLESS` | `false` for the reviewed headed workflow. |
| `NETCORE_LIVE_LOGIN_ENABLED` | Keep `false` during general setup; enable only for an approved live session or the isolated check-only validation below. |
| `NETCORE_MAX_LOGIN_SUBMISSIONS` | `1`; rejected credentials are not retried. |
| `NETCORE_EVIDENCE_FILE` | Leave blank for current autonomous/supervised campaign paths. Separately selected evidence-based routes need their own reviewed input. |
| `NETCORE_SKILL_HISTORY_DIR` | Use the restored default `.runtime-state/skill_history/login`, unless a reviewed override is required. |
| `TEACHER_LIVE_REPLAY_ENABLED` | `false`. |

Keep the reviewed Login URL/host and separate Doer/Teacher budgets from the template. Do not invent account indicators, selectors or authenticated endpoints. Environment overrides inherited from another workstation can select the wrong browser or private store; review them without printing secrets.

### 4. Restore the private state and payloads

**GitHub contains source code, not the complete accumulated agent intelligence.** Obtain the approved private runtime archive and required private payloads through the company's restricted transfer workflow.

| Private path | Why it matters |
| --- | --- |
| `.runtime-state/` | Approved Login history, active strategies, full version histories, knowledge overlay, reservations, claims, locks, outcomes and reconciliation. |
| `outputs/` | Retained execution traces, Observer/Teacher evidence, summaries and dependency-linked historical records. |
| Ignored `learning/` stores | Historical attempts, candidates, strategies and provenance. |
| `credentials/whatsapp-campaign-payload.json` | Exact approved payload for the current shared WhatsApp campaign path. Earlier draft routes use their own private payloads. |

SMS/RCS current payloads are tracked in `modules/sms/payload.json` and `modules/rcs/payload.json`. Validate their schedules and approval pins; do not assume they are still eligible.

Verify a received archive's SHA256 against its independent handoff record before restoring. For a reviewed schema-1 runtime ZIP compatible with this checkout:

```powershell
$runtimeZip = 'D:\RestrictedTransfer\netcore-private-runtime.zip'
Get-FileHash -LiteralPath $runtimeZip -Algorithm SHA256
.\.venv\Scripts\python.exe scripts/workstation_migration.py $runtimeZip --restore
.\.venv\Scripts\python.exe scripts/workstation_migration.py $runtimeZip --check-tree
```

The migration tool verifies manifest entries, hashes, compatible source ancestry and Git-ignore boundaries. It rejects conflicting destination files. Restore into a fresh compatible checkout; do not overwrite or delete existing claims to make setup pass. Follow the archive's own reviewed restoration instructions for additional payloads and active-strategy hash checks.

See [workstation migration](docs/WORKSTATION_MIGRATION.md). Its dated archive hashes and active versions apply to those historical exports, not every future run. Private ZIPs may be unencrypted; company-approved storage, transfer and encryption rules still apply. Do not copy browser profiles, cookies, tokens or authentication exports.

### 5. Validate without a live run

These commands do not start campaign execution or provider inference:

```powershell
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m app.cli --help
.\.venv\Scripts\python.exe -m app.cli rcs --help
.\.venv\Scripts\python.exe -m app.cli whatsapp-contract
```

For a copied runtime, also run its manifest/tree and active-intelligence checks. A clean source clone can load seeds; it does not prove recovery of the prior approved Login bundle or learned versions.

## Running the agent

### Check-only launchers

The Windows wrappers perform **check-only by default**. Explicit `-Run:$false` makes that visible in the command. Each example supplies one fresh UUID, corresponding to one potential iteration.

```powershell
# SMS
.\scripts\run-sms.ps1 -Run:$false -Autonomous -AcceptTestDrafts -AttemptId ([guid]::NewGuid()) -ConsoleVerbosity Verbose

# RCS
.\scripts\run-rcs.ps1 -Run:$false -Autonomous -IndependentAttempts -AttemptId ([guid]::NewGuid()) -ConsoleVerbosity Verbose

# WhatsApp: requires its separately transferred private campaign payload
.\scripts\run-whatsapp-campaign.ps1 -Run:$false -Autonomous -IndependentAttempts -AttemptId ([guid]::NewGuid()) -ConsoleVerbosity Verbose
```

Check-only validates the payload, grant, schedule, startup settings, eligible history and loaded strategy; it does not reserve an attempt or prove browser/provider/tenant compatibility. Some startup checks require configured credential fields and `NETCORE_LIVE_LOGIN_ENABLED=true` even without `-Run`. Use an isolated child PowerShell with placeholder values for non-live validation, as documented in [workstation migration](docs/WORKSTATION_MIGRATION.md); do not enable live mode in general setup merely to avoid a validation error.

A schedule-expiry or historical-claim stop is a real prerequisite failure. Review it rather than changing the clock, clearing state, substituting another name or repeatedly issuing fresh UUIDs. A schedule renewal requires explicit approval of the changed bytes and corresponding contract/launcher pins and applicable historical-grant linkage.

### One authorized autonomous RCS run

Only after successful preflight and explicit approval of the exact payload, tenant, one single-use attempt, expiring launch, paid inference and possible additional test draft:

```powershell
.\scripts\run-rcs.ps1 -Run -Autonomous -IndependentAttempts -AcceptTestDrafts -AttemptId ([guid]::NewGuid()) -ConsoleVerbosity Verbose
```

`-Run` enables the actual workflow; `-Autonomous` selects independent Login verification; `-IndependentAttempts` selects the guarded independent-test route; `-AcceptTestDrafts` records acceptance of possible additional persistence. The wrapper supplies the pinned payload digest and a bounded launch-expiry ceiling. These flags do not override failed security, cleanup, evidence or eligibility checks.

The browser is headed and visible on Windows. Keep credentials and any unrelated tenant data out of demonstrations. No routine terminal Login confirmation or per-stage coaching is required in the autonomous route. Supervised and Login-only modes have different contracts; consult the launcher and operations guide before selecting them.

For SMS and WhatsApp, use their corresponding wrappers with the same explicit separation between check-only and live authorization. Do not use the old `app.cli whatsapp` V2 command as a substitute for `whatsapp-campaign`; it is a separately authorized route.

### Platform note

Windows/PowerShell is the primary setup described here. Linux needs a newly created environment, appropriate platform dependencies (omit Windows-only `pywin32`), an approved Chromium with sandbox support, and Xvfb or another protected display for headed execution. The existing Linux owned-process path uses `pidfd` APIs. Do not reuse a Windows venv or assume local Windows validation establishes Linux/EC2 readiness. Never expose browser debugging or viewer services publicly.

## Execution traces and usage

`-ConsoleVerbosity Verbose` shows sanitized Login Doer, Campaign Doer, browser operations, Observer results, stage transitions, recovery, Teacher/learning activity and final summaries. `Normal` gives readable progress; `Compact` gives milestones and summaries.

Current campaign attempts commonly write to:

```text
outputs/human-assisted/login-whatsapp-<run_id>/
```

The shared Login handoff explains the `login-whatsapp-` prefix even for RCS/SMS runs. Do not infer the channel from that directory name alone; use the result's workflow/channel fields.

Depending on the channel and outcome, retained artifacts include:

- `terminal-events.jsonl`, `agent-trace.json` and sanitized terminal logs;
- `<channel>-attempt-evidence.json`, `<channel>-result.json` and Teacher reviews;
- exact loaded strategy/stage-guidance snapshots and hashes;
- independent field, stage and Preview readbacks, failed predicates and cleanup receipts;
- model/provider usage, timing and separately permitted privacy-checked visual evidence.

Some historical routes use different filenames; absence of an expected artifact is an evidence gap, not proof of success. Persistent safety records live separately under `.runtime-state/` and must survive output rotation.

To inspect an existing authorized, retained run without making inference requests:

```powershell
$runDirectory = 'outputs\human-assisted\login-whatsapp-<actual-run-id>'
.\.venv\Scripts\python.exe -m learning.run_metrics $runDirectory
```

[learning/run_metrics.py](learning/run_metrics.py) reports provider requests/tokens by role and stage, browser calls, dispatches, Observer activity and guidance/window metrics. Cached input and reasoning tokens are subsets, not extra totals. Missing usage is unavailable, not zero. Configured budgets and offline prompt estimates are not actual provider spend or demonstrated live savings.

## Development and verification

Start with [AGENTS.md](AGENTS.md), [architecture](docs/ARCHITECTURE.md), [implementation plan](docs/IMPLEMENTATION_PLAN.md), [implementation status](docs/IMPLEMENTATION_STATUS.md), [MCP contract](docs/MCP_CONTRACT.md) and [decisions](docs/DECISIONS.md).

Trace the actual caller, capability contract, dispatcher, deterministic executor and readback before changing behavior. Reuse the current browser stack and version stores. Keep code defects separate from model guidance failures. Preserve original integrity manifests, evidence and learned knowledge.

Use focused checks appropriate to the change; inspect a test's prerequisites before running it. For example, the following intelligence-contract tests are local checks and do not establish live campaign acceptance:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_agent_intelligence_m2.py tests/test_agent_intelligence_m3.py -q
```

Some retained-run tests skip without private evidence; some Chromium fixtures require an explicit environment flag and a real local browser. Historical suites may target retired contracts. Do not delete tests or rebase integrity records merely to make a broad suite green.

After editing the tracked knowledge JSON, regenerate its readable projection and review the result:

```powershell
.\.venv\Scripts\python.exe -m learning.knowledge --project
git diff --check
```

That projection command changes `knowledge/KNOWLEDGE.md`; it is an engineering action, not an ordinary runtime step. Live Netcore, provider inference, stable skill promotion, payload renewal and publishing have separate authorization boundaries.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| `RCS_SCHEDULE_NOT_IN_FUTURE` or another schedule-expiry stop | The actual payload date/time/timezone. Request an approved renewal; preserve all other values and exact-byte pin agreement. |
| Payload SHA256 mismatch | Payload bytes, launcher digest and contract approval. Avoid automatic line-ending conversion or unapproved formatting. |
| Startup configuration rejected | Venv dependencies, approved model/budget limits, actual Chromium path, expected host and private configuration. Do not print secrets to diagnose. |
| Prior claim, lock or reserved UUID blocks execution | Historical outcome/evidence/cleanup agreement and the applicable reconciliation policy. Do not remove records or reuse consumed UUIDs. |
| Wrong or empty strategy/knowledge store | Relative paths, inherited environment overrides, archive restoration and active pointers. Preserve the original stores. |
| Login cannot be independently verified | Current tenant/application evidence, authentication rejection or challenge, protected tab and browser transport. A new URL or screenshot alone is insufficient. |
| Teacher rejects a proposal | Evidence citations, ledger consistency, tool contracts, scope, retry safety and independent Teacher budget. A rejected proposal is not a validated update. |
| Browser closes after Preview | Normal owned-session cleanup. Draft persistence and human acceptance/reconciliation are separate. |
| New workstation passes check-only but live run fails | Check-only does not test the installed browser/extension, current tenant UI, provider compatibility or full workflow. Capture the actual failed predicates. |

## Documentation

| Document | Use it for |
| --- | --- |
| [Architecture](docs/ARCHITECTURE.md) | Component ownership and execution boundaries. |
| [Implementation status](docs/IMPLEMENTATION_STATUS.md) | Latest changes, retained evidence, validation level and open blockers. |
| [Implementation plan](docs/IMPLEMENTATION_PLAN.md) | Authorized phases and acceptance criteria. |
| [MCP contract](docs/MCP_CONTRACT.md) | Tool roles, supported capabilities and independent verification. |
| [Decisions](docs/DECISIONS.md) | Recorded approvals, tradeoffs and historical policy changes. |
| [Agent intelligence plan](docs/AGENT_INTELLIGENCE_PLAN.md) | Evidence ledger, knowledge architecture, Doer context, Teacher validation and measurement. |
| [Operations](docs/operations.md) | Detailed operational modes and reviewed workflows; check dated examples against current source. |
| [Workstation migration](docs/WORKSTATION_MIGRATION.md) | Private-state retention, restoration and historical handoff instructions. |
| [Known limitations](docs/known_limitations.md) | Historical limitations and preserved evidence; read alongside the latest implementation status. |
| [Doer failures](learning/DOER_FAILURES.md) | Historical failure evidence and lessons. |

Source code, private runtime intelligence and credentials have different owners and transfer rules. Keep the repository, retained evidence and approval history consistent when onboarding a new contributor or moving to another machine.
