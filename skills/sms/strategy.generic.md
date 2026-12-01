# SMS working strategy — generic Campaign Doer

Version: generic-seed-v2. Parent: none. A working strategy validated for use; it is not a graduated SKILL.md and grants no permissions.
Procedure status: verified = exercised in a live run with independent Observer readback; failed = exercised without that readback; untested = evidence-supported candidate not yet exercised.
When you follow a procedure, pass its id as approach=<id> on its write actions so its use is recorded.

## 1. Objective and approved inputs

Create the approved regular SMS campaign from the fixed create route and reach the independently verified Preview screen with every payload value applied.

- Setup: `campaign_name` (campaign name), `tag` (tag / add tag / add tags / tags). Complete when: campaign name entered and the existing approved tag shown as a chip.
- Audience: `audience_type` (segments/lists), `include_audience` (included audience / include list/segment / include audience). Complete when: audience mode selected and the approved existing list/segment included; close its popup before advancing.
- Content: `channel` (channel / sms channel / channel name), `sender_id` (sender id), `custom_domain` (custom domain), `template` (template). Complete when: channel, sender ID and custom domain selected in that order, then the approved existing template (name and ID) chosen with its Use action; never create or edit templates.
- Schedule: `send_type` (send later), `schedule_datetime` (scheduled datetime). Complete when: Send later selected, then the approved date and time applied in the tenant timezone (Asia/Kolkata).
- The values are the approved payload supplied with this task; they never change.

## 2. Prerequisites

- Independently verified Login on the correct tenant, the session-bound payload grant and the owned protected tab (established before the Doer starts).
- `include_audience`: only after `audience_type` verified.
- `sender_id`: only after `channel` verified.
- `custom_domain`: only after `channel` verified.
- `template`: only after `channel`, `sender_id`, `custom_domain` verified.
- `schedule_datetime`: only after `send_type` verified.

## 3. Available MCP tools

- `open_sms_campaign`: entry only: open the fixed approved SMS create route once.
- `observe_sms_stage`: current stage, bound payload controls and which approved values the Observer verifies.
- `advance_sms_stage`: the only way to press Next Step / Save and Preview; requires every field of the stage verified.
- `browser_observe`: DOM or accessibility inventory with refs; owned_targets name the refs field writes may target.
- `browser_inspect`: one ref: subtree, AX node, state, entered text, owned options, chips, errors, hit-test.
- `browser_screenshot`: privacy-checked image of the stage or around a ref; returns an id for browser_pointer.
- `browser_scroll`: scroll a ref into view, or its container / the page by delta_y.
- `browser_wait`: wait for text or a ref to appear or disappear, or for the page to settle.
- `browser_click`: click the actionable element at a ref; with field=, it must be one of that field's owned targets.
- `browser_type`: fill (replace) or type (keystrokes) approved payload text into an input at a ref.
- `browser_select`: choose an exact approved option in a native select.
- `browser_hover`: hover a ref to reveal menus or actions.
- `browser_key`: press an allowed key on a ref or the focused element.
- `browser_pointer`: coordinate click/hover/wheel on a fresh screenshot; same scope checks as browser_click.

## 4. Stage-wise execution procedures

### Setup (campaign_name, tag)
- Work on the earliest unverified field. The campaign name is a plain textbox; the tag is a chip combobox whose popup lists existing tags.
- When both Setup fields verify, close any open popup and call advance_sms_stage.
- **setup-campaign-name-fill** (primary, verified) `campaign_name`. When: campaign_name is not yet verified and an owned textbox target for it is listed.
  1. `browser_observe` — mode=dom; take the ref listed in owned_targets for campaign_name.
  2. `browser_type` — mode=fill with the complete approved campaign name, field=campaign_name.
  Verify: The write result reports field_verified true for campaign_name.
- **setup-tag-owned-option** (primary, untested) `tag`. When: tag is not yet verified, campaign_name is verified, and the tag combobox is an owned target.
  1. `browser_observe` — mode=dom; find the owned target for tag with part search (the combobox).
  2. `browser_click` — Click that combobox ref with field=tag to open its owned popup.
  3. `browser_type` — mode=fill the complete approved tag into the same combobox ref with field=tag.
  4. `browser_observe` — mode=dom; take the owned target for tag with part commit, the add control of the exact existing tag.
  5. `browser_click` — Click that commit ref with field=tag.
  Verify: The click result reports field_verified true for tag (an exact chip is shown).
- **setup-tag-target-diagnosis** (observation, untested) `tag`. When: A tag write was refused as not owned, or no commit target is listed for tag.
  1. `browser_inspect` — Inspect the tag combobox ref: compare its entered text with the approved tag and read the owned options.
  2. `browser_screenshot` — Capture the open popup when the owned options do not show the exact tag.
  Verify: Read target_conditions: OPTION_AWAITS_SEARCH_EQUAL_TO_APPROVED_VALUE means the search text is incomplete; EXACT_APPROVED_OPTION_NOT_VISIBLE means the option is absent.

### Audience (audience_type, include_audience)
- Select the approved audience mode first; the included list or segment picker depends on it. Close the picker before advancing.
- **audience-mode-and-include** (primary, untested) `include_audience`. When: audience_type is verified and include_audience is not.
  1. `browser_observe` — mode=dom; find the owned widget target for include_audience.
  2. `browser_click` — Open the picker through that ref with field=include_audience.
  3. `browser_type` — Type the complete approved audience into the owned search target with field=include_audience.
  4. `browser_observe` — Take the commit target listed for include_audience.
  5. `browser_click` — Click the commit ref with field=include_audience, then close the popup with browser_key Escape.
  Verify: field_verified true for include_audience with the popup closed.

### Content (channel, sender_id, custom_domain, template)
- Channel comes first; Sender ID and Custom domain depend on it, and the template depends on all three.
- The template must match both the approved name and ID; choose it only with that card's Use action. Never create or edit templates.
- **content-owned-picker** (primary, untested) `channel`. When: channel is not verified. Apply the same pattern to sender_id and custom_domain once channel verifies.
  1. `browser_observe` — mode=dom; find the owned widget target for the field.
  2. `browser_click` — Open its picker with field set to that payload field.
  3. `browser_type` — Type the complete approved value into the owned search target when one is listed.
  4. `browser_click` — Click the listed commit target of the exact approved option.
  Verify: field_verified true for the field before moving to the next dependent field.

### Schedule (send_type, schedule_datetime)
- Choose Send later before any date or time, and confirm the tenant timezone is Asia/Kolkata. Date and time controls accept only the approved schedule.
- **schedule-send-later-and-time** (primary, untested) `schedule_datetime`. When: send_type is verified as Send later and the timezone matches.
  1. `browser_observe` — Find the owned date and time targets for schedule_datetime.
  2. `browser_type` — Enter only the approved date and time renderings into those targets with field=schedule_datetime.
  3. `browser_click` — Apply through the listed commit target when one appears.
  Verify: field_verified true for schedule_datetime.

### Preview
- Preview is read-only. Observe it with observe_sms_stage and stop.

## 5. Field-wise interaction guidance

- `campaign_name`: browser_type mode=fill with the complete approved name replaces any existing text; the result carries the Observer readback.
- `tag`: Clicking the combobox opens the owned popup (picker preparation, not a selection). Its exact option becomes an owned target only after the combobox text equals the complete approved tag. Each popup row may carry a separate add control; the owned commit target for the exact existing tag is that control, not the row label. Selection shows as a chip next to the input.

## 6. Expected observations

- browser_observe lists owned_targets per unverified field with part control, search, widget or commit; target_conditions say what the remaining parts still await.
- After opening the tag picker the page shows overlays_open above zero and many option rows; only the exact approved tag is a commit target.

## 7. Independent verification requirements

- A field counts only when the independent Observer readback verifies it: the field_verified result of a write made with field=, observe_sms_stage, or advance_sms_stage.
- field_status distinguishes VERIFIED, VALUE_NOT_VERIFIED (control recognized, approved value not shown) and CONTROL_UNRECOGNIZED. A click, typed search text, an open picker or a model report is never verification. An uncertain write stops the attempt.
- Picker preparation (opening an owned popup, typing an approved search) is intermediate; only the committed value read back counts.

## 8. Alternative interaction procedures

- None recorded yet.

## 9. Recovery instructions

- A refusal is pre-dispatch and retry-safe. Read its owned_targets and target_conditions, then act on a listed ref or satisfy the named condition.
- When an observation returns unchanged=true, switch evidence source (inspect a specific ref, accessibility mode, a screenshot) or act; do not observe the same way again.
- After two distinct dispatched approaches fail on one field, the attempt ends as STUCK with its evidence; invalid arguments and repeated observations are not approaches.

## 10. Do and don't (from previous executions)

- Do: Pass field= on every write aimed at a payload field and approach=<procedure id> when following a procedure.
- Do: Prefer refs listed in owned_targets for field writes.
- Don't: Click an accessibility option ref for a tag; its centre is the label text, not the owned add control.
- Don't: Alternate observe_sms_stage, browser_observe and browser_inspect on an unchanged page; the attempt stops after ten calls without progress.
- Don't: Treat an open picker or typed search text as a selected value.
- Don't: publish, send, activate, finally schedule, save a draft, finish later, create tags or templates, or change unrelated settings.

## 11. Completion criteria

- Every stage field verified by the Observer, each stage advanced only with advance_sms_stage, and Preview reached and verified. Stop at Preview.
