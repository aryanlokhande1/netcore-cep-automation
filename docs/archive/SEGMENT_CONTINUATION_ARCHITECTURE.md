# Segment agent: continuation and recovery architecture

Date: 2026-12-10. **Architecture review only; nothing is implemented.** Changes the recovery parts of
`docs/SEGMENT_AGENT_FILE_PLAN.md` (its sections 5.6, 5.7 and the journal tree).

Evidence labels: **[live]** seen in a verified run or capture; **[docs]** Netcore documentation; **[code]** read in this
repository; **[unknown]** not established.

## 1. Assessment

The proposal is right, and the earlier "use a new list name" rule was wrong for production. A list is a lasting thing with an
ID; only the upload is transient. Recovery should therefore keep the **list** and judge the **upload** separately.

Four points shape the design:

1. **Creating a list and submitting an upload are the two actions that matter.** Choosing the file and saving options
   happen inside an upload that is not yet submitted.
2. **An unfinished upload should be treated as lost when its browser is lost.** See section 2.
3. **CREATE and CONTINUE meet at the same drawer**, so they differ only in how they reach it. This is a small addition,
   not a second workflow.
4. **At attribute mapping, a Teacher can rarely help.** The mapping is filled in by Netcore and only read by us. If it is
   wrong, the payload or Netcore needs a person; if it cannot be read, the code needs a fix. Same-session recovery is worth
   having, but mainly for navigation, drawers, toggles and covered buttons.

## 2. Evidence

### From our own captures [live]

- From opening the upload page to the confirmation, the address never changes and there is no page navigation. Its query has
  `list_id`, `list_name`, `user_count`, `ContactType`, `add` and `redirect_url`, and **no upload identifier**. The mapping step is therefore
  page state. This is strong evidence, not proof, that a new browser cannot return to it.
- Opening the upload page from the drawer sent no writing request, for a newly created list.
- The row menu button exists as `more_vert_<list ID>` and the script already reads the ID from it without hovering. Hovering is needed only to
  click it.
- The upload page address includes the list's user count, so a list can be checked as empty before uploading.

### From Netcore's documentation [docs]

| Question | Documented | Source |
|---|---|---|
| Adding to an existing list | Yes: the list menu's Add Contacts, by file or singly | Lists |
| Contact Logs fields | Request ID, File Name, Status, Upload Started On, Requested On, Selected Lists, Failure Report | All Contacts |
| Contact Logs search | "Search by request ID, file or list name"; by year and month | All Contacts |
| Status values | Processed, Completed, Failed; meanings not given | All Contacts |
| Processing delay | up to 30 minutes before contacts are available for segmentation | All Contacts |
| API upload | asynchronous; success means accepted, not finished | Bulk contact API |
| Blank CSV cells | "The empty cells overwrite the existing attribute value for that user" | Attributes FAQ |
| Mobile numbers with a plus sign | rejected to an error file | All Contacts |

**Not documented:** List ID or success and failure counts in Contact Logs; how long logs are kept; whether an abandoned upload appears;
resuming or cancelling an upload; which key matches existing contacts; duplicate membership; unique list names; a status
endpoint. "Do This Later" defers an upload that has not started; it is not a saved draft.

Sources: [All Contacts](https://cedocs.netcore.ai/docs/contact-overview), [Lists](https://cedocs.netcore.ai/docs/list),
[Attributes](https://cedocs.netcore.ai/docs/attributes-2), [FAQs](https://cedocs.netcore.ai/docs/audience-management-faqs),
[Bulk contact API](https://developer.netcore.ai/docs/add-bulk-contact-2), [Logs](https://cedocs.netcore.ai/docs/export-logs-segments).

### Two data risks found on the way

- **Any upload can erase data.** `csv_check.py` accepts blank EMAIL, MOBILE or FIRSTNAME cells, and Netcore documents that blanks overwrite
  existing values. The agent path should refuse blank cells unless the operator approves them for that file.
- `csv_check.py` accepts a leading plus sign in MOBILE, which Netcore says it rejects.

Neither changes the script now. Both deserve a decision before production use.

### What the screenshots show

The three images show the Edit list drawer and two views of the list row's inspected HTML. They do **not** show the open
actions menu or the Add contacts drawer, so those selectors are still unverified (section 9).

## 3. Recommended architecture

One **job** owns one list. It may take several attempts. Code chooses the route from the job's recorded state; the Doer
does not choose it, and no route is ever picked by guessing.

| Job state | Route | What it may write |
|---|---|---|
| new | CREATE | create list, then upload |
| list ready | CONTINUE | upload only |
| create or submit uncertain | RECONCILE | nothing |
| submitted | VERIFY | nothing |
| complete, or closed | none | nothing |

```
CREATE:    name unused -> create list -----------------------+
                                                             +-> drawer -> upload -> mapping -> submit -> verify
CONTINUE:  find row by ID and name -> Actions -> Add contacts +
```

CONTINUE accepts only a List ID recorded by the job itself, never one from a payload. Uploading to an arbitrary existing list would be a
separate, separately approved operation.

**Finding the right list.** All must hold: exactly one row whose button is `more_vert_<recorded ID>`; that row shows
`ID - <recorded ID>`; its name equals the recorded name (or its shortened form); and the upload page's `list_id` equals it too. Name
alone is never enough, because long names are shortened and uniqueness is not documented. Generated Angular attributes are not used.

**Menu safety.** The same menu holds Edit, Move, Refresh, Download and Delete. The Doer hovers and clicks with the existing generic
tools, but the only menu item bound to the field is the exact text "Add contacts". Everything else is refused, and the tools already refuse Delete,
Edit and Download by name.

**A unique upload file name per upload**, such as `atto-<job>-u1.csv`, set by the CSV helper. Contact Logs are documented as searchable by file name, so
this identifies one exact upload even when no Upload Request ID was seen. It is the cheapest reconciliation aid available. The
cost: Netcore's history shows that name rather than the S3 name.

## 4. Recovery matrix

"Same browser" means the browser is still open on that page. "Auto" means no new approval within the job's existing grant.

| Case | What is recovered | Reuse the list? | Resume the upload? | Fresh CSV? | Evidence before another write | Person needed when |
|---|---|---|---|---|---|---|
| **A** before creation | nothing to recover | not created | no | yes | no create claim, and name unused. **Auto** CREATE, same name | the name is already taken |
| **B** list created, no upload | List ID | **yes** | no | yes (first) | ID and name match, list is empty, no upload claim. **Auto** CONTINUE | list is missing or not empty |
| **C** create uncertain | possibly a list | yes, once adopted | no | yes (first) | before: name was unused. Now: exactly one exact match, empty, created at or after the claim | **always**, to adopt it or to allow another create |
| **D** file choice failed | List ID; whether the file was sent | yes | same browser: only if nothing was dispatched | yes | not dispatched: **auto**. Rejected or uncertain: approval | rejected or uncertain |
| **E** Fix typos or options failed | List ID | yes | **same browser: yes** for Fix typos (not saved yet). Options: only if the mapping tab is now showing | in a new browser | in a new browser: approval until U1 is settled | options uncertain, or browser lost |
| **F** stuck at mapping | List ID | yes | **same browser: yes**; nothing is submitted | in a new browser | same as E | mapping is really wrong (payload decision) |
| **G** mapped, not submitted | List ID | yes | **same browser: yes**; re-check and submit | in a new browser | no submit claim; same as E | browser lost, until U1 is settled |
| **H** submit uncertain | List ID; maybe contacts | yes, but **no second upload** | no | no | proof that it was accepted ends the job. Absence proves nothing | not proved after 30 minutes and a second check |
| **I** accepted; Done or verification failed | all of it | finished | not needed | **no** | none; read-only finish. **Auto** VERIFY | list cannot be found |
| **J** crash | the journal; browser and CSV are gone | as for the last recorded state | no | as for that case | a claim with no outcome counts as uncertain, then use that row | as for that row |

U1 is the one missing fact: **does a file that was chosen but never submitted change any contact?** [unknown]. Until it is known, uploading again after
D to G in a new browser needs an approval. If evidence shows it changes nothing, that approval becomes automatic: one policy setting,
no redesign.

**Proof that a submission was accepted** (case H): the list was empty before and now has users; or Contact Logs show an entry with our unique file
name and list; or the confirmation page was seen. Any one is enough. A count of zero or a missing entry is never proof of failure.

**Never repeat without a decision:** re-uploading is not harmless. It may overwrite attributes changed since, or blank them.

## 5. Same-session and fresh-session Teacher

### Feasibility [code]

| Concern | Finding |
|---|---|
| Browser ownership | The browser stays open until the attempt function returns to the shared Login controller, so a Teacher call inside the attempt keeps it open. No shared file changes. |
| Teacher | `review_generic_campaign` takes recorded evidence, not a browser. It can run at any time. |
| Precedent | The older WhatsApp flow already reviews with the browser held open. It does not resume the Doer afterwards. |
| MCP | Tool access is granted per Doer step and revoked when it ends. The second Doer opens a new one; the Teacher gets none. |
| Stuck record | Two failed approaches block a field for the life of the tool object. A new tool object clears it. |
| Model budget | Doer and Teacher budgets are already separate. |
| Time | **The real limit.** A session is capped at 15 minutes including sign-in, and a review may take over 2 minutes of it. |
| CSV file | The helper lives as long as the agent process, so the file stays available. |
| Netcore session | Idle limit unknown [unknown]. The page and tenant are re-checked before resuming. |
| Recorded decision | The engine's `DECISIONS.md` says the attempt closes **before** Teacher analysis. Same-session review needs an approved exception, for the segment only. |

### Comparison

| | Same session | Fresh session | Hybrid |
|---|---|---|---|
| Avoids re-uploading after D to G | **yes** | no | yes, when possible |
| Survives a crash or lost browser | no | **yes** | yes |
| Works for script-to-agent fallback | no | **yes** | yes |
| Fixes code defects | no | after a rebuild | after a rebuild |
| Extra work | small | required anyway | both |

### Recommendation: hybrid, built in order

**Fresh-session continuation first.** It is needed in any case, because crashes and the future script fallback always arrive without a
browser. **Then add one bounded same-session round**, for the segment only:

1. The Doer reports STUCK. Its access ends; the browser stays open and idle.
2. Allowed only if: the stop is a recoverable recognition problem; no write is pending or uncertain; the page is still ours; and at
   least 6 minutes remain on both session and grant.
3. Evidence so far is sealed. The Teacher reviews it.
4. Only a validated new strategy continues. The second Doer starts with fresh tools, re-reads the page and carries on.
5. Once per attempt. A second STUCK, a `CODE_FIX_REQUIRED`, or no valid revision closes the attempt normally.

If this proves of little use in practice, it can be switched off without affecting anything else.

## 6. Journal redesign

The twelve permanent claim files are replaced by **one append-only journal per job**. Lines are only ever added, each forced to disk, under a
lock that admits one process. The state is worked out from the lines, so nothing needs to be overwritten.

```
.runtime-state/segment/jobs/<job id>/journal.jsonl
.runtime-state/segment/names/<hash of tenant and list name>     -> job id, created once
```

| Recorded | When |
|---|---|
| job ID, tenant, list name, payload SHA-256, CSV SHA-256, approval | job opened |
| attempt ID, executor (agent or script), route, strategy version | attempt started |
| List ID and where it was seen | list verified |
| last verified checkpoint | each stage |
| `claimed`, `dispatched`, then `verified`, `rejected` or `uncertain`, with evidence | each write |
| upload number, file name, Upload Request ID | each upload |
| what reconciliation saw | each reconciliation |
| decision, reason, what it permits, who | each operator decision |

Writes are numbered by upload: `create` happens once per job; `upload`, `options` and `submit` belong to upload 1, 2 and so on. A claim is never
reused or removed. A new upload number is the only way to upload again, and it opens only if:

- the previous upload's submit was **never claimed**, and either policy or an unused operator decision allows it; or
- its submit was uncertain and the operator has decided that it was not accepted.

```
NEW --create claimed--> CREATING --verified--> LIST_READY --upload claimed--> UPLOADING --submit claimed--> SUBMITTING
                           |                      ^   ^                          |                              |
                       uncertain                  |   +---- allowed re-upload ---+                verified      | uncertain
                           v                      |                                                  v          v
                    CREATE_UNCERTAIN --adopted----+                                  SUBMITTED <--proved-- SUBMIT_UNCERTAIN
                           |                                                             |                      |
                 decided not created -> NEW                                         VERIFY -> COMPLETE   decided not accepted
                                                                                                             -> LIST_READY
any state --operator closes--> CLOSED
```

**No bypass:**

- *Another attempt ID:* state belongs to the job, so a new attempt inherits every claim.
- *Another job for the same list:* the name marker admits one job.
- *Another list name:* opening a job whose CSV SHA-256 already belongs to an unfinished or submitted job needs an explicit operator decision.
- *A changed payload or CSV:* refused while an upload is unresolved.
- *A damaged journal or unfinished last line:* treated as uncertain, never as empty.

An operator decision is a journal line naming one exact action. It is used once, and kept.

## 7. Fit with the existing controller

```
segment run
  -> open the job, read its state, choose the route          new
  -> prepare the CSV (CREATE and CONTINUE only)              planned
  -> existing shared Login                                   unchanged
  -> attempt: Doer, Observer [, one same-session Teacher]    planned, extended
  -> browser closes, journal updated
  -> Teacher, if not already run                             planned
  -> LangGraph: another attempt if the state allows it       planned rule, changed
```

The loop's rule changes from "any claimed write ends it" to **"another attempt is allowed only when the job state gives an automatic route"**. Up to three
attempts remain the limit. The launch grant covers one job: at most one list creation and one accepted submission.

## 8. Changes to the file-level plan

No additional shared engine file: still four edits. No change to the verified script.

| File | Change |
|---|---|
| `modules/segment/journal.py` | **replaced** by `modules/segment/job.py`: `Job`, `open_job`, `append`, `state`, `route`, `claim`, `resolve`, `decide` |
| `modules/segment/reconcile.py` | **new**: `find_list`, `list_counts`, `contact_log_entry`, `reconcile`, `verify`; all read-only |
| `modules/segment/session_recovery.py` | **new, second step**: `may_resume`, `teacher_round` |
| `modules/segment/pages.py` | adds list row by ID, actions menu, drawer for an existing list, Contact Logs |
| `modules/segment/tools.py`, `observer.py` | entry by route; list identity check |
| `modules/segment/workflow.py` | route choice and the new loop rule |
| `modules/segment/contract.py` | refuses blank cells unless approved |
| `modules/segment/result.py` | adds a `job` section: job ID, attempt, state, route, what is allowed next |
| `modules/segment/skill/*` | both entries, and the row menu |
| `segment/handoff/prepare_input.py` | unique upload file name |
| `app/cli.py` (already listed) | `segment` also gets `decide` and, later, `import-result` |
| tests | `test_segment_job.py` replaces `test_segment_journal.py`; new `test_segment_continue.py`, `test_segment_reconcile.py`, `test_segment_session_recovery.py` |

### Reused from the verified script

| From | Reused how |
|---|---|
| `s3_input.py`, `csv_check.py` | run as they are, by the helper |
| `ui.py` | selectors as evidence for `pages.py`; the whole drawer, upload, mapping and confirmation set serves both routes |
| `lists.py` | search, settling and name rules, re-expressed for the agent, and checked against the same cases |
| `workflow.py` | the request-plus-page rule for each write; the List ID agreement rule |
| `run_result.py` | result schema |

### Script-to-agent fallback, later

The script's result is **nearly enough**. It already records the list name, ID and state, the upload state, the Upload Request ID, the CSV's SHA-256, completed steps,
and each write with whether it was dispatched and verified. Missing:

| Gap | Effect |
|---|---|
| no job or attempt ID, no tenant | cannot be tied to a job with certainty |
| written only at the end, and only if `--result-file` is given | a hard kill leaves none; `events.jsonl` remains and records each write before it happens |
| List ID first read on the upload page | a failure just after creation has a name but no ID; it must be looked up |
| `upload.state` says `file_sent` whether or not the upload was verified | the detail is in `server_writes`, which must be used instead |
| script has no CONTINUE | a rerun stops with exit 4, which is safe |

So a shared checkpoint contract **will be needed**, and the journal above should be that contract: its lines already name the executor. For now the agent
can import a script result. An import never upgrades a claim: anything not marked verified becomes uncertain. The script itself need change only when the Phase 2
controller is built, and then only to record a job ID and checkpoints.

## 9. Unknowns

**Read-only exploration.** One short session in the exploratory browser, with captures; nothing is saved or uploaded.

| # | To learn | How | Stop before |
|---|---|---|---|
| R1 | actions menu: items and stable attributes | hover a test list's row, open the menu | choosing any item except Add contacts |
| R2 | Add contacts drawer for an existing list: same component and defaults? | choose Add contacts | |
| R3 | does Next open the same upload page, with the list selected, without a writing request? | click Next | **choosing a file** |
| R4 | Contact Logs: where, columns, can the known Upload Request ID be found, does it show list and counts | open and search | any download |
| R5 | list table's user counts, and how zero is shown | read the table | |

List 12358 is enough for all of these, since nothing is changed; they can equally be done on another test list.

**Cannot be learned read-only:**

| # | Unknown | Safest way to learn it |
|---|---|---|
| U1 | does an unsubmitted file change contacts or appear in Contact Logs? | optional step in the acceptance run, section 10 |
| U2 | does a list count or a log entry always appear after acceptance, and how soon? | watch the acceptance run |
| U3 | Netcore's idle session limit | seen if it happens; recovery already handles it |

## 10. Revised plan

| Step | Work | Netcore |
|---|---|---|
| 1 | exploration R1 to R5 | read-only |
| 2 | job journal, routes, reconciliation, result; offline tests | none |
| 3 | agent module for both routes; offline tests with synthetic pages, killing the process at every point of A to J | none |
| 4 | one image build, one consolidated test session | none |
| 5 | read-only live learning. CONTINUE can be practised to the upload page using a list that already exists, which the earlier plan could not do | read-only |
| 6 | VERIFY on list 12358 by importing the script's result | read-only |
| 7 | acceptance, below | **one list, one submitted upload** |
| 8 | same-session Teacher round | none, then as it arises |

**Acceptance with one list.** Run 1 uses CREATE and is told to stop after the list is verified: scenario B, on purpose. Run 2 uses CONTINUE on that list, uploads
and submits. Together they prove creation, interruption, continuation and the whole upload, with one new list and one submission.

Optional, separately approved: between them, upload the file and stop at mapping, then look at the list and Contact Logs. This answers U1 with the same
approved test contacts and no extra list, at the cost of one unsubmitted file.

## 11. Decisions needed

1. Approve the job and route design, replacing the new-list-name rule.
2. Approve the same-session exception to the engine's recorded decision, for the segment only, as the last step.
3. Blank CSV cells: refuse unless approved (recommended), or allow.
4. Unique upload file names: use (recommended), or keep the S3 name.
5. Run the R1 to R5 exploration.
