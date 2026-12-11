# SMS tag investigation and operator execution preparation

Validation level: implemented and locally checked, **not live Netcore verified**.
The 30 November mission authorizes this SMS repair after the earlier RCS work.
No Netcore launch, runtime provider inference, payload edit, publication or send occurred.

## Live findings and unresolved cause

Latest run: `6a0bcbab10c24f3699b19190d2ca6233`, independent attempt
`191eb91b-4aa0-4128-af1b-0cc1be170e19`. Evidence remains in
`outputs/human-assisted/login-whatsapp-6a0bcbab10c24f3699b19190d2ca6233/`.
Its sealed evidence SHA-256 is
`bcdb6ccc1de2a1cd1d3ef82b1a28ff010a3fa893b89a0f6165d92bcfc737d614`.

| Requested causal fact | Retained live evidence |
| --- | --- |
| Picker opened | Yes: preparation event `:913`, later expanded owned popup. |
| Approved search reached correct input | Search event `:1079`; options narrowed from 1,160 to 24. Raw/exact query readback was not retained in the old diagnostic checks. Source requires exact query before selection. |
| Exact existing option identified | Yes, `:1128`: exact label, visible owned existing action. |
| Actual clicked element | Bound target was a `MAT-OPTION` row. The actual native event target/hit position was not captured. |
| Distinct plus required | Unknown. Option had exact SPAN label, MAT-ICON add marker, no separate button. The same row-target representation also succeeded historically. |
| Application registered selection | Not established. Popup closed; retained postfailure state has zero selected chips. |
| Chip appeared | No retained observation of a chip. Transient appearance is unknown. |
| Chip disappeared on rerender | Unknown; old evidence has no transient history. |
| Observer missed a successful selection | Not established; no retained selected-value evidence supports that claim. |
| Preparation misclassified as selection mutation | No evidence of this in the run. Open/search were preparation; selection dispatched at `:1261` with `TAG_SELECTION_PERSISTENCE_UNVERIFIED`. |

At `:1334`, the popup was absent, combobox collapsed and selected chip count zero.
The operation failed after 5.422 seconds, before Audience. Teacher reported
`UI_EVIDENCE_GAP` and `UNSAFE_ATTEMPT_ANALYSIS_ONLY`; no strategy was installed.
The privacy-checked retained PNG was almost completely black and cannot resolve
these questions. No historical source diff is available: all three compared runs
record `NOT_CAPTURED_BASELINE_UNAVAILABLE`.

| Historical run | Comparison |
| --- | --- |
| `031361e34d684b5a9cab37caa13d782f` | Same row/plus shape at `:1120`; tag executed `:1266`, independently verified `:1290`; reached Content and later stopped at template-search handoff refusal. |
| `a6ac3480687d4822a13564f5f4094346` | Same shape at `:1142`; selection dispatched `:1275`, followed by the same mismatch. |
| Latest | Same composed procedure and representation, followed by mismatch. |

Consequently, neither row targeting nor settling time is an established live root
cause. Row-versus-child targeting is a confirmed implementation inconsistency
and a locally reproduced failure mode, not an explanation proven for Netcore.

## Corrections

- SMS option selection now uses the distinct plus glyph when its inferred action
  owner is the whole option row, matching the existing SMS DOM alternative.
  Plain native Material options and explicit button children remain supported.
  Actual input and click events still use installed Stagehand locator methods.
  Shared WhatsApp chip helpers are unchanged.
- Before selection, protected diagnostics retain approved-query, ownership,
  option/chip predicates and the bound target's structure/native identity.
  A passive, bounded widget observer records up to 16 distinct chip/popup states
  and two trusted native click identities/coordinates. It neither synthesizes
  events nor changes application state. It records comparisons rather than raw
  labels, input values or unrelated page text. Listeners are removed on closure.
- Tag readback now uses a five-second elapsed predicate window and requires two
  successive exact selected-state observations. Search text remains insufficient;
  substring, multiple-chip and ambiguous-label state remain rejected. Other field
  settling and the existing Schedule readiness window are unchanged. The real
  widget's timing remains a live uncertainty.
- One fresh retry is available after a recognized safe pre-dispatch tag binding
  miss. Results include dispatch status, failed predicate, current field state
  and supported recovery. A current exact approved query can be rebound after
  input replacement without requiring the obsolete native-node tuple. Actual
  selection uncertainty remains terminal; protected context loss stays unsafe.
  Valid alternative selection attempts retain the existing distinct-method bound.
- Unsafe mutation status no longer suppresses protected controller tag diagnosis.
  Pending transient diagnostics are drained before sealing, even when click
  execution itself failed. Actual failed tag operation/sub-operation is retained
  separately from the terminal observation's earliest unresolved field. A previous
  safe blocker cannot replace the actual unsafe failure predicate.
- Teacher's existing captured packet admits and prioritizes causal tag checkpoints
  under event/token pressure. Security failures propagate through diagnostic
  cleanup. No Teacher strategy was generated or promoted by this engineering task.

The existing tool catalog/signatures are retained. The tag DOM shortcut takes no
arguments; visual selection requires its current screenshot ID and crop
coordinates. Both still require an owned searched popup and zero selected chips.
Setup does not expose keyboard/pointer recovery; arbitrary keyboard recovery is
not an available alternative. Controller read-only capture remains available
after terminal mutation; Doer writes remain blocked.

## Verification and limits

Final focused run: **68 passed, two skipped**, in 100.12 seconds. Two additional
checks exercise actual MCP tag dispatch/schema rejection and protected visual
tag recovery. The exact commands/results are retained in
`outputs/engineering/sms-tag-final-tests.txt` and the session tool trace.

Regression tests first exposed skipped unsafe diagnostics, lost Teacher events,
glyph-only click failure and rejection of independently present approved search
after rebinding. The final focused tests cover native/Material/glyph/button/DOM
selection, delayed and disappearing chips, search-only and substring rejection,
safe rebinding, claims, unsafe stops, protected cleanup, Teacher retention and
failure attribution, plus preserved gallery and payload calendar behavior.

The wider focused suite produced **24 failures, 75 passes, four skips** both with
the changed modules and with original HEAD module sources. Failure node sets are
identical. Existing fixture defects include outdated schedule mocks, incomplete
executor doubles and historical preflight/strategy expectations. Exact node names
and details are saved in `outputs/engineering/sms-tag-current-tests.txt` and
`sms-tag-baseline-tests.txt`. No tests or integrity policies were removed to make
these checks pass. The old full-workflow synthetic model additionally counts the
trimmed prompt history as its scenario index; it repeated an already-verified tag.
That harness was left unchanged; it does not establish current full-flow coverage.

Imports, AST, 16 registered shortcut schemas and tag handler signatures were
checked. Context7 had no indexed Stagehand 4.4.0 documentation, so the installed
4.4.0 `locator.py`/`page.py` methods and actual local Chromium were checked directly.
Local fixtures establish implementation behavior only. Audience/Content tenant
compatibility, the revised tag target and complete Preview require the operator's
next live execution. Local browser fixtures require confirmed owned process,
profile and transport cleanup.

## Payload, eligibility and next command

Approved payload remains **639 bytes**, SHA-256
`aeebe367b8c3ab4ea5e0b304725886ddfb5abc67ef32c4374cbe0aee46f72b7a`,
scheduled for **1 December 2026, 16:00 Asia/Kolkata**. No automatic renewal.

Actual launcher check-only passed with unused UUID
`a58bd91a-f3a8-4cfa-a6f6-4cb75e4aa110` and reported
`SMS_CHECK_PASSED`, `attempt_reserved:false`, live/inference `NOT_EXECUTED`.
The immediate pre/post check-only comparison retained identical hashes for all
144 checked historical safety/evidence files; no new safety file was created.
Final check-only passed again. A whole-set comparison across subsequent tests is
unavailable because that initial snapshot was not persisted; the named predecessor's
five reported hashes still matched, and final eligibility rechecked historical
evidence/cleanup agreement. Historical uncertainty remains `reconciled:false`.
The reviewed independent-test exception validates evidence/cleanup and retains
historical records and the same-name lock; it does not claim absence of drafts.

Run from the repository root in interactive PowerShell:

```powershell
.\scripts\run-sms.ps1 -Run -AcceptTestDrafts -AttemptId ([guid]::NewGuid())
```

Prerequisites: an unused eligible UUID, no same-name concurrent run, intact
historical evidence/cleanup agreement, schedule still future, and the existing
session-bound Login/tenant and exact payload approval checkpoints. This authorizes
only the existing Preview scope. Never publish, activate or send.

## Usage, ownership and deferred work

Latest historical iteration 1 took 62.594 seconds; campaign name was verified,
tag was not, and cleanup was `CLOSED_AND_PROFILE_REMOVED`. Root-cause ownership
of the live selection failure remains unresolved. The evidence suppression and
target inconsistency are deterministic implementation defects, not demonstrated
model reasoning failures.

| Historical role | Requests | Input | Output | Total | Cached subset | Reasoning subset |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Login Doer | 4 | 11,734 | 185 | 11,919 | 0 | 0 |
| Campaign Doer | 4 | 17,974 | 89 | 18,063 | 8,890 | 13 |
| Teacher | 1 | 13,313 | 894 | 14,207 | 0 | 464 |
| Total | 9 | 43,021 | 1,168 | 44,189 | 8,890 | 477 |

No runtime provider requests occurred during this engineering session. Codex
session token usage is unavailable from the exposed tools. Synthetic tests and
configured runtime limits are not billed-provider usage.

Defer fundamental cross-channel Doer–Teacher redesign, whole-suite fixture repair,
generalized operator/keyboard capabilities, strategy graduation and stable skill
promotion. Preserve the continuous Doer, graph lifecycle, budgets, permissions,
Login, RCS and WhatsApp behavior. Developer-written corrections are not autonomous
Teacher learning.

Changed files: `modules/sms/executor.py`, `modules/sms/tags.py`,
`modules/sms/workflow.py`, `modules/sms/review.py`,
`tests/test_sms_tag_evidence.py`, `tests/test_sms_workflow.py` (glyph fixture only),
`docs/IMPLEMENTATION_STATUS.md`, this report and
`docs/superpowers/plans/2026-11-30-sms-tag-resolution.md`.
