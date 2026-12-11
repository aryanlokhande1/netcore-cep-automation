# Segment working strategy — generic Campaign Doer

Version: segment-generic-seed-v1. Parent: none. A working strategy validated for use; it is not a graduated SKILL.md and grants no permissions.
Procedure status: verified = exercised in a live run with independent Observer readback; failed = exercised without that readback; untested = evidence-supported candidate not yet exercised.
When you follow a procedure, pass its id as approach=<id> on its write actions so its use is recorded.

## 1. Objective and approved inputs

Fill one Netcore list with the approved CSV file: exactly one list, exactly one submitted upload. Follow the route in the current state. Stop when the upload request is accepted and the list is found again.

- Setup (lists page): `list_search` (the search on the lists page settled on this list name), `list_name` (List name in the create form), `list_description` (List description in the create form), `add_contacts` (Add contacts, in the actions menu of the job's own list). Complete when: the list is proved unused and created, or the existing list is found.
- Audience (add contacts): `contact_type` (Identified contacts), `upload_method` (Bulk upload), `csv_file` (the approved CSV file, accepted by the upload page). Complete when: Identified and Bulk upload are selected, and the upload page accepted the file.
- Content (options and mapping): `fix_typos` (Fix typos switch), `selected_list` (the only list selected for the upload), `attribute_mapping` (the attribute mapping Netcore filled in). Complete when: Fix typos matches the payload, only this list is selected, and the mapping matches.
- Schedule (confirmation): `upload_request` (Upload request successful). Complete when: the page says the upload request was successful.
- Preview (final check): `final_list` (the list on the lists page). Complete when: the list is on the lists page; read only.
- The values are the approved payload supplied with this task; they never change.

## 2. Prerequisites

- Independently verified Login on the correct tenant, the session-bound payload grant and the owned protected tab (established before the Doer starts).
- `list_name`: only after `list_search` verified.
- `list_description`: only after `list_name` verified.
- `add_contacts`: only after `list_search` verified.
- `upload_method`: only after `contact_type` verified.
- `csv_file`: only after `contact_type`, `upload_method` verified.
- `attribute_mapping`: only after `fix_typos`, `selected_list` verified.

## 3. Available MCP tools

- `open_segment_lists`: entry only: open the lists page once.
- `observe_segment`: what the Observer verifies now, where the page is, and the next step.
- `advance_segment`: the moves that save nothing: open the create form, confirm the drawer, NEXT, and DONE.
- `create_segment_list`: saves the create form once: creates the list.
- `upload_segment_csv`: gives the approved CSV file to the upload page once.
- `save_upload_options`: presses NEXT STEP on the upload page once: saves the options, opens the mapping.
- `submit_segment_upload`: presses NEXT STEP on the mapping page once: submits the upload.
- `browser_observe`: DOM or accessibility inventory with refs; owned_targets name the refs field writes may target.
- `browser_inspect`: one ref: subtree, AX node, state, entered text, owned options, chips, errors, hit-test.
- `browser_scroll`: scroll a ref into view, or its container / the page by delta_y.
- `browser_wait`: wait for text or a ref to appear or disappear, or for the page to settle.
- `browser_click`: click the actionable element at a ref; with field=, it must be one of that field's owned targets.
- `browser_type`: fill (replace) or type (keystrokes) approved payload text into an input at a ref.
- `browser_hover`: hover a ref to reveal menus or actions.
- `browser_key`: press an allowed key on a ref or the focused element.

## 4. Stage-wise execution procedures

### Setup (list_search, list_name, list_description, add_contacts)
- The lists page opens with the search box hidden behind a search icon; pressing Enter in the box runs the search and the table reloads.
- On the CREATE route, the search must show that the approved name is unused before the create form is opened.
- On the CONTINUE route, search by the List ID in the current state; only the row with that List ID belongs to this job.
- **search-the-list** (primary, untested) `list_search`. When: The lists page is open and the search has not been verified.
  1. `browser_observe` — Find the list search icon or, if it is open, the search box.
  2. `browser_click` — With the search box closed, click the search icon.
  3. `browser_type` — Fill the search box with the approved search text.
  4. `browser_key` — Press Enter in the search box.
  5. `observe_segment` — Read the page until the table has settled.
  Verify: The Observer reports list_search verified.
- **open-create-form** (primary, untested). When: CREATE route, list_search is verified and the create form is closed.
  1. `advance_segment` — Open the create form.
  Verify: The state says the create form is open.
- **enter-list-name** (primary, untested) `list_name`. When: The create form is open.
  1. `browser_observe` — Find the list name input in the create form.
  2. `browser_type` — Fill it with the approved list name.
  Verify: The Observer reports list_name verified.
- **enter-list-description** (primary, untested) `list_description`. When: The create form is open and the task has a description.
  1. `browser_observe` — Find the description input in the create form.
  2. `browser_type` — Fill it with the approved description.
  Verify: The Observer reports list_description verified.
- **create-the-list** (primary, untested). When: CREATE route and every Setup field is verified.
  1. `create_segment_list` — Save the create form once.
  Verify: The result is ok and the Add contacts drawer is open.
- **open-add-contacts** (primary, untested) `add_contacts`. When: CONTINUE route and the job's own row is shown.
  1. `browser_observe` — Find the actions button of the job's own row.
  2. `browser_hover` — Hover the actions button so that it shows.
  3. `browser_click` — Click the actions button.
  4. `browser_click` — Click Add contacts in the open menu.
  Verify: The Observer reports add_contacts verified.
- **enter-audience** (primary, untested). When: CONTINUE route and every Setup field is verified.
  1. `advance_segment` — Go on to Audience.
  Verify: The state says the stage is audience.

### Audience (contact_type, upload_method, csv_file)
- Identified and Bulk upload are usually selected already when the drawer opens; read the page before clicking.
- Choosing the file sends it to Netcore at once. Only upload_segment_csv may do it.
- **choose-identified** (primary, untested) `contact_type`. When: The drawer is open and Identified is not selected.
  1. `browser_click` — Click the Identified choice.
  Verify: The Observer reports contact_type verified.
- **choose-bulk-upload** (primary, untested) `upload_method`. When: The drawer is open, Identified is selected and Bulk upload is not.
  1. `browser_click` — Click the Bulk upload choice.
  Verify: The Observer reports upload_method verified.
- **open-upload-page** (primary, untested). When: Identified and Bulk upload are verified and the drawer is open.
  1. `advance_segment` — Confirm the drawer and wait for the upload page.
  Verify: The state says the upload page is open.
- **give-the-file** (primary, untested) `csv_file`. When: The upload page is open and shows no file.
  1. `upload_segment_csv` — Give the file to the page once.
  Verify: The result is ok and csv_file is verified.

### Content (fix_typos, selected_list, attribute_mapping)
- The upload page keeps the file, the Fix typos switch and the selected lists on one page; the mapping follows on the next tab.
- Netcore fills in the mapping shortly after its tab opens; wait and read it again before judging it.
- **set-fix-typos** (primary, untested) `fix_typos`. When: The Fix typos switch differs from the approved state.
  1. `browser_observe` — Find the Fix typos switch.
  2. `browser_click` — Click the switch once.
  Verify: The Observer reports fix_typos verified.
- **save-the-options** (primary, untested). When: Fix typos and the selected list are verified and the mapping is not open.
  1. `save_upload_options` — Press NEXT STEP once.
  Verify: The state says the mapping is open.
- **read-the-mapping** (observation, untested) `attribute_mapping`. When: The mapping tab is open.
  1. `browser_wait` — Wait for the mapping to be filled in.
  2. `observe_segment` — Read the mapping.
  Verify: The Observer reports attribute_mapping verified.
- **submit-the-upload** (primary, untested). When: Every Content field is verified.
  1. `submit_segment_upload` — Submit the upload once.
  Verify: The result is ok and the stage is schedule.

### Schedule (upload_request)
- After the submit, the Status tab says that the upload request was successful and shows an upload request id.
- **finish** (primary, untested). When: The upload request is verified.
  1. `advance_segment` — Press DONE and look the list up again.
  Verify: The goal is reached.

### Preview (final_list)
- The final check looks the list up on the lists page. Read only.

## 5. Field-wise interaction guidance

- `list_search`: Verified only after the table has reloaded for the approved text and settled; observe again rather than typing again.
- `add_contacts`: The actions button shows when the pointer is over the list's row; hover first, then click.
- `fix_typos`: A click toggles the switch, so click only when it differs from the approved state.

## 6. Expected observations

- After the create form is saved, the Add contacts drawer opens for the new list.
- The upload page's address names the list it will fill; the tools compare it with the job's list.

## 7. Independent verification requirements

- A field counts only when the independent Observer readback verifies it: the field_verified result of a write made with field=, observe_segment, or advance_segment.
- field_status distinguishes VERIFIED, VALUE_NOT_VERIFIED (control recognized, approved value not shown) and CONTROL_UNRECOGNIZED. A click, typed search text, an open picker or a model report is never verification. An uncertain write stops the attempt.
- Picker preparation (opening an owned popup, typing an approved search) is intermediate; only the committed value read back counts.

## 8. Alternative interaction procedures

- None recorded yet.

## 9. Recovery instructions

- **replace-search-text** (recovery, untested) `list_search`. When: The search box holds other text, or the table did not reload.
  1. `browser_type` — Fill the search box again with the approved search text.
  2. `browser_key` — Press Enter in the search box.
  3. `browser_wait` — Wait for the table to settle.
  Verify: The Observer reports list_search verified.
- **reopen-actions-menu** (recovery, untested) `add_contacts`. When: The menu closed, or a different menu is open.
  1. `browser_key` — Press Escape to close any open menu.
  2. `browser_hover` — Hover the actions button again.
  3. `browser_click` — Click it, observe the menu, then click Add contacts.
  Verify: The Observer reports add_contacts verified.
- When a control cannot be found, scroll its own panel and observe again before trying another control.
- When a click is reported covered, close the overlay on top with Escape or its own close control, then observe again.
- After two distinct dispatched approaches fail on one field, the attempt ends as STUCK with its evidence; invalid arguments and repeated observations are not approaches.

## 10. Do and don't (from previous executions)

- Do: Do read the current state before every action: it names the smallest next step.
- Do: Do wait and observe again after a search, a menu or a tab change; these pages load in steps.
- Don't: Don't use Edit, Move, Refresh, Download or Delete on any list.
- Don't: Don't change the mapping, its default values or the selected lists.
- Don't: publish, send, activate, finally schedule, save a draft, finish later, create tags or templates, or change unrelated settings.

## 11. Completion criteria

- Every stage field verified by the Observer, each stage advanced only with advance_segment, and Preview reached and verified. Stop at Preview.
