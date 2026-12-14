# WhatsApp working strategy — generic Campaign Doer

Version: whatsapp-generic-seed-v1. Parent: none. A working strategy validated for use; it is not a graduated SKILL.md and grants no permissions.
Procedure status: verified = exercised in a live run with independent Observer readback; failed = exercised without that readback; untested = evidence-supported candidate not yet exercised.
When you follow a procedure, pass its id as approach=<id> on its write actions so its use is recorded.

## 1. Objective and approved inputs

Create the approved regular WhatsApp campaign from the fixed create route and reach the independently identified Preview screen with every payload value applied and verified.

- Setup: `campaign_name` (Campaign name), `waba` (WABA ID / WABA / WhatsApp Business Account / WhatsApp Business Account ID), `business_number` (Business number), `tags` (Add tags / Tags), `google_analytics_tracking` (Google Analytics tracking / GA tracking / Enable Google Analytics tracking). Complete when: campaign name entered, the exact approved WABA selected, then the exact approved Business number (its options depend on the selected WABA), the existing approved tag shown as a chip and Google Analytics tracking in its approved state.
- Audience: `audience_type` (Lists/Segments / Lists / Segments), `include` (Include list/segment / Include list/segments / Include audience), `exclude_enabled` (Exclude list/segment / Exclude list/segments), `exclude` (Exclude list/segment / Exclude list/segments / Exclude audience). Complete when: Lists/Segments selected, the approved include list chosen, exclusion enabled and the approved exclude list chosen; close an owned popup before advancing.
- Content: `template_name` (Template / Select Template). Complete when: the exact approved existing template selected and its rendered preview populated; never create or edit templates.
- Schedule: `send_later` (Send later), `schedule` (Select date and time), `frequency_cap` (Frequency cap), `contact_limit` (Contact limit). Complete when: Send later selected, the approved date and time applied in the tenant timezone, and Frequency cap and Contact limit in their approved states.
- The values are the approved payload supplied with this task; they never change.

## 2. Prerequisites

- Independently verified Login on the correct tenant, the session-bound payload grant and the owned protected tab (established before the Doer starts).
- `business_number`: only after `waba` verified.
- `include`: only after `audience_type` verified.
- `exclude`: only after `audience_type`, `exclude_enabled` verified.
- `schedule`: only after `send_later` verified.

## 3. Available MCP tools

- `open_whatsapp_campaign`: entry only: open the fixed approved WhatsApp create route once.
- `observe_whatsapp`: current stage readback: which approved values the Observer verifies (DOM or accessibility).
- `advance_whatsapp`: the only way to press Next Step / Save and Preview; requires every field of the stage verified.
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
- `set_whatsapp_field`: the field procedure, used first: one call per field enters every approved value and returns the Observer readback; if it fails on a field, use the generic tools for that field.

## 4. Stage-wise execution procedures

### Setup (campaign_name, waba, business_number, tags, google_analytics_tracking)
- Work on the earliest unverified field whose prerequisites are verified; leave already verified fields unchanged.
- Google Analytics tracking can sit in a collapsed Advanced section: expand that owned section first; an already-Off switch needs no click, only a readback.
- Keep a verified tag chip selected; missing tag Summary text alone is not a reason to select it again.
- Select the WABA before Business number and observe again after it changes; Business number options load for the selected WABA.
- **setup-campaign-name-fill** (primary, untested) `campaign_name`. When: campaign_name is not yet verified and an owned textbox target for it is listed.
  1. `browser_observe` — mode=dom; take the ref listed in owned_targets for campaign_name.
  2. `browser_type` — mode=fill with the complete approved campaign name, field=campaign_name.
  Verify: The write result reports field_verified true for campaign_name.
- **setup-waba-owned-picker** (primary, untested) `waba`. When: waba is not verified and its owned picker is listed.
  1. `browser_observe` — mode=dom; find the owned targets for waba (WABA ID).
  2. `browser_click` — Open its picker through the owned widget or commit target with field=waba.
  3. `browser_type` — Type the complete approved value into the owned search target when one is listed, field=waba.
  4. `browser_click` — Click the listed commit target of the exact approved option with field=waba.
  Verify: field_verified true for waba with the exact approved WABA shown as selected.
- **setup-business-number-owned-picker** (primary, untested) `business_number`. When: business_number is not verified, waba is verified and its owned picker is listed.
  1. `browser_observe` — mode=dom after the WABA changed; find the owned targets for business_number (Business number).
  2. `browser_click` — Open its picker through the owned widget target with field=business_number.
  3. `browser_click` — Click the listed commit target of the exact approved option with field=business_number.
  Verify: field_verified true for business_number with the exact approved number selected.
- **setup-tag-owned-option** (primary, untested) `tags`. When: tags is not yet verified and the tag control is an owned target.
  1. `browser_observe` — mode=dom; find the owned target for tags with part search or widget.
  2. `browser_click` — Click that ref with field=tags to open its owned popup.
  3. `browser_type` — mode=fill the complete approved tag into the owned search target with field=tags.
  4. `browser_observe` — mode=dom; take the owned target for tags with part commit, the exact existing tag.
  5. `browser_click` — Click that commit ref with field=tags.
  Verify: The click result reports field_verified true for tags (one exact chip is shown).
- **setup-ga-tracking-state** (primary, untested) `google_analytics_tracking`. When: google_analytics_tracking is not verified; its switch or the section that holds it is listed as owned.
  1. `browser_observe` — mode=dom; read the owned targets and target_conditions for google_analytics_tracking.
  2. `browser_click` — Click an owned browse target that expands its section only when the switch is not listed.
  3. `browser_click` — Click the owned switch with field=google_analytics_tracking only when target_conditions say it differs from the approved state.
  Verify: field_verified true for google_analytics_tracking in the approved state.

### Audience (audience_type, include, exclude_enabled, exclude)
- Select Lists/Segments before include; enable exclusion before the exclude list.
- **audience-mode-and-include** (primary, untested) `include`. When: audience_type is verified and include is not.
  1. `browser_observe` — mode=dom; find the owned targets for include (Include list/segment).
  2. `browser_click` — Open its picker through the owned widget or commit target with field=include.
  3. `browser_type` — Type the complete approved value into the owned search target when one is listed, field=include.
  4. `browser_click` — Click the listed commit target of the exact approved option with field=include.
  Verify: field_verified true for include with the popup closed (press Escape with field=include if it stays open).
- **audience-exclude** (primary, untested) `exclude`. When: include is verified; exclude_enabled or exclude is not.
  1. `browser_click` — If exclude_enabled is not verified, click its owned switch with field=exclude_enabled.
  2. `browser_observe` — mode=dom; find the owned targets for exclude (Exclude list/segment).
  3. `browser_click` — Open its picker through the owned widget or commit target with field=exclude.
  4. `browser_type` — Type the complete approved value into the owned search target when one is listed, field=exclude.
  5. `browser_click` — Click the listed commit target of the exact approved option with field=exclude.
  Verify: field_verified true for exclude_enabled and exclude with the popup closed.

### Content (template_name)
- Open Template before looking for the option; the message preview must be populated.
- **content-template-owned-picker** (primary, untested) `template_name`. When: template_name is not verified and its owned picker is listed.
  1. `browser_observe` — mode=dom; find the owned targets for template_name (Template).
  2. `browser_click` — Open its picker through the owned widget or commit target with field=template_name.
  3. `browser_type` — Type the complete approved value into the owned search target when one is listed, field=template_name.
  4. `browser_click` — Click the listed commit target of the exact approved option with field=template_name.
  Verify: field_verified true for template_name and the message preview is populated (observe_whatsapp).

### Schedule (send_later, schedule, frequency_cap, contact_limit)
- Wait for the Schedule controls to settle before writing; set Frequency cap and Contact limit only when they differ from the approved state.
- **schedule-send-later-and-time** (primary, untested) `schedule`. When: Schedule is visible; send_later is not verified, or send_later is verified and schedule is not.
  1. `browser_click` — If send_later is not verified, click its owned target with field=send_later.
  2. `browser_click` — Click the owned calendar date field once with field=schedule; never again while open.
  3. `browser_observe` — mode=dom; read target_conditions for schedule: a month to navigate to, CLICK_APPROVED_DAY_n, HOUR_SHOWS_x_SELECT_hh or MINUTE_SHOWS_y_SELECT_mm.
  4. `browser_click` — Click the owned approved day (navigate months first if listed) with field=schedule.
  5. `browser_select` — Select the approved hour, then the approved minute, in the owned calendar selects, with field=schedule.
  6. `browser_click` — When target_conditions say APPROVED_DATE_TIME_SET_CLICK_APPLY, click the owned Apply of this calendar once with field=schedule.
  7. `observe_whatsapp` — Confirm schedule and ttl verify, then call advance_whatsapp to reach Preview and stop.
  Verify: field_verified true for schedule with Send later selected, the calendar closed and ttl verified unchanged.
- **schedule-frequency-cap-state** (primary, untested) `frequency_cap`. When: frequency_cap is not verified and its switch is listed in owned_targets.
  1. `browser_observe` — mode=dom; find the owned target for frequency_cap (Frequency cap).
  2. `browser_click` — Click the listed commit target once with field=frequency_cap only when it differs from the approved state.
  Verify: field_verified true for frequency_cap in its approved state.
- **schedule-contact-limit-state** (primary, untested) `contact_limit`. When: contact_limit is not verified and its switch is listed in owned_targets.
  1. `browser_observe` — mode=dom; find the owned target for contact_limit (Contact limit).
  2. `browser_click` — Click the listed commit target once with field=contact_limit only when it differs from the approved state.
  Verify: field_verified true for contact_limit in its approved state.

### Preview
- Preview is read-only: observe it and stop. Reaching Preview and verifying its displayed values are separate outcomes.

## 5. Field-wise interaction guidance


## 6. Expected observations

- An owned picker lists its search target only while its popup is open.
- A Setup popup can cover Next Step; advance_whatsapp dismisses an owned popup and confirms it closed before pressing Next Step.

## 7. Independent verification requirements

- A field counts only when the independent Observer readback verifies it: the field_verified result of a write made with field=, observe_whatsapp, or advance_whatsapp.
- field_status distinguishes VERIFIED, VALUE_NOT_VERIFIED (control recognized, approved value not shown) and CONTROL_UNRECOGNIZED. A click, typed search text, an open picker or a model report is never verification. An uncertain write stops the attempt.
- Picker preparation (opening an owned popup, typing an approved search) is intermediate; only the committed value read back counts.

## 8. Alternative interaction procedures

- None recorded yet.

## 9. Recovery instructions

- A refusal is pre-dispatch and retry-safe. Read its owned_targets and target_conditions, then act on a listed ref or satisfy the named condition.
- If a picker stays closed after one opener click, focus the combobox and press browser_key ArrowDown once with its field, then observe; inspect the popup state before any other method.
- When an observation returns unchanged=true, switch evidence source (inspect a specific ref, accessibility mode, a screenshot) or act; do not observe the same way again.
- After two distinct dispatched approaches fail on one field, the attempt ends as STUCK with its evidence; invalid arguments and repeated observations are not approaches.

## 10. Do and don't (from previous executions)

- Do: Pass field= on every write aimed at a payload field and approach=<procedure id> when following a procedure.
- Do: Prefer refs listed in owned_targets for field writes.
- Don't: Don't repeat a dispatched action whose outcome is unverified.
- Don't: Don't change link tracking or any default the payload keeps unchanged.
- Don't: Don't click Save & Publish, Send, Send Test, Activate or Finish Later.
- Don't: publish, send, activate, finally schedule, save a draft, finish later, create tags or templates, or change unrelated settings.

## 11. Completion criteria

- Every stage field verified by the Observer, each stage advanced only with advance_whatsapp, and Preview reached and verified. Stop at Preview.
