# SMS baseline (live-verified through Preview)

Checkpoint: `checkpoints/whatsapp-rcs-sms-baseline-20261207-135234.zip` holds the source of the
three-channel (WhatsApp + RCS + SMS) implementation at this point (source only; no `.env`,
`*.local.json`, `runs/` or traces). The earlier WhatsApp and WhatsApp + RCS checkpoints are kept.

## Run 20261207-135234

`python run.py --payload inputs/sms-campaign.local.json --keep-trace --hold`, exit 0.
Preview: matched campaign_name, tags, template_name, send_later, schedule, sender_id,
custom_domain, template_id; no mismatched or unreadable fields; not displayed: audience_type,
include, timezone, sms_channel. Save and Publish was not clicked.

**Execution time: 66.8 s** from `run_started` to `preview_verified` (events.jsonl). The remaining
37.5 s to `run_finished` was the `--hold` inspection, trace save and browser close.

| Stage | Time | Main operations |
|---|---|---|
| Launch and login | 15.7 s | sign-in 7.2 s, Campaigns page 3.5 s |
| Entry | 3.2 s | direct route 1.2 s, Setup form ready 2.0 s |
| Setup | 27.4 s | name 0.2 s, tags 2.1 s, Next Step 24.8 s (one click; Netcore took that long to show Audience, no cover) |
| Audience | 6.3 s | Segments/Lists 0.3 s, include list 5.0 s |
| Content | 4.3 s | channel 1.2 s, Sender ID already set, custom domain 0.9 s, template (search, menu, Use) 1.3 s |
| Schedule | 8.6 s | Send later 6.8 s (page settling), date/time 1.6 s, time zone label checked |
| Preview | 1.3 s | Preview click + verification |

## SMS-specific findings (from traces 131121, 133000, 133851)

- **Custom domain readback.** The selected value is a projected `<mat-select-trigger>` that holds the
  URL as direct text plus its own `<span><a data-cy="domain-clear-link">Clear</a></span>`. The
  readback drops exactly that one owned link (as the Netcore agent's `campaignSelection` does), and
  `same_domain` compares only full root URLs (scheme and host; trailing slash optional).
- **Template gallery.** The search input (`nxt-search-bar[sit=sms-template-search]`, "Search by
  Name or ID") is hidden until its icon `mat-icon.mat-search-icon-search` is clicked. Cards are
  `.sms-template-thumbnail` with the name in `p[id^=preview_template_button_]` (never clicked: it
  opens a preview) and an `ID: <id>` span. The three-dot button (`.nxt-hover-action-btn`) appears on
  hover; its menu opens in `.cdk-overlay-container` with a transparent backdrop that is left alone.
- **Icon glyph in names.** The Use menu item's `<i class="nxticon-send">` adds the Private Use glyph
  `\ea7b` to the accessible name ("Use"), so it is matched with the shared `END` pattern.
- **Preview action label.** SMS Schedule's header action is `button#preview_publish` labelled
  "Preview" (WhatsApp and RCS: "Save and Preview"). Preview opens at
  `campaign/email_campaign/preview?channel=..&id=..`.
