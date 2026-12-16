# Handover: status, architecture and roadmap (2026-12-14)

For the developer who takes over the project. It states what works, what was verified and how, how the parts fit
together, how to deploy and roll back, and what to do next, in order. Read [ONBOARDING.md](ONBOARDING.md) first for the
project in one minute and the reading order; this page is the reference for the current state.

**Status words.** *Implemented*: in the repository. *Tested offline*: passed in a container without network (real
Chromium on local pages where stated). *Verified live*: shown in a run against Netcore, with the run named. *Failed*:
a live run ended without the result. *Pending*: not done. *Known limitation*: accepted for now, with a reason.

## Current status

| Part | Implemented | Tested offline | Verified live | Pending / known limitation |
|---|---|---|---|---|
| Deterministic scripts (WhatsApp, SMS, RCS) | yes, `engines/script` | 119 of 119 | **yes**: all three to verified Preview through the API (2026-12-11, [API.md](API.md#live-acceptance-2026-12-11)) | Google Analytics fields are tested offline only (the fallback tests stop the script before it enters anything) |
| Segment (list and CSV upload) | yes, `segment/` | 37 of 37 | **yes** (2026-12-11) | Contact processing after the upload is not checked |
| API and worker | yes, `service/` | service tests pass; `image_check` 7 of 7 | **yes**, deployed (`netcore-service:api`, live mode) | No list or cancel endpoint; loopback only ([INTEGRATION.md](INTEGRATION.md#calling-it)) |
| Script-to-agent fallback (orchestration) | yes, `service/fallback.py`, all four operations | yes | **yes** for WhatsApp (5 runs), SMS (1), RCS (1): same job and payload, separate records, one sign-in per engine, fresh browser, cleanup, results in the API | **Not deployed.** Segment fallback not run live |
| WhatsApp agent | yes | yes | Setup and Audience verified (`878a6990`) | **Failed** in Content (CDP message size, corrected offline); Content, Schedule, Preview not shown live |
| SMS agent | yes | yes | Setup and Audience verified (`9a0876f9`) | **Failed** in Content (Channel binding, corrected offline); Content onwards not shown live |
| RCS agent | yes | yes | **Every stage verified, Preview reached** with exact name and ID 19602 (`05ece00e`) | **Failed** the Preview field check on one Google Analytics row (corrected in part offline) |
| Doer–Observer–Teacher | yes | yes | Doer and Observer as above; Teacher ran on SMS (`CODE_FIX_REQUIRED`) and RCS (`UI_EVIDENCE_GAP`) | No run saved a new strategy version; learning across runs not yet shown live |
| Skills and knowledge | yes | seeds verify; prompts tested | KNOWLEDGE.md loaded and hashed in every batch run | Teacher's per-field vocabulary; manual promotion |
| Docker and EC2 | yes | candidate builds and passes its checks | deployed API healthy after every test | Fallback candidate not deployed: live acceptance incomplete |

No agent run has yet ended `succeeded`. **The system is not production-tested as a hybrid**: the deployed service runs
the scripts only.

## Live evidence

All runs used `tools/fallback-test/live-test` (an isolated Compose project beside the deployed API, induced script
failure in Setup before anything was saved). Details per run: [FALLBACK.md](FALLBACK.md#live-results).

| Run | Job | Last stage verified by the Observer | Outcome | Netcore draft |
|---|---|---|---|---|
| WhatsApp 1, 2 | `1a830a79`, `caff37c5` | none | agent stopped on Setup (Observer timing; corrected) | none |
| WhatsApp 3 | `8eb941c2` | Setup | uncertain write in Audience (corrected) | ID 18063, DRAFT, kept |
| WhatsApp 4 | `d3a1fc29` | Setup | uncertain write in Audience (corrected) | found on Drafts page 1, kept |
| WhatsApp 5 | `878a6990` | Audience | CDP websocket 1009 in Content (corrected) | saved, not looked up |
| SMS | `9a0876f9` | Audience | Channel control not bound (corrected) | saved, not looked up |
| RCS | `05ece00e` | Schedule, then Preview reached and identified | one Preview row unverified | ID 19602, saved, **not published** |

Every job above is `needs_reconciliation` except runs 1 and 2 (`failed`, nothing saved). Nothing was published or sent.
Reproduce a diagnosis with `tools/fallback-test/live-test CHANNEL timeline` (names, codes and counts only).

Measured speed ([AGENT_AUDIT.md](AGENT_AUDIT.md#speed-measured)): the script finishes a whole campaign in about 34 s;
the RCS agent needed about 1 min 47 s of campaign work plus a 28 s sign-in, with 16 Doer model calls.

## System architecture

```text
 internal website (backend)                         EC2 host (Amazon Linux 2023), Docker
 ─────────────────────────                          ─────────────────────────────────────
 POST /make_campaign_whatsapp|sms|rcs, /make_segment
   Authorization: Bearer <key>, Idempotency-Key ──▶ api container (FastAPI, 127.0.0.1:8090)
 GET /jobs/{id}  ◀── status and result ───────────    │ validates, stores the job (SQLite, data volume)
                                                     ▼
                                                   worker container (one job at a time)
                                                     │
                     ┌───────────────────────────────┴─────────────────────────────┐
                     ▼                                                             ▼
         script engine (engines/script/run.py)                     segment module (segment/run_segment.py)
         Playwright Chromium, headed under Xvfb                    S3 CSV ─▶ new list ─▶ upload
         Setup ─▶ Audience ─▶ Content ─▶ Schedule ─▶ Preview
                     │ failed before saving anything, operation enabled for fallback
                     ▼
         agent (engines/agent), fresh browser, from Login     (candidate image only, docs/FALLBACK.md)
           LangGraph controller ─▶ Login Doer ─▶ Campaign Doer (Deep Agents, OpenAI)
                                     tools: set_<channel>_field, advance_<channel>, generic browser tools (MCP)
                                     Observer: independent page readback after every write
           after the browser closes: Teacher reviews the sealed evidence ─▶ validated strategy version
```

- Each engine runs as a subprocess with its own pinned virtualenv; the service never imports an engine.
- Each stage's Next Step saves a draft in Netcore. A job is `failed` only when it is proved that nothing was saved;
  otherwise `needs_reconciliation`, and a person looks. Nothing is ever retried automatically.
- Two sign-ins at most per job, over both engines. Every engine stops at Preview: publishing is out of scope.

### The fallback, step by step

```text
worker ─▶ ScriptAdapter: run.py --payload  ─▶ result.json
           │ succeeded ─────────────────────────────────────────────▶ job succeeded (engine: script)
           │ needs_reconciliation ──────────────────────────────────▶ job needs_reconciliation (never the agent)
           │ failed, saved_in_netcore: none, operation in NETCORE_AGENT_FALLBACK, sign-ins left
           ▼
         service/fallback.py ─▶ AgentAdapter: engines/agent (modules/campaign_job.py) with the same payload and job ID
           │ the agent's own result, evidence folder and Teacher record are kept apart from the script's
           ▼
         job result: engine agent, fallback.used true, script and agent records side by side (docs/INTEGRATION.md)
```

### The agent's learning lifecycle

```text
 skills/<channel>/SKILL.md (stable, human-approved)      skills/campaign/KNOWLEDGE.md (shared facts, evidence labels)
 strategy.generic.json/.md (seed)                        │
          │                                              │
          ▼                                              ▼
 working strategy: latest validated version in the agent-state volume (.runtime-state/<channel>/strategies/generic)
          │ loaded and hashed by every Doer (<channel>_working_strategy_loaded)
          ▼
 Doer acts ─▶ Observer verifies each field ─▶ evidence ledger (no AI) ─▶ browser closed
          ▼
 Teacher (one or few model calls) proposes changes ─▶ Python validation (no payload, permission or safety change,
 cited evidence, registered tools only) ─▶ new version only when the guidance changed ─▶ next Doer loads it
```

The deployed fallback uses one shared agent-state volume, so every job loads the last saved version. Test runs use
their own volumes; `live-test CHANNEL preflight FROM` starts from an earlier test run's state. Promoting a test
volume's strategy into the deployed volume is a manual, reviewed copy.

## Development workflow

Everything runs on the EC2 host in Docker (Docker needs `sudo` there). Nothing below reaches Netcore or a model.

| Task | Command or place |
|---|---|
| Environment smoke | `sudo -E docker compose -f compose.yaml -f compose.private.yaml run --rm offline netcore-smoke` |
| API tests (host) | `python3.11 -m unittest discover -s service/tests -t .` |
| Script and segment tests | [README.md](../README.md#tests) |
| Agent tests, with real Chromium | [FALLBACK.md](FALLBACK.md#build-and-test-offline); 170 known failures on empty volumes (2026-12-16; 163 expected on the deployed volumes), compare names with the baseline |
| Validate a script payload, no browser | `run.py --payload FILE --validate-only` inside the image |
| Run one script campaign or segment by hand | [engines/script/README.md](../engines/script/README.md), [SEGMENT_MODULE.md](SEGMENT_MODULE.md) (live: authorized only) |
| Run the agent alone | `engines/agent/app/cli.py` inside the engines image ([engines/agent/README.md](../engines/agent/README.md)); live: authorized only |
| Test the fallback live | [FALLBACK.md](FALLBACK.md#the-live-tests-one-job-per-channel-beside-the-deployed-api) |
| Watch a run | the view-only noVNC viewer: [BROWSER_VIEWER.md](BROWSER_VIEWER.md) |
| Inspect a job | `GET /jobs/{id}`; on the host `sudo docker compose --env-file /srv/netcore-private/service.env -f compose.service.yaml run --rm --no-deps -T --entrypoint /opt/venv/service/bin/python worker -m service admin show JOB` |
| Diagnose an agent run | `live-test CHANNEL timeline` (test jobs); codes in [AGENT_AUDIT.md](AGENT_AUDIT.md) |
| Change a skill | edit the channel's `SKILL.md` (RCS: hash-pinned by `skills/rcs/version.json`, an approved change updates both); WhatsApp/SMS seed strategies are renders of their JSON (`engines/agent/AGENTS.md`) |
| Evaluate Teacher output | the run's `<channel>-teacher-review.json` and the strategy store's `strategy.diff` per version; a version is useful only if its guidance differs from the parent and a later run's Observer verifies what it taught |

Rules that apply to everyone: [CLAUDE.md](../CLAUDE.md) (Preview only, no live run or paid model call without
authorization, never read private evidence or credentials, never retry an uncertain write).

## Deployment

**Deployed now:** `netcore-service:api` with `compose.service.yaml`: script engine and segment module, live mode, no
agent. Healthy at the end of 2026-12-14 (`GET /health`: ok, worker running).

**Candidate:** `netcore-service:fallback-candidate`, the API with both engines and the fallback, built from the final
commit (image identities: [below](#image-identities)). It is **not deployed**, because no agent run has yet succeeded
live. Deploy it only after the live checks in the roadmap pass and the owner approves.

How to deploy it then, with the normal hybrid settings (no induced failure):
[FALLBACK.md](FALLBACK.md#deploy-after-approval). In short:

```bash
cd /srv/netcore/Netcore_service
sudo grep -c '^NETCORE_INDUCED_FAILURE=.' /srv/netcore-private/service.env     # must print 0
echo 'NETCORE_AGENT_FALLBACK=campaign_whatsapp,campaign_sms,campaign_rcs,segment' | sudo tee -a /srv/netcore-private/service.env
sudo docker compose --env-file /srv/netcore-private/service.env -f compose.service.yaml -f compose.fallback.yaml up -d
curl -s http://127.0.0.1:8090/health
```

Roll back to the scripts-only service (jobs and learned strategies are kept in their volumes):

```bash
sudo docker compose --env-file /srv/netcore-private/service.env -f compose.service.yaml up -d
```

Older candidates are kept as `fallback-candidate-pre-upgrade` and `fallback-candidate-1211`; never remove a volume
(`netcore-service_*`, `netcore-api_*`, `netcore-fallback-test-*`): they hold jobs, learned strategies and evidence.

### Image identities

Built on 2026-12-14 from a `git archive` export of commit `688355e` (the implementation commit; root `docs/` are not
part of any image), each labelled `org.opencontainers.image.revision=688355ea95de45803575b601af210c7767270692`:

| Tag | Image ID | What |
|---|---|---|
| `netcore-service:engines-688355e` (also `agent-upgrade-engines`) | `bbeb0ee65720` | both engines, for development and tests |
| `netcore-service:candidate-688355e` (also `fallback-candidate`, `agent-upgrade-candidate`) | `9f9da4c66ceb` | the API with both engines and the fallback: the deployment candidate |
| `netcore-service:api` | `5c3f6f0f1ac9` | **deployed**: API, scripts and segment, no agent |
| `netcore-service:fallback-candidate-pre-upgrade` | `537b59f76b27` | the candidate before the upgrade (rollback) |

On these exact images: agent suite 1,618 passed and the 172 known failures (same names as the baseline), focused
Chromium set 175 passed with its 7 known failures, script 119 and segment 37 passed, lookup 12 passed, candidate smoke
and `image_check` passed. To check that an image matches a commit:
`sudo docker inspect IMAGE --format '{{index .Config.Labels "org.opencontainers.image.revision"}}'`.
Rebuild exactly: `git archive COMMIT | tar -x -C DIR`, then the two builds of [FALLBACK.md](FALLBACK.md#build-and-test-offline)
in `DIR`, with `--label org.opencontainers.image.revision=COMMIT`.

### Provided separately (not in Git)

- Host access (SSH) to the EC2 instance and `sudo` for Docker.
- `/srv/netcore-private`: `.env` (Netcore login, OpenAI key), `service.env` (mode, S3 prefixes, limits), `api-key`,
  `fixtures/` (the agent's approved payloads), `fallback-test/` (test runs' payloads and job IDs). Ask the owner.
- The agent's approved Login skill and learned strategies live in the Docker volume
  `netcore-service_agent-runtime-state`, not in Git.
- AWS access for segments comes from the instance role.
- Write access to the GitHub repository.

## Roadmap

In order. Each item needs the owner's authorization for any live run.

### 1. Verify the four corrections live (one run per channel)

- **Implemented:** CDP message limit and no request bodies (`browser/navigation_guard.py`, `browser/readonly_cdp.py`);
  SMS Channel binding by name (`modules/rcs/surface.py`); Preview yes/no vocabulary and value shapes (same file);
  one re-bind of a stale option (`modules/rcs/tools.py`). Tested offline.
- **Incomplete:** none of them ran live.
- **Why:** they are the only known blockers between each channel and a verified Preview.
- **Evidence:** runs `878a6990`, `9a0876f9`, `05ece00e` ([AGENT_AUDIT.md](AGENT_AUDIT.md#live-batch-2026-12-14-findings-and-corrections)).
- **How:** `live-test whatsapp-6 prepare`, `preflight`, `stop-existing`, `start`, `submit`, `watch`, `inspect`,
  `timeline`, `restore`; then `sms-2`, `rcs-2`.
- **Done when:** each job is `succeeded` with `engine: agent`, `outcome: preview_verified`, `published: false`, or a
  new failure is diagnosed to a named cause with its timeline.

### 2. Google Analytics row at RCS Preview

- **Implemented:** the Observer records `value_shapes` for an unmatched yes/no row.
- **Incomplete:** the row's wording is unknown; if it is not True/False, the vocabulary needs that word.
- **Why:** it is the only field that stopped the RCS agent at a reached, identified Preview.
- **How:** after the next RCS run, `live-test rcs-2 timeline | grep preview_diagnostics` and read
  `google_analytics_tracking.value_shapes`. Add the word to `matching` in `modules/rcs/surface.py` with a test in
  `tests/test_campaign_surface.py`.
- **Done when:** RCS Preview verifies with the row read, or the row is documented as not a yes/no value and handled.

### 3. Learning across executions (three-iteration evaluation)

- **Implemented:** versioned strategies, Teacher review, validation, no header-only versions, `preflight FROM`.
- **Incomplete:** no live run has saved a new version; improvement over iterations is unproven.
- **Why:** the brief's Doer–Teacher goal; it also decides whether the agent gets faster on repeat payloads.
- **How:** per channel, three runs chained with `preflight FROM`; compare the Teacher's saved version (strategy store
  `strategy.diff`) with what the next run loaded (`<channel>_working_strategy_loaded`) and whether the stage it
  targeted verified with fewer model calls.
- **Done when:** a version saved by run N is loaded by run N+1 and measurably changes its behaviour.

### 4. Reconcile the kept drafts

- **Implemented:** the read-only lookup tool (`tools/fallback-test/lookup.py`) and `live-test CHANNEL resolve`.
- **Incomplete:** runs 3, 4, 5, SMS and RCS are `needs_reconciliation`; the admin tool has no "partial draft kept"
  state, so their status cannot be closed truthfully.
- **Why:** an open job means "a person must look"; leaving them open is correct until a state for kept drafts exists.
- **How:** add a resolution value for "draft kept, not published" in `service/admin.py` with tests, then look each
  name up once (`live-test CHANNEL lookup NAME`) and resolve it. Never delete or publish a draft automatically.
- **Done when:** every test job is closed with its draft's ID and status in the note.

### 5. Teacher vocabulary per field procedure

- **Implemented:** the Teacher sees the field procedure in the tool list and strategy (`modules/*/campaign_learning.py`).
- **Incomplete:** `Diagnosis.approach` (`modules/rcs/workflow.py`) and the SMS review schema describe primitive steps.
- **Why:** lessons such as "procedure failed with code X on field F; method Y verified" cannot be expressed exactly.
- **How:** extend the schema with procedure-level approaches; cover with `tests/test_sms_procedural_learning.py`.
- **Done when:** a Teacher proposal for a failed procedure validates and renders into the strategy.

### 6. Script self-healing (the healing agent proper)

- **Implemented:** the fallback, the evidence files ([FALLBACK.md](FALLBACK.md#evidence-for-people-and-for-the-healing-agent)), `script/versions` design.
- **Incomplete:** no automated repair of `engines/script` from agent evidence.
- **Why:** the script is 3 to 4 times faster than the agent and deterministic; repairing it is the long-term fix.
- **How:** [HEALING_AGENT.md](HEALING_AGENT.md): versioned candidates, offline validation, rollback.
- **Done when:** a script candidate generated from a failed run passes offline tests and one authorized live run.

### 7. Speed and cost

- **Measured:** Setup 38 to 58 s and 5 to 7 model calls; sign-in 26 to 31 s.
- **How:** read `model-usage.json` per run for tokens; reduce Observer resampling (16 to 19 readbacks in Setup) and
  look at whether `advance_*` waits are longer than needed. Keep every safety check.

### 8. Regression coverage and the known failures

- 170 agent tests fail on empty volumes (2026-12-16; 163 expected on the deployed volumes, as nine of the original 172 were
  resolved, [AGENT_AUDIT.md](AGENT_AUDIT.md#agent-regression-audit-2026-12-16)); most need retained private run records or describe older
  behaviour ([AGENT_AUDIT.md](AGENT_AUDIT.md#the-172-failing-tests)). Fix or retire them group by group, never by
  deleting a test to pass.

### 9. Production hardening

- Monitoring: poll `GET /health`; alert on `needs_reconciliation` jobs. The API listens on loopback only; exposing it
  to the website's backend is a network decision ([INTEGRATION.md](INTEGRATION.md#calling-it)).
- Job store backups (the `netcore-api_data` volume), log retention, and a decision on deploying the fallback.

### 10. Website integration

- The full-stack developer integrates the API from [INTEGRATION.md](INTEGRATION.md). No frontend is built here.

## Repository and Git

- Work is on `main` of `github.com/aryanlokhande1/netcore-cep-automation`. The old `hard-coded-script` branch
  (`4ee7908`) is the script's own history: never merge it. `script-healing-agent` (`62df1fe`, a colleague's, 2026-12-14)
  is a single standalone commit with unrelated history (a `healing_agent` folder); it was left untouched and is not
  part of `main`.
- **Known exposure in public history:** commits before the integration commit `2a19cf6` (the agent repository's
  history, already on GitHub) contain `modules/rcs/payload.json` and `modules/sms/payload.json` with approved campaign
  values (names, lists, tags, templates). They are not in the current tree, but they remain in history; removing them
  needs a history rewrite and force-push, which is an owner decision. No credentials are known to be in history.
- Never commit `secrets/`, `.env`, payloads, traces, screenshots or database files; `.gitignore` covers them, but
  review `git diff --staged` before every commit.
