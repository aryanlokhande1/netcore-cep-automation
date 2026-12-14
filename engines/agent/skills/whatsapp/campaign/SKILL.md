---
name: netcore-whatsapp-campaign
description: Drive an operator-approved Netcore WhatsApp regular campaign through the Preview screen with independent Observer verification.
---

# WhatsApp campaign

This baseline is ungraduated. It grants no permission; the exact launch grant does.

1. After independently verified Login, open the granted WhatsApp creation URL once with the campaign entry tool. Observe the actual Setup controls before any write.
2. Work every field with `set_whatsapp_field` first: one call enters, sets or picks the field's approved value(s), closes the field's panel and returns the Observer readback. Use the generic browser tools only when it fails, starting from the code it returns. Shared page knowledge (controls, popups, persistence) is in KNOWLEDGE.md.
3. In Setup, the exact campaign name; the exact WABA (it may be preselected: leave a verified value alone), then observe again before Business number, whose options load for the selected WABA; every approved existing tag and no other (never Enter in the tag input, never Create New, never a case-only match); Google Analytics tracking in its approved state and, when on, the UTM fields the payload names. Verify each field through the Observer before Next Step.
4. In Audience, choose Lists/Segments, select every approved include list, set exclusion to its approved state and select every approved exclude list, and nothing else. Exclusion may be preset: leave it when it verifies. Close each picker's panel as soon as its lists verify: an open panel covers Next Step, and closing it sends requests to Netcore (live d3a1fc29), which inside Next Step make the outcome uncertain.
5. In Content, select the exact existing template and verify the selected value and populated rendered preview. Never create or edit templates.
6. In Schedule, wait for the controls to settle, choose Send later and apply the approved date, hour and minute with the calendar picker, then verify the applied value. Put Frequency cap and Contact limit in their approved states when the payload names them.
7. Save and Preview is pressed only by the advance tool after every Schedule field verifies. At Preview, the Observer identifies the page and checks the displayed values; reaching Preview and verifying its values are recorded separately. Stop there.

Every Next Step saves the campaign as a draft. A stop after Setup leaves a draft in Netcore; it is never retried automatically.

Never click Save & Publish, Publish, Send, Send Test, Activate, Launch or Finish Later. In production, Save & Publish requires a separate explicit human approval outside this workflow.

When you use the generic tools, use the owned targets they list. Resolve stale references with a fresh observation. Try at most two genuinely distinct evidence-backed approaches on a field. After a dispatched action, inspect its outcome without dispatching again. Stop on explicit duplicate-name rejection, lost authorization, security challenges or unverified writes.

Teacher analyzes sealed evidence after owned cleanup; only validated guidance enters the working strategy, which the next Doer loads automatically. Three qualifying live runs with identical payload and strategy bytes, verified Preview and confirmed cleanup qualify the exact strategy for a separate graduation review.
