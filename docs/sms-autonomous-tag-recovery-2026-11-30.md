# SMS autonomous launch and distinct tag recovery, 30 November 2026

## Authorization and validation level

Scoped local engineering only. No live Netcore session or runtime provider inference was performed. Preserve payload SHA-256 `aeebe367b8c3ab4ea5e0b304725886ddfb5abc67ef32c4374cbe0aee46f72b7a`, 1 December 2026 16:00 Asia/Kolkata. This report supplements `sms-tag-resolution-2026-11-30.md`; it does not replace its prior corrections or evidence.

## Confirmed historical path

Run `536f4bf7e47a4fd0b117c93b2bc6d69c`, attempt `00a8e4a4-6013-4b43-8061-cf6e091a9954`, failed safely at Setup. The campaign-name mutation dispatched and independently verified; tag selection did not dispatch. Its original `agent-trace.json` records these suffixes:

| Event | Actual result |
| --- | --- |
| 790 | `set_sms_field(tag)` invoked |
| 1246 | `SMS_TAG_OWNED_EXISTING_OPTION_UNVERIFIED`; owned popup true, exact option false, exact action count zero, selected chip count zero |
| 1255 / 1434 | Tag inspection; `scoped_dom_exact_add=false`, exact option false |
| 1443 | Popup view invoked |
| 1520 | Same tag set operation repeated; distinct selection method was required |
| 1549 / 1728 | Repeated inspection retained the unresolved predicates |
| 1737 | Repeated popup view |
| 1809 | Six unchanged calls; `SMS_STUCK_NO_MEANINGFUL_PROGRESS` |

Neither `select_sms_tag_dom` nor `click_sms_tag_add` was invoked. Both were available in Setup's provider/MCP catalog. These shortcuts accept no opaque browser reference (visual click instead requires its own fresh crop ID and coordinates). The generic prompt's actionable-reference instruction and an undifferentiated blocked-result operations list did not make this difference clear. The working strategy contained Audience and Content lessons, with no Setup recovery. Inspection did not establish the exact DOM Add target, and the protected crop did not establish an approved-label plus hit. Thus availability did not establish selection eligibility. The record does not prove a usable hidden target or justify an invented selector/coordinate.

The historical Teacher classified the missing target evidence `UI_EVIDENCE_GAP`. That remains an honest limit on live target recognition. A separate confirmed controller/contract contradiction was that a safe distinct binding attempt existed but could be bypassed by repeated inspection until the unchanged-call stop.

## Minimal implementation

* `modules/sms/executor.py:2176`: a safe owned-option miss now offers `next_operation=select_sms_tag_dom` only after fresh observation of an owned searched popup with zero chips. It explicitly describes this as a distinct predispatch binding attempt, not an eligible selection. The operation clears its pending recovery state and reports the actual failed DOM predicate before any dispatch. Its exact case-sensitive existing label, distinct plus, protected identity, claim-before-write and independent chip readback remain required.
* `modules/sms/workflow.py:98,116,154`: the current independent state and existing provider `tool_choice` mechanism require that one supported attempt before another observation loop. It is suppressed outside Setup, after the DOM method was attempted, on terminal/stop state, and after independent tag verification. The Doer still invokes the tool; LangGraph performs no normal campaign interaction. No extra retry or observation budget was added. A second failed valid method retains the existing bounded stop.
* Setup provider descriptions and prompt explain that the tag shortcut needs no opaque browser reference. Visual selection still requires an actual exact approved-label plus and fresh owned screenshot/hit-test evidence; unavailable visual evidence never authorizes a click.
* `modules/sms/preflight.py:224`: autonomous payload authorization consumes the exact browser/binding/digest/attempt launch grant and records `SESSION_BOUND_LAUNCH_GRANT` without opening the payload console. Missing grants or incompatible diagnostic scope fail closed. The protected document is checked before and after authorization.
* `modules/sms/workflow.py:835,926` and `modules/sms/executor.py:851`: attach the launch grant before the first protected check, enforce expiry on every subsequent protected action, and suppress field-assistance consoles for autonomous runs. Authentication status remains separate from operator confirmation.
* `modules/sms/workflow.py:1130` and `modules/sms/skill.py:491`: iteration/graduation gates retain operator-confirmed acceptance and additionally accept `AUTHENTICATED_AND_VERIFIED` only with `authentication_verified=true`. Historical read-only reconciliation's operator-only receipt requirement is preserved.

The preceding uncommitted tag identity, exact chip readback, gallery and Schedule changes were preserved. No stable skill, working strategy, payload, budget or historical evidence was rewritten by this scoped SMS work.

## Independent draft eligibility correction

Read-only launcher preparation initially rejected the latest historical attempt because `historical_link` accepted only observer `SMS_WRITE_READBACK_MISMATCH`, even for renewed-grant attempts ending in a sealed safe predispatch tag miss.

`modules/sms/eligibility.py:60` retains the observer-stop isolation and requires full outcome/seal/evidence failure equality. The additional new-grant path requires exactly safe recognition `SMS_STUCK_NO_MEANINGFUL_PROGRESS` in Setup with predicate `SMS_TAG_OWNED_EXISTING_OPTION_UNVERIFIED`, matching complete captured failure and fingerprint, `dispatch=false`, an execution list with no unsafe/dispatched tag mutation, and all original exact digest, attempt identity, approval, seal hash and confirmed cleanup predicates. It does not settle the prior campaign-name claim. Matching claim and reservation stems are now discovered from the union of both file types; an orphan claim cannot be ignored. Security, missing outcomes, mismatched failures or seals, uncertain tag dispatch, missing pairs, wrong payloads and unconfirmed cleanup remain blocked. Future successful Preview receipts remain outside this historical-stop isolation and currently fail closed rather than granting an unreviewed continuation exception.

The actual PowerShell command `powershell -NoProfile -File scripts/run-sms.ps1 -Autonomous -AttemptId 9f236aa6-4e21-4e3d-852e-2ebcf6059640` subsequently returned `SMS_CHECK_PASSED`, `attempt_reserved=false`, `live_execution=NOT_EXECUTED`, `provider_inference=NOT_EXECUTED`. Source inspection established that without `-Run`, the launcher appends `--check-only` and adds no live/inference authorization. An initial combined edit/test/launcher request was rejected by automatic review over possible live execution; no part of that rejected command ran. The same read-only command was accepted after presenting this concrete gate evidence. The UUID remains available; this check is not execution authorization or live compatibility proof.

## Verification and limitations

* Final focused offline command: `.venv/Scripts/python.exe -m pytest tests/test_sms_tag_recovery_contract.py tests/test_sms_schedule_renewal.py tests/test_sms_review.py tests/test_sms_schedule_contract.py -q`: **49 passed, 4 browser cases skipped**.
* Actual local headed Chromium, `RUN_RCS_TTL_FIXTURE=1` and installed Chrome: `tests/test_sms_tag_evidence.py`: **20 passed**, covering exact target variants, delayed/disappearing chips, search-only/substring rejection, DOM, protected MCP and visual paths. Fixture cleanup completed.
* New real-Chromium tests in `test_sms_tag_recovery_contract.py` cover the safe owned-option miss followed by exactly one DOM selection and independent tag readback, plus a missing-plus case with zero selection dispatches and the existing bounded safe stop.
* `RUN_SMS_DOM_FIXTURE=1` gallery/schedule/tag-contract set: **25 passed, 14 skipped** (the tag fixture requires the separate RCS TTL flag, then was run explicitly above). Gallery preservation and exact nested chip readback were checked. These counts overlap and must not be summed as unique coverage.
* Full six-case model/Chromium workflow harness returned six failures, initially wrapped `MODEL_OR_CONTROLLER_EXCEPTION`. An isolated `owned` diagnostic reproduced `SMS_STUCK_NO_MEANINGFUL_PROGRESS` with the new `required_tag_operation` disabled. The synthetic model derives plan position from `len(previous ToolMessage)` while middleware intentionally retains two exchanges: diagnostic calls 3 through 8 saw only `[set_sms_field,set_sms_field]`, so the fixture repeatedly chose plan item 2. This proves the isolated owned failure is independent of the new required tag attempt. It does not diagnose all six earlier failures or establish a full baseline comparison. Production context truncation and unrelated fixture behavior were not changed.
* Additional preflight run: **8 failed, 24 passed, 1 skipped, 4 deselected**, with stale date expectations and fixtures missing `schedule_datetime`/mock signatures. Additional phase2/review run: **10 failed, 60 passed, 2 skipped**, including old CLI handoff/date/mock assumptions. These remain reported failures; no broad fixture repair or security weakening was undertaken. Final focused checks above pass.

Live outcome remains unverified. The latest historical run independently verified only campaign_name; tag remained false and Audience/Content/Schedule/Preview were not reached. Historical elapsed time was **112.641 seconds**, owner recognition for the terminal stop, cleanup `CLOSED_AND_PROFILE_REMOVED` with confirmed process/profile/transport receipt. This session's loopback fixtures establish local executor behavior, not tenant/provider compatibility or a successful live Preview.

Historical actual provider usage from the run's `batch_provider_usage` (one iteration): Login Doer **4 requests, 11,730 input / 181 output / 11,911 total**; task Doer **9 requests, 59,575 / 335 / 59,910**, including 30,410 cached input and 168 reasoning tokens; Teacher **1 request, 14,699 / 1,291 / 15,990**, including 688 reasoning tokens. Cached/reasoning figures are included subsets, not additional totals. This local engineering task made no Netcore runtime provider requests; Codex session usage is unavailable here.
