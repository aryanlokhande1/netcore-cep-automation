# WhatsApp baseline (live-verified 2026-12-07)

Reference run: `runs/20261207-121624` (private, not in the checkpoint).
Checkpoint: `checkpoints/whatsapp-baseline-20261207-121624.zip` (source only; see `MANIFEST.txt` inside).

Result: Setup, Audience, Content and Schedule verified; Save and Preview clicked once; Preview
verified with 9 fields matched, 0 mismatched, 0 unreadable, 6 not displayed. Save and Publish not clicked.

## Execution time

47.4 s from `run_started` to `preview_verified` (`elapsed_ms` 47 390). That includes launch (1.4 s)
and login (6.3 s). Human inspection (`--hold`), saving the trace and closing the browser come after
this point and are excluded (they took a further 14.6 s in that run).

| Stage | Time |
|---|---|
| Launch, login, Campaigns page | 13.1 s |
| Open the create route, verify Setup form | 3.4 s |
| Setup (name, WABA, business number, tags, GA, readback, Next Step) | 8.7 s |
| Audience (Lists/Segments, include, exclusion, readback, Next Step) | 6.9 s |
| Content (template, readback, Next Step) | 2.6 s |
| Schedule (settle, Send later, date and time, time zone, delivery controls, readback) | 10.9 s |
| Save and Preview, Preview comparison | 1.7 s |

The slowest single operations were Send later (8.6 s, waiting for the Schedule page to accept
the click), the include list (5.4 s) and Business number (4.3 s).

## Reusable fixes (apply to RCS and SMS too)

### Tag selection (`choose_tags`, `BIND_TAG_ADD` in `campaign.py`)
Run `20261207-114034`. Netcore offers both `test` and `Test`. Each tag in the autocomplete
panel is a chip `button[role=option]` wrapping a `mat-option[role=option]`, so one tag is two
nested options with the same accessible name, and a role/name match counts 2.
- Scope to the one painted panel named by the tag input's `aria-controls`.
- Use the innermost option row that owns exactly one `+` glyph (mat-icon `add`); its label is the
  row text without the glyph. Compare case-sensitively. Skip "Create new".
- Click only that row's `+`, poll until the chip appears, then read the chips back.
- Never press Enter (Enter creates a tag). No `first()`, `nth()` or force-click.

### Selector parsing (name regexes in `campaign.py`)
Run `20261207-115500`.
- Playwright serialises a regex into the selector as `/source/flags`. A bare `/` in the source
  (`Lists/Segments`) makes the selector invalid, and `expect` fails at once instead of waiting.
  Escape it as `\/`. A unit test rejects unescaped slashes.
- Netcore labels carry info icons whose CSS `::before` glyph (Private Use Area, e.g. ``) is
  part of the accessible name. Anchored name regexes end with `END = [\s*-]*$`.
  `has_text` and `get_by_label` ignore pseudo-element content.

### Popup handling (`install_overlay_handlers` in `netcore.py`)
Run `20261207-115500`. The Important Update handler was triggered by a generic close/x button that
is always visible, so it ran before every action. Each handler is now triggered by its own
specific element: Important Update by its exact title; ZENO and Dropped events by their own
buttons ("Okay, Got it", "DISMISS"). Unknown dialogs are left alone.

### Chip readback (`READ_SELECTION` in `campaign.py`)
Run `20261207-115500` (exclude list). A selected chip's label sits inside
`button[matchipaction] > .mat-mdc-chip-action-label`, and the remove control is
`mat-icon[matchipremove]`. Read the label element; never strip buttons. Stripping them read `[]`,
which would have clicked the preset option again and deselected it. Multi-select `choose()` also
refuses to click an option already marked `aria-selected="true"`.

### Transitions
- Next Step changes the URL fragment in about 150 ms and saves a draft ("Campaign successfully
  saved." toast). It is never retried; an unverified result exits with code 3.
- Save and Preview goes to `…/whatsapp_campaign/preview?channel=…&id=…` (no fragment). The header
  shows SAVE & PUBLISH, which is only checked, never clicked.
- Preview rows are `Label:` / value text; Tags and exclude lists are chip lists. Fields Preview
  does not show are reported as not displayed, never as verified on Preview.
