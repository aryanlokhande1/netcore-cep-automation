# Private runtime provisioning (Phase 1b)

Private fixtures and the agent's learned state never enter the image or this project folder. They
live in a restricted folder outside the project and in the named Docker volumes.

**A record of the first provisioning, on Windows.** On the EC2 host the private folder is `/srv/netcore-private` and the
volumes are already filled: do not run these commands there. Checking the state is in [CLAUDE.md](../CLAUDE.md).

## Private folder

`%LOCALAPPDATA%\NetcoreService\private` (ACL: the Windows user, SYSTEM, Administrators; inheritance off).

| File | Source | SHA256 |
|---|---|---|
| `fixtures/whatsapp-page1.json` | `Netcore_agent/modules/whatsapp/page1.json` (= `afe221a`) | `d33ba631db0366511fc11200b87db8d03a4e435339cb6fe323ca6d89fc835060` |
| `fixtures/rcs-payload.json` | `Netcore_agent/modules/rcs/payload.json` (approved 5 December renewal) | `6f273785278ba63a91dc8736239e48109330bfcff9974c4786a05acc9eaa99c6` |
| `fixtures/sms-payload.json` | `Netcore_agent/modules/sms/payload.json` (= `afe221a`) | `fee6581370e03caff978c3f2c3120ea2c0a2748f684f99e6d4daf5426a41ab65` |
| `expected-state.json` | `tools/record_source_state.py` (hashes and active pointers read as plain JSON) | n/a |

`compose.private.yaml` mounts these read-only over the paths the agent reads. `NETCORE_PRIVATE_DIR`
must be set; Compose refuses to start otherwise.

On Linux/EC2 use a directory owned by the deploying user with mode `0700`, files `0400`, readable by
UID 10001 (`chown 10001:10001` or a group the container user is in).

## Provisioned agent state (named volumes)

Allowlist in `tools/private_state.py`: `.runtime-state/`, `learning/{strategies,attempts,cycles,
whatsapp_setup,pass1_candidates}/` and `skills/rcs/strategy.md`. Excluded because no agent code reads
them: `*.ps1`/`*.log` Windows launch wrappers and logs, `.runtime-state/phase1-*` migration records
(including the retired Page 1 archive) and `.runtime-state/docker-live/`. `outputs/` (historical
evidence and traces, 2.5 GB) is not provisioned; see "Not provisioned" below.

The copy runs inside the image, offline, with the source checkout mounted read-only (the wrapper
checks `/proc/mounts` and never writes to `/source`). It refuses symlinks, never overwrites a
differing file, never deletes, and checks the source tree digest before and the destination digest
after copying.

## Commands (PowerShell, from this folder)

```powershell
$env:NETCORE_PRIVATE_DIR = "$env:LOCALAPPDATA\NetcoreService\private"
$agent = 'C:\Aryan\Attributics\Browser_automation\Netcore_agent'

# 1. Record the expected state from the source (read-only, no agent code imported).
python -B tools\record_source_state.py $agent "$env:NETCORE_PRIVATE_DIR\expected-state.json"
$tree = (Get-Content "$env:NETCORE_PRIVATE_DIR\expected-state.json" | ConvertFrom-Json).tree_sha256

# 2. Copy into the volumes (offline container, source read-only).
docker compose -f compose.yaml -f compose.private.yaml run --rm -v "${agent}:/source:ro" offline netcore-provision-state --expect-tree $tree

# 3. Verify with the agent's own loaders; fails on any difference or any write.
docker compose -f compose.yaml -f compose.private.yaml run --rm offline netcore-verify-state

# 4. Smoke and agent tests with fixtures present.
docker compose -f compose.yaml -f compose.private.yaml run --rm offline netcore-smoke
docker compose -f compose.yaml -f compose.private.yaml run --rm -w /opt/netcore/agent offline /opt/venv/agent/bin/python -m pytest -q -p no:cacheprovider tests
```

## The `agent-skills` volume shadows the image

`skills/` is a volume because the agent writes to it (Login promotion, the RCS projection). Docker
seeds a named volume from the image only when the volume is empty, so after a source update the
volume keeps the old files. Re-sync the tracked skill files from the image without touching
runtime-written files:

```powershell
docker run --rm --network none -v netcore-service_agent-skills:/vol netcore-service:phase1 sh -c "cp -a /opt/netcore/agent/skills/. /vol/"
```

## Uncommitted RCS change in Netcore_agent: included

`Netcore_agent` at `afe221a` has an uncommitted, operator-approved, schedule-only RCS renewal
(send date 4 → 5 December 2026; digest `a63d849b…` → `6f273785…`; the old digest joins the renewal
lineage). It is included because the live state depends on it: the latest RCS attempt
`ee8fee3d` (run `7e614c61`, `RCS_PREVIEW_VERIFIED`, 4 December 18:25) is claimed under `6f273785…`,
and it produced the active RCS strategy `a5e5bcfb…`. The committed contract would not recognise that
claim. Applied: `modules/rcs/contract.py`, `tests/test_rcs_ttl.py` (byte-identical to the source
working tree). Not applied: `scripts/run-rcs.ps1` (Windows launcher,
not in this project) and the three docs. Both schedules are now in the past; a new operator-approved
renewal is needed before any live RCS run.

## Results (2026-12-08, offline containers)

**Defect fixed in the Phase 1 export.** `git archive` applied the source repositories'
`core.autocrlf=true`, so 312 of 333 agent files and all 15 script files were exported with CRLF.
Hash-pinned assets (for example `skills/login/SKILL.md`) then failed their digest checks. All files
were re-exported with `core.autocrlf=false` and compared with the Git blobs: identical, except the two
intentional RCS files. The `agent-skills` volume, seeded with the CRLF copies, was re-synced from the
new image (15 files); the provisioned `rcs/strategy.md` was kept.

| Check | Result |
|---|---|
| Provisioning | 1,651 files copied, source and destination tree `cf945759…` identical; volumes 10.6 MB. |
| `netcore-verify-state` | PASS. Login bundle `cf7b1f0f…` approved. SMS `90828aaa…` / `2d5fea3f…` (22 versions). RCS `a5e5bcfb…` / `af04f889…` (9 versions). WhatsApp `6e05eb64…` / `5de2fef6…` (3 versions). RCS stable `d52b7370…`, approach `879a533d…`. Knowledge 62 entries, overlay `2a7668cf…`. No loader skipped a version and no loader wrote. |
| Versus the 4 December migration snapshot | Identical except RCS, which is one version newer (`6c7a8572…` → `a5e5bcfb…`, from attempt `ee8fee3d`). |
| Fixtures | Byte-identical to the source; RCS and SMS match the contracts' `APPROVED_DIGEST`; `page1.json` validates on import. |
| `netcore-smoke` | SMOKE PASSED: 19 core + 7 channel modules; script Playwright browser and agent Stagehand browser (sandboxed) headed, cleanup verified; no processes left; 29 script tests OK. |
| Agent `pytest tests` | 1,473 passed, 160 failed, 306 skipped. Of the 160: 46 pass when the source's historical `outputs/` and `scripts/` are mounted read-only (test-only diagnostic run), so they need historical evidence, not environment changes. The other 114 are stale tests in the source: retired WhatsApp paths (`RETIRED_WHATSAPP_*`), changed signatures, hash pins on files later changed on purpose, and an expectation that no Login bundle is approved. None involve paths, sandbox, display or platform. The source documents similar known failures (144 at `69cb1d1`, 105 later). An identity-level comparison with a Windows run was not made, because running the suite there writes into the source workspace. |
| Image scan (`docker export`) | No `.env` value (password, username, API key) from either source, no fixture bytes and no private-state identifiers. `.env` files are symlinks to `/run/secrets`; `.runtime-state` is an empty directory. The account/tenant name appears in agent source (known). |

## Not provisioned

- `outputs/` (2.5 GB; 730 MB JSON alone). Consequences: the 34 strategy versions' evidence links are
  absent; `live_exercises` guidance drops exercises without sealed evidence; SMS independent-attempt
  eligibility and RCS prior-claim reconciliation read sealed evidence and will refuse live runs.
  Before any live agent run, decide whether to provision a reviewed subset (sealed evidence, results
  and cleanup receipts for the runs that claims and journals reference).
- `credentials/` (the WhatsApp launcher's `whatsapp-campaign-payload.json` and other private payloads)
  and `.env` values: separate, approved secret channel.
