# Segment agent: architecture review and plan

Date: 2026-12-10. **Proposal only: nothing described here is implemented.** Based on reading the source at
`f074002` plus the uncommitted segment module. No browser, container or Netcore run was made for it.

Purpose: an agent (Doer, Observer, Teacher) that creates a list and fills it by CSV upload by working the
Netcore pages itself. The deterministic script (`segment/`) stays the primary path and does not change.

Items marked **[verify]** were not established by this review and have a check in section 8.

## 1. Architecture

```
operator command (payload, approved digest, expiry)
  |
  v
input preparation: script venv subprocess          S3 download + csv_check, private file in /tmp
  |  returns path, SHA-256, row count              (no contact values)
  v
Login: existing autonomous Login and protected tab
  v
LangGraph attempt, module modules/segment
  Doer     -> in-process MCP -> generic browser tools + segment tools -> Stagehand/CDP -> Netcore
  Observer -> independent readback before and after every persistent action
  v
browser cleanup -> Teacher (sealed, sanitized evidence) -> segment strategy -> segment result JSON
```

Decisions:

1. **New module `engines/agent/modules/segment`, not a `RegularChannel`.** That class and the RCS `Attempt`
   require a campaign name, schedule and Preview.
2. **The Doer does the work; four tools own the four writes.** The Doer logs in, navigates, searches, types,
   chooses options and decides when to act. The generic tools already refuse create, save, upload and submit
   controls (`FORBIDDEN_CONTROL`), and that stays so. Each write is one argument-free segment tool that
   performs one click or file selection.
3. **Each engine keeps its own venv.** The agent venv has no Boto3. The existing `segment/` code prepares the
   CSV as a subprocess; the agent never imports it.
4. **One live write attempt per list name.** The three-iteration loop is only for iterations with no write.

## 2. What is reused

| Component | Where | Use |
|---|---|---|
| Autonomous Login, protected tab, cleanup | `modules/whatsapp/workflow.py::run_human_assisted`, `modules/login` | as is, plus a command-name entry |
| MCP router, role scopes, step client | `app/browser_mcp.py`, `app/browser_mcp_client.py` | as is; tools come from the registered Doer |
| Generic browser tools | `browser/capabilities.py` | as is, through a segment capability adapter |
| Page-text whitelist | `BrowserCapabilities.public_text` | basis of the contact-data protection |
| Navigation guard, raw CDP | `browser/navigation_guard.py` | as is; it intercepts documents only, so the contacts API calls pass |
| Node identity checks | `browser/observed_control.py` | binds each write to the exact control |
| Single-use claim (exclusive create plus fsync) | `modules/whatsapp/unattended.py::claim_write` | one claim per persistent action |
| Strategy engine, versions, rollback | `learning/procedural.py::LearningChannel` | own seed and own store |
| Teacher | `modules/sms/review.py::review_generic_campaign` | as is, plus a knowledge opt-out (below) |
| Evidence ledger, stage guidance | `learning/evidence_ledger.py`, `learning/doer_context.py` | own ledger spec; no knowledge store |
| S3 download, CSV validation, payload | `segment/s3_input.py`, `csv_check.py`, `payload.py` | by subprocess |
| Page evidence | `segment/ui.py` and the live script run | seed strategy and Observer selectors |

Three things must **not** be reused:

- The campaign click guard (`V2BrowserTools.install_guard`): it blocks Save and Next Step clicks and would
  break the segment's own writes. The segment installs its own guard, which denies publish, activate and
  send, and allows a write control only during its claimed dispatch.
- The RCS retry rule: with independent attempts it lets a run retry after a persistence claim.
- The shared knowledge base: the Teacher writes proposals into it, and its campaign entries would also be
  offered to the segment Doer. Both directions are switched off, so learning stays in the segment strategy.

## 3. New files and edits

New, in `engines/agent/`:

| File | Content |
|---|---|
| `modules/segment/contract.py` | payload loading, approved values, stage fields, action names |
| `modules/segment/workflow.py` | LangGraph attempt, retry rule, reconciliation, result |
| `modules/segment/tools.py` | Doer tools, the write dispatcher, the upload |
| `modules/segment/capability_adapter.py` | connects `BrowserCapabilities` to the segment |
| `modules/segment/observer.py` | page-state predicates and write verification |
| `modules/segment/actions.py` | the action journal (section 7) |
| `modules/segment/learning.py` | `LearningChannel` binding |
| `modules/segment/result.py` | `netcore.segment.result` v1 |
| `modules/segment/skill/` | `SKILL.md`, `strategy.seed.json`, `strategy.seed.md` |
| `tests/test_segment_*.py` | focused tests |

New, outside it: `segment/prepare_input.py`, `docker/bin/netcore-segment-agent`, `compose.segment-agent.yaml`,
`docker/segment-agent.Dockerfile` (the agent source is baked into the image). Compose and Dockerfile additions
need approval.

The skill lives under `modules/segment/skill/`, not `skills/segment/`: the `agent-skills` volume hides
anything new added to `skills/` in the image.

Edits to shared engine code, all additive:

| File | Edit | Why |
|---|---|---|
| `app/cli.py` | `segment` subcommand | entry point |
| `modules/whatsapp/workflow.py:1662` | add `segment` to the command set | otherwise autonomous Login is refused |
| `modules/login/autonomous.py` | channel `segment`; scope `THROUGH_VERIFIED_UPLOAD_REQUEST` | grants accept only the three campaign channels, and a non-Preview scope may not carry a digest |
| `modules/sms/review.py` | let a channel opt out of knowledge proposals | keeps learning inside the segment |
| `app/browser_mcp.py`, `app/browser_mcp_client.py` | only if SMS-specific branches get in the way **[verify]** | error names are SMS-specific |

**Stage names.** `setup/audience/content/schedule/preview` are fixed in the strategy schema, the Teacher's
output schema and the ledger. Version 1 uses those five slots unchanged, with segment titles in the contract:

| Slot | Segment meaning |
|---|---|
| `setup` | lists page, name check, create list |
| `audience` | Identified, Bulk upload, CSV upload |
| `content` | Fix typos, selected list, upload options, attribute mapping |
| `schedule` | submit the request, confirmation, Done |
| `preview` | final List ID check (read-only, done by the Observer) |

This leaves stored RCS, SMS and WhatsApp strategies untouched. The cost is odd labels. Making stage names
configurable per channel is cleaner, but edits the schema that validates the restored intelligence.

## 4. SKILL.md and strategy

`SKILL.md` is stable and changes only with separate approval:

1. Goal and what "finished" means
2. Stage slots and the fields verified in each (table above)
3. Tools, and when each may be called
4. The four persistent actions: call once, never repeat, stop if uncertain
5. Contact data: never read, request, type or report it; what is withheld on the mapping page
6. Stop conditions, and what the Observer decides rather than the Doer

`strategy` is the learned part, in the existing format: structured JSON, with `strategy.md` rendered from it.
It has stage notes, procedures (`primary`, `alternative`, `recovery`, `observation`), don'ts and evidence
references. The seed is written from the verified script run:

| Stage | Seed guidance |
|---|---|
| setup | wait for the lists table to settle before judging a search; long names appear shortened, so an absent exact match is not proof; clear the search before creating |
| audience | Identified and Bulk upload may already be selected, so read before clicking; **choosing the file uploads it at once** |
| content | the Next Step control stays disabled until the upload finishes; read the toggle before changing it; the mapping is filled in by Netcore, so verify it and never edit it |
| schedule | the same Next Step control submits the request; IDs appear on the confirmation page; Done returns to the lists |

Seed procedures start as seed guidance, not as agent-verified: the script's success is not agent evidence.

## 5. Tools and file upload

| Tool | Kind | Effect |
|---|---|---|
| `open_segment_lists` | navigation | fixed lists route (entry tool) |
| `observe_segment` | read | stage, verified fields, allowed next actions |
| `advance_segment` | navigation | open the form, go to the upload page, press Done; refuses any write |
| `create_segment_list` | **write 1** | Save on the create form |
| `upload_segment_csv` | **write 2** | select the prepared file |
| `save_upload_options` | **write 3** | Next Step on the upload tab |
| `submit_segment_upload` | **write 4** | Next Step on the mapping tab |

No tool takes arguments, apart from the generic browser ones. Generic tools stay as they are, without
screenshot and pointer. MCP exposes only the tools valid for the current stage and role; the Observer and
Teacher get no write tools.

### File upload

The agent engine has no upload support today. Two mechanisms were found:

- **Stagehand v4 `locator.set_input_files`**, which takes a local path or an in-memory payload. The current
  documentation describes it: it serializes the file in memory, limit 50 MiB (ours is 10 MiB).
  **[verify]** that the pinned 4.4.0 has it, and that its transport and logs never record the content.
- **CDP `DOM.setFileInputFiles`** through the existing guard, which takes a path only.

**Recommendation: Stagehand first, with CDP as the alternative chosen at build time** if either check fails.
The choice is fixed before any live run. There is no runtime fallback, because a second attempt is a second upload.

Safety of `upload_segment_csv`:

- The path comes from the prepared input. The model cannot supply it, and is told only the file name.
- Immediately before dispatch: the file is a regular private file inside the run's temporary directory, its
  SHA-256 equals the validated one, the page is the upload page of the created list, there is exactly one
  file input, and nothing is uploaded yet.
- The native file picker is never opened.
- The file is deleted when the run ends, whatever the outcome.

### Keeping contact data from the model

- `public_text` already returns only known labels and approved payload values; other text becomes empty. The
  segment's label list must contain interface words only. Default values are not given to the model.
- On the mapping slot, generic observe, inspect and screenshot are withheld as a second barrier. The Observer
  reads the column name, attribute and default-value match, never the sample cells, and returns names and booleans.
- The existing Teacher receives the whole approved payload, so the segment passes a reduced one: list
  name, attributes, options. No S3 location, no default values.
- Network evidence keeps method, path and status only. Request and response bodies are never read: the upload
  request contains the contacts.

## 6. Doer, Observer, Teacher

1. The Doer loads `SKILL.md` and the segment strategy for its stage.
2. It observes, acts and reads the Observer's verdict after each action.
3. Before a write, the Observer independently confirms the preconditions; afterwards it confirms the result.
   The Doer's own claim of success never counts.
4. The run stops on completion, an uncertain write, a conflict, exhausted approaches or the budget.
5. The browser closes, then the Teacher reviews the sealed evidence.
6. The Teacher either writes a new segment strategy version, citing evidence, or classifies the failure as
   `CODE_FIX_REQUIRED`, which no strategy text can repair. A validator checks the revision before activation;
   the parent version is kept for rollback.

| Checkpoint | Observer evidence |
|---|---|
| name unused | settled search; absent, exists, possible or inconclusive |
| list created | one successful create request, and the add-contacts form |
| CSV uploaded | one successful upload request, the exact file name, Next Step enabled |
| right list | the list chip equals the payload name; `list_id` from the page address |
| options saved | one successful request, and the mapping tab |
| mapping correct | every column and attribute equals the payload, and defaults match |
| request submitted | one successful request, and the confirmation heading |
| final | after Done: an exact-name lookup whose List ID agrees with the earlier source |

### Learning plan

| Level | Netcore | Model | Covers |
|---|---|---|---|
| A. Offline pages | none | none | all tools, guards, uncertainty, masking, all five stages with a scripted Doer |
| B. Read-only live, up to 3 iterations | reads only | yes | Login, lists page, name check, create form opened and filled but not saved |
| C. One end-to-end run, new list name | four writes | yes | everything |

Level B enforces read-only in code: the four write tools are not registered. **Limit:** pages after list
creation cannot all be reached without writing. The mapping and confirmation pages can be practised live only in
C, so their guidance rests on the script's evidence. Opening the upload page of the list the script already
created may extend B safely, but that entry route is unverified **[verify]**, and needs your approval.

After C the Teacher may update the strategy, but nothing reruns automatically.

## 7. State and persistent actions

Each action has its own journal file, kept in the private state volume and keyed by tenant and **list name**,
so a later run with another payload or run ID still finds it:

```
intended -> claimed (exclusive create, fsync) -> dispatched -> verified
                                                    \-> uncertain   (stop, reconcile)
```

- Order is enforced: create, upload, options, submit. Each needs the previous one verified in the same run.
- The claim is written before the dispatch. If a claim exists, the tool refuses. A crash after a claim counts as uncertain.
- A claim without proof of dispatch also counts as uncertain. Claims are never deleted to allow a retry.
- Any claimed action, even a verified one, makes the attempt non-repeatable. This replaces the RCS retry rule.

| Stopped after | Known state | What happens next |
|---|---|---|
| before any write | nothing created | another iteration allowed, if the Teacher produced a valid revision |
| create uncertain | list may exist | read-only name lookup; report the result; operator decides |
| create verified, upload not dispatched | empty list | reported with its ID; no automatic resume |
| upload uncertain or verified | file may be on Netcore's side | reported; never sent again |
| options uncertain | no confirmed request | reported |
| submit uncertain | contacts may be importing | look for IDs read-only; never resubmitted |

Reconciliation is read-only: it opens the lists page, looks up the name and reads the List ID. It cannot
prove that contacts were not imported, so an uncertain submit stays `uncertain` (exit 3) even when the list is found.

Resuming a half-finished list is out of scope for version 1. A new run uses a new list name.

### Authorization

The operator approves a digest covering the payload **and the CSV's SHA-256**, with an expiry. Input
preparation prints the digest first; the run refuses if the S3 object changed afterwards.

### Result

`netcore.segment.result` v1, same statuses and exit codes (0, 1, 2, 3, 4, 130). Two additions are needed: an
`engine.name` of `agent`, and an optional `agent` section (attempt ID, strategy version and digest, Teacher
classification, iterations). Script results stay valid; consumers must ignore unknown keys.

## 8. Implementation and tests

| Step | Work | Needs the operator |
|---|---|---|
| 0 | Git checkpoint (section 9) | approval |
| 1 | Contract, action journal, result, input preparation, unit tests | no |
| 2 | Observer, tools, upload, adapter, MCP registration | no |
| 3 | Workflow, Login and grant edits, learning binding, SKILL.md, seed | no |
| 4 | Offline page fixtures with invented contacts; consolidated tests | one image build and one test session |
| 5 | Level B, read-only live | authorization: live and inference |
| 6 | Level C, one end-to-end run | separate authorization with the new list name |

The consolidated session in step 4 runs, in one go:

1. Upload checks in the pinned environment: does Stagehand 4.4.0 have `set_input_files`, does it fire the
   page's change event, does the file content appear in any log or trace.
2. Focused segment tests: every write dispatched once; a claim blocks a second dispatch across processes; a failure
   before, during and after each dispatch gives the right state; writes absent in read-only mode; order enforced;
   wrong path, changed file, second file input and wrong list all refused.
3. Contact-data test: invented values placed on the mapping page must appear nowhere in model input, traces,
   Teacher evidence, result or artifacts.
4. Learning test: a Teacher revision changes only the segment store; RCS, SMS and WhatsApp store digests and the
   knowledge base stay identical.
5. Regression: agent suite against its baseline (1,473 passed, 160 known failures, 306 skipped on Windows),
   script 71 tests, segment 33 tests.

Level C passes only if all of these hold: exit 0; four actions each dispatched once and verified; a List ID confirmed
by two sources; an Upload Request ID; no contact values in any artifact; the file deleted.

## 9. Git checkpoint

State: branch `main` at `f074002`, 6 modified files and 24 untracked paths (plus this plan), nothing staged.
Proposal, on a new branch `checkpoint/segment-script`, with no push:

1. **Viewer and runtime settings (Phase 2C)**
   - `viewer/`, `tools/netcore-viewer`, `tools/netcore-runtime-env`
   - `docker/viewer.Dockerfile`, `docker/apt-https.sh`, `docker/bin/netcore-{display,explore,netcheck,smoke,xvfb}`
   - `compose.{viewer,explore,explore-login,explore-segment,runtime}.yaml`
   - `docs/BROWSER_VIEWER.md`, `docs/ENV_SETUP.md`
   - the viewer parts of `Dockerfile`, `.dockerignore`, `CLAUDE.md`
2. **Deterministic segment module**
   - `segment/`, `docker/segment.Dockerfile`, `docker/requirements-script-segment.txt`
   - `docker/bin/netcore-segment`, `docker/bin/netcore-segment-check`, `compose.segment.yaml`
   - `config/segment-payload.example.json`, `config/script.env.example`, `docs/SEGMENT_MODULE.md`
   - the segment parts of `Dockerfile`, `.dockerignore`, `CLAUDE.md`
3. **This plan**: `docs/SEGMENT_AGENT_PLAN.md`

`Dockerfile`, `.dockerignore` and `CLAUDE.md` contain both, so they are split with `git apply --cached`.

Before committing:

- Leave out the file named `\` at the repository root: owned by root, 1,622 bytes, origin unknown, not opened.
  It was probably left by a mistyped command. The operator should inspect and remove it.
- `local_csv_check/` holds real contacts. It is excluded only in this clone (`.git/info/exclude`);
  confirm it is not staged.
- Scan the staged changes for credentials, contact values and the S3 location.
- `docs/SEGMENT_MODULE.md` still says "not yet run"; update it to record the successful live run.
- Keep `core.autocrlf=false`.

## 10. Risks

| Risk | Handling |
|---|---|
| Pages after creation cannot be practised without writing | seed from script evidence; accept that the single run may stop early |
| Contact values on the mapping page reach the model | whitelist, tools withheld, leak test |
| Stagehand logs the file content | checked offline before any live use; CDP alternative |
| Shared edits affect RCS, SMS or WhatsApp | additive edits only; regression and store-digest tests |
| A partial run leaves an empty list in Netcore | reported with its ID; removing it is manual |
