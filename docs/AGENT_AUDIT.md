# Agent regression audit, 2026-12-16

Every one of the 172 known failures (2026-12-10 to 2026-12-16, the same names throughout) was classified from its
traceback and the source. Evidence is offline only: nothing here was checked against Netcore.

## Classification

| Group | Cause | Tests | On the service path? | What to do |
|---|---|---|---|---|
| A1 | Read old run records that are not on this host: `outputs/`, Teacher replay originals, `scripts/sms-reconcile-25nov.py`, one `credentials/` file | 71 | No | small synthetic fixtures where the rule still matters; retire the rest |
| A2 | Run records only partly present in the mounted outputs volume | 2 | No | same as A1 |
| R1 | Test retired WhatsApp code, which raises `RETIRED_*`, or the removed `whatsapp-setup` command | 28 | No | retire, with approval |
| R2 | Drive `continue_setup` or `run_phase1`, which refuse on their first line | 9 | No | retire, with approval |
| O1 | Fixed SMS dates now in the past (`SMS_SCHEDULE_NOT_IN_FUTURE`) or a pinned payload digest that was renewed | 9 | No: the service takes the schedule from the request | inject the clock and the payload |
| O2 | Test doubles or harness that no longer match current signatures (`content_diagnostic`, `schedule_datetime`, `guard`, `schedule=`) | 23 | Mostly no | update the doubles |
| O3 | Codes, prompts or limits changed on purpose (teardown codes, Teacher output limit 2000, guard snapshot, RCS retry-gate shape) | 13 | One (RCS retry gate), and it fails safe | confirm each change, then update the expectation |
| D1 | Real defect in unused code: diagnostic tool mode looks up `STAGE_FIELDS['diagnostic']` (`KeyError`) | 8 | No: no production caller passes `diagnostic_origin` | guard the lookup or retire the mode |
| S1 | Login session-safety test expected a `query_absent` check | 1 | Yes (login) | **resolved, below** |
| U1 | Cause hidden by a catch-all | 8 | No | **resolved, below** |
| | Missing test packages | 0 | | |
| | Docker, sandbox or display | 0 | | |

Per-test list: kept with the audit working files, not in the repository.

The test container mounts the same named volumes as the fallback worker (`compose.yaml`), so results that read
`outputs/` depend on what live runs left there. Two Chromium tests, which run only when switched on, write diagnostics
there. Run the suite with empty anonymous volumes (as on 2026-12-16) for a stable comparison.

## S1: login session safety and query strings (resolved)

- `human_assisted_session_safety` (`modules/whatsapp/workflow.py`) has never had a `query_absent` predicate. It is
  byte-identical to its first version (`85065db`, 2026-11-20). The test and the eval check that expected it were added in
  the same commit, so the test failed from the start. Nothing removed a restriction.
- Netcore's authenticated pages carry query strings: the live Preview route has the query keys `channel` and `id`
  (`engines/agent/docs/IMPLEMENTATION_STATUS.md`). The same check runs on operator routes. A query rule would block legitimate pages and
  possibly login.
- Allowing a query does not weaken the check:
  - Ownership, origin, tenant path, credential-free URL, fragment, guard health and active page still fail closed.
  - `authentication_grant` is always false. Login still needs the independent verifier (`human_assisted_route`).
  - Only the presence of a query is recorded, never its values.
- Change: the docstring now states this. The test checks that a query is recorded without failing ownership or granting
  authentication. It runs the six fail-closed cases with and without a query. The eval check in
  `evals/local_human_assisted.py` matches.

## U1: the eight hidden failures (resolved)

| Tests | Real exception | Cause | Kind |
|---|---|---|---|
| 5 in `test_sms_working_strategy.py` | `ValidationError` (probe confirmed: both fields missing) | `SMSCampaignReview` requires `preparation` and `efficiency`; the test's Teacher answers had neither. The schema and the test arrived together (`a2515c7`) and never matched. | stale test |
| 2 in `test_teacher_live_repair.py` (rejection) | `KeyError` inside the test's model double (probe), stage `MODEL_EXECUTION` | The double read `events` and `evidence_index_contract` and expected `EVIDENCE_INDEX_OUT_OF_RANGE`; no committed code ever had them. The package uses evidence cards; an unoffered citation is `EVIDENCE_REFERENCE_NOT_OFFERED`. The tests then asserted `teacher_rejected_proposal` and a `teacher_validation_summary`, which no committed version writes on a rejection: the summary exists only for an accepted proposal, and the rejected answer is kept only on the production decision path (`teacher_rejected_decision`). The original repository already listed both as failing on 2026-11-17. | stale test |
| 1 in `test_teacher_live_repair.py` (discovery draft) | `AttributeError`, reported as `LOGIN_CONTEXT_UNAVAILABLE` (probe confirmed) | The fake guard had no `ensure_observable` or `primary_observable`, so the page context was not coherent and the deliberate `LOGIN_PAGE_CONTEXT_UNVERIFIED` limitation (`85065db`) withheld the draft. | stale double behind a deliberate fail-closed check |

None is on the service path: `review_preflight` serves only the old `sms-preflight` command, and the login review only
the login-learning commands. The doubles now supply what the current code requires; no assertion was relaxed. The rejection tests keep the status,
no-proposal and exact-code checks, and now also assert one model call, the `PROPOSAL_VALIDATION` stage and category, no
validation summary, and an evidence package of one event. Production code is unchanged.

## Active Teacher diagnostics (implemented)

`review_generic_campaign` (`modules/sms/review.py`), used by the campaign and segment fallback, kept only the class name
of an unexpected exception. It now also records:
- `failure_stage`: `CONSTRUCTION`, `MODEL_EXECUTION`, `RESPONSE_VALIDATION` or `STRATEGY_PERSISTENCE`;
- `failure_category`: `TIMEOUT`, `PROVIDER`, `BUDGET_OR_OUTPUT_LIMIT`, `PROGRAMMING_ERROR` or `EXECUTION_FAILURE`.

It writes an `sms_teacher_unavailable` trace event (named after the channel) and one `[TEACHER] Analysis unavailable`
line. Exception messages are never kept. The result is unchanged otherwise: `ANALYSIS_UNAVAILABLE`, an integration
failure, no classification, and no learned strategy (an Observer status update only). Prompts, learning, strategy
promotion, permissions and budgets are unchanged. Test: `tests/test_teacher_failure_diagnostics.py`.

The old `review_preflight` keeps its catch-all: only the old SMS command uses it.

## Validation (offline, container)

Offline evidence only. Nothing was run against Netcore and no model provider was called. Image
`netcore-service:candidate-688355e`, the changed files mounted read-only, network off, **empty anonymous volumes** and no
secrets.

| Run | Result |
|---|---|
| Agent suite, baseline (image as built) | 179 failed, 1,583 passed, 330 skipped, 2 errors |
| Agent suite, with these changes | **170 failed**, 1,617 passed, 330 skipped, 2 errors, 27 subtests passed |
| Comparison of failing test names | the 9 targeted failures resolved (S1 1, U1 8); no new failing name |
| Focused: the two rejection cases, the discovery test, `test_teacher_failure_diagnostics.py` | 13 passed |
| API service suite, in the service image | 159 tests OK, 14 skipped (below) |
| API service suite, on the host (`python3.11`) | 159 tests OK, 10 skipped (below) |
| Login eval `evals/local_human_assisted.py`, Linux container | stops at its first check, `owned_headed_window_visible` (below) |

On the shared volumes the same nine are resolved, so the old 172 count becomes 163. That count was not re-measured.

### Results that depend on the environment

These are not regressions; the same results come from the unchanged image.

- **Empty volumes versus the deployed volumes.** On empty volumes:
  - 12 tests skip instead of failing, because their retained run records are absent.
  - 23 tests fail that pass on the deployed volumes:
    - 21 supervised SMS login cases stop with `APPROVED_LOGIN_SKILL_UNAVAILABLE`. The approved login skill lives in the
      state volume (`skill_history/login`), and without it login correctly refuses to run.
    - One skill-storage history migration test and one SMS renewal reservation test.
  - The 2 errors, in `test_sms_schedule_renewal.py`, come from the fixture `historical_sms_predecessor`. It copies one
    historical SMS attempt record from the state volume, which the empty volume lacks. On the deployed volumes both tests
    get past the fixture and fail on the expired SMS date (group O1).

  Compare runs only within one configuration.
- **`owned_headed_window_visible` is Windows-only.** `owned_window_observation` (`browser/diagnostics.py`) counts the
  browser's visible windows through the Windows `user32` API. On any other platform it returns `UNAVAILABLE`. Under
  Linux and Xvfb the eval's first check therefore always fails, and the eval stops before its later checks run. The code
  is unchanged since the first commit (`2a19cf6`), and so is the check, which comes before the line changed here. In
  production the observation is only recorded as a trace event and gates nothing. The check was not weakened. The eval's
  later checks were last run on Windows.
- **The 14 skips in the service image** are the 14 `AgentProgress` tests (`service/tests/test_agent_progress.py`). They
  need the agent's `modules/job_progress.py`, which the API image does not contain by design. The same tests pass on the
  host. The 10 skips on the host are the 9 HTTP tests (FastAPI is not installed) and the real segment validator test (it
  needs the script environment). Both run in the service image. Every service test therefore runs in at least one of
  the two environments.

## Remaining technical debt

| Item | Effort | Priority |
|---|---|---|
| O1: inject the clock and payload, so the SMS grant-bypass tests reach their real checks again | 2–3 h | P2 |
| Run agent tests on empty volumes by default (a Compose override, needs approval) | 1 h | P2 |
| D1: guard the `STAGE_FIELDS` lookup or retire diagnostic mode | 1 h | P3 |
| O2: update stale doubles, including the evidence-approval page double | 4–6 h | P3 |
| O3: confirm each deliberate change, then update the expectations | 2–3 h | P3 |
| R1, R2: retire the 37 tests of retired code (needs approval) | 1–2 h | P3 |
| A1, A2: synthetic fixtures where the rule still matters; retire the rest | 2–4 days | P3 |
| Same hidden-cause catch-all in the old `review_preflight` | 1 h | P3 |
| A Linux (X11) window observation, so the login eval runs past its first check in the container | 2 h | P3 |
| A test that a rejected Teacher answer is kept on the production decision path (needs a native-JSON model double) | 1–2 h | P3 |

# Agent audit and upgrade, 2026-12-14

For whoever works on the agent next. What the four live WhatsApp fallback runs showed, why the agent failed where the
script succeeds, what was changed, how it was tested, and what is still open. Paths are relative to `engines/agent`
unless they start with `service/`, `tools/` or `docs/`.

Evidence used: the names-only timelines of runs 3 and 4 (`tools/fallback-test/live-test whatsapp-N timeline`), the
strategy store of run 3's isolated state volume, the source, and the test runs listed below. The outputs volumes
(traces, Teacher reviews) were **not** read: the project rules forbid it.

**Status words.** *Implemented*: in the repository. *Tested offline*: passed in a container with no network, with real
Chromium on local pages where stated. *Verified live*: shown in a run against Netcore. Items 1 to 6 were exercised in
the approved live batch of 2026-12-14 (one fallback run per channel, [below](#live-batch-2026-12-14-findings-and-corrections));
items 10 to 13 are its corrections, tested offline only.

## Confirmed root causes

| # | Finding | Evidence |
|---|---|---|
| 1 | **The WhatsApp and SMS Doers had no field procedure.** Every control was driven one primitive per model turn (`browser_observe`, click, type, click, ...), each followed by an Observer readback. The RCS procedure (`set_rcs_field`) existed but was registered for RCS only (`shortcuts=False` for WhatsApp and SMS), and the job builder switched it off for RCS too whenever a field had several values (several tags, include lists). | Run 4 Setup: 19 Doer model calls, 19 tool calls, 8 dispatches, 11 readbacks, 89 s. Run 3: 19 / 19 / 8 / 10, 91 s. The script's whole run, sign-in included, took 34 s |
| 2 | **Runs 3 and 4 failed the same way:** after choosing the Audience lists with single clicks, the Doer called advance with the list panel still open. The transition dismissed the panel by its backdrop (`POPUP_ONLY`); closing it sent one Fetch POST and one XHR POST inside the transition's write window, and the gate correctly stopped as an uncertain write. The script never hits this because it closes every panel with Escape right after its choice (`close_panels`). | Both timelines: click, click, type, click, advance, `transition_popup_dismissed`, `transition_popup_unconfirmed` (`no_possible_write_request`; run 4 `Fetch:POSTx1`, `XHR:POSTx1`) |
| 3 | **Run 3's "new strategy version" contained no new guidance.** Version `47597ce2` differs from its parent in the version line only; so does `6e05eb64` from the earlier run `d7961fc8`. The Teacher classified run 3 as `NO_CHANGE`; the status-only fallback then published a version because evidence references (never shown to the Doer) changed. | `strategy.diff` of both versions in run 3's state volume |
| 4 | **Run 4 could not load run 3's learning anyway.** `live-test ... preflight` seeds every test from the deployed volume `netcore-service_agent-runtime-state`; run 3 wrote to its own test volume. Normal deployment (`compose.fallback.yaml`) uses one shared volume, so learning does persist there; only the acceptance harness broke the chain. | `tools/fallback-test/live-test` preflight step 1; volumes listed by `docker volume ls` |
| 5 | **The advertised field procedure could not target the job's own fields.** `FieldArgs.field` was the fixed RCS field list, so even on RCS the UTM fields the job adds were not accepted. | `modules/rcs/tools.py` `FIELD_NAMES` |

Earlier root causes, already corrected before this session and kept: the Observer's single-sample stop on a fragment
change (runs 1 and 2, `MIN_PROTECT_SAMPLES`), and the request monitor's definition of a write (run 3).

## Guardrails reviewed

The transition gate in finding 2 behaved correctly: Next Step saves the draft, and requests inside its window cannot be
told apart from that save. The defect was that the agent let a panel's own requests fall into that window. It is
not relaxed. Other gates reviewed and kept: payload hash grant, tenant and route protection, the claim before the first
write, the Observer readback after every write, no retry of an uncertain write, refusal of fields the agent does not
read. The generic browser tools used to end the run on any `V2Stop` (`_guarded_capability`), including recognition
stops where nothing was dispatched, while the composed tools (`set_*_field`, `advance_*`) returned those as
recoverable. They now follow the composed tools' rule (item 7 below); unsafe, uncertain and non-recognition stops still
end the Doer.

## What was changed (implemented, tested offline)

1. **One field procedure for every channel** (`set_whatsapp_field`, `set_sms_field`, `set_rcs_field`;
   `modules/rcs/tools.py` `set_field`). For a picker or tag field it opens the field's own panel, searches the value
   the Observer names next (`next_index`, new in `modules/rcs/surface.py`), clicks the exact option, verifies that the
   count of missing values fell by exactly one (`partial_selected`), repeats for every value, and closes the panel with
   Escape (`close_field_panel`, the script's `close_panels`). Anything unverified after a click stays an uncertain
   write. Text, switch, radio, retained (RCS Medium) and calendar fields keep their procedures; the SMS template
   gallery is left to the generic tools. The schema is built per channel from the job's own writable fields.
2. **The Doer uses it first.** `execution_state.next` recommends the procedure for the earliest field; after a failure
   on a field it recommends the generic tools. The WhatsApp/SMS working method and the RCS prompt say so.
3. **Panels are closed when Escape cannot reach them.** Dismissal gives focus back to the field's own control first
   (no click), and `advance` also closes open tag panels, not only pickers.
4. **No content-free strategy versions.** `save_revision` publishes nothing when the rendered guidance equals the
   parent's (`learning/procedural.py`); it records `<channel>_working_strategy_unchanged`.
5. **Learning carries across acceptance runs.** `live-test CHANNEL preflight FROM` seeds the test from an earlier
   run's state volume, so the next run loads what the previous Teacher learned.
6. **Knowledge.** `skills/campaign/KNOWLEDGE.md`: one shared page of Netcore campaign knowledge with an evidence label
   per fact (script-live, agent-live, untested), loaded into all three Doer prompts; its SHA-256 is in the attempt
   evidence (`knowledge_sha256`) and a copy in the run folder (`loaded-KNOWLEDGE.md`). WhatsApp and SMS SKILL.md now
   describe the procedure-first method, several values per field, and closing panels per field. The RCS SKILL.md is
   hash-pinned (`skills/rcs/version.json`) and was not changed.

7. **Generic tools recover like the composed tools** (`modules/rcs/capability_adapter.py` `_guarded_capability`): a
   safe recognition stop with nothing dispatched returns `ok: false, terminal: false` to the Doer, which can try another
   approach; a stop while a dispatch is pending is still an uncertain write, and browser, authorization or unsafe stops
   still end the Doer (`tests/test_rcs_generic_runtime.py`).
8. **Teacher and strategy vocabulary.** The WhatsApp and SMS tool lists the strategy renders (and the Teacher reads as
   its parent) now include `set_whatsapp_field` / `set_sms_field`; the seeds `strategy.generic.md` were re-rendered
   from their unchanged JSON (whose pinned SHA-256 is unchanged). Teacher text naming the procedure validates; an
   unregistered name is refused (`tests/test_field_procedure.py`). Event rows and the Teacher's tool catalog already
   used the public names (`channel.public`). The Teacher's `Diagnosis.approach` vocabulary is unchanged (open item).
9. **RCS skill and runtime.** The RCS SKILL.md is the operator's pinned baseline (one tag, one list, Google Analytics
   off). It stays unchanged; the RCS Doer prompt now says that where it differs from the approved payload (several tags
   or lists, Google Analytics on), the payload governs (`modules/rcs/workflow.py`).

Not changed: the script engine, the segment module, the API service, the fallback orchestration, Dockerfiles, Compose
files.

## Live batch, 2026-12-14: findings and corrections

One fallback run per channel on the upgraded agent (`docs/FALLBACK.md`, Live results). Every finding below comes from the
run's names-only timeline (`live-test CHANNEL timeline`); no trace or output volume was read.

| Run | Verified live | Stopped at | Confirmed cause | Owner |
|---|---|---|---|---|
| WhatsApp `878a6990` | Setup (all five analytics fields), Audience | Content, before Next Step: `WHATSAPP_PROTECTED_TAB_OWNERSHIP_CHANGED` | The agent's CDP guard closed its own browser websocket: `sent_close_code: 1009` (message too big). One CDP message on the Content page exceeded the 4 MiB `max_size` of `browser/navigation_guard.py`; the Observer then rightly found the protected tab gone | code |
| SMS `9a0876f9` | Setup, Audience | Content: `SMS_PREVIEW_UNREACHED` after 67 Doer model calls without a dispatch | `set_sms_field(sms_channel)` returned `SMS_PICKER_CONTROL_UNBOUND`: the Channel combobox has no exact label, and the shared Observer (`modules/rcs/surface.py`) matches labels exactly. The earlier SMS agent and the script bind it by name pattern. The Doer then only observed and scrolled. Teacher: `CODE_FIX_REQUIRED` | code |
| RCS `05ece00e` | Setup, Audience, Content, Schedule; Preview reached with exact name and ID 19602 | Preview: `RCS_PREVIEW_FIELDS_UNVERIFIED` | One Google Analytics row was displayed and read (one label, one value) but was not On, Enabled or Yes. Its wording is unknown: values never leave the page | Observer vocabulary (cause partly open) |

Also seen: WhatsApp's template option went stale between search and click (`TARGET_STALE`, nothing dispatched); the Doer
recovered with a generic click, as designed.

Corrections (implemented, tested offline, **not verified live**):

10. **CDP message size** (`browser/navigation_guard.py`, `browser/readonly_cdp.py`): `CDP_MAX_MESSAGE = 2**28` for
    both browser-level clients, and the guard's `Network.enable` asks for no request bodies (`maxPostDataSize: 0`; it
    never reads them). Test: a 5 MiB event over a real local websocket (`tests/test_target_attach_repair.py`).
11. **SMS Channel binding** (`modules/rcs/surface.py`): when no control has an exact label, the one visible combobox
    whose name says channel and not sender, domain, type, category or group (the script's `SMS_CHANNEL`); two such
    controls bind nothing (`tests/test_campaign_surface.py`).
12. **Preview yes/no rows** (`modules/rcs/surface.py`): True and False accepted, as the script's `on_off`; an unmatched
    row records `value_shapes` (`on_word`, `off_word` or `other_<length>`), never the text. The next RCS run shows
    which it is.
13. **Stale option after a search** (`modules/rcs/tools.py` `set_field`): one re-sample and re-bind when the option
    went stale before any click (`picker_option_rebind`); a second miss goes to the Doer
    (`tests/test_field_procedure.py`).

The diagnosis tool (`tools/fallback-test/timeline.py`) now also prints the targeted field name, the Observer's
per-field true/false readback, Preview's unverified and not-displayed fields with value-free diagnostics, and the
guard's websocket close codes.

## Speed: measured

| | Script, live | Agent before (run 4) | Agent after (batch) |
|---|---|---|---|
| Whole job (script to its induced stop, then agent) | 34 to 37 s | 2 min 36 s, stopped in Audience | WhatsApp 2 min 8 s, SMS 4 min 16 s, RCS 2 min 42 s (agent part, sign-in included) |
| Agent sign-in | — | — | 26 to 31 s |
| Setup | not recorded per stage | 89 s, 19 Doer model calls | WhatsApp 57.5 s / 6 calls; SMS 38 s / 5; RCS 46 s / 7 |
| Audience | — | stopped | WhatsApp 14.7 s / 3; SMS 13.4 s / 3; RCS 14.2 s / 3 |
| Content, Schedule | — | — | RCS 14.2 s / 2 and 39.1 s / 3 |
| Doer model calls, whole run | — | — | WhatsApp 15, SMS 76 (67 of them the Content stall), RCS 16; Teacher 0, 1, 3 |

The RCS agent reached Preview in about 1 min 47 s of campaign work: roughly 3 to 4 times the script's whole run. Token
counts and cost are in each run's `model-usage.json` (outputs volume; not read here).

## Offline test results

Reported in [FALLBACK.md](FALLBACK.md#test-results-2026-12-14-upgrade): 172 known failures, identical to the baseline; none new.

## Open items, in order

Detailed, with files and completion criteria: [HANDOVER.md](HANDOVER.md#roadmap).

1. Verify corrections 10 to 13 live: one run per channel on the final `fallback-candidate`.
2. Runs 3, 4 and the batch's three runs are `needs_reconciliation`, each with a kept, unpublished draft (run 3: ID
   18063; RCS: ID 19602; run 4 found on Drafts page 1). The admin tool has no state for "partial draft kept".
3. If RCS Preview's Google Analytics row is still unverified, read its `value_shapes` and extend the vocabulary.
4. The Teacher's `Diagnosis.approach` vocabulary is primitive-level; per-field procedure lessons are not modelled.
5. Learning promotion from a test volume to the deployed one is a manual copy; no run in the batch saved a version.
6. The 172 pre-existing test failures (2026-12-11 audit below) are unchanged.

---

# Agent audit, 2026-12-11 (history)

For whoever works on the agent next. A read-only review of `engines/agent` and of how it would serve as the fallback.
Nothing was changed or run for it: test findings come from a saved container run of 2026-12-10, behaviour from the source.
Paths are relative to `engines/agent` unless they start with `service/`.

## Summary

The safety design is sound. The agent cannot be the fallback yet, for four reasons:

1. **Campaign payloads are fixed in code, and their dates have passed.** No campaign agent can run live today.
2. **Values would be dropped silently.** If the fixed check were simply removed, extra lists, tags and *exclusions* would
   be ignored and Preview still reported as verified.
3. **The result is not machine-readable.** Failure, refusal and uncertainty all exit with code 1.
4. **The fallback would hardly ever be allowed to run.** The script saves a draft when it leaves Setup, so every later
   failure is `needs_reconciliation`, where the agent must not run. Without a way to continue or settle a draft, a campaign
   fallback helps only with failures in Setup.

The **segment agent** has solved 1 and 3 and part of 4. Copy its design, and make it the first fallback.

## The 172 failing tests

As of 2026-12-11. Their current state: [Agent regression audit, 2026-12-16](#agent-regression-audit-2026-12-16), nine resolved.

| | Cause | Tests | Kind | What to do |
|---|---|---|---|---|
| A | Read old run records (`outputs/`, one script, one credentials file) that are not on this host | 73 | missing evidence | small synthetic fixtures where the rule still matters |
| B | Test retired WhatsApp code or removed commands | 51 | obsolete | remove, with approval |
| C | Fixed dates have passed, or a fixed hash changed | 9 | fixed payloads | inject the clock and payload |
| D | Test doubles do not match current function signatures | 19 | stale test | update |
| E | Error codes, prompts or limits changed on purpose | 15 | mostly stale test | update; two need review, below |
| F | Cause hidden by the code | 5 | undetermined | one container run with the error shown |

None came from Docker, the sandbox or the display. Tests are never deleted without approval.

**The two in E that may be real defects**
- `human_assisted_session_safety` (`modules/whatsapp/workflow.py:309`) reports a query string in the URL but does not
  refuse it, as its test expects.
- `browser/discovery.py`: the discovery draft is not written.

**F** is all `tests/test_sms_working_strategy.py`. `review_preflight` (`modules/sms/review.py`) returns
`ANALYSIS_UNAVAILABLE`, and a broad `except Exception` near line 1471 keeps only the error's class name. Hiding the cause
is itself a defect.

## Findings

### Payloads

| Finding | Where | Kind |
|---|---|---|
| One approved payload per channel, by digest or literal values; all are dated 4 or 5 December 2026 | `modules/rcs/contract.py`, `modules/whatsapp/campaign_contract.py` (`APPROVED_DIGEST`, `load_payload`); `modules/sms/contract.py` (`SMSPreviewPayload`), `modules/sms/eligibility.py` | defect |
| Importing the agent reads a private file, and about 55 modules import it: RCS and SMS cannot start without it | `modules/whatsapp/contract.py` (`PAGE1_TASK`) | defect |
| Only the first tag, list and excluded list are used. An empty `exclude` crashes, as do missing optional fields | `approved_values` in `modules/rcs/contract.py` and `modules/whatsapp/campaign_contract.py` | defect, **safety** |
| The Observer accepts exactly one value per field and always requires `exclude` | `modules/rcs/surface.py`; `STAGE_FIELDS` | defect |
| SMS uses a different payload layout from the API's | `modules/sms/contract.py` | defect |

The place for a per-job approval exists: `CampaignLaunchGrant.from_args` (`modules/login/autonomous.py`) already takes
whatever digest the launcher approves.

### Missing evidence

- SMS always refuses: `prerequisites` (`modules/sms/eligibility.py`) demands records of one fixed past attempt.
- RCS and WhatsApp need old records only when the campaign name was used before, so new names avoid the problem.
- `live_exercises` (`learning/procedural.py`) silently drops past exercises whose records are missing, so the Teacher sees
  less history than exists.

### Doer

- One model is fixed in code (`deep_agents/models.py`, `app/model_settings.py`). The campaign Doer gets 1,536 output tokens
  and no reasoning setting; the Login Doer and Teacher have one.
- It sees only its last 2 to 4 tool exchanges, plus a summary.
- It is declared stuck after two approaches per field or six reads without change.
- **The WhatsApp Doer cannot see the page**: it gets text only. RCS has a visual option.
- **One slow model answer ends the run.** There are no retries, and any unexpected exception becomes `DOER_INTERRUPTED`,
  not safe to retry (`Attempt.__call__`, `modules/rcs/workflow.py:498`). In a service this will be a common failure.

### Observer

The strongest part: no AI, exact reading of each field, honest when unsure. Two weaknesses: it recognizes fields by label
text, so a renamed label stops a run; and at Preview only the campaign name must match (`preview_required`), the rest
resting on earlier readings, listed in `not_displayed_at_preview`.

### Teacher

- It gets no final screenshot or page content: `'terminal': None` (`modules/rcs/workflow.py:699`). It explains failures it
  cannot see.
- The whole review is cut off at 135 seconds (line 1326), but its three requests may take 60 seconds each.
- Failures owned by `browser`, `authentication` or `authorization` are never taught.
- New strategies go live automatically with **no check that they helped**. None has graduated, so there is no evidence yet
  that learning improves results.
- Segments are outside the shared knowledge base (`CHANNELS`, `learning/knowledge.py`).

### Result, drafts and recovery

- `run` in `modules/rcs/workflow.py` writes `outcome.json` in its own folder. There is no `--result-file`, and no campaign
  ID for RCS and WhatsApp. `interpret` in `service/results.py` accepts only the script and segment results.
- The agent records a claim before the first saving action (`Attempt.claim`): good. But RCS and WhatsApp have no command to
  find out what happened to it, and no channel can continue or delete a draft.

### Unneeded rules and code

Remove, with approval: fixed digests and the fixed SMS past attempt; the old RCS Teacher (`legacy_review`,
`teacher_packet`, and `prior_transition` at `modules/rcs/workflow.py:559`, which would crash on an undefined name); the
retired WhatsApp graphs. The last need care: RCS and SMS still import pieces of `modules/whatsapp/workflow.py`. Some locked
packages look unused but may be needed by others; not verified.

**Keep:** claims, stopping on an uncertain save, the navigation guard, the sign-in limit, the Preview stop.

### Deployment

| Needed | Today |
|---|---|
| Agent environment and Debian Chromium in the worker's image | not in `netcore-service:api` |
| Agent state volumes mounted in the worker | not mounted: it would start with nothing learned |
| One time limit for script plus agent | script job 1,800 s (`NETCORE_JOB_TIMEOUT`), agent session 900 s |
| A second sign-in | the approved limit is one per run |
| Memory for a second, different browser | worker has 4 GB: not measured |

## Plan

No step here is approved yet. Each ends with offline tests; none needs Netcore until step 7.

| Step | Priority | Work | Done when |
|---|---|---|---|
| 1 | P0 | **Safe dynamic payloads.** Approve per job; accept the API's payload layouts; handle or *refuse* multiple and missing values; stop reading `page1.json` at import; drop the fixed SMS attempt | every example in `service/examples/` is accepted or clearly refused, never shortened |
| 2 | P0 | **Result file and exit codes** for campaigns, copied from `modules/segment/result.py`; add the campaign ID | success, failure, refusal and uncertainty can be told apart by a program |
| 3 | P0 | **Drafts.** Read-only reconciliation first; then continuing a known draft, if decision 2 allows | a saved draft can be settled without repeating a save |
| 4 | P1 | **Adapters.** `AgentAdapter` and `FallbackAdapter`, tested with fake engines; segments first | the rules in [HEALING_AGENT.md](HEALING_AGENT.md) are tested |
| 5 | P1 | **Reliability.** Retry a model request that timed out *before* any browser action; vision for WhatsApp; final page for the Teacher, and a time limit that fits | each has a focused test |
| 6 | P1 | **Tests.** Groups C, D, E and F, then A, then B with approval. Alongside the steps above | the suite passes or each skip says why |
| 7 | P2 | **Deployment and pilot.** Image, volumes, one time limit; authorized live runs, segment first | the owner accepts the runs |
| 8 | P2 | **Learning and cleanup.** Measure strategies before activating; retire old code; compare models | a new strategy must beat the old one |

## Decisions needed from the owner

**On hold, 2026-12-11:** the owner will decide these together with updated campaign payloads and steps. Until then do not
start agent changes, remove tests, change sign-in limits or build draft recovery. The segment module stays unchanged.

1. **Second sign-in.** May one job sign in twice? Without it there is no fallback. *Suggested: yes, once, only after the
   script's sign-in had succeeded.*
2. **Drafts.** After a script saved a draft: continue it, delete it, or leave it and create another under a new name?
   *Suggested: leave it to a person for now; later continue it, only when its campaign ID is known.*
3. **Segment pilot.** May the agent continue a list the script created but did not fill? The segment agent supports it
   (`import-result`), but today's rule forbids it. *Suggested: yes, as the first pilot.*
4. **Obsolete tests.** May group B be removed?
