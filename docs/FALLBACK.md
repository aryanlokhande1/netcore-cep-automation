# Agent fallback

When the deterministic script fails before it saved anything, the agent runs the same job in a fresh browser.

**Status (2026-12-14, end of day):** the orchestration is verified live on all three campaign channels (seven runs):
induced script failure before saving, same job and payload, one sign-in per engine, the agent in a fresh browser after
the script ended, browser cleaned up, results through the API. The agent has **not yet completed** a live campaign with
`succeeded`. In the final batch, with the upgraded agent, RCS reached Preview with every stage Observer-verified and the
exact name and campaign ID shown (stopped on one unverified Preview row); WhatsApp and SMS verified Setup and Audience and
stopped in Content. The causes were found and corrected in code and tested offline; the corrections are **not yet
verified live** ([live results](#live-results), [AGENT_AUDIT.md](AGENT_AUDIT.md)). The fallback is off unless
`NETCORE_AGENT_FALLBACK` names the operation, and only available with `compose.fallback.yaml`; it is **not deployed**.
Segment fallback (`segment`) is implemented and tested offline; it has not run live.

```text
job ─▶ script ─▶ succeeded ───────────────────────────────▶ done
               ├▶ needs_reconciliation (something may be saved) ─▶ a person
               └▶ failed (nothing saved) ─▶ eligible? ─ no ─▶ failed
                                                     └ yes ─▶ agent: fresh browser, Login, the whole campaign
```

Same job ID, idempotency key and payload. One browser at a time. Both stop at Preview.

**At most two sign-ins per job**, over both engines. The agent signs in once at most, so it runs only if the script used one
or none. The script's own limit (`NETCORE_MAX_CREDENTIAL_SUBMISSIONS`) is cut to two. `execution.json` shows the count in
`credential_submissions`. A job is never run again by itself.

## When the agent may run

`eligibility()` in `service/fallback.py`. `execution.fallback.reason` in the job's result says why or why not:

| Reason | Agent | Meaning |
|---|---|---|
| `script_failed_before_saving` | **runs** | the script proved that it saved nothing |
| `not_needed` | no | the script succeeded, or the job only validates |
| `fallback_not_enabled` | no | the operation is not in `NETCORE_AGENT_FALLBACK` |
| `reconciliation_required` | no | a draft or list is, or may be, saved; or a file was sent or an upload submitted |
| `payload_changed` | no | the job's `payload.json` is no longer the request |
| `invalid_payload`, `name_in_use` | no | another browser cannot fix it |
| `sign_in_not_verified` | no | rejected credentials, CAPTCHA, MFA |
| `session_or_tenant_in_doubt` | no | wrong tenant, or a blocked create page |
| `sign_in_limit_reached` | no | a second sign-in would exceed two |
| `interrupted`, `script_*` | no | stopped, timed out, or no clear result |

Netcore saves a campaign draft when the script leaves Setup. So a campaign falls back only for failures up to the end of
Setup; later ones are `needs_reconciliation`.

A segment falls back only if the script created no list and sent no file. The agent then checks the name again, and its own
journal, kept per tenant and list name, allows each write once and refuses a CSV that another agent job used.

## Evidence, for people and for the healing agent

In the job's folder. They hold campaign values: keep them out of Git, logs and prompts.

| File | Schema | Holds |
|---|---|---|
| `payload.json` | | the request, byte for byte |
| `result.json` | `netcore.script.result`, `netcore.segment.result` | the script's result ([EXECUTION_RESULT.md](EXECUTION_RESULT.md)) |
| `fallback-context.json` | `netcore.fallback.context` v1 | what the agent is told |
| `agent-result.json` | `netcore.agent.result` v1 (segment: `netcore.segment.result`) | the agent's result |
| `agent-teacher.json` | `netcore.agent.teacher` v1 | what the Teacher did |
| `agent-progress.jsonl` | `netcore.agent.progress` v1 | the agent's live stage reports for `progress` (API.md "Progress"); names only |
| `execution.json` | `netcore.job.execution` v1 | script, decision, agent and final result, each with times |
| `engine.log`, `agent.log` | | console output |

**Script failure** (`fallback-context.json`): job ID, operation, payload SHA-256, and under `script`: run ID, `failure`
(classification, reason, error type, stage, operation, step), `last_verified`, `completed_ops`, `remaining_stages`,
`saved_in_netcore`, `campaign_id`, `credential_submissions`, `induced_failure` and the paths of its events, trace and DOM evidence. The Doer's prompt gets only
`failure`, `last_verified` and `remaining_stages`, marked as evidence to check, not as instructions.

**Agent recovery** (`agent-result.json`): `status`, `exit_code`, `category`, `published` (always false), `campaign` (ID and
whether Preview showed its name), `draft.state`, `failure`, `progress`, `verification` (stages the Observer verified in
Setup to Schedule, apart from the fields confirmed or not displayed at Preview), `learning` (Teacher status, strategy before and
after), `evidence` (run ID and folder).

**Teacher** (`agent-teacher.json`): `ran` (was its model called), `status`, `review` (classification, working strategy,
usage), `assessment` (its redacted diagnosis and corrections) and `files` (paths in the agent's volumes). It reviews every
attempt whose browser closed properly, but calls its model only when the attempt failed for a reason that guidance could fix:

- after a verified Preview: `NOT_RUN_PREVIEW_VERIFIED`, `ran: false`; it only updates procedure statuses;
- after a sign-in, authorization or browser failure: `NOT_RUN_<owner>`, `ran: false`;
- after any other failure: the model diagnoses it, and may save a new strategy version for the **next** job.

| `category` | Job status | Meaning |
|---|---|---|
| `verified_completion` | `succeeded` | Preview verified, browser closed |
| `failed` | `failed` | stopped; nothing saved |
| `authorization_refused` | `failed` | refused; nothing saved |
| `human_intervention_required` | `failed` | sign-in or security needs a person; nothing saved |
| `reconciliation_required` | `needs_reconciliation` | a draft is, or may be, saved |
| `uncertain_mutation` | `needs_reconciliation` | a write was sent and its effect is not known |

`execution` in `GET /jobs/{id}` is the short form: engine, category, whether and why the fallback ran, and both runs.
`induced_failure: true` marks a test failure, so that it is never counted as a natural one.

## The agent's side

- `modules/campaign_job.py` is the entry point. It needs `--authorized-fallback` and the payload's exact SHA-256.
- `modules/rcs/job.py` builds the channel for one payload: every tag, inclusion and exclusion, and the analytics fields.
  Nothing is tied to the historical payloads.
- SMS runs on the same runtime as RCS and WhatsApp (`modules/sms/campaign_channel.py`). The older SMS route is unchanged
  and not used.
- A model request that times out or is refused for load is repeated twice, after 3 and 10 seconds. Browser writes are
  never repeated.

Limits:

- A CSV over the segment agent's size limit cannot fall back.
- After signing in, the agent needs to land on Campaigns; on another page it stops.
- The Teacher cannot yet write procedures for the analytics fields.
- WhatsApp and SMS have no screenshots; the Doer reads the DOM and the accessibility tree.

## Test results, 2026-12-14 upgrade

Offline containers (`offline` service, no network) on the final `netcore-service:agent-upgrade-engines` (`4451c29a8cdd`)
and `netcore-service:agent-upgrade-candidate` (`f3ae543d1448`, also tagged `fallback-candidate`). No test reaches Netcore,
and none uses a model. The agent tests ran against the image's own `skills/` (the dev `agent-skills` volume holds an
older copy: add `-f` an override that mounts an anonymous volume at `/opt/netcore/agent/skills`, as below).

| Tests | Result |
|---|---|
| Agent, full suite | 1,618 passed, **172 failed**, 304 skipped. The 172 failing test names are identical to those of the baseline `fallback-engines` run the same way (1,603 passed): no new failure, none fixed |
| Agent, focused set with real Chromium (`RUN_RCS_TTL_FIXTURE=1`): field procedure, CDP guard, campaign job, surface, transitions, protect, RCS runtime, WhatsApp channel, Preview and schedule shapes, intelligence M1, SMS learning, segment workflow | 175 passed, 7 failed: all 7 need retained private run records that are not in the image, and all are in the 172 |
| Script engine | 119 of 119 passed |
| Segment module | 37 of 37 passed |
| Lookup tool (`tools/fallback-test/test_lookup.py`, in the container) | 12 of 12 passed |
| Candidate build: service tests and `test_campaign_job.py` | passed (the build stops on a failure) |
| Candidate: `netcore-smoke` | passed, except the known blocked agent channel-module imports in step 2 |
| Candidate: `service.tests.image_check`, both engines' real browsers | 7 of 7 passed |
| API service on the host (`python3.11 -m unittest discover -s service/tests -t .`) | OK, 8 skipped (they need the image) |

```bash
cat > /tmp/image-skills.yaml <<'END'
services:
  offline:
    volumes:
      - /opt/netcore/agent/skills
END
export NETCORE_PRIVATE_DIR=/srv/netcore-private NETCORE_IMAGE=netcore-service:agent-upgrade-engines
sudo -E docker compose -f compose.yaml -f compose.private.yaml -f /tmp/image-skills.yaml run --rm -T \
  -w /opt/netcore/agent offline netcore-xvfb /opt/venv/agent/bin/python -m pytest -q -p no:cacheprovider -rf tests
```

## Test results (2026-12-11)

In containers, reported by the operator. No test reaches Netcore.

| Tests | Result |
|---|---|
| Script engine, rebuilt image | 119 of 119 passed |
| Segment module, previous build | 37 of 37 passed |
| Service with both engines' real browsers (`service.tests.image_check`), rebuilt image | 7 of 7 passed |
| Agent, `test_sms_procedural_learning.py` | 32 passed, **5 failed**: run records that are not on this host |

On the host: 77 service tests, 69 passed and 8 skipped (they need the image). `live-test` was run only against stand-ins for
Docker and the API; its Compose files merge.

The five failures are in older SMS tests; that test file and the code it tests have not changed since `0879ac8`.
**Confirmed baseline (2026-12-14):** the same five test names fail in `segment-agent-candidate`, the image from before
the fallback, and in `fallback-engines`. Command, for a later comparison (no output means the same):

```bash
export NETCORE_PRIVATE_DIR=/srv/netcore-private
for i in segment-agent-candidate fallback-engines; do
  sudo -E env NETCORE_IMAGE=netcore-service:$i docker compose -f compose.yaml -f compose.private.yaml run --rm -T \
    -w /opt/netcore/agent offline netcore-xvfb /opt/venv/agent/bin/python -m pytest -q -rf -p no:cacheprovider \
    tests/test_sms_procedural_learning.py </dev/null 2>&1 | grep '^FAILED' | cut -d' ' -f2 | sort > /tmp/sms-$i.txt
done
wc -l /tmp/sms-*.txt; diff /tmp/sms-*.txt                     # expect 5 lines in each
```

`tests/test_whatsapp_phase_a.py` has seven failures (2026-12-14), all from one cause that predates the fallback (the
test, skill, registry and CLI are unchanged since `3799f39`): they expect the
retired Page 1 WhatsApp baseline skill (`UNVERIFIED_BASELINE`, a `workflow` key from `whatsapp-contract`), while the tree
holds the V2 skill (`netcore-whatsapp-v2`) and the CLI prints the V2 summary. Nothing in the fallback uses that skill,
`page1_contract`, `learning_loop` or `browser_runtime`.

`tests/test_channel_reliability_m10.py::test_a_stop_after_payload_approval_but_before_the_campaign_doer_does_not_block_the_next_attempt`
fails the same way in `fallback-engines-1211` and in `fallback-engines` (2026-12-14). It checks retained evidence of
the old SMS live run `3610874e` in the `outputs` volume, and that evidence no longer holds its `-summary.json` or
`evidence-manifest.json`. A state baseline, not a code failure: `modules/sms/eligibility.py` is unchanged, and the
dynamic fallback (`modules.campaign_job`, `modules/sms/campaign_channel.py`) never imports it. Which condition fails,
names only: `python - < tools/fallback-test/m10_evidence.py` in the `offline` container, from `/opt/netcore/agent`.

`tests/test_sms_workflow.py` with `RUN_SMS_DOM_FIXTURE=1` (10 loopback Chromium tests, skipped without it) fails the
same 10 tests (4 pass) in `fallback-engines-1211` and in `fallback-engines`, run side by side (2026-12-14),
in the original SMS executor (`modules/sms/workflow.py`: `SMS_DESTINATION_STAGE_UNVERIFIED`,
`MODEL_OR_CONTROLLER_EXCEPTION`). A baseline; the dynamic SMS fallback does not use that executor.

### Live results

| Date, channel, job | Result |
|---|---|
| 2026-12-14, WhatsApp, `1a830a79` (agent run `0df2280f`) | Fallback orchestration accepted: induced script failure in Setup, nothing saved, same job and payload, one sign-in per engine, agent started after the script ended, browser cleaned up. **Agent failed** on the newly opened Setup page: `WHATSAPP_PROTECTED_DOCUMENT_NOT_COHERENT`, predicate `sdk_url_stable` only, SDK/CDP difference empty. No draft |
| 2026-12-14, WhatsApp run 2, `caff37c5` (agent run `91ac466c`) | Same orchestration result, same agent failure. The first correction (running page scripts through the bound CDP session) did not address it and was withdrawn. Cause, confirmed from timestamps: `Observer.protect()` decided by wall-clock alone. One read-only sample ran about 2.5 s against its 1-second window (`Page.getFrameTree` waited 1,043 ms while the guard paused and denied a subframe document request); the URL fragment changed between its two reads (`read_differences: fragment`), and STOP followed WAIT 4 ms later with no second read. Every denied document request in the run was a subframe; no top-level navigation was refused. Corrected: at least three samples before a stop, and never more than three once the window has passed, every check unchanged (`MIN_PROTECT_SAMPLES`, `modules/rcs/observer.py`); reproduced and verified in local Chromium (`tests/test_protect_actual_chromium.py`). Shared by WhatsApp, SMS and RCS. No draft |
| 2026-12-14, WhatsApp run 3, `8eb941c2` (agent run `61333ec4`) | Orchestration accepted again. The Observer correction held live (Setup: WAIT then STABILIZED, `sdk_url_stable`, 0.6 s); Setup verified with all five analytics fields, and the agent advanced to Audience. **Stopped as an uncertain write** in Audience (`WHATSAPP_DISPATCH_OUTCOME_UNVERIFIED`, job `needs_reconciliation`): NEXT STEP was covered, only the popup's dismiss control was clicked (`popup_only`; NEXT STEP never dispatched), the document did not change, and the settle check returned `unconfirmed` without naming why. Its request monitor counted every Fetch/XHR GET as a possible write, unlike the agent's persistence observer; which condition fired was not recorded. Corrected: one write definition (unsafe method or document request), and the settle result is recorded with its failed predicates and request types and methods (`modules/rcs/tools.py`, `tests/test_transition_popup_settle.py`). Teacher ran (ANALYZED). Not published. Script 33 s, agent 2 min 38 s. **The agent recorded the draft as saved** (`draft_state: saved`, from the Setup step): reconcile "Fallback test whatsapp run 3 141214" in Netcore |
| 2026-12-14, run 3 reconciliation, lookup 1 | Read-only lookup (`live-test whatsapp-3 lookup`), one authorized sign-in: signed in and verified the Campaigns page, found no search field it recognised (`search_fields: 0`), and stopped without searching or reading rows. **Not reconciled.** The lookup now reads the first page first, reveals a search field behind its icon, and records the page's labels when it still cannot search (`tools/fallback-test/test_lookup.py`) |
| 2026-12-14, run 3 reconciliation, lookup 2 | Second authorized sign-in. Read the first page of the All tab (1 table, 10 rows): the name was not on it. The list has no labelled search field (two unlabelled inputs, one possibly the chat widget: not typed into), and the "Dropped events detected" popup was still open. **Not reconciled**; run 3 stays `needs_reconciliation`. The lookup now dismisses the known popups with the script's own handler and, without a labelled search field, reads the Drafts tab page by page with the list's own next-page control (8 offline tests). The admin tool has no state for "a partial draft exists and is kept"; such a job stays `needs_reconciliation` with the evidence recorded here |
| 2026-12-14, run 3 reconciliation, lookups 3 to 5 | Lookup 3 timed out (a click was covered; its report was lost, since fixed). Lookup 4: the Drafts tab click was covered twice. Lookup 5: the covering element was an Angular overlay backdrop (`div.cdk-overlay-backdrop`); the click event was sent to the Drafts tab itself, the tab switch was confirmed, and page 1 of Drafts held the exact name: **campaign ID 18063, status DRAFT, Sent on NA, all counts 0 (not sent, not published)**. The draft is kept, untouched. Run 3's job stays `needs_reconciliation`: the admin tool cannot record "partial draft kept" |
| 2026-12-14, WhatsApp run 4, `d3a1fc29` | Orchestration accepted (script 34 s, agent 2 min 36 s); Setup verified with all five analytics fields; agent advanced to Audience. **Stopped as an uncertain write in Audience again** (`needs_reconciliation`, `draft_state: saved`, Teacher ANALYZED, not published). The recorded settle evidence: failed predicate `no_possible_write_request`, requests `Fetch:POSTx1`, `XHR:POSTx1`, no GET. So run 3's explanation (background GETs) was wrong; the GET relaxation is reverted. Cause: the Doer chose the exclude list (click, click, type, click) and advanced with the list picker still open; the transition closed it by its backdrop, and that closing sent the two POSTs inside the transition's write window. The script closes every dropdown with Escape right after its choice (`close_panels`). Corrected for every channel: `advance()` first closes any open picker of the stage through its verified dismissal (`close_open_pickers`, selection checked unchanged), and only then dispatches Next Step (`tests/test_transition_open_picker.py`). Draft "Fallback test whatsapp run 4 141234" is not reconciled (no lookup budget left) |

| 2026-12-14, run 4 reconciliation | Authorized read-only lookup (`live-test whatsapp-4 lookup`), one sign-in: the exact name "Fallback test whatsapp run 4 141234" was found on page 1 of the Drafts tab (`found_on: drafts_page_1`). Its ID and status were printed but not retained (the operator's terminal cut the report); no second sign-in was made. Run 4 stays `needs_reconciliation`; the draft is kept, untouched |
| 2026-12-14, **upgraded agent**, WhatsApp run 5, `878a6990` | Orchestration accepted (script 37 s, agent 2 min 8 s, one sign-in each). Loaded: strategy `6e05eb64…` (deployed state), KNOWLEDGE.md `34948c20…`. **Setup verified in 57.5 s with 6 Doer model calls** (run 4: 89 s, 19), all five analytics fields; **Audience verified in 14.7 s, 3 calls** (runs 3 and 4 stopped here). Content: the template procedure's option went stale after its search (`TARGET_STALE`, nothing dispatched); the Doer recovered with a generic click and the template verified. Then advance stopped before Next Step: `WHATSAPP_PROTECTED_TAB_OWNERSHIP_CHANGED`, because the agent's own CDP guard closed its websocket with **1009 (message too big)**: one browser-level CDP message on the Content page exceeded its 4 MiB limit. Corrected: limit 256 MiB for both browser-level CDP clients, no request bodies in the guard's Network events; the stale option is bound again once. `needs_reconciliation`, draft saved (from Audience), not published; Teacher not run (browser failure) |
| 2026-12-14, **upgraded agent**, SMS, `9a0876f9` | Orchestration accepted (script 37 s, agent 4 min 16 s). Loaded: strategy `sms-campaign-seed-v1`, KNOWLEDGE.md `34948c20…`. **Setup verified in 38 s, 5 calls; Audience in 13 s, 3 calls.** Content: the SMS channel's combobox had no exact label (`SMS_PICKER_CONTROL_UNBOUND`); the Doer spent 67 model calls observing and scrolling (no dispatch) and ended `SMS_PREVIEW_UNREACHED`. Teacher: `CODE_FIX_REQUIRED` (agreed). Corrected: the Observer binds the one combobox whose name says channel and not sender, domain, type, category or group (the script's live-verified rule). `needs_reconciliation`, draft saved, not published |
| 2026-12-14, **upgraded agent**, RCS, `05ece00e` | Orchestration accepted (script 34 s, agent 2 min 42 s). Loaded: strategy `a5e5bcfb…`, KNOWLEDGE.md `34948c20…`. **Every stage Observer-verified** (Setup 46 s / 7 calls, Audience 14 s / 3, Content 14 s / 2, Schedule 39 s / 3; 16 Doer calls in all) and **Preview reached**: exact name, campaign ID **19602** from two sources, bot, tags, template and exclude list confirmed there. Stopped `RCS_PREVIEW_FIELDS_UNVERIFIED`: the one Google Analytics row on Preview was read (one label, one value) and did not match On, Enabled or Yes. Corrected: the script's words (True, False) are accepted too, and an unmatched yes/no row now records the shape of what it showed (never the text). Teacher: `UI_EVIDENCE_GAP`, strategy unchanged. `needs_reconciliation`, draft 19602 saved, **not published** |

Diagnosis of a finished test job, names only and no values: `tools/fallback-test/live-test CHANNEL timeline`.

## Build and test offline

```bash
cd /srv/netcore/Netcore_service
# New tags each time, so no rollback image is overwritten. The candidate is the engines image plus the API.
TAG=$(date +%Y%m%d)
sudo DOCKER_BUILDKIT=1 docker build -t netcore-service:engines-$TAG .
sudo DOCKER_BUILDKIT=1 docker build --build-arg BASE=netcore-service:engines-$TAG \
  -t netcore-service:candidate-$TAG -f docker/fallback.Dockerfile .      # runs the service tests; fails on one

export NETCORE_PRIVATE_DIR=/srv/netcore-private NETCORE_IMAGE=netcore-service:engines-$TAG
P="-f compose.yaml -f compose.private.yaml"
sudo -E docker compose $P run --rm -w /opt/netcore/script offline /opt/venv/script/bin/python -m unittest discover -s tests
sudo -E docker compose $P run --rm -w /opt/netcore/segment offline /opt/venv/script/bin/python -m unittest discover -s tests
# Agent, with its real browser on local pages
T="tests/test_field_procedure.py tests/test_target_attach_repair.py tests/test_campaign_job.py tests/test_campaign_surface.py
   tests/test_transition_open_picker.py tests/test_transition_popup_settle.py tests/test_protect_actual_chromium.py
   tests/test_rcs_generic_runtime.py tests/test_whatsapp_campaign_channel.py tests/test_live_preview_schedule_shapes.py
   tests/test_sms_procedural_learning.py tests/test_segment_workflow.py"   # 5 known failures in the SMS file
sudo -E docker compose $P run --rm -e RUN_RCS_TTL_FIXTURE=1 -w /opt/netcore/agent offline \
  netcore-xvfb /opt/venv/agent/bin/python -m pytest -q -p no:cacheprovider $T

# The final image: both engines' browsers, then API, worker, engines and fallback together. No network, no secrets.
RUN="sudo docker run --rm --init --network none --user 10001:10001 --cap-drop ALL --cap-add SYS_CHROOT \
  --security-opt no-new-privileges:true --security-opt seccomp=docker/seccomp/chromium-seccomp.json --shm-size 256m \
  --tmpfs /tmp:mode=1777 --tmpfs /opt/netcore/agent/profiles:uid=10001,gid=10001,mode=0700 \
  --entrypoint netcore-entrypoint netcore-service:candidate-$TAG"
$RUN netcore-smoke
$RUN /opt/venv/service/bin/python -m unittest -v service.tests.image_check
# Only then, for live tests and deployment (keep the previous one for rollback):
sudo docker tag netcore-service:fallback-candidate netcore-service:fallback-candidate-before-$TAG
sudo docker tag netcore-service:candidate-$TAG netcore-service:fallback-candidate
```

## Deploy, after approval

The normal hybrid deployment: script first, the agent for every eligible failure of all four operations, no induced
failure. `service.env` must hold

```text
NETCORE_EXECUTION=live
NETCORE_AGENT_FALLBACK=campaign_whatsapp,campaign_sms,campaign_rcs,segment
```

and **no** `NETCORE_INDUCED_FAILURE` line (that setting is for acceptance tests only; `live-test` keeps it in the
test's own `test.env`). Check before `up`:

```bash
sudo grep -c '^NETCORE_INDUCED_FAILURE=.' /srv/netcore-private/service.env    # must print 0
```

The image is `netcore-service:fallback-candidate` (`NETCORE_FALLBACK_IMAGE` overrides it). Enable one operation at a
time if you prefer, as below; `service.env` is unchanged until the last line, so the fallback is off until then.

```bash
API="sudo docker compose --env-file /srv/netcore-private/service.env -f compose.service.yaml -f compose.fallback.yaml"
$API config --quiet && $API up -d && $API ps
curl -s http://127.0.0.1:8090/health
echo 'NETCORE_AGENT_FALLBACK=campaign_whatsapp' | sudo tee -a /srv/netcore-private/service.env   # one operation at a time
$API up -d
```

Roll back (jobs and learned strategies are kept):

```bash
sudo docker compose --env-file /srv/netcore-private/service.env -f compose.service.yaml up -d
```

## Live acceptance of the upgraded agent (2026-12-14): what was run, what remains

Approved by the owner and run as one bounded batch: the image retag (rollback `fallback-candidate-pre-upgrade`), one
read-only lookup of run 4's draft, and one fresh fallback run each for WhatsApp, SMS and RCS. Results are in
[Live results](#live-results). Each run that failed was diagnosed from its names-only timeline and corrected in code
with offline tests; **no correction was retried live**, by the batch's rules.

Remaining, for the next developer (each run needs the owner's authorization):

1. One run per channel on the final `fallback-candidate`, to verify the three corrections live: `whatsapp-6`, `sms-2`,
   `rcs-2`, each `prepare`, `preflight` (from the deployed state), then the usual steps below.
2. Learning over iterations: three more runs per channel, each with `preflight FROM` the previous run. Learning counts
   only when the next run's `<channel>_working_strategy_loaded` names the version the previous Teacher saved, and that
   version differs from its parent in guidance, not only in its version line.
3. Reconcile the drafts left by runs 3, 4, 5 and the SMS and RCS runs (all unpublished, kept): see the open items in
   [AGENT_AUDIT.md](AGENT_AUDIT.md).

`tools/fallback-test/live-test CHANNEL timeline` now also shows the field each tool call targeted, the Observer's
per-field true/false readback, Preview's unverified and not-displayed fields with value-free row diagnostics, and the
CDP guard's websocket close codes.

## Live acceptance, after approval for each run

Each run signs in twice, uses paid inference and leaves one draft.

### The live tests: one job per channel, beside the deployed API

Run them one channel at a time, WhatsApp, then SMS, then RCS, and finish each (`restore`) before the next one.
`tools/fallback-test/live-test CHANNEL ...` (a later run of a channel: `whatsapp-2`, with its own folder and volumes) runs one job in a Compose project of its own (`netcore-fallback-test-CHANNEL`,
port 8091), with its own job store, evidence, private folder (`/srv/netcore-private/fallback-test/CHANNEL`) and a copy of
the agent's state: without the approved Login skill in it, the agent refuses to sign in. The payload is that of the last
successful job of that channel on the deployed API, with a new name, a future date and the Google Analytics values.
The viewer is on, view-only, for both engines.

Run in one terminal, in this order. The deployed API is down from step 2 to step 4.

```bash
cd /srv/netcore/Netcore_service
C=whatsapp                                                    # then sms, then rcs

# 1. Prepare and check. No browser, no sign-in, no model call; the deployed API keeps running.
tools/fallback-test/live-test $C prepare 2026-12-31
sudo cat /srv/netcore-private/fallback-test/$C/payload.json   # review it; do not paste it anywhere
tools/fallback-test/live-test $C preflight [FROM]             # must end with PREFLIGHT PASSED
# FROM: an earlier run of the same channel (whatsapp-5) whose agent state, with what its Teacher learned, this run
# starts from. Without it the run starts from the deployed agent state.

# 2. After approval of the live run
tools/fallback-test/live-test $C stop-existing
tools/fallback-test/live-test $C start                        # shows the SSH command and address for the viewer

# 3. Once only
tools/fallback-test/live-test $C submit
tools/fallback-test/live-test $C watch                        # at most 45 minutes
tools/fallback-test/live-test $C inspect                      # should end with ALL CHECKS PASSED

# 4. Always, whatever happened
tools/fallback-test/live-test $C restore
```

**Viewer**, from a laptop: run the `ssh` command that `start` shows, and open the address below it. No display exists until the
job starts, so reload the page after `submit` until it connects. When the script ends, the picture goes away for a
moment; the page reconnects by itself and shows the agent's fresh browser. Detail: [BROWSER_VIEWER.md](BROWSER_VIEWER.md).

**Afterwards, in Netcore:** one draft with that name, not published, with every value, inclusion and exclusion.

| If | Then |
|---|---|
| `preflight` fails | Nothing was started. Fix the cause first; the deployed API still runs |
| `start` is not healthy after 2 minutes | `start` once more, else `restore`. Nothing was submitted |
| `submit` gets no answer | `submit` again: same idempotency key, so never a second job |
| `submit` is refused | `restore`. Nothing was submitted |
| `watch` gets no answer for 2 minutes, or 45 minutes pass | The job goes on. `watch` again; if it is stuck, `stop-test` |
| The job is `needs_reconciliation`, or was stopped | Look in Netcore for a draft. **Never submit again** |
| `restore` is not healthy after 2 minutes | `restore` again, then the command that it prints |

`restore` keeps the test's volumes: they are the evidence. `inspect` still works after it.

### By hand, on the deployed API

1. Set `NETCORE_AGENT_FALLBACK` to the operation, and `NETCORE_INDUCED_FAILURE` to the exact, new campaign name. Then
   `$API up -d`. The script fails for that name only, on the open Setup form, before it enters anything.
2. Submit the campaign once and poll the job.
3. Expect `succeeded`, `published: false`, `execution.engine: agent`, `execution.fallback.reason:
   script_failed_before_saving`, `execution.script.induced_failure: true`, `execution.agent.teacher.evidence:
   agent-teacher.json`. On success `teacher.ran` is false: see Teacher above.
4. In Netcore: one draft with that name, not published, with every value, inclusion and exclusion. Compare `campaign_id`.
5. Remove `NETCORE_INDUCED_FAILURE`, then `$API up -d`.

The segment script has no induced failure; its agent is accepted with its own commands ([SEGMENT_AGENT.md](SEGMENT_AGENT.md)).
