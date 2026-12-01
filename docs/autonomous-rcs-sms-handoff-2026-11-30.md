# Autonomous execution and channel recovery handoff

Engineering assignment 2, 30 November 2026. No live Netcore execution or runtime paid inference was launched. Existing uncommitted SMS corrections were retained. This report distinguishes saved live evidence from local checks; autonomous Login, RCS Preview, SMS Preview and cross-run learning are not live-proven.

## Login and launch authorization

`modules/login/autonomous.py` implements a separate compound authentication capability. It requires the exact HTTPS protected host and `/bajajfinservmarket/admin/index.php/campaign/unified`, current owned protected tab/document, security-negative checks, a visible exact tenant outside a form, a semantic application shell with actionable native controls and tenant-scoped navigation, and matching accessibility evidence. Native backend node IDs correlate shell/navigation DOM and AX observations. Two samples must preserve the document. It does not manufacture `EvidenceConfig`, replay endpoints, or treat URL/settling as authentication. The existing reviewed-resource capability remains intact.

Sanitized recent historical `dashboard-candidates.json` and `tenant-evidence.json` are `NOT_CAPTURED`; their Login receipt is `OPERATOR_CONFIRMED`, `authentication_verified=false`. These records do not prove the new landmark predicate fits the tenant. Local headed Chromium proves the implementation contract only. Missing actual live landmarks cause `AUTONOMOUS_AUTHENTICATION_LANDMARKS_INSUFFICIENT` with named failed predicates.

Selecting `-Autonomous` replaces the shared Login confirmation and SMS payload prompt with the explicit launch grant. RCS already used its digest-based payload authorization; its Login checkpoint is now bypassed only after independent proof. Grants require exact payload bytes/digest, channel, expected tenant, independent attempt UUID, live/inference authorization, test-draft acceptance and timezone-aware expiry. They bind the original protected browser/tab before campaign entry. The browser action budget, Login submission boundary and channel protection enforce expiry. The launchers create a 15-minute grant unless `-GrantExpiresAt` is supplied; an existing grant is never renewed within execution. Payload schedule expiry remains separate.

Autonomous mode cannot open normal field-assistance consoles. Diagnostic/supervised modes remain selectable by omitting `-Autonomous`. MFA/CAPTCHA/challenges, rejection, access denial, wrong tenant, incomplete proof, lost ownership/transport, expiry, unsafe writes and recovery exhaustion stop safely. Manual authentication challenges require a separately selected human workflow; they are never bypassed. Campaign operations end at independently verified Preview; no publication/delivery actions are authorized.

## Channel findings

- **RCS saved run `e818141199da41ba889c92f57621b618`:** Setup/Audience/Content and Send later verified. The TTL recognizer stopped at a radio-containing wrapper, missing a possible sibling expiry. Local reproduction confirmed that structural defect. Discovery now seeks a complete bounded TTL owner, supports a complete native date/time pair, and retains read-only semantic display diagnostics. The saved trace never captured a complete actual expiry, so application-specific TTL recognition remains unverified. DOM and actual AX TTL observations are available; recommendations stop repeating schedule while TTL is unresolved. The existing five-second readiness/calendar remains. See [RCS evidence and verification](rcs-ttl-recovery-2026-11-30.md).
- **SMS saved run `536f4bf7e47a4fd0b117c93b2bc6d69c`:** Campaign name verified; tag selection was not dispatched. The owned searched popup had zero chips, no verified exact option/add target and `scoped_dom_exact_add=false`. DOM and visual alternatives were exposed but unused. General reference guidance contradicted the no-reference DOM shortcut and failure results did not distinguish its safe availability. A bounded safe miss now recommends one distinct DOM binding attempt through existing middleware. It still requires the actual exact approved label/plus and independent chip readback before success. No speculative selector was added and no tag is created. See [SMS recovery evidence](sms-autonomous-tag-recovery-2026-11-30.md).

RCS Teacher packets now retain actual failed field/sub-operation/dispatch rather than a later observation. Citation validation requires the same field action and relevant focus; a failed unrelated observation cannot exhaust another recovery. `CODE_FIX_REQUIRED` cannot install executable guidance via the successful-procedure branch. Invalid calls remain bounded but do not count as meaningful recovery. No runtime skill/strategy promotion or forced Teacher update occurred.

## Changed boundaries

Shared changes: `app/cli.py`, `browser/stagehand_client.py`, `modules/login/autonomous.py`, `modules/whatsapp/login_handoff.py`, `modules/whatsapp/workflow.py`, both PowerShell launchers. RCS: `surface.py`, `tools.py`, `schedule_recovery.py`, `workflow.py`. SMS: `preflight.py`, `executor.py`, `workflow.py`, `eligibility.py`, retaining preceding changes in `tags.py` and `review.py`. Focused tests, architecture/decision/status/contract amendments and diagnostic reports accompany the implementation. Payloads and package pins are unchanged.

WhatsApp retains its previous manual/operator-confirmed and reviewed independent modes. A future autonomous WhatsApp integration needs its own reviewed payload grant, persistence/reconciliation policy, stage-adapter changes and channel acceptance; this assignment did not migrate it.

## Operator commands

Run from the repository root; these commands were **prepared, not executed with `-Run`**:

```powershell
.\scripts\run-rcs.ps1 -Run -Autonomous -AcceptTestDrafts -IndependentAttempts -AttemptId '59c84d93-0aab-4507-8a90-94b8b1a88302'
.\scripts\run-sms.ps1 -Run -Autonomous -AcceptTestDrafts -AttemptId '9f236aa6-4e21-4e3d-852e-2ebcf6059640'
```

Omit `-Run` for the read-only eligibility checks. Each UUID remains single-use; check-only does not reserve it. Eligibility must still pass at launch, and the schedule cannot be renewed automatically. Both files retain 1 December 2026, 16:00 Asia/Kolkata:

| Channel | Exact approved SHA-256 |
| --- | --- |
| RCS | `d1d6290894497a74f7e370d327a5a2a9146344f056e1583c133362e7f49cc72d` |
| SMS | `aeebe367b8c3ab4ea5e0b304725886ddfb5abc67ef32c4374cbe0aee46f72b7a` |

## Runtime and evidence accounting

Installed: Python 3.11.6; Deep Agents 0.7.34; LangGraph 1.2.20; Stagehand 4.4.0; MCP 1.30.0; LangChain 1.4.9/core 1.7.6/OpenAI integration 1.7.4; OpenAI 3.46.0; Chromium 156.0.8078.4. Context7 consulted current LangGraph documentation, explicitly unavailable for the exact installed version; no upgrades or dependency changes were made.

The engineering session issued zero repository-runtime Login/Doer/Teacher provider requests. Codex/subagent inference token totals are unavailable here and are not reported as zero. Historical observed usage below uses per-role totals; cached and reasoning tokens are subsets, never added again.

| Saved run / role | Requests | Input | Output | Total | Cached input | Reasoning |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| SMS iteration 1 / Login | 4 | 11730 | 181 | 11911 | 0 | 0 |
| SMS iteration 1 / Campaign | 9 | 59575 | 335 | 59910 | 30410 | 168 |
| SMS iteration 1 / Teacher | 1 | 14699 | 1291 | 15990 | 0 | 688 |
| RCS iteration 0 / Login | 4 | 11738 | 189 | 11927 | 0 | 0 |
| RCS iteration 0 / Campaign | 24 | 75768 | 1980 | 77748 | 41814 | 1427 |
| RCS iteration 0 / Teacher | 2 | 9332 | 323 | 9655 | 0 | 254 |

SMS total: 14 requests, 86004 input/1807 output/87811 total; browser elapsed 112.641 seconds, cleanup `CLOSED_AND_PROFILE_REMOVED`. RCS total: 30 requests, 96838 input/2492 output/99330 total; browser 191.312 seconds, Campaign Doer 103.734 seconds, Teacher 6.938 seconds, overall 198.657 seconds, cleanup `CLOSED_AND_PROFILE_REMOVED`. RCS's final immutable `review.json` contains Teacher usage; its earlier `model-usage.json` was sealed before Teacher and is incomplete for that role. Failure ownership in the saved terminal outcomes is recognition; confirmed local code/contract defects are reported separately.

## Next architecture assignment

1. Unify role/state capability descriptions and prerequisite/recovery recommendations further: tools can be exposed without being executable, and model choice alone does not establish that a valid alternative was tried.
2. Preserve causal field/sub-operation and immutable capture timing throughout every failure packet; final role usage currently spans separate pre-Teacher and post-cleanup records.
3. Distinguish procedural hypothesis, installed strategy, actual exercise and successful transfer. No improvement or cross-run learning can be claimed from these local checks.
4. Fix the model-double integration harness contract separately: a diagnostic case assumes full tool history while middleware retains only recent exchanges. The six broader SMS harness failures are unresolved; do not equate them with live tenant outcomes.
5. Complete live dashboard and full TTL evidence collection on the operator's next authorized attempt. Keep current precise stops if evidence remains incomplete; do not replace them with invented selectors or defaults.
