# Netcore CEP workstation migration

## Current checkpoint, 3 December 2026 (supersedes the values below where they differ)

The code checkpoint is the head of `checkpoint/codex-2026-11-30`, at the commit that adds this section. The 2 December private ZIP and its manifest predate the WhatsApp runtime migration and the 3 December runs. A new manifest must be built at packaging time; `scripts/workstation_migration.py` only verifies, restores and repacks an existing manifest. Nothing has been packaged or transferred for this checkpoint.

**Required private state.** All of it is Git-ignored. Teacher knowledge, claims and eligibility depend on these items:

| Path | Size (approx.) | Why it is required |
| --- | --- | --- |
| `.runtime-state/` (entire tree) | 11 MB | Active strategy pointers, every version, journal and provenance (`skill_history/sms`, `skill_history/login`, `rcs/strategies`, `whatsapp/strategies`). Also attempt reservations, outcomes, claims, locks, startup failures, reconciliation and rollback records, `sms-preview`, and the `whatsapp-v2` receipts. |
| `outputs/human-assisted/` | 720 MB | Sealed attempt evidence, results and Teacher reviews. 129 of its 143 run directories are referenced by strategy provenance, claims or learning records. SMS eligibility and the RCS budget-stop check read them by run ID. Teacher provenance cites them. |
| `outputs/<run_id>-summary.json` | 14 MB | Cleanup receipts. SMS (`modules/sms/eligibility.py`) and RCS (`modules/rcs/workflow.py`) eligibility read them. |
| Ignored `learning/` paths (`attempts/`, `strategies/`, `cycles/`, `pass1_candidates/`, `whatsapp_setup/`, candidates, reports) | 3 MB | Legacy strategy and candidate history |
| `credentials/` | 5 MB | Private approved payloads (for example `whatsapp-campaign-payload.json`, SHA-256 `c8980aaa…`) and private login material. **Transfer only through the approved secret channel.** |
| `.env` | 1 KB | Do not copy. Re-provision on the office machine from the approved credential source. |

**Optional historical outputs (archive; not needed for current runtime):** about 1.5 GB of `outputs/<run_id>.json` raw traces, read only by legacy WhatsApp/SMS replay helpers, and the other `outputs/*` folders (`engineering`, `live-integration`, `p0-*`, `docker-*`, `codex`).

**Do not transfer:** `.venv/` (rebuild it), `.cache/`, `.pytest_cache/`, `__pycache__/`, `.superpowers/`, and any browser profile. The runtime removes its owned profiles after each run.

**Current active versions (verify after restore):**
- SMS working strategy `8797bb9d…43f`, digest `770efd56…b908`, with 21 retained versions.
- RCS working strategy `e32df44f…2593`, digest `21e7d0e2…ecbf8`.
- RCS stable skill digest `879a533d…ff8d`.
- WhatsApp working strategy `c3b662eb…14cf`, digest `211892fe…5bfc`. Its parent is `whatsapp-generic-seed-v1`.
- Login skill bundle approved.

All payloads are pinned to **4 December 2026, 16:00 Asia/Kolkata**.

**Before packaging:** review `modules/rcs/payload.json` and `modules/sms/payload.json`. They are tracked in Git by design, because the launchers pin their digests. They hold approved campaign values, not credentials.

**Agent-intelligence milestone 1 (3 December):**
- It adds no runtime state to transfer. The evidence ledger (`learning/evidence_ledger.py`) is recomputed from each run's trace.
- New Teacher reviews gain the keys `observer_field_outcomes`, `deterministic_findings` and `teacher_classification`.
- `tests/test_agent_intelligence_m1.py` replays the retained WhatsApp run `outputs/human-assisted/login-whatsapp-cefbef90db1f4f0a8ad291379bef385d` when it is present. That run is already in the required `outputs/human-assisted/` transfer. Without it, those two tests skip.
- The knowledge base proposed in [the plan](AGENT_INTELLIGENCE_PLAN.md) would be tracked in Git, not in private state.

**Core intelligence architecture (3 December, commits `16963eb` to `bb361d4` and the documentation commit after them):**
- **Git-tracked (transfer with the repository):**
  - the knowledge base `knowledge/browser.json`, `netcore.json`, `campaign.json` and `channels.json`, with base digest `61806bc0…f35b` (LF-normalized, so it is stable under `core.autocrlf`);
  - the generated projection `knowledge/KNOWLEDGE.md` (regenerate with `python -m learning.knowledge --project`; a test fails when it is stale);
  - `.gitattributes`, which pins LF for `knowledge/`.
- **Private learned knowledge (transfer with `.runtime-state/`):** `.runtime-state/knowledge/active.json`, `versions/<sha>.json` and `journal.jsonl`. They are created by the first Teacher proposal or Observer status update, and no overlay exists yet at this checkpoint. `NETCORE_KNOWLEDGE_STATE` overrides the location; tests always redirect it. Roll back with `learning.knowledge.rollback(<sha>|'empty')`.
- **Per-attempt artifacts (inside the run directory, already covered by `outputs/human-assisted/`):** `loaded-strategy-<stage>.md` (the exact stage views), and new evidence keys: `campaign_metrics`, `knowledge_observer_outcomes` and, in Teacher reviews, `root_cause`, `knowledge_update`, `suspected_implementation_defects`, `engineering_diagnosis` and `ledger_summary`.
- **Verify after restore:**
  - `python -c "from learning import knowledge; print(knowledge.load_store().provenance())"` prints the base digest above;
  - `python -m learning.run_metrics outputs/human-assisted/login-whatsapp-cefbef90db1f4f0a8ad291379bef385d` reports 120 Doer requests and 1,118,492 input tokens;
  - `tests/test_agent_intelligence_m*.py` pass. The retained-run tests skip without `outputs/`, and the Chromium tests need `RUN_RCS_TTL_FIXTURE=1`.

## Checkpoint and scope

The source implementation is `e122cbe0d215407b822956f4def11da3dafc60fe` on `checkpoint/codex-2026-11-30`. The local migration commit immediately above it adds this guide, the updated implementation status and the archive verifier. The private runtime ZIP records the implementation commit in `migration-manifest.json`. Use the migration branch from an approved Git destination or from the local Git bundle. The source remote uses the workstation-specific SSH host alias `github-work`; configure your office Git access using the approved destination URL.

LangGraph owns lifecycle, authorization, bounded iterations and failure routing. The Login Doer uses a trusted credential broker in a fresh owned headed Chromium session. The continuous SMS Campaign Doer navigates through MCP and the Observer verifies state independently. Teacher analyzes sealed evidence after cleanup and maintains validated versions. RCS uses its own guarded workflow and private strategy pointer. WhatsApp retains its current execution and reconciliation routes. Start with [architecture](ARCHITECTURE.md), [implementation plan](IMPLEMENTATION_PLAN.md), [implementation status](IMPLEMENTATION_STATUS.md), [MCP contract](MCP_CONTRACT.md) and [decisions](DECISIONS.md).

| Checkout path | Role |
| --- | --- |
| `app/`, `browser/`, `deep_agents/` | CLI and orchestration, Stagehand and protected Chromium/CDP, MCP, Doer and Teacher |
| `modules/login/`, `modules/sms/`, `modules/rcs/`, `modules/whatsapp/` | Workflow implementations, payload contracts, readbacks and authorization |
| `skills/`, `learning/skill_storage/` | Runtime skill and strategy sources, registry and validation |
| `.runtime-state/` | Private version stores, approved Login bundle, pointers, journals, reservations, claims and reconciliation |
| `outputs/`, selected ignored `learning/` paths | Private dependency-linked evidence, replays, legacy strategies and candidate history |
| `scripts/`, `tests/`, `evals/`, `docs/` | Operator entry points, offline fixtures and engineering context |

## Export on the source laptop

Keep the source checkout and evidence intact. Run these commands from the source repository in PowerShell. The migration ZIP preserves the reviewed files byte for byte and keeps their repository-relative paths. Keep it outside the checkout on approved restricted storage. Transfer it through an approved private channel after the destination is agreed. The ZIP itself is unencrypted.

```powershell
$migration = Join-Path $env:LOCALAPPDATA 'NetcoreMigration-2026-12-02'
$runtimeZip = Join-Path $migration 'netcore-private-runtime.zip'
$codeBundle = Join-Path $migration 'netcore-code-checkpoint.bundle'
git status --short --branch
git rev-parse HEAD
.\.venv\Scripts\python.exe scripts/workstation_migration.py $runtimeZip --check-tree
git bundle verify $codeBundle
Get-FileHash -LiteralPath $runtimeZip,$codeBundle -Algorithm SHA256
```

For an identical-file export to a new ZIP, use the reviewed manifest embedded in the first ZIP. This checks every source byte before writing the new ZIP. ZIP container metadata may yield a different archive-level hash. To recreate the local branch bundle in a new restricted folder, use `git bundle create <new-bundle-path> checkpoint/codex-2026-11-30`.

```powershell
.\.venv\Scripts\python.exe scripts/workstation_migration.py $runtimeZip --repack-to (Join-Path $migration 'netcore-private-runtime-copy.zip')
```

The private ZIP includes the active runtime stores, historical strategy data, claim and cleanup receipts, selected evidence and replay inputs, and qualifying privacy-checked images. Sources for the selection are existing code and test references, the claim-to-run and strategy-to-evidence links, and the Phase 1 retention and rollback records. The manifest records the exact list, sizes, SHA-256 hashes and privacy exceptions. `.env`, credential files, browser profiles, authentication exports, AWS material, virtual environments, caches, and unrelated or unreviewed runtime outputs stay on the source laptop.

## Set up the office checkout

Use Git for Windows, a writable local NTFS checkout with a short path, Windows PowerShell and 64-bit CPython 3.11.6 (the source interpreter). Install or locate an office-approved Chromium browser, such as Google Chrome, and secure access to the organization-approved Python package index. The lock pins the base and test environment. The MCP extra is pinned in `pyproject.toml`, and its supplemental pins below reproduce the source Windows installation. A writable source checkout satisfies runtime paths derived from `app/config.py`.

Set `$transfer` to the restricted office storage containing the files. If the approved Git remote already has the migration branch, replace the bundle path in the clone command with that approved URL. The bundle is the offline route before publication. Checking out with `core.autocrlf=false` preserves committed bytes for skill manifests and payload approvals.

```powershell
$transfer = Read-Host 'Restricted folder containing the migration files'
$runtimeZip = Join-Path $transfer 'netcore-private-runtime.zip'
$codeBundle = Join-Path $transfer 'netcore-code-checkpoint.bundle'
Get-FileHash -LiteralPath $runtimeZip,$codeBundle -Algorithm SHA256
if ((Get-FileHash -LiteralPath $runtimeZip -Algorithm SHA256).Hash -ne '1B6DEFB3B69233F69C4A523A790320F6D9A2CF3AAE781E6D887F37EA4ABAC57E') { throw 'Runtime ZIP SHA-256 mismatch' }
# Compare the bundle SHA-256 to the source handoff before cloning.
$checkout = Join-Path (Get-Location) 'netcore-cep-automation'
git clone -c core.autocrlf=false --branch checkpoint/codex-2026-11-30 $codeBundle $checkout
Set-Location -LiteralPath $checkout
git log -2 --oneline
git merge-base --is-ancestor e122cbe0d215407b822956f4def11da3dafc60fe HEAD
py -3.11 --version
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
# MCP is required by app/browser_mcp.py and the strategy and launcher imports.
$runtimePackages = @(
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
.\.venv\Scripts\python.exe -m pip install -c requirements.lock.txt @runtimePackages
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe scripts/workstation_migration.py $runtimeZip --restore
.\.venv\Scripts\python.exe scripts/workstation_migration.py $runtimeZip --check-tree
git status --short --branch
```

The restore command verifies all ZIP entries against the manifest before extraction. It restores directly under the checkout, including `.runtime-state/`, and refuses a conflicting existing file or a path Git does not ignore. The manifest stays inside the ZIP. Restore into a fresh checkout if you already have local runtime state. Keep the old state intact for reconciliation.

## Configure the workstation

```powershell
Copy-Item -LiteralPath .env.example -Destination .env
Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe' -ErrorAction SilentlyContinue | Select-Object -ExpandProperty '(default)'
Get-ItemProperty 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe' -ErrorAction SilentlyContinue | Select-Object -ExpandProperty '(default)'
```

Set `CHROMIUM_EXECUTABLE_PATH` in the private `.env` to the installed executable on this machine. A per-user or managed browser install can have a different path. Use a normal writable checkout and let the runtime allocate its own fresh browser profiles. Keep `HEADLESS=false`, the exact reviewed Login URL and host, the one-submission limit and `TEACHER_LIVE_REPLAY_ENABLED=false`. Keep `NETCORE_SKILL_HISTORY_DIR=.runtime-state/skill_history/login`. The reviewed `NETCORE_EVIDENCE_FILE` was unset at export. Keep it blank for supervised runs and the current autonomous Login path. If you later select the separately reviewed evidence route, provision that route's reviewed configuration locally and use a valid office path.

Provision `NETCORE_ACCOUNT_NAME`, `NETCORE_USERNAME`, `NETCORE_PASSWORD` and `OPENAI_API_KEY` from the office-approved credential source via the existing private `.env` or securely injected process environment. Keep `.env` in the restricted checkout and values out of prompts, chat, command history, screenshots and commits. Keep live-login disabled for general setup. Enable `NETCORE_LIVE_LOGIN_ENABLED` only for the isolated RCS check-only configuration below or after separate live authorization. Provision AWS access separately under the office identity for the future segment task. Any private WhatsApp payload or unattended grant must be reviewed and provisioned separately for its authorized run.

### Verify restored runtime

Use the actual loaders and hash checks from the repository root. The SMS loader validates the active version, rendering, source and journal; the loop below checks retained parents and their digests. It also checks that the saved Teacher report identifies the active revision and links to the matching attempt seal. The provenance's `teacher_review_sha256` hashes the canonical validated Teacher data. The human-readable saved report is checked against the archive manifest.

```powershell
@'
import hashlib, json
from pathlib import Path
from learning.skill_storage.registry import SkillStore, module_baseline
from modules.rcs.skill import load as load_rcs
from modules.sms.learning import generic_root, load_generic_strategy, load_seed

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

login = SkillStore().snapshot()
assert login is not None and login.approved
assert module_baseline('whatsapp').digest
sms = load_generic_strategy()
assert sms.metadata['version'] == '8797bb9ddb396a33ba8aac79c7e6492b9518fecc90fd5cea183fb66dd3a2f43f'
assert sms.digest == '770efd5634515f0c22bfbc26cfb2e5f19311316e48970d5c7c99dc8cafdcb908'
versions = generic_root() / 'versions'
seed = load_seed()
for folder in versions.iterdir():
    meta = json.loads((folder / 'provenance.json').read_bytes())
    assert meta['version'] == folder.name
    assert sha(folder / 'strategy.md') == meta['content_sha256']
    parent = meta['parent_version']
    parent_sha = seed.digest if parent == seed.metadata['version'] else sha(versions / parent / 'strategy.md')
    assert parent_sha == meta['parent_sha256']
latest = json.loads((versions / sms.metadata['version'] / 'provenance.json').read_bytes())
evidence = Path('outputs/human-assisted') / ('login-whatsapp-' + latest['source_run'])
review = evidence / 'sms-teacher-review.json'
report = json.loads(review.read_bytes())
assert report['working_strategy']['version'] == sms.metadata['version']
assert report['working_strategy']['content_sha256'] == sms.digest
assert sha(evidence / 'sms-attempt-evidence.json') == report['attempt_sha256']
_, rcs = load_rcs()
assert rcs.digest == '879a533da512cecede9993dd932f432c02d313b85c0b3e9a760fb42ee56dff8d'
from modules.rcs import learning as rcs_learning
from modules.whatsapp import campaign_learning as whatsapp_learning
assert rcs_learning.load_generic_strategy().digest == '21e7d0e27c01159cf38f89b8b9ca9bbbda80798e8dfc830a86381ba4532ecbf8'
assert whatsapp_learning.load_generic_strategy().digest == '211892fe3a278928f4584b691ba9c74be7934585013cf7652f9fe18a3d1b5bfc'
print('Login, WhatsApp, SMS and RCS skill and strategy checks passed')
'@ | .\.venv\Scripts\python.exe -
```

### Run the existing check-only launchers

The SMS, RCS and WhatsApp payloads are pinned to **4 December 2026, 16:00 Asia/Kolkata**. After that time the unchanged launchers should report schedule expiry. Keep the original bytes and system clock. Renew the payload only under a separate task and approved digest. SMS historical eligibility also needs explicit test-draft acceptance for the retained claimed stops. In check-only this exercises eligibility without reserving the UUID or starting a browser.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command '& .\scripts\run-sms.ps1 -Run:$false -Autonomous -AcceptTestDrafts'
.\.venv\Scripts\python.exe -B -m app.cli whatsapp-contract
```

RCS check-only validates startup settings and requires nonempty credential fields and a browser executable path. Before provisioning real credentials, use a disposable PowerShell session with the placeholders below and the newly configured Chromium path in `.env`. Close the session after the check. Each launcher command explicitly sets `-Run:$false`.

```powershell
$env:OPENAI_API_KEY = 'migration-check-only-placeholder'
$env:NETCORE_ACCOUNT_NAME = 'migration-check-only-placeholder'
$env:NETCORE_USERNAME = 'migration-check-only-placeholder'
$env:NETCORE_PASSWORD = 'migration-check-only-placeholder'
$env:NETCORE_LIVE_LOGIN_ENABLED = 'true'
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command '& .\scripts\run-rcs.ps1 -Run:$false -Autonomous -IndependentAttempts -AttemptId ([guid]::NewGuid())'
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command '& .\scripts\run-rcs.ps1 -Run:$false -Autonomous -LoginOnly'
```

Rerun the ZIP verifier with `--check-tree` and check `git status --short --branch` after the launchers. This confirms that restored files kept their manifest hashes and the checkout has no staged runtime files. For a history rejection, identify the failing record in the relevant eligibility code and compare it to the manifest. Retain all claims and settlement records, including pre-campaign stops.

### Resolve installation and path issues

- If `py -3.11` selects a different interpreter, use the approved 3.11 installation's full executable path for `-m venv`. Build a fresh `.venv` at the office path because the old one contains machine-specific paths.
- If pip cannot find a pinned distribution, use the approved index serving that version or an approved wheel source for the matching Python and Windows architecture. Keep the lock unchanged and use `pip check` after installation.
- Invoke `.venv\Scripts\python.exe` directly. The child PowerShell execution policy setting above applies only to that process. Follow office policy if a managed signing or execution policy controls scripts.
- If Chromium validation fails, check `Test-Path -LiteralPath <installed-executable>` and fix `CHROMIUM_EXECUTABLE_PATH`. Check process-environment overrides as well as `.env`.
- If a tracked payload or stable skill digest differs, re-clone with `core.autocrlf=false` and compare against the expected Git commit. A changed ZIP member must be reacquired from the verified source copy without reformatting.
- Saved evidence can contain historical source-machine paths as descriptive metadata. Validators backed by run IDs resolve against the current root. Keep those sealed bytes unchanged. If a historical replay helper requires a source path, pass its corresponding restored relative file through the helper's supported input.

## Resume development with Codex or Claude

Open the restored root and give the agent this guide and `AGENTS.md`. Ask it to read the architecture and implementation documents above, verify the code and runtime checkpoint, and preserve authorization and evidence boundaries. The next assignment is the segment creation module. From the office laptop, obtain authorized AWS S3 access, retrieve the user-selected CSV, validate its structure and identifiers, upload contacts through Netcore, and create and independently verify the segment. Use the verified segment later to replace the hardcoded `agent_test` audience across SMS, WhatsApp and RCS. This checkpoint adds no segment implementation.

Campaign debugging is separate. SMS run `eb174a557a05427d93edd0f793cc2310` independently authenticated and reproduced verified Setup, Audience, Channel, Sender ID and Custom domain. Template search, the exact approved card and hover were demonstrated. The operator saw the three-dot menu. The saved run stopped at `SMS_STUCK_NO_FIELD_PROGRESS` before a menu click, Use, independent Template selection readback, Schedule or Preview. The Teacher revision above made the search-icon action conditional on a currently available owned control and moved gallery exploration to untested scroll-and-rediscover recovery, with exact name/ID and independent readback. Its parent and exact diff are in the archived SMS registry. RCS reached Schedule and still has pending live TTL, Schedule and Preview verification. WhatsApp has scoped live GA evidence and incomplete end-to-end campaign validation. See the [implementation status](IMPLEMENTATION_STATUS.md) for the evidence and limits.

## Local rehearsal

On 2 December 2026 a separate local checkout installed the 71 locked packages and all 15 supplemental MCP pins in a fresh Python 3.11.6 environment. `pip check` passed. ZIP restoration and source/restored verification matched 5,611 files and 1,396,812,770 uncompressed bytes. The approved Login bundle, WhatsApp baseline, all 13 SMS working version hashes and parent digests, active SMS/Teacher evidence link, and RCS active strategy were verified. The historical check matched 45 SMS claim seals, 17 sealed RCS outcomes, 3 RCS strategy evidence links and 6 WhatsApp reconciliation receipts. SMS autonomous, RCS autonomous independent, RCS Login-only check-only, and the WhatsApp contract command exited 0. No new runtime files, reservations or claims appeared. No browser launched, no live tenant interaction or inference occurred, and zero runtime provider tokens were used.

The source had 22 legacy SMS claimed runs without the newer seal/result link and one older claimed run (`04e7b5a15ddb4933b79d107da3fa1838`) without `sms-result.json`. Available evidence, including that run's source seal and cleanup summary, was carried over. Seventeen runs had 34 logs with appended rows after the original evidence manifest was written. The manifest records those members and their matching sealed prefixes. Restore preserves the full source bytes and the original manifests. The offline results leave office credential provisioning, browser startup on the office machine and any future live outcome unverified.
