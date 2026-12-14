# Netcore CEP campaign automation

Deterministic Python + Playwright scripts that configure a Netcore campaign from a
JSON payload. No LLM calls. After the verified **Schedule** step it presses **Save and
Preview** (SMS: **Preview**) once and verifies the Preview page against the payload. It **never
clicks Save and Publish, Publish or Send**.

## Supported channels

| Channel | Payload `channel` | Workflow | Live-verified run | Execution time* |
|---|---|---|---|---|
| WhatsApp | `whatsapp` | Setup → Audience → Content → Schedule → Save and Preview → verified Preview | 2026-12-07, run 20261207-121624: 9 fields matched, 0 mismatched | 47.4 s |
| RCS | `rcs` | same; Time to live kept at Netcore's default | 2026-12-07, run 20261207-125239: 8 matched, 0 mismatched | 45.7 s |
| SMS | `sms` | same; gallery template by name and ID; Schedule action "Preview" | 2026-12-07, run 20261207-135234: 8 matched, 0 mismatched | 66.8 s |

\* From `run_started` to `preview_verified` in `events.jsonl`, including launch and login and
excluding `--hold` inspection. Details per channel: `docs/whatsapp-baseline.md`,
`docs/rcs-baseline.md`, `docs/sms-baseline.md`. Fields Preview does not display are verified only
by their stage readback.

## Architecture

| File | Role |
|---|---|
| `run.py` | Command line, `.env` settings, payload validation per channel (`CHANNEL_VALIDATORS`), exit codes. |
| `netcore.py` | Browser launch, login, tenant check, recovery when Campaigns is not shown after login, campaign entry, known-popup handling (ZENO walkthrough, Dropped events, Important Update banner), Playwright tracing with secret headers scrubbed, `events.jsonl` progress log. |
| `campaign.py` | The stages. `run_stages` runs Setup → Audience → Content → Schedule → Preview with channel-specific stage functions from `CHANNELS` (WhatsApp, RCS, SMS) and shared operations (dropdown choose with readback, tags, lists/segments, Send later calendar, Next Step, Save and Preview, Preview comparison). |
| `tests/test_login_recovery.py` | Recovery after sign-in: retry rules (no browser) and landing checks (headless Chromium, fake tenant). |
| `tests/test_payload.py` | Browser-free tests: validation, routing, name patterns, schedule parsing, Preview comparison. |
| `inputs/*.example.json` | Payload templates with placeholders. Real payloads are `inputs/*.local.json` (Git-ignored). |

Every operation reads the current value first, acts only when it differs, and reads it back;
transitions (campaign entry, Next Step, Save and Preview, template Use) are clicked once and never
retried. Controls are found by role and accessible name; Netcore's icon-font glyphs in names are
tolerated by the shared `END` pattern.

## Setup

Requires Windows PowerShell and Python 3.11. From the project directory:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r .\requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
```

If Chromium is already installed, set `NETCORE_CHROMIUM_PATH` to its executable and
skip the browser installation. Copy `.env.example` to `.env` and fill in the login URL,
account name, username and password. Keep `.env` local.

## Payload

The payload's `channel` field selects the workflow: `whatsapp`, `rcs` or `sms`
(`CHANNEL_VALIDATORS` in `run.py`, `CHANNELS` in `campaign.py`). The same command runs every channel.

```powershell
Copy-Item .\inputs\whatsapp-campaign.example.json .\inputs\whatsapp-campaign.local.json
Copy-Item .\inputs\rcs-campaign.example.json .\inputs\rcs-campaign.local.json
Copy-Item .\inputs\sms-campaign.example.json .\inputs\sms-campaign.local.json
```

**SMS** converts the Netcore agent's SMS payload (`modules/sms/payload.json`): Setup has only
`campaign_name` and `tags`; `audience.type` is `"Segments/Lists"` (as SMS names the radio) and
exclusion is optional (left untouched when omitted); `content` holds `sms_channel`, `sender_id`,
`custom_domain` (an absolute root URL; the trailing slash may be shown or not; the field's own
**Clear** link is excluded from the readback) and the existing template by `template_name` **and**
numeric `template_id`. The template is picked in the gallery: click its search icon once, fill the
complete template name, Enter, wait for the filtered results, take the one card with that exact name
and ID, scroll it into view, hover it, open its three-dot menu and click **Use** once. It is then
verified in the selected-template summary under Change Template (name and Template ID). Without the
search icon the run stops rather than scanning the gallery. On SMS the Schedule header action that
saves and opens Preview is labelled **Preview** (not "Save and Preview"); it is pressed once like the
others. SMS opens Setup by the direct create route.

**RCS** uses the Netcore agent's RCS payload format (`modules/rcs/payload.json`) plus
`channel`: `bot_name` replaces `waba` / `business_number`, there are no
`delivery_controls`, and `schedule.ttl` may only be `"preserve_default"`. The Time to live
is read and never edited: the run checks it is unchanged after the schedule is applied and
ends after the send time. Netcore's default is about 30 days after the campaign is
created, so the send time must fall before that. RCS opens Setup only by the direct create
route (`--entry direct`).

The WhatsApp format matches the Netcore agent's WhatsApp payload, plus `channel`. Dropdown values
(`waba`, `business_number`, tags, lists/segments, template) must match the option text
shown in Netcore **exactly**. The script only selects existing options and never creates
tags or templates. `schedule` needs a future `date` (`YYYY-MM-DD`), a 24-hour `time`
(`HH:MM`) and an IANA `timezone`. `google_analytics_tracking` and `delivery_controls`
are optional; when omitted, those controls are left as they are.
`utm_source` and `use_case_name` (optional, together, with `google_analytics_tracking: true`) fill the
Google Analytics fields; Campaign is `campaign_name`, Content is emptied. Medium keeps Netcore's value;
for RCS a blank, editable Medium is filled with `RCS` after the bot is selected, and otherwise a blank Medium stops the run.

Validate locally (no `.env`, no browser):

```powershell
python run.py --payload .\inputs\whatsapp-campaign.local.json --validate-only
```

## Run (authorized live runs only)

```powershell
.\.venv\Scripts\python.exe run.py --payload .\inputs\whatsapp-campaign.local.json --keep-trace --hold
.\.venv\Scripts\python.exe run.py --payload .\inputs\rcs-campaign.local.json --keep-trace --hold
.\.venv\Scripts\python.exe run.py --payload .\inputs\sms-campaign.local.json --keep-trace --hold
```

Each run creates a draft campaign in Netcore (it is saved by Next Step / Save and Preview).

| Option | Purpose |
|---|---|
| `--stop-after setup\|audience\|content\|schedule\|preview` | Last stage to configure (default `preview`; `schedule` stops before Save and Preview). |
| `--entry direct\|menu` | Open Setup by the fixed create route (default) or via CREATE > Engage with users > WhatsApp. |
| `--keep-trace` | Keep the Playwright trace after a successful run. |
| `--hold` | Leave the browser open at the end until Enter is pressed. |
| `--result-file <path>` | Also write one versioned JSON execution result, atomically (schema and use: `Netcore_service/docs/EXECUTION_RESULT.md`). Without it nothing changes. |

Each **Next Step** may save an intermediate draft in Netcore. Campaign entry and
Next Step / Save and Preview are never retried automatically. If a click's result cannot be verified, the
run stops with exit code 3 so a second campaign or step is not created.

Every operation reads the current value first and acts only when it differs from the
payload. It then reads the value back, and each stage is read back as a whole before
Next Step. Known popups (ZENO walkthrough, Dropped events, Important Update) are
dismissed with their own buttons whenever they block an action. Dropdown panels are
closed with Escape. Unknown dialogs are left alone.

Before Next Step and Save and Preview a trial click (nothing dispatched) confirms the button
would receive the click. If the RCS "Important Update" web message (a sticky iframe over the
header) is the cover, it is closed with its own X and its closure verified. Any other cover is
waited out for up to 15 s, and the button is clicked as soon as it is clear. If it stays
covered, the run stops without clicking (exit 1, safe to rerun).

On Preview every payload field is reported as **matched**, **mismatched**, **unreadable**
(row shown, format not recognised) or **not displayed**. The run fails if the campaign name
is not shown and matching, or if any displayed field differs. Fields Preview does not
display keep only their earlier stage readback; they are not counted as verified on Preview.

Exit codes: `0` verified, `1` step failed, `2` invalid input, `3` uncertain outcome,
`130` interrupted.
A Next Step or Save and Preview click that raises while being dispatched is an uncertain outcome
(`3`), because the click may have reached Netcore and saved the draft.

## Run artifacts

Each run writes `runs/<timestamp>/` (Git-ignored, keep private):

- `events.jsonl`: one line per operation (`setup.tags`, `audience.include`,
  `schedule.datetime`, ...) with timing, the action taken (`already_set` / `changed`)
  and the failure type. It contains no payload values or credentials.
- `trace.zip`: Playwright trace with DOM snapshots, kept on failure. Open it with
  `python -m playwright show-trace runs\<timestamp>\trace.zip`. Tracing starts after
  Login, and cookie and authorization headers are redacted. It still shows campaign
  values and page content, so do not share it outside the team.

## Setup check only (original command)

```powershell
python run.py --payload .\inputs\whatsapp-verify.json --mode verify-setup
```

This opens WhatsApp Setup via the CREATE menu, verifies the form and leaves it untouched.

## Tests

```powershell
python -m unittest discover -s tests
```

Browser-free checks of payload validation for every channel, channel routing, name
patterns, schedule parsing and Preview comparison.

`docs/whatsapp-baseline.md`, `docs/rcs-baseline.md` and `docs/sms-baseline.md` record the
live-verified baselines, their timing and the reusable fixes. Local source-only checkpoint archives
are kept in `checkpoints/` (Git-ignored; the Git history is the shared checkpoint).
