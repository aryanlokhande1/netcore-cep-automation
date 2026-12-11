# Agent audit, 2026-12-11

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
