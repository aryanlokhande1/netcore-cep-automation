# RCS baseline (live-verified through Preview)

Checkpoint: `checkpoints/whatsapp-rcs-baseline-20261207-125239.zip` holds the source of the combined
WhatsApp + RCS implementation at this point (source only; no `.env`, `*.local.json`, `runs/` or
traces). The earlier `checkpoints/whatsapp-baseline-20261207-121624.zip` is kept unchanged.

## Run 20261207-125239

`python run.py --payload inputs/rcs-campaign.local.json --keep-trace --hold`, exit 0.
Preview: matched campaign_name, bot_name, tags, template_name, send_later, schedule, exclude, ttl;
no mismatched or unreadable fields; not displayed: audience_type, include, timezone,
google_analytics_tracking, exclude_enabled.

**Execution time: 45.7 s** from `run_started` to `preview_verified` (events.jsonl). The remaining
13.5 s to `run_finished` was the `--hold` inspection, trace save and browser close.

| Stage | Time | Main operations |
|---|---|---|
| Launch and login | 12.6 s | sign-in 7.0 s, Campaigns page 2.7 s |
| Entry | 7.2 s | direct route 1.1 s, Setup form ready 6.0 s |
| Setup | 7.4 s | Bot name 1.0 s, tags 1.9 s, Important Update banner closed + Next Step 3.5 s |
| Audience | 6.9 s | include list 5.3 s; exclusion preset (already set) |
| Content | 1.9 s | template 1.0 s |
| Schedule | 8.9 s | Send later 6.9 s (page settling), date/time 1.8 s, TTL kept |
| Preview | 0.9 s | Save and Preview + verification |

## Reusable fixes found during RCS development

- **Important Update banner (live 20261207-123359).** On RCS Setup a Smartech sticky web message
  (`div#st_notification_sticky > iframe.st_preview_frame_sticky`, fixed, full width, 100 px) covers
  the header Next Step. Its text and its only close control (`<a id="smt-close-icon">X</a>`) are
  inside the iframe, so a main-frame popup handler never sees it. Before every transition click
  `clear_cover` makes a trial click (nothing dispatched); if the cover is this banner it is closed
  with its own X and the closure verified; any other cover is waited out for up to 15 s.
  A still-covered button is never clicked.
- **Shared stage loop.** `run_stages` runs Setup -> Audience -> Content -> Schedule -> Preview; the
  channel supplies its own stage functions. `send_later_schedule` holds the Send later / calendar /
  time zone steps.
- **Labels instead of form names.** `exclude_control` uses WhatsApp's form-control names and falls
  back to the single control beside the "Exclude list/segment" heading.
- **Read-only fields.** The RCS Time to live is read before the schedule is set and must be
  unchanged afterwards and later than the send time; it is never edited.
- **Preview identity.** Preview is recognised by its route (`?channel&id`, no fragment), a final
  action button (Save & Publish etc., never clicked), no Save and Preview button, and a Campaign
  name row; RCS Preview has no heading.
- **Regex escapes in patch scripts.** Writing Python source through non-raw shell strings turned
  `\b` into a backspace character in two regexes; check edited files for control characters.
