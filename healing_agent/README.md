# Script Healing Agent (`healing_agent/`)

A standalone Playwright self-healing agent and 3-stage wrapper for Netcore CEP campaigns (`rcs`, `whatsapp`, `sms`).

When the deterministic Playwright script (`engines/script/`) fails safely before saving anything, `healing_agent/` coordinates recovery, extracts live DOM & Doer evidence, generates a single-function Python patch, verifies it in real Chromium through **Save and Preview** (never Publish), and promotes the `100%` working version.

---

## 1. Workflow Architecture

```mermaid
flowchart LR
    Payload(["Original payload.json (Read-Only)"]) --> S1["Stage 1: Playwright Script (engines/script/campaign.py)"]

    S1 -->|"100% verified"| Done1(["Log to draft-ledger.jsonl -> SCRIPT_SUCCEEDED"])
    S1 -->|"Unsafe failure (invalid_input, auth/CAPTCHA, draft != none, interrupted)"| Blocked(["Log to draft-ledger.jsonl -> FALLBACK_BLOCKED"])
    S1 -->|"Safe failure (draft.state == none)"| S2["Stage 2: Deep Agent Doer + Teacher (modules.campaign_job)"]

    S2 -->|"Writes agent-result.json + agent-trace.json"| S3["Stage 3: Healing Agent (heal_and_verify, max_heals = 3)"]

    subgraph HealLoop["Self-Healing & Verification Loop"]
        Ctx["ContextBuilder: Failing fn + trace.zip Inspect HTML + SKILL.md + Doer trace + rejected lessons"] --> LLM["Healer LLM (healer.py) -> ScriptPatch"]
        LLM --> Val["AST & Safety Validator (validator.py)"]
        Val -->|"Rejected"| Ctx
        Val -->|"Approved"| Cand["Create Candidate v2.py (version_manager.py)"]
        Cand --> Verify["Real Chromium Verification (engines/script/run.py)"]
        Verify -->|"Score <= best_score"| Trunc["Truncate candidate + save rejected_lesson"]
        Trunc --> Ctx
    end

    S3 --> Ctx
    Verify -->|"Score == 100% (Preview verified)"| Promote["Replace target script with v2 + delete failed v1"]
    Promote --> Cleanup["Safe Draft Cleanup (only HEAL_TEST_* DRAFT rows)"]
    Cleanup --> Done3(["Log HEALED_AND_PROMOTED -> draft-ledger.jsonl"])
```

---

## 2. Module Map

| File | Responsibility |
|---|---|
| `__main__.py` | CLI entrypoint (`python -m healing_agent` for standalone healing, or `--wrap` for the 3-stage pipeline). |
| `wrapper.py` | 3-stage orchestrator (`run_with_healing`): Stage 1 Playwright → safety gate (`is_safe_fallback_eligibility`) → Stage 2 Deep Agent (`run_agent_subprocess`) → Stage 3 Healing Agent. |
| `runner.py` | Executes Playwright candidates in real Chromium (`run_playwright_subprocess`) and runs the bounded `heal_and_verify` loop (`max_heals = 3`). |
| `context_builder.py` | Stage-scoped, sanitized context extractor: failing Python function (`extract_function_source`), `SKILL.md` stage rules (`extract_markdown_stage`), Doer trace slice (`extract_doer_stage_trace`), and sanitized Inspect HTML from Playwright `trace.zip` (`extract_playwright_failure_dom`). |
| `healer.py` | Calls the LLM (`gpt-6-luna` / `OPENAI_MODEL`) to produce a structured `ScriptPatch` and applies AST-level single-function replacement (`apply_function_patch`). |
| `validator.py` | Deterministic AST and safety gate (`validate_patch`): enforces valid syntax, exact single-function scope, non-empty `verification_check`, and blocks `publish`, `activate`, `send_now`, `.env`, `os.environ`, `payload.json`, `eval`, `exec`, `subprocess`. |
| `version_manager.py` | Tracks `v1`/`v2`/`v3` progress scores, truncates regressions (`score <= best_score`), promotes at `100%` by replacing `active_script_path` with `v2`, and deletes the failed `v1` and superseded candidate files. |
| `draft_ledger.py` | Append-only JSONL ledger (`draft-ledger.jsonl`) recording every script, agent, and heal verification run, Netcore draft IDs, progress scores, and rejected lessons. |
| `draft_cleanup.py` | Non-fatal cleanup for `HEAL_TEST_*` Netcore drafts (`delete_heal_test_draft`, `select_unique_draft_row`) and local `state_dir/runs/heal-*` folders (`cleanup_local_heal_artifacts`). |
| `schema.py` | Data contracts (`ScriptPatch`, `DraftLedgerEntry`) and deterministic `compute_progress_score()`. |
| `tests/test_healing_agent.py` | Offline unit and end-to-end test suite covering all modules above. |

---

## 3. Safety Rules & Guards

1. **Never Publishes:** Both prompts and `validator.py` block `Save & Publish`, `Publish`, `Activate`, and `Send`. Every run stops at **Save and Preview** (`draft.state == "saved"`).
2. **Read-Only Payloads:** Original `payload.json` files are never modified; `campaign_job.py` and `engines/script/run.py` receive the exact original bytes.
3. **Safe Fallback Eligibility:** Stage 2 and Stage 3 only trigger when Stage 1 failed with `draft.state == "none"` and not due to `invalid_input`, `name_in_use`, `AuthenticationNotVerified` (CAPTCHA/OTP/MFA), `CreateBlocked`, or `interrupted`.
4. **Single-Function Scope:** `validator.py` rejects any patch that modifies more than the single failing function.
5. **100% Promotion & Regression Truncation:** A candidate only replaces the active script at `100%` Preview verification. Regressions (`score <= best_score`) are deleted immediately, and the next attempt retries from `best_version`.
6. **Strict Test-Draft Cleanup:** `draft_cleanup.py` refuses to delete any Netcore draft unless `campaign_name` starts with `HEAL_TEST_`, status is `DRAFT`, and **exactly 1 row** matches. Local cleanup only deletes `state_dir/runs/heal-*`.

---

## 4. State & Artifacts Layout

```text
healing_agent/state/
├── draft-ledger.jsonl                 # Append-only history of every run, score, and draft ID
├── rcs_payload.json                   # Original RCS payload (read-only)
├── whatsapp_payload.json              # Original WhatsApp payload (read-only)
├── sms_payload.json                   # Original SMS payload (read-only)
├── runs/<run_id>/result.json          # Per-run Playwright or Agent JSON result
└── versions/<channel>/
    ├── state.json                     # Best version, best score, rejected lessons, history
    └── promoted_campaign.py           # Active promoted script (when not using --promote-main)
```

---

## 5. Commands

### Run offline unit tests
```powershell
.venv\Scripts\python.exe -m unittest discover -s healing_agent/tests -t . -v
```

### Run the 3-stage wrapper against the main Playwright script
```powershell
.venv\Scripts\python.exe -m healing_agent --wrap `
  --channel rcs `
  --job-id live-check-001 `
  --payload healing_agent/state/rcs_payload.json `
  --initial-script engines/script/campaign.py `
  --script-python .venv-script\Scripts\python.exe `
  --promote-main
```

### Run standalone healing on an existing failed ledger state
```powershell
.venv\Scripts\python.exe -m healing_agent `
  --channel rcs `
  --payload healing_agent/state/rcs_payload.json `
  --state-dir healing_agent/state_test `
  --script-python .venv-script\Scripts\python.exe `
  --doer-evidence <path-to-attempt-evidence.json> `
  --doer-trace <path-to-agent-trace.json>
```

