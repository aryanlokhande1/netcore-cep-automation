# SMS tag resolution implementation plan

**Goal:** Correct confirmed SMS tag contract/evidence defects and prepare a fresh operator attempt; do not claim an established live root cause.

**Architecture:** Reuse the existing continuous Doer, protected snapshots, SMS tag helpers, Observer and captured Teacher packet. Keep changes SMS-specific, retain uncertain-write stops, and preserve payload and historical state.

**Spec:** Operator mission attachment, 30 November 2026; repository AGENTS.md.

## Constraints and review focus

- No live Netcore or paid provider execution; no publish/send; no payload changes.
- Same option-row representation exists in failed and successful live runs. A glyph target correction is locally testable, not proof of the live cause.
- Preserve exact owned chip readback, protected-session gates and claim-before-selection.
- Capture must remain bounded, sanitized, read-only and useful after unsafe selection.
- DOM/visual alternatives require owned searched popups; Setup has no supported keyboard path.

## Task 1: Tag targeting and causal evidence

- [x] Add a real Chromium glyph-only click regression using the existing workflow fixture; run it before implementation.
- [x] Align SMS-only option targeting with the existing DOM plus-target rule; leave shared WhatsApp helpers unchanged.
- [x] Retain sanitized protected tag state before dispatch and during tag readback, including exact target identity/shape, query/popup/chip predicates and dispatch classification. Use a bounded predicate deadline for tag readback; retain other field behavior.
- [x] Allow protected controller tag diagnostics after unsafe mismatch; retain terminal unsafe result. Preserve actual failing field separately from earliest currently unresolved field and deliver diagnostics to Teacher.
- [x] Test unsafe capture, Teacher retention, exact chip rejection, and transient selected-state behavior.

## Task 2: Verification and operator preparation

- [x] Run focused SMS contract/readback/review/eligibility tests plus actual local Chromium tag, gallery and Schedule checks.
- [x] Verify imports, tool schemas/signatures, exact payload hash and actual PowerShell check-only eligibility without consuming an attempt UUID.
- [x] Obtain independent critical diff review and resolve material findings.
- [x] Record findings, validation limits and operator command in implementation status and a concise engineering report. Preserve all historical evidence.

Verification: 68 passed/two skipped in the final focused run; actual MCP/visual checks additionally exercised. Original HEAD and current broader focused suites have identical 24 failing nodes (75 passes/four skips). No broad suite or live Netcore run was authorized or claimed. Independent review found security-stop suppression, causal-checkpoint eviction and actual-field attribution gaps; corrected and covered by focused regressions. The obsolete full-workflow synthetic scenario harness remains deferred. No commit, branch merge or historical record rewrite was performed.

Native implementation in this session is authorized by the mission's instruction to proceed independently. No additional design approval or branch integration is requested.
