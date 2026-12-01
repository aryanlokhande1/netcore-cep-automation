# SMS generic working strategy candidate

This guidance is locally reviewed against the generic SMS tool catalog. A procedure earns live verification only when a later owned session records the action and independent readback.

- Use `open_sms_campaign` for the approved creation route. Use `observe_sms_stage` to read current stage, prerequisites and approved field matches. Advance only with `advance_sms_stage` after independent verification. Stop at verified Preview.
- Discover current controls and owned overlays with `browser_observe` using DOM or accessibility. Use `browser_inspect` to check a reference, including its visible state, approved matches, options and obstruction. Discard stale references and observe again when rebinding is ambiguous.
- Choose `browser_click`, `browser_type`, `browser_select`, or `browser_key` according to current evidence. Native selects take an exact approved option label. Search text belongs to the owned picker for that payload field. Include the field on writes and check the independent readback. An opened or filtered picker is intermediate evidence.
- For an existing tag, require an owned popup and the exact existing option, including the distinct add control when present. An exact chip in the owned grid is the selection evidence. For an existing template, require both the approved name and ID before choosing its owned Use action. For Schedule, apply only the approved date and time after the required mode and timezone checks.
- Use `browser_scroll`, `browser_hover`, or `browser_wait` for observed preparation needs. Use `browser_screenshot` and `browser_pointer` when a fresh privacy-checked image can resolve a target. Observe current state again when structure, viewport or widget state changes.
- Use a different supported route only after a retry-safe miss and fresh evidence. Stop on uncertain writes, a missing prerequisite, or a final action outside Preview scope.
