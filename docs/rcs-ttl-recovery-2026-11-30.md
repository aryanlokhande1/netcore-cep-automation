# RCS TTL Schedule recovery, 30 November 2026

Local engineering verification only. No Netcore execution or runtime provider inference occurred during this correction. Final Preview remains unverified.

## Confirmed evidence and limits

The sealed `outputs/human-assisted/login-whatsapp-e818141199da41ba889c92f57621b618/rcs-attempt-evidence.json`, independent attempt `a6d77b7c-1ad4-475d-85c2-bd0e3636ca06`, records verified Setup, Audience and Content. Schedule `e176` records successful composed Send later. `e178`, `e180`, `e182` and `e184` independently report selected Send later, readiness (after five seconds), a selected Specific date and time TTL mode, and `CONTROL_MISSING` for the TTL configuration candidate. `e186` fails the approved schedule field with `RCS_TTL_CONTROL_MISSING`, before calendar dispatch. `e187` requests accessibility TTL observation; `e189` reports `owned_ttl_dom` and `e190` reports success, although that branch previously skipped accessibility. `e195` and `e207` record started schedule calls without corresponding rejected-result events. Final failure is `RCS_SCHEDULE_REPEATED_REJECTED_CALL`, recognition ownership, retry_safe=true and dispatch_uncertain=false.

The trace does not capture the actual expiry element or its complete date/time. It proves a binding/evidence gap, not the live expiry representation. Existing discovery stopped at the first ancestor containing a radio; a local Chromium fixture reproduces `CONTROL_MISSING` when the heading and radio share a wrapper and the expiry is a sibling. This is a confirmed structural executor defect; the precise live DOM representation is still unknown. A read-only semantic output fixture now retains date-shaped display diagnostics while continuing to block writes without a verified expiry control. Missing, partial or ambiguous expiry remains unresolved. No date, time or duration is inferred from help text.

## Scoped changes and contract

| Operation | Accepted behavior and retained gate |
| --- | --- |
| `observe_rcs`, Schedule, DOM/accessibility TTL focus | Bounded discovery chooses the smallest complete owner beneath TTL, without crossing When to send, Summary, form or page roots. Conventional combined controls and exactly one native date plus one native time are supported. Mode and full expiry must remain unchanged. |
| Semantic TTL display diagnostics | Inspect bounded owned output/time/textbox/button/leaf-text candidates. Retain only date-shaped text and structural metadata. Diagnostics do not establish expiry validity or authorize calendar writes. |
| Accessibility TTL focus | Actually read the current protected accessibility tree, validate the document again and return known semantic cues. DOM ownership and complete independent expiry remain the write gate. |
| `set_rcs_field(schedule)` | Still requires verified Send later and the unchanged complete original TTL before the existing calendar procedure. A cached TTL miss can be cleared only after a fresh independent full-TTL verification. |
| Rejected calls | Record the exact arguments and rejection before dispatch, including the terminal repeated-rejection result. Field failures identify the approved field, failed sub-operation and dispatch status. |
| Next operation guidance | Unverified TTL recommends an untried DOM TTL observation, then an untried accessibility TTL observation, then no next action. It does not recommend repeatedly setting schedule while TTL remains unresolved. |
| Autonomous handoffs | Schedule and transition operator assistance stop before opening OperatorConsole. Pending outcomes retain uncertain-write ownership. Assisted routes remain separately supported when authorized. |
| Launch lifetime | CampaignTools protection checks an attached launch grant expiry before accessing the browser. Existing independent tab/session protection remains required. |

TTL is read-only in the provider schema. Unsupported TTL mutation, visual TTL focus, cross-stage operations and extra value/dependency arguments remain rejected. Five-second readiness and the calendar implementation are unchanged. The approved payload is unchanged: SHA-256 `d1d6290894497a74f7e370d327a5a2a9146344f056e1583c133362e7f49cc72d`, 1 December 2026, 16:00 Asia/Kolkata, preserve_default TTL. No stable skill, working strategy or historical evidence was rewritten by this correction.

## Verification

The new radio-wrapper and split-date/time regressions failed against the original discovery in actual headed local Chromium (`CONTROL_MISSING` and `CONTROL_AMBIGUOUS`). Final command:

```powershell
$env:RUN_RCS_TTL_FIXTURE='1'
.venv/Scripts/python.exe -m pytest tests/test_rcs_ttl_discovery_recovery.py tests/test_rcs_ttl.py tests/test_rcs_schedule_blocker.py tests/test_rcs_schedule_recovery.py -q --disable-warnings
```

Result: 65 passed in 27.48 seconds. This includes actual accessibility reads, full expiry preservation, readonly diagnostics, date-only refusal, cross-send isolation, Summary/nested ownership, minimum readiness, calendar APPLY/readback, stale binding, operator guards, autonomous assistance suppression, grant expiry, next-operation guidance and prerequisite-specific cache recovery. Each browser fixture requires confirmed process exit, profile removal and transport closure. Python compilation and scoped diff whitespace checks also passed. Fixtures establish local behavior, not tenant compatibility. No live retest occurred; complete live expiry and final Preview remain unverified.

Historical usage for iteration 1 of the named run (the earlier model-usage artifact labels its capture iteration 0): Login Doer 4 requests, 11,738 input / 189 output / 11,927 total tokens (cached 0, reasoning 0); task Doer 24 requests, 75,768 input / 1,980 output / 77,748 total (cached input 41,814, reasoning 1,427, both subsets). The immutable final `.runtime-state/rcs/attempts/a6d77b7c-1ad4-475d-85c2-bd0e3636ca06/review.json` records Teacher 2 requests, 9,332 input / 323 output / 9,655 total tokens (cached input 0, reasoning 254), Teacher elapsed 6.938 seconds and overall elapsed 198.657 seconds. Its two proposals were rejected for citing observations instead of a failed action for the same approved field; the working strategy was unchanged. Combined reported usage is 30 requests, 96,838 input / 2,492 output / 99,330 total tokens, with cached input 41,814 and reasoning 1,681 already included as subsets.

The `model-usage.json` and diagnostic `teacher-review.json` artifacts were captured before post-cleanup Teacher execution and therefore their NOT_INVOKED_DIAGNOSTIC_ONLY marker is stale for final Teacher accounting. Its 28 provider-dispatch-ready requests describe that earlier Login/task capture; they must not be added to the 30 final requests. The final immutable `outcome.json` independently confirms CLOSED_AND_PROFILE_REMOVED and browser elapsed 191.312 seconds; Campaign Doer elapsed is 103.734 seconds. Resource evidence marked NOT_CAPTURED is not a cleanup receipt. These are historical figures, not new inference. Current correction used no runtime Login/Doer/Teacher provider requests.
