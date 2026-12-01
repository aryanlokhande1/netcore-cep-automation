# Autonomous campaign Login and launch authorization, 30 November 2026

## Scope and evidence

This implementation adds an explicitly selected autonomous mode to the existing SMS and RCS launchers and shared Login lifecycle. It retains the normal Login Doer, approved Login skill, trusted credential broker, one-submission latch, fresh owned headed browser, protected tabs and origin/security checks. WhatsApp retains its established manual and separately reviewed independent authentication modes; this is not a complete WhatsApp migration.

The inspected historical successful SMS trace `031361e34d684b5a9cab37caa13d782f` records a single Login submission followed by `OPERATOR_CONFIRMED`, with `authentication_verified=false`. Its dashboard and tenant artifacts do not establish independent authentication. A bounded scan of historical sanitized `dashboard-candidates.json` artifacts found no nonempty candidates. No historical dashboard label, selector, logout control or authenticated endpoint was invented.

Automatic approval review rejected inspection of a Login-capture JSON beneath `credentials/`, because that file could contain prohibited authentication artifacts. Investigation continued using sanitized output and source evidence; that rejected access was not bypassed and is not needed by this implementation.

## Contract

`modules/login/autonomous.py` defines `CampaignLaunchGrant.from_args(args, channel=..., digest=..., attempt_id=...)`. Autonomous live entry requires `autonomous_campaign`, explicit live and inference authorization, acceptance of possible test drafts, the approved exact SHA-256, tenant `bajajfinservmarket`, a UUID and a timezone-aware unexpired launch expiry. Scope is `THROUGH_VERIFIED_PREVIEW`; existing channel rules determine the authorized final Preview transition. Claim reservation, reconciliation, same-name locks and uncertain-write handling remain channel-owned.

After independent Login proof, `await grant.bind(browser, binding)` pins the actual browser and protected dashboard tab. `await grant.require(browser, binding, digest, attempt_id)` verifies expiry and exact owner/payload/attempt. The shared callback receives `launch_grant` and `autonomous_campaign`. Each iteration needs its own validated grant and fresh browser. Expiry is checked before Login model turns and submission, through the existing browser budget checks before broker writes, before authentication observations and before campaign authorization consumption. Channel executors retain their action-boundary checks.

The new authentication capability requires two stable observations of the protected HTTPS dashboard document at `tprappin2r.netcoresmartech.com/bajajfinservmarket/admin/index.php/campaign/unified`. Each observation requires an actually visible exact tenant label outside credential forms, one semantic main/application shell, a native actionable control, and a visible same-tenant navigation link. Native accessibility evidence independently corroborates the exact tenant and the actual backend node identities of the shell and navigation. Existing visibility predicates are reused. Semantic-root/element bounds fail closed when coverage is truncated. Current protected SDK/CDP document identity and security checks surround both samples. Rejection, expiry, restriction, challenge, incomplete landmarks or changing document identity stop precisely; a URL transition alone never proves authentication.

This separate capability records `AUTHENTICATED_AND_VERIFIED`, `authentication_verified=true` and `PROTECTED_SEMANTIC_DOM_AX`. It does not create a fake evidence file, set a fabricated reviewed `EvidenceConfig`, or weaken the pre-existing independent resource-contract verifier. Positive compatibility with the actual Netcore dashboard remains unverified: an authorized live attempt must supply the actual compound landmarks, otherwise it stops with the failed predicates.

## Commands

Default launcher behavior remains check-only. Autonomous mode is opt-in. Omit `-Autonomous` to preserve manual checkpoints. These examples are operator commands, not executions performed by Codex:

```powershell
./scripts/run-sms.ps1 -Run -Autonomous -AcceptTestDrafts -AttemptId <fresh-UUID>
./scripts/run-rcs.ps1 -Run -Autonomous -AcceptTestDrafts -IndependentAttempts -AttemptId <fresh-UUID>
```

Both launchers accept `-GrantExpiresAt <timezone-aware-ISO>`; when omitted they produce an expiry 15 minutes after launch. The CLI fields are `--autonomous-campaign --launch-tenant bajajfinservmarket --launch-expires-at <ISO>`, alongside the existing exact digest, live/inference, draft-acceptance and per-attempt UUID arguments. SMS additionally exposes `--accept-test-drafts` to bind its launch acceptance explicitly.

Both actual PowerShell check-only commands passed with `-Autonomous`: SMS UUID `89436f71-4bc4-4a54-a34e-7870165e2cdf`, RCS UUID `d2d68158-ed6d-4e8a-b576-18f404d51ce0` with `-IndependentAttempts`. Neither check reserved the UUID or ran Netcore/provider inference. Exact payload digests remain SMS `aeebe367b8c3ab4ea5e0b304725886ddfb5abc67ef32c4374cbe0aee46f72b7a` and RCS `d1d6290894497a74f7e370d327a5a2a9146344f056e1583c133362e7f49cc72d`.

## Verification level

`tests/test_autonomous_campaign_login.py` passed 19 tests, covering missing authority, expiry, digest/tenant/UUID/channel mismatch, unbound/cross-browser/cross-attempt grants, conjunctive landmarks, full capability positive/negative cases, native backend mismatch and document changes. Its actual headed local Chromium case executes the complete DOM/native AX observation helper and confirms browser cleanup; missing tenant fails. This establishes local browser behavior only.

`tests/test_supervised_sms_login_handoff.py` passed 21 tests with one environment-dependent skip. New graph cases verify autonomous success and insufficient proof with noninteractive stdin and no terminal Login checkpoint. These graph routing cases use controlled proof doubles; the distinct actual Chromium helper test verifies real DOM/native AX behavior. Existing manual and security scenarios remain covered. The earlier combined autonomous/supervised/WhatsApp compatibility selection passed 46 tests with one skip before the later added expiry/native helper cases.

Final consolidated focused verification is recorded in the parent engineering report. No live Netcore execution or runtime paid Login/Campaign Doer/Teacher inference occurred. There are no live verified campaign fields or Preview outcome from this engineering change. Local test-browser cleanup was independently confirmed. Model usage from runtime providers is not claimed from configured limits; no live provider requests were made by these commands.

Changed shared files: `app/cli.py`, `browser/stagehand_client.py`, `modules/login/autonomous.py`, `modules/whatsapp/login_handoff.py`, `modules/whatsapp/workflow.py`, `scripts/run-sms.ps1`, `scripts/run-rcs.ps1`, `tests/test_autonomous_campaign_login.py`, `tests/test_supervised_sms_login_handoff.py`. Channel-specific grant consumption and assistance suppression are documented separately by their owning implementations.

Final shared focused command:

```powershell
.venv/Scripts/python.exe -m pytest tests/test_autonomous_campaign_login.py tests/test_supervised_sms_login_handoff.py tests/test_whatsapp_operator_confirmed.py tests/test_human_assisted_graph.py tests/test_baseline_login_handoff.py tests/test_real_baseline_login_handoff.py -q
```

Result: **99 passed, 2 skipped in 17.49 seconds**. `git diff --check` passed. Compilation of the changed shared Python files passed. Skips do not establish live compatibility.
