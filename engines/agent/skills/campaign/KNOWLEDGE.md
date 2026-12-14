# Netcore campaign pages: shared knowledge for the WhatsApp, SMS and RCS Doers

Read with the channel's SKILL.md and working strategy. This page grants no permission: the launch grant, the payload
and the tool boundaries do. Evidence levels:

- **[script-live]**: the deterministic script (`engines/script`) does this on every live run; its live acceptance
  passed for all three channels (2026-12-11). The run IDs in brackets are its recorded evidence.
- **[agent-live]**: seen in an agent run against Netcore (run ID given).
- **[untested]**: expected from the evidence above; no live run has confirmed it for the agent.

## How to work a field

1. Call the channel's field procedure (`set_whatsapp_field`, `set_sms_field`, `set_rcs_field`) with the field
   name. It does what the script does for that kind of control and returns the Observer readback **[agent-live
   878a6990, 9a0876f9, 05ece00e: Setup and Audience verified on all three channels, about one model call per field]**:
   - text: fill the complete approved value, then read it back;
   - switch or radio: click only when the current state differs from the approved one;
   - picker (mat-select) or tag (chip input with autocomplete): open the field's own panel, type the next approved
     value into the panel's search when there is one, click the option whose name equals the value exactly, and
     repeat for every approved value; then press Escape to close the panel. Escape keeps the selection.
2. If it fails, the result names the code. Nothing was retried. Continue the same field with the generic browser
   tools, guided by `owned_targets` and `target_conditions`; do not call the procedure again unchanged.
3. A field counts only when the Observer reports it verified. A click, or text typed into a search box, is not a
   selected value.

## Controls and their behaviour

- Campaign name: a plain text box labelled "Campaign name". [script-live]
- Tags ("Add tags"): a chip input. Typing filters its own autocomplete panel; each tag row is an option with a "+".
  Choose only an existing tag whose label matches exactly, case included. **Never press Enter in the tag input: it
  creates a new tag.** Never click "Create New". [script-live 20261207-114034]
- WhatsApp WABA and Business number: mat-selects. Business number options load for the selected WABA, so choose
  the WABA first and observe again. A single-account tenant may have the WABA preselected: if it already verifies,
  leave it. [script-live d7961fc8]
- Google Analytics tracking: a switch, the same on all three channels. It may sit in a collapsed "Advanced" section:
  expand that section first. With tracking on, five UTM inputs appear. Netcore copies the campaign name into
  Campaign (utm_campaign); Medium (utm_medium) is Netcore's own value and is never edited on WhatsApp or SMS (on
  RCS it is filled with "RCS" only when Netcore left it blank after the bot was chosen). Content (utm_content)
  stays empty. [script-live, exploration 20261211-093414]
- Audience: the "Lists/Segments" radio (SMS: "Segments/Lists"), then the include picker (it may have no accessible
  name: it is the only list picker in the form of that radio), then the exclusion switch and the exclude picker.
  Exclusion is often preset (switch on, a default suppression list chosen): if the Observer already verifies it,
  leave it. Include and exclude may each hold several lists: all of them, and nothing else. [script-live d7961fc8,
  20261207-115500]
- Labels carry info-icon glyphs, so an accessible name can end in an extra character ("Lists/Segments "). [script-live
  20261207-115500]
- WhatsApp and RCS Content: the "Template" combobox with a Search box in its panel; choose the exact existing
  template. Never create or edit templates. [script-live 7e614c61]
- WhatsApp Content: after typing in the Template panel's search, the option list re-renders, and an option found
  just before can go stale before it is clicked. Observe again and choose the fresh option; the procedure now does
  this once by itself. [agent-live 878a6990]
- SMS Content: the Channel combobox has no exact label; it is the one combobox whose name says "channel" and not
  sender, domain, type, category or group (the script finds it that way). [script-live; agent-live 9a0876f9: before
  the Observer learned this rule the procedure returned `SMS_PICKER_CONTROL_UNBOUND`, and observing and scrolling
  did not help: report it instead of searching for 60 turns]
- SMS Content: Channel, Sender ID and Custom domain pickers, then a template gallery: open its search, fill the
  complete template name, press Enter, find the one card with the exact name and Template ID, hover it, open its
  three-dot menu, click Use once. The field procedure does not drive the gallery; use the generic tools, which name
  each next step in `target_conditions`. [script-live, agent-live a3d65904]
- Schedule: wait for the controls to settle (RCS took about 29 s once; the first Send later click was covered while
  the page loaded), choose "Send later", then the date and time picker: move to the approved month, click the day,
  choose hour and minute, click Apply. The time zone shown must be the approved one. RCS shows a read-only Time to
  live: never edit it. [script-live d7961fc8, 7e614c61]
- WhatsApp Schedule also has Frequency cap and Contact limit switches: set them only when the payload names them.
  [script-live]

## Popups and covers

- "Action required: Dropped events detected" with DISMISS, and a ZENO walkthrough with "Okay, Got it": ordinary
  application popups; close them with their own button. [script-live]
- "Important Update": a sticky web message in an iframe at the top of the page that can lie over the header
  Next Step; its only close control is an "X" inside the iframe. `advance_*` waits a bounded time for a cover to go.
  [script-live 20261207-123359]
- An Angular overlay backdrop (`cdk-overlay-backdrop`) stays over the page while any picker panel is open, and
  covers other controls and Next Step. Close the panel (Escape) as soon as its values verify. [agent-live 8eb941c2,
  d3a1fc29; reconciliation lookup 5]
- Closing the Audience list panel sends requests to Netcore (live d3a1fc29: one Fetch POST, one XHR POST). That is
  why a panel must be closed as part of its field, before Next Step: inside Next Step's write window the same
  requests make the transition's outcome uncertain and stop the run. `advance_*` now closes an open picker of the
  stage first and checks that its selection is unchanged. [agent-live d3a1fc29]
- Never interact with authentication or security frames (CAPTCHA, sign-in, MFA). Stop instead.

## Stage transitions and persistence

- Next Step saves the campaign as a draft on every press; the first one creates the draft. The URL fragment changes
  to the next stage within about 150 ms and a "Campaign successfully saved." toast appears. [script-live
  20261207-115500]
- So everything after Setup's Next Step leaves a draft in Netcore. A failure after that point is never retried
  automatically; the job ends `needs_reconciliation` and a person checks the draft list.
- Only `advance_*` presses Next Step or Save and Preview. SMS's last header action is "Preview", not "Save and
  Preview". [script-live 20261207-133851]
- Preview's URL carries `?channel=..&id=..`: the campaign ID. [script-live, all three channels; agent-live
  05ece00e, RCS: name, ID, bot, tags, template and exclude list confirmed at Preview]
- RCS Preview does not display the include list, schedule, time zone, TTL or UTM fields; they rest on their own
  stage's verified readback. It shows one Google Analytics row whose wording was not On, Enabled or Yes (its text is
  not recorded); a yes/no row now also accepts True and False, as the script does. [agent-live 05ece00e]
- Never click Save & Publish, Publish, Send, Send Test, Activate, Launch or Finish Later.

## What the agent has not yet shown live

- [agent-live] RCS reached Preview with every stage verified (05ece00e). WhatsApp and SMS verified Setup and Audience
  (878a6990, 9a0876f9).
- [untested] WhatsApp Content's Next Step, Schedule and Preview; SMS Content (Channel binding), Schedule and Preview;
  the Google Analytics row at RCS Preview. Each has a correction tested offline only.
- [untested] Learning across runs: no batch run saved a new strategy version (the failures were code defects).
