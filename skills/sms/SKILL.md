---
name: netcore-sms
description: Use the protected SMS campaign tools to fill an approved fixed payload and stop at independently verified Preview.
---

## Entry and observation

Start after the Login Doer and operator have confirmed Login and the tenant in
this owned session. Your objective is to create the approved SMS campaign through
Preview. Use open_sms_campaign with no arguments to open the approved channel
route. Keep all activity in the owned campaign tab. Only the approved payload
and the application grant authorize changes.

Read the stage and supported operations from the tool result. Use
observe_sms_stage with approach=semantic for scoped accessibility labels or
approach=dom for scoped control bindings. An empty observation or a closed
popup can still describe a valid protected page. Read the failed predicate and
use the other applicable observation when it can resolve that predicate. Use
fresh tool evidence after a transition or a widget change.

## Setup

Use set_sms_field with field=campaign_name and then field=tag. The executor
supplies the fixed values. For Add tags, inspect_sms_tag can show whether the
visible enabled control belongs to the Setup form and chip grid, whether its
popup is open and owned, and whether the exact existing option is visible.
A closed popup is compatible with a bound combobox. The effective input type
can be text even if the type attribute is absent.

The tag operation handles the current supported control. It may open the
combobox, searches for the approved label and selects only the exact existing
option from its owned popup. After a retry-safe miss, use inspect_sms_tag for
scoped DOM and accessibility. If scoped_dom_exact_add is true, use
select_sms_tag_dom to bind the exact text and adjacent plus without option
roles. Alternatively, if view_sms_tag_popup is available and shows
the exact case-sensitive label with a separate plus, use click_sms_tag_add with
the current screenshot ID and the plus coordinates in that crop. Changing
only the observation does not change the selection method. The independent
readback must match the selected chip for a
chip combobox or the selected value for a native select. A typed search string
or panel visibility alone cannot establish selection. Creating tags is outside
the authorized operation.

Live Netcore provenance: run `89a300904dcc41ebb51da243d279141b` used
`set_sms_field` with `field=tag` on the owned chip-combobox option. The executor
opened Add tags, searched for exact lowercase `test`, bound its existing add
action and selected it (event 1305). The independent Observer verified the
selected chip (event 1329). Continue to `advance_sms_stage` after both Setup
fields are verified. This records a verified procedure.

## Audience

Live Netcore run `2ec0114975f24aa98b3352b695dbfc25` verified the owned Audience
stage after Setup. The previously bound Audience input failed the visibility
check before any click. Runs `04a4dabb1cbc4bd090d11d6f13fa6493` and
`217e4618b4f840a58e66e9789b84165c` independently verified Segments/Lists after
clicking its exact associated label with `select_sms_audience_label`. The
include-audience picker still requires live validation. Its existing-option
and selected-value checks reuse the WhatsApp checks for matching components.

1. Confirm Audience in the destination result from `advance_sms_stage`. Use
   `observe_sms_stage` with `approach=dom` for scope, bound controls, and
   `audience_recovery`. Use `approach=semantic` for scoped accessible labels.
   On delayed paint, take a fresh observation in the same protected tab.
2. Select the exact approved Segments/Lists mode with `set_sms_field` and
   `field=audience_type` when the input or exact accessible radio is actionable.
   If the input visibility check fails before dispatch, inspect the current
   control and its associated label. If `label_bound` is true, use
   `select_sms_audience_label` with `field=audience_type`. That tool scrolls the
   exact label into view, revalidates association and identity, and clicks it.
   `view_sms_audience` can corroborate layout with a privacy-filtered crop.
   A crop alone cannot authorize a click. Require checked-state readback.
3. Once the mode is verified, use `browser_dom` and `browser_observe` to find
   the include picker. Inspect its current reference with `browser_inspect`.
   An unclassified candidate can be inspected or scrolled into view, but the
   write tools require an owned `include_audience` reference. Compare the
   current approved-name and checked-radio form evidence if either binding
   misses. Use `browser_click` on a bound combobox control and take fresh
   `browser_options` or `browser_dom` evidence from its owned popup. Pass an
   owned search reference to `browser_search` with `field=include_audience`.
   It types only the approved name, `agent_test` for this payload. Use
   `browser_wait` for a fresh observation while results render. For a native
   select, inspect options and select using the control reference. For a
   combobox, use `browser_select` on the unique exact existing option reference
   with `field=include_audience`. Use `browser_verify` on a fresh control
   reference and require independent selected-value or chip readback. A safe
   `browser_screenshot` crop can corroborate current layout when privacy checks
   pass. Use scoped SMS picker shortcuts only after a shared tool safely
   reports a binding or capability miss. Observer samples the selected state
   after dispatch. If the outcome remains uncertain, stop without another
   selection click.
4. If the owned popup remains open and the exact selection is independently
   verified, obtain a fresh trigger reference with `browser_dom` and use
   `browser_click` once on that trigger to close it. Use a fresh
   `browser_verify` to confirm the list remains selected. Then use
   `advance_sms_stage`. If the default DOM transition binder misses before
   dispatch, use `approach=semantic` when the current scoped control can bind.
   A pre-dispatch obstruction permits fresh `browser_dom`, `browser_inspect`,
   `browser_scroll`, or `browser_wait` on the reviewed transition candidate.
   Close an owned picker only with its existing verified dismissal path.
   Rebind and retry advancement once the blocker clears. The transition tool
   reports whether it stopped before dispatch. A dispatched Next Step with
   uncertain outcome permits readback only.
   Proceed when the Observer verifies Content. Never repeat an uncertain click.

## Content

The SMS Content controls require live validation. Confirm Content and use a
fresh DOM or semantic observation. Apply the approved channel, sender ID and
custom domain as `channel`, `sender_id` and `custom_domain`. Prefer Channel
first. If its reference remains unresolved after distinct DOM and semantic
observations, use current references for the other enabled, independently
bound fields. Skip a field if its owner or existing exact option is unclear.
If Channel later changes, reverify Sender ID and custom domain.
Use `browser_dom` for the current control reference. For a custom combobox,
open using `browser_click`, search through its owned input when needed, then
select the unique exact existing option with `browser_select`. Use
`set_sms_field` when the bound control is a native select. Require each
exact selected value. A newly
rendered dropdown or loading overlay calls for a fresh scoped observation.
The current tools bind supported exact existing options and stop when ownership
or uniqueness is unresolved. Repeated observations of the same unresolved
controls usually add no evidence. Use a distinct supported observation or
report the remaining binder gap when no safe operation remains.
When an owned search returns only non-exact results, leave that value
unverified and avoid repeating the same query. Preserve any other verified
fields. A fresh observation replaces older opaque references.

Invoke `use_sms_template` with `field=template` for the exact approved name and
ID. The executor scrolls and hovers the owned card, validates its menu identity,
then uses the template from that card. A similar name with a different ID is
outside the payload. Require independent readback of the selected name and ID,
then advance and verify Schedule.

## Schedule

The SMS Schedule controls require live validation. Confirm Schedule and use
`set_sms_field` with `field=send_type` for the approved Send later mode. Verify
the selected mode and the actual tenant UI timezone. If the date/time controls
are still rendering, observe again within the same verified stage. Then use
`apply_sms_schedule` with `field=schedule_datetime`. That operation checks the
approved future date and time, verifies the input values, applies them once and
verifies the rendered summary. Missing or mismatched timezone blocks scheduling.
Advance only with independently verified schedule readback.

## Advance and stop at Preview

Use `advance_sms_stage` with the default DOM approach or the scoped semantic
alternative after a pre-dispatch binding miss. The tool verifies source fields
before dispatch and polls the destination read-only within a bounded window.
At Preview, require the exact approved name and the matching values for every
displayed, supported payload field. Wait for the Observer's `preview_verified`
result, report completion and stop. Finish Later, Save and Publish, Publish,
Activate, and Send are outside scope. SMS Preview still requires live validation.

## Recovery and current limits

Use failed predicates and read-only structural evidence to choose a distinct
supported approach. Stop after two distinct valid approaches fail. Stop
immediately on lost authorization, a security or transport failure, uncertain
target identity, a confirmed executor defect, or an uncertain write. Never
repeat a write whose outcome is uncertain.

The owned-option tag selection above has live Netcore evidence. SMS Preview
still requires live validation. A DOM label or accessible widget role alone cannot establish
an actionable target. When pixel privacy checks deny a focused screenshot,
refer to the scoped structural evidence and the recorded denial reason.
