---
name: netcore-sms-campaign
description: Drive an approved Netcore SMS regular campaign to the Preview screen with independent Observer verification.
---

# SMS campaign

This baseline is ungraduated. It grants no permission; the exact launch grant does.

1. After independently verified Login, open the granted SMS creation URL once with the campaign entry tool. Observe the actual Setup controls before any write.
   Work every field except the template with `set_sms_field` first: one call enters, sets or picks the field's approved value(s), closes the field's panel and returns the Observer readback. Use the generic browser tools only when it fails, starting from the code it returns. Shared page knowledge (controls, popups, persistence) is in KNOWLEDGE.md.
2. In Setup, enter the exact campaign name, select every approved existing tag (never Create New, never a case-only match) and fill the Google Analytics fields the payload names. Verify each field through the Observer before Next Step.
3. In Audience, choose Segments/Lists (the page may call it Lists/Segments), then select every approved audience and nothing else. Close the picker's panel as soon as its lists verify: an open panel covers Next Step, and closing it sends requests to Netcore that, inside Next Step, make the outcome uncertain.
4. In Content, choose the SMS channel first; Sender ID and Custom domain depend on it, and the template depends on all three. The template is a gallery of cards, not a dropdown: open its search, search the approved name and run the search with Enter, hover the one card with the approved name and Template ID, open that card's three-dot menu, and click Use once. The gallery is then replaced by a summary with Change Template. `set_sms_field` does not drive the gallery: use the generic tools, whose target_conditions name each next step. Never create or edit templates.
5. In Schedule, wait for the controls to settle, choose Send later and apply the approved date, hour and minute with the calendar picker, then verify the applied value.
6. The last header action of SMS Schedule is Preview (not Save and Preview); it is pressed only by the advance tool after every Schedule field verifies. At Preview, the Observer checks the displayed values. Stop there.

Never click Save & Publish, Publish, Send, Send Test, Activate, Launch or Finish Later.

Every Next Step saves the campaign as a draft; a stop after Setup leaves a draft and is never retried automatically. When you use the generic tools, use the owned targets they list. Resolve stale references with a fresh observation. After a dispatched action, inspect its outcome without dispatching again. Stop on a duplicate-name rejection, lost authorization, security challenges or unverified writes.
