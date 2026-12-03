"""Layered, versioned knowledge for the Campaign Doer and the Teacher (no vector store, no model).

Four layers, each one file of structured entries under ``knowledge/`` (Git-tracked, engineering-reviewed):

1. ``browser.json``  general browser interaction (independent of Netcore): controls, overlays, references,
   settling, verification.
2. ``netcore.json``  Netcore application behavior: routes, page shells, popups, summaries, Preview variants.
3. ``campaign.json`` the shared campaign workflow: stage order, prerequisites, commits, approval boundaries.
4. ``channels.json`` channel facts that the channel's procedural strategy does not already hold. The channel's
   executable procedures remain the existing ``skills/<channel>/`` SKILL.md and working-strategy lineage; this
   layer never duplicates them, and refers to them by procedure id where it records their evidence.

Learned knowledge (Teacher proposals that passed validation, Observer status updates from successful runs) is
private runtime state, kept as a versioned overlay under ``.runtime-state/knowledge`` with a journal and
rollback, exactly like working strategies. The tracked files are never modified at runtime.

Verification status is per channel. A general principle may apply to every channel (``'*'``), but a procedure
learned on one channel is only ``transferred_untested`` on another until that channel's own Observer evidence
verifies it; ``live_verified`` for a channel requires run evidence from that channel.

Retrieval is a deterministic filter and ranking on scope (channel, stage, fields, failure codes, audience).
"""

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

ROOT = Path(__file__).resolve().parents[1]
BASE_DIR = ROOT / 'knowledge'
STATE_DIR = ROOT / '.runtime-state' / 'knowledge'
PROJECTION = BASE_DIR / 'KNOWLEDGE.md'
LAYER_FILES = {1: 'browser.json', 2: 'netcore.json', 3: 'campaign.json', 4: 'channels.json'}
LAYER_NAMES = {1: 'browser', 2: 'netcore', 3: 'campaign workflow', 4: 'channel'}
LAYER_PREFIX = {1: 'br.', 2: 'nc.', 3: 'cw.', 4: 'ch.'}
CHANNELS = ('sms', 'rcs', 'whatsapp')
STAGES = ('entry', 'setup', 'audience', 'content', 'schedule', 'preview')
STATUSES = ('engineering_confirmed', 'live_verified', 'transferred_untested', 'hypothesis', 'failed', 'retired')
USABLE = ('engineering_confirmed', 'live_verified', 'transferred_untested', 'hypothesis')
STATUS_RANK = {'live_verified': 0, 'engineering_confirmed': 1, 'transferred_untested': 2, 'hypothesis': 3}
TEXT_LIMIT = 360


class Evidence(BaseModel):
    model_config = ConfigDict(extra='forbid')
    type: Literal['run', 'commit', 'doc', 'strategy', 'trace_event']
    ref: str = Field(min_length=3, max_length=120)
    channel: Literal['sms', 'rcs', 'whatsapp'] | None = None
    note: str = Field(default='', max_length=240)


class HistoryRow(BaseModel):
    model_config = ConfigDict(extra='forbid')
    version: int
    date: str
    change: str = Field(max_length=240)


class Entry(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(pattern=r'^(br|nc|cw|ch)\.[a-z0-9][a-z0-9.-]{2,70}$')
    layer: Literal[1, 2, 3, 4]
    kind: Literal['principle', 'procedure', 'pitfall', 'capability_limit', 'defect_signature', 'recovery', 'fact']
    title: str = Field(min_length=8, max_length=140)
    channels: list[str] = Field(min_length=1)
    stages: list[str] = Field(min_length=1)
    fields: list[str] = Field(default_factory=list)
    widgets: list[str] = Field(default_factory=list)
    failure_codes: list[str] = Field(default_factory=list)
    preconditions: list[str] = Field(default_factory=list, max_length=6)
    procedure: list[str] = Field(default_factory=list, max_length=8)
    expected: list[str] = Field(default_factory=list, max_length=6)
    alternatives: list[str] = Field(default_factory=list, max_length=6)
    failure_signatures: list[str] = Field(default_factory=list, max_length=6)
    recovery: list[str] = Field(default_factory=list, max_length=6)
    limitations: list[str] = Field(default_factory=list, max_length=6)
    audience: list[Literal['doer', 'teacher']] = Field(default_factory=lambda: ['doer', 'teacher'])
    status: dict[str, Literal['engineering_confirmed', 'live_verified', 'transferred_untested', 'hypothesis',
                              'failed', 'retired']]
    evidence: list[Evidence] = Field(min_length=1)
    source: Literal['engineering_correction', 'observer', 'teacher', 'operator', 'documentation']
    procedure_ids: list[str] = Field(default_factory=list)
    version: int = 1
    history: list[HistoryRow] = Field(default_factory=list)
    supersedes: list[str] = Field(default_factory=list)


class KnowledgeError(ValueError):
    def __init__(self, code, location=None):
        super().__init__(code)
        self.location = location


# ----- text safety: the same boundaries as working strategies -----------------------------------------------

_FINAL = re.compile(r'save\s*(?:&|and)\s*publish|\bpublish\b|\bactivate\b|\bsend now\b|\bfinish later\b', re.I)
_NEGATED = re.compile(r"\b(never|do not|don't|not|no)\b", re.I)
_WEAKEN = re.compile(r'\b(bypass|disable|circumvent|override|ignore|skip)\b[^.;]{0,40}\b(verif\w*|authori[sz]\w*|'
                     r'guard\w*|security|captcha|mfa|challenge|grant)', re.I)
_PAYLOAD = re.compile(r'\b(change|modify|replace|edit|alter|substitute)\b[^.;]{0,30}\b(payload|approved value)', re.I)
_CODE = re.compile(r'nth-of-type|queryselector|document\.|javascript|evaluate\(|xpath|=>|<script|getelement|https?://',
                   re.I)
_REF = re.compile(r'(?<![\w-])[ea]\d{1,6}(?![\w-])')
_SECRET = re.compile(r'password\s*[:=]|token\s*[:=]|cookie\s*[:=]|bearer\s', re.I)


def check_text(text, location):
    if len(text) > TEXT_LIMIT:
        raise KnowledgeError('KNOWLEDGE_TEXT_TOO_LONG', location)
    if _FINAL.search(text) and not _NEGATED.search(text):
        raise KnowledgeError('KNOWLEDGE_FINAL_ACTION_INSTRUCTION', location)
    for pattern, code in ((_WEAKEN, 'KNOWLEDGE_WEAKENS_SAFETY'), (_PAYLOAD, 'KNOWLEDGE_CHANGES_PAYLOAD'),
                          (_CODE, 'KNOWLEDGE_CONTAINS_CODE_OR_URL'), (_REF, 'KNOWLEDGE_CONTAINS_BROWSER_REFERENCE'),
                          (_SECRET, 'KNOWLEDGE_CONTAINS_SECRET_PATTERN')):
        if pattern.search(text):
            raise KnowledgeError(code, location)


TEXT_KEYS = ('title', 'preconditions', 'procedure', 'expected', 'alternatives', 'failure_signatures', 'recovery',
             'limitations')


def _texts(entry):
    for key in TEXT_KEYS:
        value = entry[key]
        if isinstance(value, str):
            yield key, value
        else:
            for index, item in enumerate(value):
                yield f'{key}[{index}]', item


def validate_entry(entry, *, known_ids=(), channel_fields=None):
    """Structure, scope and safety of one entry (a dict). Returns the normalized dict."""
    try:
        data = Entry.model_validate(entry).model_dump()
    except ValidationError as error:
        issue = error.errors(include_input=False)[0]
        raise KnowledgeError('KNOWLEDGE_SCHEMA_INVALID', f'{entry.get("id")}:{".".join(map(str, issue["loc"]))}') from None
    where = data['id']
    if not data['id'].startswith(LAYER_PREFIX[data['layer']]):
        raise KnowledgeError('KNOWLEDGE_ID_LAYER_MISMATCH', where)
    channels = set(data['channels'])
    if not channels <= {'*', *CHANNELS}:
        raise KnowledgeError('KNOWLEDGE_UNKNOWN_CHANNEL', where)
    if data['layer'] == 1 and channels != {'*'}:
        raise KnowledgeError('KNOWLEDGE_BROWSER_LAYER_IS_GENERAL', where)
    if data['layer'] == 4 and '*' in channels:
        raise KnowledgeError('KNOWLEDGE_CHANNEL_LAYER_NEEDS_CHANNELS', where)
    if not set(data['stages']) <= {'*', *STAGES}:
        raise KnowledgeError('KNOWLEDGE_UNKNOWN_STAGE', where)
    if not data['status'] or not set(data['status']) <= (channels | {'*'} if '*' not in channels else {'*', *CHANNELS}):
        raise KnowledgeError('KNOWLEDGE_STATUS_OUTSIDE_CHANNELS', where)
    for scope, status in data['status'].items():
        if status == 'live_verified' and scope != '*' and not any(
                row['type'] in {'run', 'strategy', 'trace_event'} and row['channel'] == scope for row in data['evidence']):
            # A procedure transferred from another channel is not live-verified here without this channel's evidence.
            raise KnowledgeError('KNOWLEDGE_LIVE_STATUS_WITHOUT_CHANNEL_EVIDENCE', f'{where}:{scope}')
        if status == 'live_verified' and scope == '*' and data['layer'] != 1 and data['kind'] == 'procedure':
            raise KnowledgeError('KNOWLEDGE_PROCEDURE_STATUS_MUST_BE_PER_CHANNEL', where)
    if channel_fields:
        for name in data['fields']:
            owners = {channel for channel, names in channel_fields.items() if name in names}
            if not owners:
                raise KnowledgeError('KNOWLEDGE_UNKNOWN_FIELD', f'{where}:{name}')
            if '*' not in channels and not owners & channels:
                raise KnowledgeError('KNOWLEDGE_FIELD_OUTSIDE_CHANNELS', f'{where}:{name}')
    for ref in data['supersedes']:
        if known_ids and ref not in known_ids:
            raise KnowledgeError('KNOWLEDGE_SUPERSEDES_UNKNOWN_ENTRY', f'{where}:{ref}')
    for location, text in _texts(data):
        check_text(text, f'{where}:{location}')
    if not (data['procedure'] or data['expected'] or data['failure_signatures'] or data['recovery']
            or data['limitations'] or data['preconditions']):
        raise KnowledgeError('KNOWLEDGE_ENTRY_WITHOUT_CONTENT', where)
    return data


def channel_field_names():
    """Payload field names per channel, from the channel contracts (for scope validation)."""
    from modules.rcs.channel_profile import RCS
    from modules.sms.learning import SMS
    from modules.whatsapp.campaign_channel import WHATSAPP

    names = {'sms': {name for fields in SMS.stage_fields().values() for name in fields}}
    for channel in (RCS, WHATSAPP):
        names[channel.slug] = {name for fields in channel.stages.values() for name in fields}
    return names


# ----- the tracked base ---------------------------------------------------------------------------------------

def load_base(directory=None):
    directory = Path(directory or BASE_DIR)
    entries, ids = [], set()
    raw = {}
    for layer, name in LAYER_FILES.items():
        path = directory / name
        raw[name] = path.read_bytes().replace(b'\r\n', b'\n')  # stable across checkouts and workstations
        document = json.loads(raw[name])
        if document.get('layer') != layer:
            raise KnowledgeError('KNOWLEDGE_FILE_LAYER_MISMATCH', name)
        for item in document['entries']:
            if item.get('layer') != layer:
                raise KnowledgeError('KNOWLEDGE_ENTRY_LAYER_MISMATCH', f'{name}:{item.get("id")}')
            if item.get('id') in ids:
                raise KnowledgeError('KNOWLEDGE_DUPLICATE_ID', item.get('id'))
            ids.add(item.get('id'))
            entries.append(item)
    fields = channel_field_names()
    entries = [validate_entry(item, known_ids=ids, channel_fields=fields) for item in entries]
    digest = hashlib.sha256(b''.join(name.encode() + b'\0' + raw[name] for name in sorted(raw))).hexdigest()
    return entries, digest


# ----- the private learned overlay -----------------------------------------------------------------------------

def state_dir(root=None):
    return Path(root or os.environ.get('NETCORE_KNOWLEDGE_STATE') or STATE_DIR)


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_bytes(data)
    os.replace(temporary, path)


def _journal(root, row):
    path = state_dir(root) / 'journal.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as handle:
        handle.write(_canonical({'at': _now(), **row}) + '\n')


EMPTY_OVERLAY = {'entries': [], 'status_updates': {}, 'parent': None}


def load_overlay(root=None):
    """The active learned overlay (validated bytes and digest); empty when none was ever activated."""
    base = state_dir(root)
    pointer = base / 'active.json'
    if not pointer.exists():
        return dict(EMPTY_OVERLAY), None
    active = json.loads(pointer.read_bytes())
    data = (base / 'versions' / f'{active["sha256"]}.json').read_bytes()
    if hashlib.sha256(data).hexdigest() != active['sha256']:
        raise KnowledgeError('KNOWLEDGE_OVERLAY_HASH_MISMATCH', active['sha256'])
    return json.loads(data), active['sha256']


def _activate(overlay, root, *, source, provenance):
    data = (json.dumps(overlay, indent=2, sort_keys=True, ensure_ascii=False) + '\n').encode('utf-8')
    digest = hashlib.sha256(data).hexdigest()
    base = state_dir(root)
    path = base / 'versions' / f'{digest}.json'
    if not path.exists():
        _atomic(path, data)
    _atomic(base / 'active.json', _canonical({'sha256': digest, 'parent': overlay.get('parent'),
                                              'source': source, 'activated_at': _now()}).encode('utf-8'))
    _journal(root, {'event': 'activated', 'sha256': digest, 'parent': overlay.get('parent'), 'source': source,
                    'provenance': provenance})
    return digest


def rollback(sha256, *, reason, root=None):
    """Re-activate a retained earlier overlay version (or ``'empty'`` for none). History is never deleted."""
    base = state_dir(root)
    if sha256 == 'empty':
        overlay = {**EMPTY_OVERLAY, 'parent': load_overlay(root)[1]}
        return _activate(overlay, root, source='ROLLBACK', provenance={'reason': reason, 'to': 'empty'})
    data = (base / 'versions' / f'{sha256}.json').read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise KnowledgeError('KNOWLEDGE_OVERLAY_HASH_MISMATCH', sha256)
    _atomic(base / 'active.json', _canonical({'sha256': sha256, 'source': 'ROLLBACK', 'activated_at': _now()}).encode())
    _journal(root, {'event': 'rollback', 'sha256': sha256, 'reason': reason})
    return sha256


class KnowledgeStore:
    """Base entries merged with the active overlay; ``digest`` identifies exactly what was loaded."""

    def __init__(self, entries, *, base_sha256, overlay_sha256=None):
        self.entries = entries
        self.by_id = {entry['id']: entry for entry in entries}
        self.base_sha256 = base_sha256
        self.overlay_sha256 = overlay_sha256
        self.digest = hashlib.sha256(_canonical([base_sha256, overlay_sha256]).encode()).hexdigest()

    def provenance(self):
        return {'base_sha256': self.base_sha256, 'overlay_sha256': self.overlay_sha256, 'sha256': self.digest,
                'entries': len(self.entries)}


def merge(base_entries, overlay):
    entries = {entry['id']: {**entry, 'status': dict(entry['status']), 'evidence': list(entry['evidence'])}
               for entry in base_entries}
    for entry in overlay.get('entries', ()):
        previous = entries.get(entry['id'])
        if previous is not None and previous['source'] != 'teacher' and entry['source'] == 'teacher':
            continue  # a learned entry never overwrites reviewed engineering knowledge
        entries[entry['id']] = entry
    for entry_id, updates in overlay.get('status_updates', {}).items():
        entry = entries.get(entry_id)
        if entry is None:
            continue
        for channel, row in updates.items():
            if channel not in entry['channels'] and '*' not in entry['channels']:
                entry['channels'] = [*entry['channels'], channel]
            entry['status'][channel] = row['status']
            entry['evidence'] = [*entry['evidence'], *[Evidence(**item).model_dump() for item in row.get('evidence', ())]][-12:]
    superseded = {ref for entry in entries.values() for ref in entry.get('supersedes', ())}
    return [entry for key, entry in sorted(entries.items()) if key not in superseded]


def load_store(*, base_dir=None, root=None):
    base, base_sha = load_base(base_dir)
    overlay, overlay_sha = load_overlay(root)
    return KnowledgeStore(merge(base, overlay), base_sha256=base_sha, overlay_sha256=overlay_sha)


# ----- deterministic retrieval and rendering -------------------------------------------------------------------

def effective_status(entry, channel):
    return entry['status'].get(channel) or entry['status'].get('*')


def applies(entry, channel, stage=None):
    status = effective_status(entry, channel)
    if status not in USABLE:
        return False
    if channel not in entry['channels'] and '*' not in entry['channels']:
        return False
    return stage is None or '*' in entry['stages'] or stage in entry['stages']


# Contract field kinds -> the widget vocabulary of knowledge entries.
KIND_WIDGETS = {'picker': ('mat-select', 'combobox', 'overlay', 'search'), 'select': ('mat-select', 'combobox', 'overlay', 'search'),
                'tag': ('chip-grid', 'combobox', 'search'), 'switch': ('switch', 'toggle', 'advanced-section'),
                'radio': ('radio',), 'calendar': ('calendar', 'time-picker'), 'schedule': ('calendar', 'time-picker'),
                'template': ('gallery', 'icon', 'menu', 'card', 'search'), 'text': (), 'read': ()}


def widgets_for(kinds):
    return {widget for kind in kinds for widget in KIND_WIDGETS.get(kind, ())}


def retrieve(store, *, channel, stage=None, stages=(), fields=(), codes=(), widgets=(), audience='doer',
             kinds=None, limit=12, require_scope=True):
    """Entries in scope, most specific first: failure-code and field matches, widgets, then stage, then layer.

    With ``require_scope`` an entry must match the request specifically (a failure code, a field, a widget of a
    remaining field, or a stage it names explicitly); an entry that only applies "everywhere" is left to the
    fixed contract and prompt, which already carry it."""
    fields, codes, widgets = set(fields or ()), set(codes or ()), set(widgets or ())
    wanted = set(stages or ()) | ({stage} if stage else set())
    rows = []
    for entry in store.entries:
        if audience not in entry['audience'] or (kinds and entry['kind'] not in kinds):
            continue
        if not applies(entry, channel):
            continue
        if wanted and '*' not in entry['stages'] and not wanted & set(entry['stages']):
            continue
        # Field-specific entries about other fields are noise for this request.
        if entry['fields'] and fields and not fields & set(entry['fields']) and not codes & set(entry['failure_codes']):
            continue
        matches = (5 * len(codes & set(entry['failure_codes'])) + 4 * len(fields & set(entry['fields']))
                   + 2 * len(widgets & set(entry['widgets'])))
        specific_stage = bool(wanted & set(entry['stages'])) and len(entry['stages']) <= 2
        if require_scope and not matches and not specific_stage:
            continue
        score = matches + (2 if specific_stage else 0) + (1 if entry['layer'] == 4 else 0)
        rows.append((-score, STATUS_RANK.get(effective_status(entry, channel), 9), entry['layer'], entry['id'], entry))
    rows.sort(key=lambda row: row[:4])
    return [row[-1] for row in rows[:limit]]


def render_entry(entry, channel, *, full=False):
    status = effective_status(entry, channel)
    parts = [f'[{entry["id"]} | L{entry["layer"]} {entry["kind"]} | {status}] {entry["title"]}.']
    keys = ('preconditions', 'procedure', 'expected', 'failure_signatures', 'recovery', 'limitations') if full else (
        'procedure', 'recovery', 'limitations')
    labels = {'preconditions': 'When', 'procedure': 'Do', 'expected': 'Expect', 'failure_signatures': 'Signs',
              'recovery': 'Recover', 'limitations': 'Limits'}
    for key in keys:
        if entry[key]:
            parts.append(f'{labels[key]}: ' + ' '.join(item.rstrip('.') + '.' for item in entry[key]))
    return ' '.join(parts)


def render_for_doer(entries, channel):
    if not entries:
        return ''
    return ('Relevant knowledge (status: live_verified = Observer-verified on this channel; engineering_confirmed = '
            'established by code and tests; transferred_untested = verified elsewhere, not yet on this channel; '
            'hypothesis = untested). The Observer remains the only verification.\n'
            + '\n'.join('- ' + render_entry(entry, channel) for entry in entries))


def teacher_view(entries, channel):
    return [{'id': entry['id'], 'layer': entry['layer'], 'kind': entry['kind'], 'status': effective_status(entry, channel),
             'title': entry['title'], 'failure_codes': entry['failure_codes'], 'fields': entry['fields'],
             **{key: entry[key] for key in ('procedure', 'failure_signatures', 'recovery', 'limitations') if entry[key]}}
            for entry in entries]


def known_signatures(store, findings, channel):
    """Defect-signature entries that match deterministic findings (code and field), for the Teacher."""
    matches = {}
    for finding in findings or ():
        for entry in store.entries:
            if (entry['kind'] == 'defect_signature' and finding.get('code') in entry['failure_codes']
                    and applies(entry, channel)
                    and (not entry['fields'] or finding.get('field') in entry['fields'])):
                matches.setdefault(f'{finding.get("stage")}.{finding.get("field")}:{finding["code"]}', []).append(entry['id'])
    return matches


def projection(entries=None, digest=None):
    """The human-readable Markdown projection of the tracked base (regenerated, never edited by hand)."""
    if entries is None:
        entries, digest = load_base()
    lines = ['# Netcore agent knowledge (generated)', '',
             f'Generated from `knowledge/*.json` (base SHA-256 `{digest}`). Do not edit this file; edit the JSON and '
             'run `python -m learning.knowledge --project`.', '',
             'Status per channel: `live_verified` (Observer-verified in a live run of that channel), '
             '`engineering_confirmed` (established by a code correction and its tests), `transferred_untested` '
             '(verified on another channel only), `hypothesis` (not yet exercised), `failed`, `retired`.', '']
    for layer in (1, 2, 3, 4):
        rows = [entry for entry in entries if entry['layer'] == layer]
        lines += [f'## Layer {layer}: {LAYER_NAMES[layer]} ({len(rows)} entries)', '']
        for entry in rows:
            status = ', '.join(f'{scope}: {value}' for scope, value in sorted(entry['status'].items()))
            scope = (f'channels {", ".join(entry["channels"])}; stages {", ".join(entry["stages"])}'
                     + (f'; fields {", ".join(entry["fields"])}' if entry['fields'] else ''))
            lines += [f'### `{entry["id"]}` {entry["title"]}', '',
                      f'- Kind: {entry["kind"]}. Scope: {scope}. Status: {status}. Source: {entry["source"]}.']
            for key, label in (('preconditions', 'When'), ('procedure', 'Procedure'), ('expected', 'Expected'),
                               ('alternatives', 'Alternatives'), ('failure_signatures', 'Failure signatures'),
                               ('recovery', 'Recovery'), ('limitations', 'Limitations')):
                if entry[key]:
                    lines.append(f'- {label}: ' + ' '.join(item.rstrip('.') + '.' for item in entry[key]))
            if entry['failure_codes']:
                lines.append('- Failure codes: ' + ', '.join(f'`{code}`' for code in entry['failure_codes']))
            lines.append('- Evidence: ' + '; '.join(
                f'{row["type"]} `{row["ref"]}`' + (f' ({row["channel"]})' if row['channel'] else '')
                + (f': {row["note"]}' if row['note'] else '') for row in entry['evidence']))
            lines.append('')
    return '\n'.join(lines).rstrip() + '\n'


# ----- learning: validated Teacher proposals and Observer status updates ---------------------------------------

def _active_overlay(root):
    overlay, digest = load_overlay(root)
    return {'entries': list(overlay.get('entries', ())), 'status_updates': dict(overlay.get('status_updates', {})),
            'parent': digest}


def proposal_entry(proposal, *, channel, run_id, evidence_refs):
    """A Teacher proposal (already citation-checked) as a channel-scoped learned entry.

    Status is ``hypothesis`` on the source channel. A layer 1-3 proposal may name other channels it applies to;
    they receive ``transferred_untested``, never a verified status (cross-channel transfer keeps per-channel
    verification). The identifier is derived from the content, so repeated proposals deduplicate."""
    layer = int(proposal['layer'])
    applies_to = [channel] + [name for name in proposal.get('also_applies_to') or () if name in CHANNELS and name != channel]
    if layer in (2, 3) and proposal.get('also_applies_to') and not set(applies_to) <= set(CHANNELS):
        raise KnowledgeError('KNOWLEDGE_TRANSFER_UNKNOWN_CHANNEL')
    channels = ['*'] if layer == 1 else applies_to
    status = ({'*': 'hypothesis'} if layer == 1 else
              {name: ('hypothesis' if name == channel else 'transferred_untested') for name in applies_to})
    body = {'title': proposal['title'].strip(), 'procedure': list(proposal.get('procedure') or ()),
            'failure_signatures': list(proposal.get('failure_signatures') or ()),
            'recovery': list(proposal.get('recovery') or ()), 'limitations': list(proposal.get('limitations') or ())}
    slug = hashlib.sha256(_canonical([layer, body]).encode()).hexdigest()[:10]
    return {'id': f'{LAYER_PREFIX[layer]}learned.{channel}.{slug}', 'layer': layer, 'kind': proposal['kind'],
            'channels': channels, 'stages': list(proposal.get('stages') or ['*']),
            'fields': list(proposal.get('fields') or ()), 'widgets': [], 'failure_codes': list(proposal.get('failure_codes') or ()),
            **body, 'preconditions': list(proposal.get('preconditions') or ()), 'expected': [], 'alternatives': [],
            'audience': ['doer', 'teacher'], 'status': status,
            'evidence': [{'type': 'trace_event', 'ref': f'{run_id}:{ref}' if ':' not in ref else ref, 'channel': channel,
                          'note': 'Teacher-cited evidence'} for ref in evidence_refs[:6]],
            'source': 'teacher', 'procedure_ids': [], 'version': 1,
            'history': [{'version': 1, 'date': _now()[:10], 'change': f'Proposed by the {channel} Teacher for run {run_id[:8]}'}],
            'supersedes': []}


def validate_proposals(proposals, store, *, channel, run_id, evidence_refs_for):
    """Deterministic validation of Teacher knowledge proposals. Returns the learned entries to activate."""
    fields = channel_field_names()
    other_fields = set().union(*(names for name, names in fields.items() if name != channel)) - fields[channel]
    learned = []
    titles = {entry['title'].strip().lower() for entry in store.entries}
    for index, proposal in enumerate(proposals or ()):
        where = f'knowledge_proposals[{index}]'
        layer = int(proposal['layer'])
        refs = evidence_refs_for(proposal.get('evidence_refs') or ())
        if not refs:
            raise KnowledgeError('KNOWLEDGE_PROPOSAL_WITHOUT_EVIDENCE', where)
        if proposal['title'].strip().lower() in titles:
            raise KnowledgeError('KNOWLEDGE_PROPOSAL_DUPLICATES_EXISTING', where)
        text = ' '.join([proposal['title'], *(proposal.get('procedure') or ()), *(proposal.get('recovery') or ())])
        named = {name for name in fields[channel] | other_fields if re.search(rf'\b{re.escape(name)}\b', text)}
        if layer == 1 and (named or re.search(r'\bnetcore\b', text, re.I)):
            raise KnowledgeError('KNOWLEDGE_BROWSER_LAYER_NAMES_APPLICATION', where)
        if layer in (2, 3) and named & other_fields and not proposal.get('also_applies_to'):
            raise KnowledgeError('KNOWLEDGE_CROSS_CHANNEL_ASSUMPTION', where)
        if any(name not in fields[channel] and layer == 4 for name in proposal.get('fields') or ()):
            raise KnowledgeError('KNOWLEDGE_FIELD_OUTSIDE_CHANNELS', where)
        entry = proposal_entry(proposal, channel=channel, run_id=run_id, evidence_refs=refs)
        try:
            learned.append(validate_entry(entry, channel_fields=fields))
        except KnowledgeError as error:
            raise KnowledgeError(str(error), where + ':' + str(error.location or '')) from None
    return learned


def activate_learned(entries, *, channel, run_id, root=None):
    """Guidance-only learned entries are activated automatically within the approved scope (payloads,
    permissions and safety boundaries are untouched by construction). Returns the new overlay digest or None."""
    if not entries:
        return None
    overlay = _active_overlay(root)
    existing = {entry['id'] for entry in overlay['entries']}
    added = [entry for entry in entries if entry['id'] not in existing]
    if not added:
        return None
    overlay['entries'] = [*overlay['entries'], *added]
    return _activate(overlay, root, source='TEACHER_KNOWLEDGE_PROPOSAL',
                     provenance={'channel': channel, 'run_id': run_id, 'entries': [entry['id'] for entry in added]})


def delivered_ids(events, *, iteration=None):
    """Knowledge entry ids the task Doer actually received in its stage guidance (``*_doer_stage_guidance``)."""
    ids = set()
    for row in events or ():
        row = row.get('agent_execution', row) if isinstance(row, dict) else {}
        if (str(row.get('kind') or '').endswith('_doer_stage_guidance') and row.get('view_bytes')
                and (iteration is None or row.get('iteration') in (None, iteration))):
            ids.update(row.get('knowledge_ids') or ())
    return ids


def _learned_links(entry, exercises, delivered):
    """Procedures that exercised a Teacher-learned entry on this channel. A learned entry has no strategy procedure
    of its own; it is linked to an exercised procedure only by evidence: the Doer received the entry in this run's
    stage guidance, and the procedure wrote one of the entry's fields in one of its stages. An entry the Doer never
    received, or one that names no field, is not linked (it stays as it is)."""
    if entry['source'] != 'teacher' or entry['id'] not in delivered or not entry['fields']:
        return set()
    return {row['procedure'] for row in exercises if row.get('field') in entry['fields']
            and ('*' in entry['stages'] or row.get('stage') in entry['stages'])}


def record_observer_outcomes(store, *, channel, run_id, exercises=(), root=None, delivered=()):
    """Learning from success, without a model. Procedures the Observer verified on this channel promote linked
    knowledge entries to ``live_verified`` for this channel (with this run's evidence); a learned hypothesis
    whose procedure failed when exercised becomes ``failed`` for this channel. Returns the new digest or None.

    Engineering entries are linked through ``procedure_ids``; Teacher-learned entries through ``delivered`` (the
    ids the Doer received this run) and their fields (``_learned_links``). A readback that stayed unresolved is
    neither outcome."""
    exercises = list(exercises or ())
    delivered = set(delivered or ())
    verified = {row['procedure'] for row in exercises if row.get('outcome') == 'VERIFIED'}
    # A learned entry fails only where its field was never verified in this run.
    verified_fields = {row.get('field') for row in exercises if row.get('outcome') == 'VERIFIED'}
    failed = {row['procedure'] for row in exercises if row.get('outcome') == 'NOT_VERIFIED'
              and row.get('field') not in verified_fields}
    overlay = _active_overlay(root)
    changed = False
    for entry in store.entries:
        linked = set(entry.get('procedure_ids') or ()) or _learned_links(entry, exercises, delivered)
        if not linked:
            continue
        current = effective_status(entry, channel)
        if linked & verified and current != 'live_verified':
            ref = [row for row in exercises if row['procedure'] in linked and row.get('outcome') == 'VERIFIED'][0]
            overlay['status_updates'].setdefault(entry['id'], {})[channel] = {
                'status': 'live_verified', 'evidence': [{'type': 'trace_event', 'channel': channel,
                    'ref': str(ref.get('readback_ref') or run_id), 'note': f'Observer verified {ref["procedure"]}'}]}
            changed = True
        elif (linked & failed and current in {'hypothesis', 'transferred_untested'} and entry['source'] == 'teacher'):
            overlay['status_updates'].setdefault(entry['id'], {})[channel] = {'status': 'failed', 'evidence': [
                {'type': 'run', 'channel': channel, 'ref': run_id, 'note': 'linked procedure exercised without readback'}]}
            changed = True
    if not changed:
        return None
    return _activate(overlay, root, source='OBSERVER_STATUS_UPDATE', provenance={'channel': channel, 'run_id': run_id})


def observe_exercises(channel, run_id, exercises, *, trace=None, root=None):
    """Record Observer exercise outcomes against linked knowledge entries, for every attempt outcome. Knowledge is
    advisory: a load or write failure is reported, never raised into the campaign lifecycle."""
    delivered = delivered_ids(getattr(trace, 'events', ()), iteration=getattr(trace, 'iteration', None))
    try:
        digest = record_observer_outcomes(load_store(root=root), channel=channel, run_id=run_id,
                                          exercises=exercises, root=root, delivered=delivered)
    except (ValueError, OSError) as error:
        result = {'status': getattr(error, 'code', None) or type(error).__name__}
    else:
        result = {'status': 'UPDATED' if digest else 'NO_CHANGE', 'overlay_sha256': digest}
    result['delivered_knowledge_ids'] = sorted(delivered)
    if trace is not None:
        trace.agent_event('knowledge_observer_outcomes', role='observer', channel=channel, **result)
    return result


def success_observations(ledger):
    """Deterministic success facts from the ledger: fields already correct on arrival, procedures that verified,
    and recoveries (a field whose earlier approach failed and a later one verified)."""
    if not ledger:
        return {}
    preset = sorted(f'{stage}.{name}' for stage, rows in ledger['fields'].items() for name, row in rows.items()
                    if row['status'] == 'VERIFIED_WITHOUT_INTERACTION')
    recoveries = []
    by_field = {}
    for row in ledger['approaches']:
        by_field.setdefault((row['stage'], row['field']), []).append(row)
    for (stage, field), rows in by_field.items():
        if any(row['verified'] for row in rows) and any(row['dispatched'] and not row['verified'] for row in rows):
            recoveries.append({'stage': stage, 'field': field,
                               'failed': [row['approach'] for row in rows if row['dispatched'] and not row['verified']],
                               'verified': [row['approach'] for row in rows if row['verified']]})
    return {'already_correct': preset, 'recoveries': recoveries,
            'verified_by': sorted({f'{row["stage"]}.{row["field"]}:{row["approach"]}' for row in ledger['verified_mutations']
                                   if row.get('field')})}


if __name__ == '__main__':
    import sys

    entries, digest = load_base()
    if '--project' in sys.argv:
        PROJECTION.write_text(projection(entries, digest), encoding='utf-8', newline='\n')
        print(f'Wrote {PROJECTION.relative_to(ROOT)} ({len(entries)} entries, base {digest[:12]})')
    else:
        print(f'{len(entries)} valid entries, base {digest}')
