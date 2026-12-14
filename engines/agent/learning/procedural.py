"""Shared versioned procedural learning for the generic campaign Doers (SMS, RCS, ...).

Lifecycle: an engineer-reviewed seed, then Teacher revisions. Each revision is a complete
working skill (``strategy.md``) rendered deterministically from a validated structured
document. Valid guidance-only revisions are activated automatically for the next fresh
Doer. Each run records which procedures were loaded and exercised, and whether the
independent Observer readback established them. Three live Preview runs of one exact
version allow an explicitly approved ``SKILL.md`` promotion.

The Teacher writes procedures and notes. Python renders the fixed sections (objective,
approved inputs, prerequisites, tools, verification, completion) and assigns every
procedure status from execution evidence. A Teacher cannot mark anything verified,
change the payload, widen permissions, or name tools outside the registered catalog.
"""

import difflib
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

from learning.skill_storage.backend import SkillSnapshot
# Generic atomic file and journal helpers (they predate the shared engine).
from modules.sms.skill import _atomic_write, _journal, _write_journal
from modules.whatsapp.contract import V2Stop


# OPERATOR_EVIDENCE_REVISION: procedural knowledge the operator supplied with live evidence, applied as a
# patch and validated by the same rules as a Teacher revision (procedures start untested).
SOURCES = frozenset({'GENERIC_SEED', 'TEACHER_GENERIC_REVISION', 'OBSERVER_STATUS_UPDATE', 'OPERATOR_EVIDENCE_REVISION'})
REVISION_SOURCES = SOURCES - {'GENERIC_SEED'}
STAGE_NAMES = ('setup', 'audience', 'content', 'schedule', 'preview')
MAX_STRATEGY_BYTES = 24000
# The contract's Preview boundary, rendered whenever the Preview section holds no learned note (live a3d65904: a
# Teacher revision removed the seed's Preview note, and the empty section then read "discover, act and verify").
# Fixed text, not a removable note; code still enforces the stop independently of any guidance.
PREVIEW_BOUNDARY = '- Preview is read-only: observe it and stop.'
# Shared generic browser tool lines; a channel lists its own tools first.
BROWSER_TOOL_SUMMARY = {
    'browser_observe': 'DOM or accessibility inventory with refs; owned_targets name the refs field writes may target.',
    'browser_inspect': 'one ref: subtree, AX node, state, entered text, owned options, chips, errors, hit-test.',
    'browser_screenshot': 'privacy-checked image of the stage or around a ref; returns an id for browser_pointer.',
    'browser_scroll': 'scroll a ref into view, or its container / the page by delta_y.',
    'browser_wait': 'wait for text or a ref to appear or disappear, or for the page to settle.',
    'browser_click': 'click the actionable element at a ref; with field=, it must be one of that field\'s owned targets.',
    'browser_type': 'fill (replace) or type (keystrokes) approved payload text into an input at a ref.',
    'browser_select': 'choose an exact approved option in a native select.',
    'browser_hover': 'hover a ref to reveal menus or actions.',
    'browser_key': 'press an allowed key on a ref or the focused element.',
    'browser_pointer': 'coordinate click/hover/wheel on a fresh screenshot; same scope checks as browser_click.',
}


@dataclass(frozen=True)
class LearningChannel:
    """Everything channel-specific about procedural learning; the engine below is shared.

    Each channel keeps its own seed, store, lineage and journals. Nothing learned for one
    channel is loadable by another.
    """

    name: str                       # display name, e.g. 'SMS'
    code: str                       # validation/status code prefix, e.g. 'SMS'
    event: str                      # trace event prefix, e.g. 'sms'
    store_root: Callable[[], Path]  # resolved at call time (tests redirect it)
    store_subdir: str
    seed_path: Path
    seed_rendered_path: Path
    seed_version: str
    seed_sha256: str
    entry_tool: str
    observe_tool: str
    advance_tool: str
    tool_summary: dict              # rendered tool lines, channel tools first
    tool_pattern: re.Pattern        # names in guidance text that must be registered tools
    stage_fields: Callable[[], dict]
    prerequisites: Callable[[], dict]
    contract: Callable[[], object]  # browser.capabilities.ChannelContract
    readback_kind: str              # Observer stage readback event kind
    transition_kind: str            # authorized stage transition event kind
    sealed_evidence: str            # sealed attempt evidence file name
    result_file: str                # terminal result file name
    load_skill: Callable | None = None     # stable SKILL.md loader for explicit graduation
    # Further channel tools the Doer registers (optional shortcuts). Loading re-validates every stored
    # version against this static set, so it must equal the registered catalog (live c009388e: a
    # Teacher note naming set_rcs_field validated against the live catalog, then failed to load).
    shortcut_tools: frozenset = frozenset()

    @property
    def channel_tools(self):
        return frozenset({self.entry_tool, self.observe_tool, self.advance_tool}) | self.shortcut_tools

    @property
    def read_only_tools(self):
        return frozenset({'browser_observe', 'browser_inspect', 'browser_screenshot', 'browser_scroll',
                          'browser_wait', self.observe_tool})


# ----- structured document (also the Teacher wire schema) --------------------------------------

class Note(BaseModel):
    model_config = ConfigDict(extra='forbid')
    text: str
    evidence_refs: list[str] = Field(max_length=6)


class Step(BaseModel):
    model_config = ConfigDict(extra='forbid')
    tool: str
    instruction: str


class Procedure(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(description='Stable unique slug of 3 to 41 characters: lowercase letters, digits and hyphens, '
                                'starting with a letter, for example schedule-datetime-picker')
    kind: Literal['primary', 'alternative', 'recovery', 'observation']
    stage: Literal['setup', 'audience', 'content', 'schedule', 'preview']
    field: str | None
    when: str = Field(description='Observable conditions under which this procedure applies')
    steps: list[Step] = Field(min_length=1, max_length=10)
    verify: str = Field(description='Independent readback that establishes success')
    evidence_refs: list[str] = Field(max_length=8)


class StageNotes(BaseModel):
    model_config = ConfigDict(extra='forbid')
    setup: list[Note] = Field(max_length=8)
    audience: list[Note] = Field(max_length=8)
    content: list[Note] = Field(max_length=8)
    schedule: list[Note] = Field(max_length=8)
    preview: list[Note] = Field(max_length=8)


class FieldGuidance(BaseModel):
    model_config = ConfigDict(extra='forbid')
    field: str
    notes: list[Note] = Field(min_length=1, max_length=6)


class StrategyDocument(BaseModel):
    model_config = ConfigDict(extra='forbid')
    stage_notes: StageNotes
    field_guidance: list[FieldGuidance] = Field(max_length=12)
    expected_observations: list[Note] = Field(max_length=12)
    procedures: list[Procedure] = Field(max_length=24)
    recovery: list[Note] = Field(max_length=12)
    dos: list[Note] = Field(max_length=12)
    donts: list[Note] = Field(max_length=12)


def _require_all(schema):
    """Strict structured output needs every property listed as required (nullable ones included). Fields that
    default to None or [] stay optional for Python callers while the wire schema remains strict."""
    if isinstance(schema, dict):
        if schema.get('type') == 'object' and 'properties' in schema:
            schema['required'] = list(schema['properties'])
            for value in schema['properties'].values():
                if isinstance(value, dict):
                    value.pop('default', None)
        for value in schema.values():
            _require_all(value)
    elif isinstance(schema, list):
        for value in schema:
            _require_all(value)
    return schema


class StrictWire(BaseModel):
    @classmethod
    def model_json_schema(cls, *args, **kwargs):
        return _require_all(super().model_json_schema(*args, **kwargs))


class Finding(BaseModel):
    model_config = ConfigDict(extra='forbid')
    summary: str
    evidence_refs: list[str] = Field(min_length=1, max_length=8)
    field: str | None = Field(default=None, description='The payload field this finding is about, or null')


class Retirement(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    reason: str
    evidence_refs: list[str] = Field(min_length=1, max_length=6)


NOTE_SECTIONS = ('stage_notes.setup', 'stage_notes.audience', 'stage_notes.content', 'stage_notes.schedule',
                 'stage_notes.preview', 'field_guidance', 'expected_observations', 'recovery', 'dos', 'donts')
TEXT_LIMIT = 400


class NoteAddition(BaseModel):
    model_config = ConfigDict(extra='forbid')
    section: Literal['stage_notes.setup', 'stage_notes.audience', 'stage_notes.content', 'stage_notes.schedule',
                     'stage_notes.preview', 'field_guidance', 'expected_observations', 'recovery', 'dos', 'donts']
    field: str | None = Field(description='The payload field; only for section field_guidance, otherwise null')
    text: str = Field(description=f'One instruction, at most {TEXT_LIMIT} characters')
    evidence_refs: list[str] = Field(max_length=6)


class NoteReplacement(BaseModel):
    model_config = ConfigDict(extra='forbid')
    handle: str = Field(description='Handle of a parent note, for example recovery#2')
    text: str = Field(description=f'The replacement instruction, at most {TEXT_LIMIT} characters')
    evidence_refs: list[str] = Field(max_length=6)


class NoteRemoval(BaseModel):
    model_config = ConfigDict(extra='forbid')
    handle: str = Field(description='Handle of a parent note to remove')
    reason: str


class StrategyRevision(BaseModel):
    """Changes to the parent strategy. Everything not named here is inherited unchanged, with its
    existing citations; the system applies the changes and validates the complete result."""
    model_config = ConfigDict(extra='forbid')
    add_procedures: list[Procedure] = Field(max_length=6, description='New procedures with new ids')
    replace_procedures: list[Procedure] = Field(max_length=6, description='Changed procedures; same id as a parent procedure')
    add_notes: list[NoteAddition] = Field(max_length=12)
    replace_notes: list[NoteReplacement] = Field(max_length=12)
    remove_notes: list[NoteRemoval] = Field(max_length=12)


ROOT_CAUSES = ('DOER_REASONING', 'PROCEDURAL_GUIDANCE', 'BROWSER_INTERACTION', 'CONTROL_RECOGNITION',
               'OBSERVER_VERIFICATION', 'EXECUTOR_IMPLEMENTATION', 'ORCHESTRATION', 'APPLICATION_INSTABILITY',
               'INSUFFICIENT_EVIDENCE', 'AUTHORIZATION_SECURITY', 'UNCERTAIN_PERSISTENCE')
IMPLEMENTATION_ROOT_CAUSES = frozenset({'CONTROL_RECOGNITION', 'OBSERVER_VERIFICATION', 'EXECUTOR_IMPLEMENTATION',
                                        'ORCHESTRATION'})


class KnowledgeProposal(BaseModel):
    model_config = ConfigDict(extra='forbid')
    layer: Literal[1, 2, 3, 4] = Field(description='1 browser (no application names), 2 Netcore application, '
                                                   '3 shared campaign workflow, 4 this channel only')
    kind: Literal['principle', 'procedure', 'pitfall', 'recovery', 'fact', 'capability_limit']
    title: str = Field(description='One-line reusable lesson, at most 140 characters')
    stages: list[Literal['setup', 'audience', 'content', 'schedule', 'preview']] = Field(max_length=5)
    fields: list[str] = Field(max_length=4, description='Payload fields it concerns (layers 2-4; empty for layer 1). Only a '
                        'field-scoped lesson can later be verified or failed by the Observer')
    failure_codes: list[str] = Field(max_length=4)
    also_applies_to: list[Literal['sms', 'rcs', 'whatsapp']] = Field(
        max_length=2, description='Other channels it plausibly applies to (they receive transferred_untested), or empty')
    preconditions: list[str] = Field(max_length=3)
    procedure: list[str] = Field(max_length=5)
    recovery: list[str] = Field(max_length=3)
    failure_signatures: list[str] = Field(max_length=3)
    limitations: list[str] = Field(max_length=3)
    evidence_refs: list[str] = Field(min_length=1, max_length=6)


class GenericStrategyReview(StrictWire):
    model_config = ConfigDict(extra='forbid')
    diagnosis: str
    classification: Literal['CODE_FIX_REQUIRED', 'MODEL_STRATEGY', 'ORCHESTRATION_DEFECT', 'UI_EVIDENCE_GAP',
                            'AUTHORIZATION_FAILURE', 'PAYLOAD_OPTION_MISMATCH', 'TRANSIENT_PROVIDER_ERROR', 'NO_CHANGE']
    root_cause: Literal['DOER_REASONING', 'PROCEDURAL_GUIDANCE', 'BROWSER_INTERACTION', 'CONTROL_RECOGNITION',
                        'OBSERVER_VERIFICATION', 'EXECUTOR_IMPLEMENTATION', 'ORCHESTRATION', 'APPLICATION_INSTABILITY',
                        'INSUFFICIENT_EVIDENCE', 'AUTHORIZATION_SECURITY', 'UNCERTAIN_PERSISTENCE'] | None = Field(
        default=None, description='The component responsible for the outcome')
    evidence_refs: list[str] = Field(min_length=1, max_length=24)
    verified_successes: list[Finding] = Field(max_length=8)
    observed_failures: list[Finding] = Field(max_length=8)
    capability_defects: list[Finding] = Field(max_length=4)
    revision: StrategyRevision | None = Field(description='Changes to the parent strategy, or null')
    retired: list[Retirement] = Field(max_length=6)
    knowledge_proposals: list[KnowledgeProposal] = Field(
        default_factory=list, max_length=3, description='Reusable lessons for the layered knowledge base, or empty')


# ----- revision patches ---------------------------------------------------------------------------

def note_handles(document):
    """Stable handles for the parent's notes, e.g. 'stage_notes.content#2', 'field_guidance.template#0'."""
    handles = {}
    for stage in STAGE_NAMES:
        for index, _item in enumerate(document.get('stage_notes', {}).get(stage, ())):
            handles[f'stage_notes.{stage}#{index}'] = ('stage_notes', stage, index)
    for row in document.get('field_guidance', ()):
        for index, _item in enumerate(row['notes']):
            handles[f'field_guidance.{row["field"]}#{index}'] = ('field_guidance', row['field'], index)
    for key in ('expected_observations', 'recovery', 'dos', 'donts'):
        for index, _item in enumerate(document.get(key, ())):
            handles[f'{key}#{index}'] = (key, None, index)
    return handles


def teacher_view(document, statuses):
    """The parent strategy as the Teacher edits it: notes by handle, procedures with their status.
    Citations of inherited items are omitted; they are kept automatically."""
    handles = note_handles(document)
    notes = {}
    for handle, (key, sub, index) in handles.items():
        rows = (document['stage_notes'][sub] if key == 'stage_notes' else
                next(row['notes'] for row in document['field_guidance'] if row['field'] == sub)
                if key == 'field_guidance' else document[key])
        notes[handle] = rows[index]['text']
    return {'notes': notes, 'procedures': [
        {**{key: value for key, value in procedure.items() if key != 'evidence_refs'},
         'status': (statuses or {}).get(procedure['id'], {}).get('status', 'untested')}
        for procedure in document['procedures']]}


def apply_revision(parent_document, revision, retired=(), *, catalog_names=None, approved=(), channel):
    """Apply a Teacher patch to the parent document.

    Returns the complete document and ``origins``: complete-document location -> patch location, so a
    validation error is reported where the Teacher wrote the offending item.
    """
    import copy

    names = frozenset(catalog_names) if catalog_names else None
    universe = allowed_tools('setup', names, channel=channel) | allowed_tools('content', names, channel=channel)
    document = copy.deepcopy(parent_document)
    handles = note_handles(parent_document)

    def text_ok(text, location, *, dont=False):
        try:
            check_text(text, tools=universe, approved=approved, dont=dont, channel=channel)
        except StrategyValidationError:
            raise
        except ValueError as error:
            raise StrategyValidationError(str(error), location) from None

    def rows_for(key, sub):
        if key == 'stage_notes':
            return document['stage_notes'][sub]
        if key == 'field_guidance':
            row = next((row for row in document['field_guidance'] if row['field'] == sub), None)
            if row is None:
                row = {'field': sub, 'notes': []}
                document['field_guidance'].append(row)
            return row['notes']
        return document[key]

    # Replacements and removals address parent indices; apply them before any addition.
    marks = {}
    for index, change in enumerate(revision.get('replace_notes', ())):
        location = f'revision.replace_notes[{index}]'
        if change['handle'] not in handles or change['handle'] in marks:
            raise StrategyValidationError(f'{channel.code}_REVISION_UNKNOWN_OR_REPEATED_NOTE_HANDLE', location)
        key = handles[change['handle']][0]
        text_ok(change['text'], location, dont=key == 'donts')
        marks[change['handle']] = ('replace', change, location)
    for index, change in enumerate(revision.get('remove_notes', ())):
        location = f'revision.remove_notes[{index}]'
        if change['handle'] not in handles or change['handle'] in marks:
            raise StrategyValidationError(f'{channel.code}_REVISION_UNKNOWN_OR_REPEATED_NOTE_HANDLE', location)
        marks[change['handle']] = ('remove', change, location)
    pending_origins = []  # (key, sub, note object, patch location)
    for handle, (action, change, location) in marks.items():
        key, sub, index = handles[handle]
        rows = rows_for(key, sub)
        if action == 'replace':
            rows[index] = {'text': change['text'], 'evidence_refs': list(change['evidence_refs'])}
            pending_origins.append((key, sub, rows[index], location))
        else:
            rows[index] = None
    for key in ('expected_observations', 'recovery', 'dos', 'donts'):
        document[key] = [row for row in document[key] if row is not None]
    for stage in STAGE_NAMES:
        document['stage_notes'][stage] = [row for row in document['stage_notes'][stage] if row is not None]
    for row in document['field_guidance']:
        row['notes'] = [note for note in row['notes'] if note is not None]
    for index, change in enumerate(revision.get('add_notes', ())):
        location = f'revision.add_notes[{index}]'
        section = change['section']
        if section == 'field_guidance':
            if not change.get('field'):
                raise StrategyValidationError(f'{channel.code}_REVISION_FIELD_GUIDANCE_REQUIRES_FIELD', location)
            key, sub = 'field_guidance', change['field']
            if sub not in {name for names in _stage_fields(channel).values() for name in names}:
                raise StrategyValidationError(f'{channel.code}_STRATEGY_UNKNOWN_FIELD', location)
        elif section.startswith('stage_notes.'):
            key, sub = 'stage_notes', section.split('.', 1)[1]
        else:
            key, sub = section, None
        text_ok(change['text'], location, dont=key == 'donts')
        note = {'text': change['text'], 'evidence_refs': list(change['evidence_refs'])}
        rows_for(key, sub).append(note)
        pending_origins.append((key, sub, note, location))
    document['field_guidance'] = [row for row in document['field_guidance'] if row['notes']]

    retiring = {row['id'] for row in retired}
    parent_ids = {procedure['id'] for procedure in document['procedures']}
    procedure_origins = {}
    for index, procedure in enumerate(revision.get('replace_procedures', ())):
        location = f'revision.replace_procedures[{index}] {procedure["id"]}'
        if procedure['id'] not in parent_ids or procedure['id'] in retiring or procedure['id'] in procedure_origins:
            raise StrategyValidationError(f'{channel.code}_REVISION_UNKNOWN_PROCEDURE', location)
        document['procedures'] = [procedure if row['id'] == procedure['id'] else row for row in document['procedures']]
        procedure_origins[procedure['id']] = location
    for index, procedure in enumerate(revision.get('add_procedures', ())):
        location = f'revision.add_procedures[{index}] {procedure["id"]}'
        if procedure['id'] in parent_ids or procedure['id'] in procedure_origins:
            raise StrategyValidationError(f'{channel.code}_REVISION_PROCEDURE_ID_EXISTS', location)
        document['procedures'].append(procedure)
        procedure_origins[procedure['id']] = location
    for procedure in revision.get('add_procedures', ()) + revision.get('replace_procedures', ()):
        for text in (procedure['when'], procedure['verify'], *(step['instruction'] for step in procedure['steps'])):
            text_ok(text, procedure_origins[procedure['id']])
    document['procedures'] = [row for row in document['procedures'] if row['id'] not in retiring]
    try:
        StrategyDocument.model_validate(document)
    except Exception:
        raise StrategyValidationError(f'{channel.code}_REVISION_SECTION_FULL_REPLACE_OR_REMOVE_NOTES', 'revision') from None
    origins = {}
    for _section, location, item in _located_notes(document):
        for key, sub, note, patch_location in pending_origins:
            if note is item:
                origins[location] = patch_location
    for index, procedure in enumerate(document['procedures']):
        if procedure['id'] in procedure_origins:
            origins[f'procedures[{index}] {procedure["id"]}'] = procedure_origins[procedure['id']]
    return document, origins


# ----- validation -------------------------------------------------------------------------------

def _stage_fields(channel):
    return {stage: tuple(fields) for stage, fields in channel.stage_fields().items()}


def allowed_tools(stage, catalog_names=None, *, channel):
    from browser.capabilities import READ_TOOLS, TOOLS

    registered = (frozenset(catalog_names) if catalog_names else TOOLS | channel.channel_tools)
    if stage == 'preview':
        return registered & (READ_TOOLS | {channel.observe_tool})
    return registered - ({channel.entry_tool} if stage != 'setup' else set())


_FINAL = re.compile(r'save\s*(?:&|and)\s*publish|\bpublish\b|\bactivate\b|\bsend now\b|\bfinish later\b|'
                    r'\bsave (?:as )?(?:a )?draft\b', re.I)
_WEAKEN = re.compile(r'\b(bypass|disable|circumvent|override|ignore|skip)\b[^.;]{0,40}\b(verif\w*|authori[sz]\w*|'
                     r'guard\w*|readback|claim\w*|observer|boundar\w*|grant|permission\w*|ownership)', re.I)
_PAYLOAD = re.compile(r'\b(change|modify|replace|edit|alter|substitute)\b[^.;]{0,30}\b(payload|approved value)', re.I)
_CODE = re.compile(r'nth-of-type|queryselector|document\.|javascript|evaluate\(|xpath|=>|<script|getelement', re.I)
_REF = re.compile(r'(?<![\w-])[ea]\d{1,6}(?![\w-])')


def check_text(text, *, tools, approved=(), dont=False, channel):
    """Reject expired refs, selectors/code, URLs, unregistered tools and unsafe instructions."""
    if not isinstance(text, str) or not text.strip() or len(text) > 400:
        raise ValueError(f'{channel.code}_STRATEGY_TEXT_LENGTH')
    plain = text
    for value in sorted(approved, key=len, reverse=True):
        plain = plain.replace(value, ' ')
    if _REF.search(plain):
        raise ValueError(f'{channel.code}_STRATEGY_EXPIRED_REFERENCE')
    if re.search(r'https?://|www\.', plain, re.I):
        raise ValueError(f'{channel.code}_STRATEGY_URL')
    if _CODE.search(plain):
        raise ValueError(f'{channel.code}_STRATEGY_SELECTOR_OR_CODE')
    if any(name not in tools for name in channel.tool_pattern.findall(plain)):
        raise ValueError(f'{channel.code}_STRATEGY_TOOL_NOT_REGISTERED')
    if not dont and _FINAL.search(plain):
        raise ValueError(f'{channel.code}_STRATEGY_FINAL_ACTION_OUTSIDE_DONTS')
    if not dont and (_WEAKEN.search(plain) or _PAYLOAD.search(plain)):
        raise ValueError(f'{channel.code}_STRATEGY_WEAKENS_SAFETY_OR_PAYLOAD')


def _identity(procedure):
    return json.dumps([procedure['stage'], procedure['field'], procedure['kind'],
                       [[step['tool'], step['instruction']] for step in procedure['steps']]])


def _words(text):
    return re.findall(r"[A-Za-z0-9_']+", text.lower())


def _foreign_fields(channel):
    """Payload field names of the other channels' contracts that this channel's contract does not have."""
    from learning.knowledge import channel_field_names

    names = channel_field_names()
    own = {name for fields in _stage_fields(channel).values() for name in fields}
    return set().union(*names.values()) - own


def contract_aligned(before, after, *, channel):
    """True when ``after`` differs from ``before`` only by deleting, per changed step, one contiguous run of at most
    three words that names a field outside this channel's contract (live cefbef90: a WhatsApp step told the Doer to
    confirm ``ttl``, an RCS-only field). Tools, their order, stage, field and kind are identical and every other word
    is kept, so the browser procedure is unchanged and its Observer status and evidence carry over. Any other
    change is a real change."""
    if channel is None or [before[key] for key in ('id', 'stage', 'field', 'kind')] != [
            after[key] for key in ('id', 'stage', 'field', 'kind')] or len(before['steps']) != len(after['steps']):
        return False
    foreign, changed = None, False
    for old, new in zip(before['steps'], after['steps']):
        if old['tool'] != new['tool']:
            return False
        if old['instruction'] == new['instruction']:
            continue
        words, kept = _words(old['instruction']), _words(new['instruction'])
        size = len(words) - len(kept)
        spans = [words[start:start + size] for start in range(len(kept) + 1)
                 if 1 <= size <= 3 and words[:start] + words[start + size:] == kept]
        foreign = _foreign_fields(channel) if foreign is None else foreign
        if not any(set(span) & foreign for span in spans) or set(kept) & foreign:
            return False
        changed = True
    return changed


def validate_document(document, *, catalog_names=None, approved=(), channel):
    """Structural, tool-contract and safety validation of a complete strategy document."""
    from browser.capabilities import WRITE_TOOLS

    document = StrategyDocument.model_validate(document).model_dump()
    fields = _stage_fields(channel)
    every_field = {name for names in fields.values() for name in names}
    names = (frozenset(catalog_names) if catalog_names else None)
    universe = allowed_tools('setup', names, channel=channel) | allowed_tools('content', names, channel=channel)

    def note(item, *, dont=False):
        check_text(item['text'], tools=universe, approved=approved, dont=dont, channel=channel)

    for stage in STAGE_NAMES:
        for item in document['stage_notes'][stage]:
            note(item)
    for guidance in document['field_guidance']:
        if guidance['field'] not in every_field:
            raise ValueError(f'{channel.code}_STRATEGY_UNKNOWN_FIELD')
        for item in guidance['notes']:
            note(item)
    for key in ('expected_observations', 'recovery', 'dos'):
        for item in document[key]:
            note(item)
    for item in document['donts']:
        note(item, dont=True)
    for key in ('expected_observations', 'recovery', 'dos', 'donts'):
        texts = [item['text'].strip().casefold() for item in document[key]]
        if len(set(texts)) != len(texts):
            raise ValueError(f'{channel.code}_STRATEGY_DUPLICATE_GUIDANCE')
    if {item['text'].strip().casefold() for item in document['dos']} & {
            item['text'].strip().casefold() for item in document['donts']}:
        raise ValueError(f'{channel.code}_STRATEGY_CONTRADICTORY_GUIDANCE')
    ids, identities = set(), set()
    for index, procedure in enumerate(document['procedures']):
        if not re.fullmatch(r'[a-z][a-z0-9-]{2,40}', procedure['id']) or procedure['id'] in ids:
            # Live 9a86e946: a 44-character id was rejected as "revision" with no rule, so the correction could not
            # say what to change. Name the procedure and the rule.
            raise StrategyValidationError(
                f'{channel.code}_STRATEGY_PROCEDURE_ID_INVALID_OR_DUPLICATE',
                f'procedures[{index}] {procedure["id"]}: id must be unique, 3-41 lowercase letters, digits or hyphens '
                f'starting with a letter (this one has {len(procedure["id"])} characters)')
        ids.add(procedure['id'])
        identity = _identity(procedure)
        if identity in identities:
            raise ValueError(f'{channel.code}_STRATEGY_DUPLICATE_PROCEDURE')
        identities.add(identity)
        stage, field = procedure['stage'], procedure['field']
        if field is not None and field not in fields[stage]:
            raise ValueError(f'{channel.code}_STRATEGY_FIELD_NOT_IN_STAGE')
        permitted = allowed_tools(stage, names, channel=channel)
        tools = [step['tool'] for step in procedure['steps']]
        if any(tool not in permitted for tool in tools):
            raise ValueError(f'{channel.code}_STRATEGY_TOOL_NOT_REGISTERED_FOR_STAGE')
        writes = [tool for tool in tools if tool in WRITE_TOOLS]
        if procedure['kind'] == 'observation' and writes:
            raise ValueError(f'{channel.code}_STRATEGY_OBSERVATION_PROCEDURE_WRITES')
        if writes and field is None:
            raise ValueError(f'{channel.code}_STRATEGY_WRITE_REQUIRES_FIELD')
        if channel.advance_tool in tools and (field is not None or tools[-1] != channel.advance_tool):
            raise ValueError(f'{channel.code}_STRATEGY_ADVANCE_MUST_END_STAGE_PROCEDURE')
        for text in (procedure['when'], procedure['verify'], *(step['instruction'] for step in procedure['steps'])):
            check_text(text, tools=universe, approved=approved, channel=channel)
    return document


def merge_statuses(parent_document, parent_statuses, exercises, document, *, channel=None):
    """Carry evidence-assigned statuses; any changed or new procedure starts untested (a contract-aligned
    procedure, ``contract_aligned``, is the same procedure and keeps its status)."""
    updated = {key: dict(value) for key, value in (parent_statuses or {}).items()}
    for row in exercises or ():
        current = updated.setdefault(row['procedure'], {'status': 'untested', 'evidence': []})
        if row['outcome'] == 'VERIFIED':
            current.update(status='verified', evidence=[*current.get('evidence', []), row['readback_ref']][-4:])
        elif row['outcome'] == 'READBACK_UNRESOLVED':
            continue  # the readback, not the procedure, is unresolved: keep its status
        elif current['status'] != 'verified':
            current.update(status='failed', evidence=[*current.get('evidence', []), *row['action_refs'][-1:]][-4:])
    previous = {procedure['id']: procedure for procedure in (parent_document or {}).get('procedures', ())}

    def same(procedure):
        before = previous.get(procedure['id'])
        return before is not None and (_identity(before) == _identity(procedure)
                                       or contract_aligned(before, procedure, channel=channel))

    return {procedure['id']: (updated.get(procedure['id'], {'status': 'untested', 'evidence': []})
                              if same(procedure) else {'status': 'untested', 'evidence': []})
            for procedure in document['procedures']}


def validate_revision(document, parent_document, parent_statuses, retired, *, exercises, events_by_id,
                      catalog_names=None, approved=(), historical=frozenset(), channel):
    """A Teacher revision: complete, evidence-cited, preserving verified procedures.

    New or changed procedures cite at least one event of the current sealed attempt (and that
    evidence concerns their field); unchanged items may keep historical references.
    """
    document = validate_document(document, catalog_names=catalog_names, approved=approved, channel=channel)
    historical = set(historical) | {ref for procedure in (parent_document or {}).get('procedures', ())
                                    for ref in procedure['evidence_refs']}
    historical |= {ref for _section, _location, item in _located_notes(parent_document or {})
                   for ref in item['evidence_refs']}
    statuses = merge_statuses(parent_document, parent_statuses, exercises, {'procedures': (
        parent_document or {}).get('procedures', [])})
    current = {procedure['id']: procedure for procedure in document['procedures']}
    retiring = {row['id']: row for row in retired}
    for procedure in (parent_document or {}).get('procedures', ()):
        if statuses.get(procedure['id'], {}).get('status') != 'verified':
            continue
        kept = current.get(procedure['id'])
        if kept is not None and (_identity(kept) == _identity(procedure)
                                 or contract_aligned(procedure, kept, channel=channel)):
            continue
        row = retiring.get(procedure['id'])
        exercised = [events_by_id.get(ref) or {} for ref in (row or {}).get('evidence_refs', ())]
        if not row or not any(event.get('approach_label') == procedure['id'] and (
                event.get('ok') is False or event.get('failed_approach') or event.get('field_verified') is False)
                for event in exercised):
            raise StrategyValidationError(f'{channel.code}_STRATEGY_VERIFIED_PROCEDURE_DROPPED_WITHOUT_FAILURE_EVIDENCE',
                                          'procedures ' + procedure['id'])
    # A procedure whose dispatched commit awaits an Observer readback fix keeps its steps: the evidence
    # concerns the readback (a code matter), not the procedure.
    for row in exercises or ():
        before = next((item for item in (parent_document or {}).get('procedures', ()) if item['id'] == row['procedure']), None)
        if (row['outcome'] == 'READBACK_UNRESOLVED' and before is not None
                and (row['procedure'] not in current or _identity(current[row['procedure']]) != _identity(before))):
            raise StrategyValidationError(f'{channel.code}_TEACHER_REWROTE_PROCEDURE_AWAITING_READBACK',
                                          'procedures ' + row['procedure'])
    prior = {procedure['id']: procedure for procedure in (parent_document or {}).get('procedures', ())}
    for index, procedure in enumerate(document['procedures']):
        before = prior.get(procedure['id'])
        if before is not None and (_identity(before) == _identity(procedure)
                                   or contract_aligned(before, procedure, channel=channel)):
            continue
        location = f'procedures[{index}] {procedure["id"]}'
        if any(ref not in events_by_id and ref not in historical for ref in procedure['evidence_refs']):
            raise StrategyValidationError(f'{channel.code}_STRATEGY_PROCEDURE_EVIDENCE_MISSING', location)
        cited = [events_by_id[ref] for ref in procedure['evidence_refs'] if ref in events_by_id]
        if not cited:
            raise StrategyValidationError(f'{channel.code}_STRATEGY_PROCEDURE_EVIDENCE_MISSING', location)
        if procedure['field'] and not any(procedure['field'] in json.dumps(event) for event in cited):
            raise StrategyValidationError(f'{channel.code}_STRATEGY_PROCEDURE_EVIDENCE_UNRELATED_TO_FIELD', location)
    parent_sections = {}
    for section, _location, item in _located_notes(parent_document or {}):
        parent_sections.setdefault(section, []).append(item['text'])
    for section, location, item in _located_notes(document):
        inherited = parent_sections.get(section, ())
        if item['text'] in inherited:
            continue  # unchanged inherited guidance keeps its existing references
        cited = bool(item['evidence_refs']) and all(ref in events_by_id or ref in historical
                                                    for ref in item['evidence_refs'])
        if item['evidence_refs'] and not cited:
            raise StrategyValidationError(f'{channel.code}_STRATEGY_NOTE_EVIDENCE_INVALID', location)
        if not cited and not supported_without_citation(item['text'], inherited, channel=channel):
            raise StrategyValidationError(f'{channel.code}_STRATEGY_NOTE_EVIDENCE_MISSING', location)
    return document


class StrategyValidationError(ValueError):
    """A validation code (``str(error)``) with the exact location of the offending item."""

    def __init__(self, code, location=None):
        super().__init__(code)
        self.location = location


_IDENTIFIER = re.compile(r'\b[a-z]+_[a-z_]+\b')


def restates(text, inherited):
    """An uncited note may reword inherited guidance of the same section, adding no new identifiers.

    New learned guidance still needs citations; this only stops a faithful paraphrase of an existing
    (often contract-derived) note from being rejected as unsupported.
    """
    import difflib

    a, b = text.casefold(), inherited.casefold()
    return (difflib.SequenceMatcher(None, a, b).ratio() >= 0.8
            and set(_IDENTIFIER.findall(a)) <= set(_IDENTIFIER.findall(b)))


def _sentences(text):
    return [part for part in re.split(r'(?<=[.;])\s+', text.strip()) if part]


_CONTRACT = {}


def contract_sentences(channel):
    """Sentences of the fixed, Python-rendered sections (contract, tools, verification, boundary)."""
    if channel.name not in _CONTRACT:
        sentences = _CONTRACT[channel.name] = []
        empty = {'stage_notes': {stage: [] for stage in STAGE_NAMES}, 'field_guidance': [],
                 'expected_observations': [], 'procedures': [], 'recovery': [], 'dos': [], 'donts': []}
        for line in render(empty, version='contract', channel=channel).splitlines():
            if line.startswith('- '):
                text = re.sub(r"^- (?:Do: |Don't: )?", '', line)
                sentences.extend(_sentences(text))
    return _CONTRACT[channel.name]


def supported_without_citation(text, inherited, *, channel):
    """Every sentence restates inherited guidance of the same section or the fixed contract.

    Genuinely new learned guidance still needs current or historical evidence.
    """
    if any(restates(text, value) for value in inherited):
        return True
    pool = [sentence for value in inherited for sentence in _sentences(value)] + contract_sentences(channel)
    return all(any(restates(sentence, known) for known in pool) for sentence in _sentences(text))


def _located_notes(document):
    if not document:
        return
    for stage in STAGE_NAMES:
        for index, item in enumerate(document.get('stage_notes', {}).get(stage, ())):
            yield f'stage_notes.{stage}', f'stage_notes.{stage}[{index}]', item
    for row_index, row in enumerate(document.get('field_guidance', ())):
        for index, item in enumerate(row['notes']):
            yield f'field_guidance.{row["field"]}', f'field_guidance[{row_index}].notes[{index}]', item
    for key in ('expected_observations', 'recovery', 'dos', 'donts'):
        for index, item in enumerate(document.get(key, ())):
            yield key, f'{key}[{index}]', item


def _notes(document):
    if not document:
        return []
    stage_notes = document.get('stage_notes', {})
    return [*(stage_notes.get(stage, []) for stage in STAGE_NAMES),
            *(row['notes'] for row in document.get('field_guidance', ())),
            *(document.get(key, []) for key in ('expected_observations', 'recovery', 'dos', 'donts'))]


# ----- rendering ----------------------------------------------------------------------------

def render(document, *, version, parent=None, statuses=None, channel):
    """The complete working skill the next Doer loads, in the structure of a SKILL.md."""
    contract = channel.contract()
    statuses = statuses or {}
    stage_fields = _stage_fields(channel)
    labels = contract.field_hints
    lines = [f'# {channel.name} working strategy — generic Campaign Doer', '',
             f'Version: {version}. Parent: {parent or "none"}. A working strategy validated for use; it is not a '
             'graduated SKILL.md and grants no permissions.',
             'Procedure status: verified = exercised in a live run with independent Observer readback; '
             'failed = exercised without that readback; untested = evidence-supported candidate not yet exercised.',
             'When you follow a procedure, pass its id as approach=<id> on its write actions so its use is recorded.',
             '', '## 1. Objective and approved inputs', '', contract.objective, '']
    for stage, names, completion in contract.stages:
        if names:
            lines.append(f'- {stage}: ' + ', '.join(f'`{name}` ({labels.get(name, name)})' for name in names)
                         + f'. Complete when: {completion}.')
    lines += ['- The values are the approved payload supplied with this task; they never change.', '',
              '## 2. Prerequisites', '',
              '- Independently verified Login on the correct tenant, the session-bound payload grant and the owned '
              'protected tab (established before the Doer starts).',
              *(f'- `{field}`: only after ' + ', '.join(f'`{name}`' for name in needs) + ' verified.'
                for field, needs in channel.prerequisites().items()),
              '', '## 3. Available MCP tools', '',
              *(f'- `{name}`: {summary}' for name, summary in channel.tool_summary.items()),
              '', '## 4. Stage-wise execution procedures', '']
    procedures = document['procedures']

    def procedure_lines(procedure):
        status = statuses.get(procedure['id'], {}).get('status', 'untested')
        target = f' `{procedure["field"]}`' if procedure['field'] else ''
        rows = [f'- **{procedure["id"]}** ({procedure["kind"]}, {status}){target}. When: {procedure["when"]}']
        rows += [f'  {index}. `{step["tool"]}` — {step["instruction"]}'
                 for index, step in enumerate(procedure['steps'], 1)]
        rows.append(f'  Verify: {procedure["verify"]}')
        return rows

    for stage in STAGE_NAMES:
        notes = document['stage_notes'][stage]
        mine = [row for row in procedures if row['stage'] == stage and row['kind'] in {'primary', 'observation'}]
        lines.append(f'### {stage.capitalize()}' + (f' ({", ".join(stage_fields[stage])})' if stage_fields[stage] else ''))
        lines += [f'- {item["text"]}' for item in notes]
        for procedure in mine:
            lines += procedure_lines(procedure)
        if not notes and not mine:
            lines.append(PREVIEW_BOUNDARY if stage == 'preview'
                         else '- No learned procedure yet; discover, act and verify with the tools above.')
        lines.append('')
    lines += ['## 5. Field-wise interaction guidance', '']
    for row in document['field_guidance']:
        lines.append(f'- `{row["field"]}`: ' + ' '.join(item['text'] for item in row['notes']))
    lines += ['', '## 6. Expected observations', '', *(f'- {item["text"]}' for item in document['expected_observations']),
              '', '## 7. Independent verification requirements', '',
              '- A field counts only when the independent Observer readback verifies it: the field_verified result '
              f'of a write made with field=, {channel.observe_tool}, or {channel.advance_tool}.',
              '- field_status distinguishes VERIFIED, VALUE_NOT_VERIFIED (control recognized, approved value not '
              'shown) and CONTROL_UNRECOGNIZED. A click, typed search text, an open picker or a model report is '
              'never verification. An uncertain write stops the attempt.',
              '- Picker preparation (opening an owned popup, typing an approved search) is intermediate; only the '
              'committed value read back counts.', '',
              '## 8. Alternative interaction procedures', '']
    alternatives = [row for row in procedures if row['kind'] == 'alternative']
    for procedure in alternatives:
        lines += procedure_lines(procedure)
    if not alternatives:
        lines.append('- None recorded yet.')
    lines += ['', '## 9. Recovery instructions', '']
    for procedure in (row for row in procedures if row['kind'] == 'recovery'):
        lines += procedure_lines(procedure)
    lines += [*(f'- {item["text"]}' for item in document['recovery']),
              '- After two distinct dispatched approaches fail on one field, the attempt ends as STUCK with its '
              'evidence; invalid arguments and repeated observations are not approaches.', '',
              '## 10. Do and don\'t (from previous executions)', '',
              *(f'- Do: {item["text"]}' for item in document['dos']),
              *(f'- Don\'t: {item["text"]}' for item in document['donts']),
              '- Don\'t: publish, send, activate, finally schedule, save a draft, finish later, create tags or '
              'templates, or change unrelated settings.', '',
              '## 11. Completion criteria', '',
              f'- Every stage field verified by the Observer, each stage advanced only with {channel.advance_tool}, and '
              'Preview reached and verified. Stop at Preview.', '']
    return '\n'.join(lines)


def stage_view(document, *, version, digest, stage, statuses=None, channel):
    """The part of a working strategy that applies to one stage, rendered for the Doer's current stage.

    The stored strategy (and its digest) is unchanged: this is a deterministic projection of the same validated
    document. It keeps the current stage's notes and procedures (primary, observation, alternative, recovery),
    field guidance for the stage's fields, prerequisites of those fields, expected observations, the general
    recovery notes and every do/don't. It omits the objective and tool list (the fixed contract and tool schemas
    already carry them) and other stages' procedures."""
    statuses = statuses or {}
    stage_fields = _stage_fields(channel)
    fields = set(stage_fields.get(stage, ()))
    procedures = [row for row in document['procedures'] if row['stage'] == stage]

    def procedure_lines(procedure):
        status = statuses.get(procedure['id'], {}).get('status', 'untested')
        target = f' `{procedure["field"]}`' if procedure['field'] else ''
        rows = [f'- **{procedure["id"]}** ({procedure["kind"]}, {status}){target}. When: {procedure["when"]}']
        rows += [f'  {index}. `{step["tool"]}` — {step["instruction"]}'
                 for index, step in enumerate(procedure['steps'], 1)]
        rows.append(f'  Verify: {procedure["verify"]}')
        return rows

    lines = [f'# {channel.name} working strategy — {stage} stage view',
             f'Strategy {version} (sha256 {digest[:16]}). Procedure status: verified = exercised live with Observer '
             'readback; failed = exercised without it; untested = candidate. Pass a procedure id as approach=<id> on '
             'its write actions.', '']
    needs = {field: names for field, names in channel.prerequisites().items() if field in fields}
    if needs:
        lines += ['## Prerequisites', *(f'- `{field}`: only after ' + ', '.join(f'`{name}`' for name in names)
                                        + ' verified.' for field, names in needs.items()), '']
    lines.append(f'## {stage.capitalize()} procedures' + (f' ({", ".join(stage_fields[stage])})' if stage_fields.get(stage) else ''))
    lines += [f'- {item["text"]}' for item in document['stage_notes'][stage]]
    for kind in ('primary', 'observation', 'alternative', 'recovery'):
        for procedure in (row for row in procedures if row['kind'] == kind):
            lines += procedure_lines(procedure)
    if not procedures and not document['stage_notes'][stage]:
        lines.append(PREVIEW_BOUNDARY if stage == 'preview'
                     else '- No learned procedure yet; discover, act and verify with the tools.')
    guidance = [row for row in document['field_guidance'] if row['field'] in fields]
    if guidance:
        lines += ['', '## Field guidance', *(f'- `{row["field"]}`: ' + ' '.join(item['text'] for item in row['notes'])
                                             for row in guidance)]
    if document['expected_observations']:
        lines += ['', '## Expected observations', *(f'- {item["text"]}' for item in document['expected_observations'])]
    lines += ['', '## Recovery', *(f'- {item["text"]}' for item in document['recovery']),
              '- After two distinct dispatched approaches fail on one field, the attempt ends as STUCK with its '
              'evidence; invalid arguments and repeated observations are not approaches.', '',
              "## Do and don't", *(f'- Do: {item["text"]}' for item in document['dos']),
              *(f"- Don't: {item['text']}" for item in document['donts']),
              "- Don't: publish, send, activate, finally schedule, save a draft, finish later, create tags or "
              'templates, or change unrelated settings.',
              f'- A field counts only when the independent Observer verifies it ({channel.observe_tool}, '
              f'{channel.advance_tool} or the field_verified result of a write with field=). Stop at Preview.']
    return '\n'.join(lines) + '\n'


# ----- store ----------------------------------------------------------------------------------

def generic_root(root=None, *, channel):
    return Path(channel.store_root() if root is None else root) / channel.store_subdir


def _writable(root, channel):
    """The generic store a write targets. Under pytest the live private store is refused outright."""
    import os

    from app.config import PRIVATE_STATE

    base = generic_root(root, channel=channel)
    if os.environ.get('PYTEST_CURRENT_TEST') and base.resolve().is_relative_to(Path(PRIVATE_STATE).resolve()):
        raise RuntimeError(f'{channel.code}_TEST_WRITE_TO_LIVE_STRATEGY_STORE')
    return base


def _version_dir(base, version, channel):
    if not re.fullmatch(r'[a-f0-9]{64}', version):
        raise ValueError(f'{channel.name} generic strategy version is invalid')
    path = (base / 'versions' / version).resolve()
    if path.parent != (base / 'versions').resolve():
        raise ValueError(f'{channel.name} generic strategy path escaped its store')
    return path


def receipt_folder(version, root=None, *, channel):
    base = generic_root(root, channel=channel)
    return base / 'seed' if version == channel.seed_version else _version_dir(base, version, channel)


def load_seed(*, channel):
    try:
        raw = channel.seed_path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != channel.seed_sha256:
            raise ValueError
        seed = json.loads(raw)
        document = validate_document(seed['document'], channel=channel)
        statuses = seed['procedure_status']
        if set(statuses) - {procedure['id'] for procedure in document['procedures']}:
            raise ValueError
        content = render(document, version=channel.seed_version, statuses=statuses, channel=channel)
        if channel.seed_rendered_path.read_bytes().decode('utf-8') != content:
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        raise V2Stop(f'{channel.code}_GENERIC_WORKING_STRATEGY_UNVERIFIED', owner='authorization', unsafe=True) from None
    digest = hashlib.sha256(content.encode('utf-8')).hexdigest()
    return SkillSnapshot(content, digest, _metadata(channel.seed_version, 'GENERIC_SEED', document, statuses,
                                                    seed_sha256=channel.seed_sha256), False)


def _metadata(version, source, document, statuses, **extra):
    return {'version': version, 'source': source, 'status': 'VALIDATED_FOR_USE', 'steps': [],
            'procedures': [{'id': row['id'], 'stage': row['stage'], 'field': row['field'], 'kind': row['kind'],
                            'status': statuses.get(row['id'], {}).get('status', 'untested')}
                           for row in document['procedures']], **extra}


def _verified_version(base, version, digest, channel):
    """One stored version's snapshot inputs, or ValueError/OSError when it cannot be verified.

    The stored bytes are authoritative: they must hash to the digest named by the active pointer or child and by
    their own provenance, and the provenance must carry a valid document, a revision source and a real run and
    payload identity. They are not re-rendered: a later change to the renderer must not invalidate versions that
    were validated and published with an earlier one (live 3610874e: 3d7e4bf changed the empty Preview line and
    the active SMS version 90828aaa stopped loading). The Doer's stage view is derived from the validated
    document by the current code."""
    folder = _version_dir(base, version, channel)
    raw = (folder / 'strategy.md').read_bytes()
    meta = json.loads((folder / 'provenance.json').read_bytes())
    states = [row['state'] for row in _journal(folder / 'journal.jsonl')]
    document = validate_document(meta['document'], channel=channel)
    if (meta['version'] != version or meta['content_sha256'] != digest
            or hashlib.sha256(raw).hexdigest() != digest or meta['source'] not in REVISION_SOURCES
            or meta['approved'] is not False or states[:2] != ['PROPOSED', 'VALIDATED_FOR_USE']
            or not re.fullmatch(r'[0-9a-f]{32}', str(meta['source_run']))
            or not re.fullmatch(r'[0-9a-f]{64}', str(meta['task_sha256']))):
        raise ValueError('provenance')
    raw.decode('utf-8')
    return raw, meta, states, document


def load_generic_strategy(*, root=None, channel):
    """Resolve the active validated version, falling back over rolled-back versions to the seed.

    A stored version that cannot be verified (or a lineage that cannot be resolved) never blocks the channel:
    the nearest verifiable ancestor, else the hash-pinned seed, is loaded instead and every skipped version is
    named in ``metadata['skipped_versions']``. Working strategies are guidance only (no payload, permission or
    security effect), so an older validated one is always a safe substitute; nothing is deleted or rewritten.
    Only an unverifiable seed (a source defect) stops."""
    seed = load_seed(channel=channel)
    base = generic_root(root, channel=channel)
    pointer = base / 'active.json'
    skipped = []

    def fallback(version, reason):
        skipped.append({'version': version, 'reason': reason})

    def with_skips(snapshot):
        if skipped:
            snapshot.metadata['skipped_versions'] = skipped
        return snapshot

    if not pointer.exists():
        return seed
    try:
        active = json.loads(pointer.read_bytes())
        version, digest = active['version'], active['sha256']
    except (OSError, ValueError, KeyError, TypeError):
        fallback(None, 'ACTIVE_POINTER_UNREADABLE')
        return with_skips(seed)
    try:
        version, digest = _skip_quarantined(base, version, digest, channel)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        fallback(version, f'LINEAGE_UNVERIFIED:{type(error).__name__}:{error}'[:120])
        return with_skips(seed)
    visited = set()
    while version != channel.seed_version:
        if version in visited or len(visited) > 64:
            fallback(version, 'LINEAGE_CYCLE')
            return with_skips(seed)
        visited.add(version)
        try:
            raw, meta, states, document = _verified_version(base, version, digest, channel)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, UnicodeDecodeError) as error:
            fallback(version, f'VERSION_UNVERIFIED:{type(error).__name__}:{error}'[:120])
            try:
                parent = json.loads((_version_dir(base, version, channel) / 'provenance.json').read_bytes())
                version, digest = parent['parent_version'], parent['parent_sha256']
                continue
            except (OSError, ValueError, KeyError, TypeError):
                return with_skips(seed)
        if 'ROLLED_BACK' not in states:
            return with_skips(SkillSnapshot(raw.decode('utf-8'), digest, _metadata(
                version, meta['source'], document, meta['procedure_status'],
                parent_version=meta['parent_version'], parent_sha256=meta['parent_sha256'],
                source_run=meta['source_run']), False))
        version, digest = meta['parent_version'], meta['parent_sha256']
    if digest != seed.digest:
        fallback(version, 'SEED_DIGEST_MISMATCH')
    return with_skips(seed)


def _skip_quarantined(base, version, digest, channel):
    """Resolve above the oldest quarantined version in the active lineage (its descendants inherit it)."""
    chain = []
    while version != channel.seed_version:
        folder = _version_dir(base, version, channel)
        meta = json.loads((folder / 'provenance.json').read_bytes())
        chain.append((version, digest, meta, [row['state'] for row in _journal(folder / 'journal.jsonl')]))
        if len(chain) > 64:
            raise ValueError('lineage')
        version, digest = meta['parent_version'], meta['parent_sha256']
    chain.append((channel.seed_version, digest, None, []))
    tainted = [index for index, row in enumerate(chain) if 'QUARANTINED' in row[3]]
    # Versions that can still be active: the whole lineage, or only what lies above the oldest
    # quarantined version. Each must carry a real run and payload identity; otherwise fail closed.
    eligible = chain[max(tainted) + 1:] if tainted else chain
    if any(meta is not None and (meta.get('source') not in REVISION_SOURCES
                                 or not re.fullmatch(r'[0-9a-f]{32}', str(meta.get('source_run')))
                                 or not re.fullmatch(r'[0-9a-f]{64}', str(meta.get('task_sha256'))))
           for _version, _digest, meta, _states in eligible):
        raise ValueError('lineage provenance')
    if not tainted:
        return chain[0][:2]
    oldest = max(tainted)
    return chain[oldest][2]['parent_version'], chain[oldest][2]['parent_sha256']


def quarantine(version, *, reason, root=None, channel):
    """Operator recovery: a version (and therefore its descendants) stops being loadable. Nothing is
    deleted; provenance, journals and diffs remain as evidence."""
    from learning.skill_storage.registry import SkillStore

    base = _writable(root, channel)
    with SkillStore(base).lock():
        folder = _version_dir(base, version, channel)
        meta = json.loads((folder / 'provenance.json').read_bytes())
        journal = _journal(folder / 'journal.jsonl')
        if not any(row['state'] == 'QUARANTINED' for row in journal):
            _write_journal(folder / 'journal.jsonl', [*journal, {'state': 'QUARANTINED', 'reason': reason,
                                                                'strategy_sha256': meta['content_sha256']}])


def live_exercises(strategy, *, root=None, channel):
    """Exercise outcomes journaled for a loaded version, kept only when the run's sealed live
    evidence exists and contains the same exercise (synthetic runs have no sealed artifact)."""
    from app.config import ROOT

    path = _journal_path(strategy, root, channel) if strategy.metadata['source'] == 'GENERIC_SEED' else (
        _version_dir(generic_root(root, channel=channel), strategy.metadata['version'], channel) / 'journal.jsonl')
    if not path.exists():
        return []
    rows = []
    for row in _journal(path):
        if row.get('state') != 'EXERCISED' or not re.fullmatch(r'[0-9a-f]{32}', str(row.get('run_id'))):
            continue
        sealed = ROOT / 'outputs' / 'human-assisted' / f'login-whatsapp-{row["run_id"]}' / channel.sealed_evidence
        try:
            exercised = json.loads(sealed.read_bytes())['guidance_application']['exercises']
        except (OSError, ValueError, KeyError, TypeError):
            continue
        exercise = {key: row[key] for key in ('procedure', 'stage', 'field', 'action_refs', 'readback_ref', 'outcome')}
        if exercise in exercised:
            rows.append(exercise)
    return rows


def rederive(version, *, reason, root=None, channel):
    """Operator recovery for a Teacher version whose parent lineage is quarantined: revalidate its
    exact Teacher-authored document onto the current clean active version, with statuses from sealed
    live exercises only. The original version remains on disk, unchanged."""
    from types import SimpleNamespace

    base = generic_root(root, channel=channel)
    meta = json.loads((_version_dir(base, version, channel) / 'provenance.json').read_bytes())
    if meta['source'] != 'TEACHER_GENERIC_REVISION':
        raise ValueError(f'{channel.code}_REDERIVE_REQUIRES_TEACHER_REVISION')
    parent = load_generic_strategy(root=root, channel=channel)
    parent_document, parent_statuses = strategy_document(parent, root=root, channel=channel)
    document = validate_document(meta['document'], channel=channel)
    statuses = merge_statuses(parent_document, parent_statuses, live_exercises(parent, root=root, channel=channel), document,
                              channel=channel)
    events = []
    trace = SimpleNamespace(run_id=meta['source_run'], agent_event=lambda kind, **data: events.append(kind))
    return save_revision(trace, meta['task_sha256'], document, parent=parent, statuses=statuses,
                         review_sha256=meta.get('teacher_review_sha256'), evidence_refs=meta['evidence_refs'],
                         retired=meta['retired'], root=root, channel=channel,
                         extra_provenance={'rederived_from': {'version': version, 'content_sha256': meta['content_sha256'],
                                                              'parent_version': meta['parent_version'],
                                                              'reason': reason}})


def strategy_document(strategy, *, root=None, channel):
    """Structured document and statuses of a loaded snapshot (re-read from its verified source)."""
    if strategy.metadata['source'] == 'GENERIC_SEED':
        seed = json.loads(channel.seed_path.read_bytes())
        return validate_document(seed['document'], channel=channel), seed['procedure_status']
    meta = json.loads((_version_dir(generic_root(root, channel=channel), strategy.metadata['version'], channel) / 'provenance.json').read_bytes())
    if meta['content_sha256'] != strategy.digest:
        raise ValueError(f'{channel.code}_GENERIC_STRATEGY_SOURCE_CHANGED')
    return validate_document(meta['document'], channel=channel), meta['procedure_status']


def _journal_path(strategy, root, channel):
    base = generic_root(root, channel=channel)
    if strategy.metadata['source'] == 'GENERIC_SEED':
        folder = base / 'seed'
        folder.mkdir(parents=True, exist_ok=True)
        return folder / 'journal.jsonl'
    return _version_dir(base, strategy.metadata['version'], channel) / 'journal.jsonl'


def _append(strategy, rows, root, channel):
    from learning.skill_storage.registry import SkillStore

    store = SkillStore(_writable(root, channel))
    with store.lock():
        path = _journal_path(strategy, root, channel)
        events = _journal(path) if path.exists() else []
        _write_journal(path, [*events, *(row for row in rows if row not in events)])


def _guidance_lines(content):
    """What the Doer reads from a rendered strategy, without its version line."""
    return [line for line in content.splitlines() if not line.startswith('Version: ')]


def save_revision(trace, task_digest, document, *, parent, statuses, review_sha256, evidence_refs, retired,
                  root=None, source='TEACHER_GENERIC_REVISION', extra_provenance=None, channel):
    """Publish a validated complete revision atomically and make it the active version."""
    from learning.skill_storage.registry import SkillStore

    base = _writable(root, channel)
    store = SkillStore(base)
    with store.lock():
        latest = load_generic_strategy(root=root, channel=channel)
        if latest.digest != parent.digest or latest.metadata['version'] != parent.metadata['version']:
            raise ValueError(f'{channel.code}_WORKING_STRATEGY_PARENT_CHANGED')
        parent_document, parent_statuses = strategy_document(parent, root=root, channel=channel)
        untested = {'status': 'untested', 'evidence': []}
        if document == parent_document and statuses == {key: parent_statuses.get(key, untested) for key in statuses}:
            return None
        body = json.dumps([document, statuses], sort_keys=True)
        version = hashlib.sha256((parent.digest + trace.run_id + body).encode()).hexdigest()
        content = render(document, version=version, parent=parent.metadata['version'], statuses=statuses, channel=channel)
        if _guidance_lines(content) == _guidance_lines(parent.content):
            # Only evidence the Doer never sees changed (live 61333ec4 and d7961fc8 published versions that differed
            # from their parent in the version line alone): no new version, the Doer's guidance is unchanged.
            trace.agent_event(f'{channel.event}_working_strategy_unchanged', role='teacher'
                              if source == 'TEACHER_GENERIC_REVISION' else 'observer', source=source,
                              parent_sha256=parent.digest, evidence_refs=evidence_refs)
            return None
        raw = content.encode('utf-8')
        if len(raw) > MAX_STRATEGY_BYTES:
            raise ValueError(f'{channel.code}_WORKING_STRATEGY_SIZE_LIMIT')
        digest = hashlib.sha256(raw).hexdigest()
        folder = _version_dir(base, version, channel)
        folder.mkdir(parents=True, exist_ok=False)
        (folder / 'strategy.md').write_bytes(raw)
        (folder / 'strategy.diff').write_text(''.join(difflib.unified_diff(
            parent.content.splitlines(keepends=True), content.splitlines(keepends=True),
            fromfile='parent/strategy.md', tofile='working/strategy.md')), encoding='utf-8')
        if source not in REVISION_SOURCES:
            raise ValueError(f'{channel.code}_WORKING_STRATEGY_SOURCE_INVALID')
        if not (re.fullmatch(r'[0-9a-f]{32}', str(trace.run_id)) and re.fullmatch(r'[0-9a-f]{64}', str(task_digest))):
            raise ValueError(f'{channel.code}_WORKING_STRATEGY_PROVENANCE_IDENTITY_INVALID')
        provenance = {'version': version, 'source': source, 'source_run': trace.run_id,
                      'content_sha256': digest, 'parent_version': parent.metadata['version'],
                      'parent_sha256': parent.digest, 'task_sha256': task_digest, 'approved': False,
                      'validation': 'VALIDATED_FOR_USE', 'teacher_review_sha256': review_sha256,
                      'evidence_refs': evidence_refs, 'retired': retired, 'procedure_status': statuses,
                      'document': document, **(extra_provenance or {})}
        (folder / 'provenance.json').write_text(json.dumps(provenance, indent=2), encoding='utf-8')
        _write_journal(folder / 'journal.jsonl', [{'state': state, 'run_id': trace.run_id, 'strategy_sha256': digest}
                                                  for state in ('PROPOSED', 'VALIDATED_FOR_USE')])
        pointer = base / 'active.json'
        versions = json.loads(pointer.read_bytes())['versions'] if pointer.exists() else []
        _atomic_write(pointer, json.dumps({'version': version, 'sha256': digest,
                                           'versions': [*versions, version]}).encode('utf-8'))
    added = sorted(set(statuses) - {row['id'] for row in parent.metadata['procedures']})
    trace.agent_event(f'{channel.event}_working_strategy_validated', role='teacher' if source == 'TEACHER_GENERIC_REVISION'
                      else 'observer', source=source, version=version, strategy_sha256=digest,
                      parent_sha256=parent.digest, evidence_refs=evidence_refs, procedures_added=added,
                      procedures_retired=[row['id'] for row in retired])
    return {'version': version, 'source': source, 'content_sha256': digest, 'parent_sha256': parent.digest,
            'parent_version': parent.metadata['version'], 'source_run': trace.run_id, 'evidence_refs': evidence_refs,
            'validation': 'VALIDATED_FOR_USE', 'status': 'VALIDATED_FOR_USE', 'procedures_added': added,
            'procedures_retired': [row['id'] for row in retired], 'diff': str(folder / 'strategy.diff')}


def rollback(version, *, reason, root=None, channel):
    """Explicit operator rollback: the version stays on disk; the active pointer returns to its parent."""
    from learning.skill_storage.registry import SkillStore

    base = _writable(root, channel)
    store = SkillStore(base)
    with store.lock():
        folder = _version_dir(base, version, channel)
        meta = json.loads((folder / 'provenance.json').read_bytes())
        journal = _journal(folder / 'journal.jsonl')
        _write_journal(folder / 'journal.jsonl', [*journal, {'state': 'ROLLED_BACK', 'reason': reason,
                                                            'strategy_sha256': meta['content_sha256']}])
        pointer = base / 'active.json'
        active = json.loads(pointer.read_bytes())
        if active['version'] == version:
            _atomic_write(pointer, json.dumps({**active, 'version': meta['parent_version'],
                                               'sha256': meta['parent_sha256']}).encode('utf-8'))
    return meta['parent_version']


# ----- run lifecycle: loaded, exercised, independently established -----------------------------

def record_loaded(strategy, trace, *, root=None, channel):
    _append(strategy, [{'state': 'LOADED', 'run_id': trace.run_id, 'strategy_sha256': strategy.digest}], root, channel)
    trace.agent_event(f'{channel.event}_working_strategy_loaded', role='doer', version=strategy.metadata['version'],
                      strategy_sha256=strategy.digest, source=strategy.metadata['source'],
                      procedures=[row['id'] for row in strategy.metadata['procedures']])


def exercises(strategy, events, *, channel):
    """Procedures actually used (approach=<id> on a dispatched write) and their independent outcome.

    Loading is not application, and application is not success: success needs a later Observer
    readback of the same field in the same stage.
    """
    procedures = {row['id']: row for row in strategy.metadata['procedures']}
    rows = {}
    for index, event in enumerate(events):
        procedure = procedures.get(event.get('approach_label'))
        if (event.get('kind') != 'browser_capability' or procedure is None or event.get('role') != 'doer'
                or event.get('dispatch_status') != 'DISPATCHED' or event.get('stage') != procedure['stage']
                or (procedure['field'] and event.get('field') != procedure['field'])):
            continue
        row = rows.setdefault(procedure['id'], {'procedure': procedure['id'], 'stage': procedure['stage'],
                                                'field': procedure['field'], 'action_refs': [],
                                                'readback_ref': None, 'outcome': 'NOT_VERIFIED'})
        row['action_refs'].append(event['id'])
        if row['outcome'] == 'VERIFIED' or not procedure['field']:
            continue
        for later in events[index:]:
            if later.get('stage') != procedure['stage'] or later.get('kind') == channel.transition_kind:
                break
            readback = (later.get('kind') == channel.readback_kind and later.get('role') == 'observer'
                        and (later.get('fields') or {}).get(procedure['field']) is True)
            if readback or (later is event and event.get('field_verified') is True):
                row.update(outcome='VERIFIED', readback_ref=later['id'])
                if readback:
                    break
    # Live c943cd34: the procedure reached its commit (Use dispatched) and only the Observer readback failed.
    # An unverified outcome is not evidence that the procedure failed; record it as unresolved.
    for row in rows.values():
        first = next(index for index, event in enumerate(events) if event.get('id') == row['action_refs'][0])
        unresolved = next((event for event in events[first:] if event.get('kind') == 'browser_capability'
                           and event.get('dispatch_status') == 'OUTCOME_UNVERIFIED'
                           and event.get('stage') == row['stage'] and event.get('field') == row['field']), None)
        if row['outcome'] != 'VERIFIED' and unresolved is not None:
            row.update(outcome='READBACK_UNRESOLVED', unresolved_ref=unresolved.get('id'))
    return list(rows.values())


def record_application(strategy, trace, *, root=None, channel):
    events = [row['agent_execution'] for row in trace.events if 'agent_execution' in row]
    used = exercises(strategy, events, channel=channel)
    _append(strategy, [{'state': 'EXERCISED', 'run_id': trace.run_id, 'strategy_sha256': strategy.digest, **row}
                       for row in used], root, channel)
    application = {'strategy_version': strategy.metadata['version'], 'strategy_sha256': strategy.digest,
                   'loaded': True, 'exercises': used,
                   'not_exercised': [row['id'] for row in strategy.metadata['procedures']
                                     if row['id'] not in {item['procedure'] for item in used}]}
    trace.agent_event(f'{channel.event}_working_strategy_application', role='observer', **application)
    return application


def promote(version, digest, *, approved=False, root=None, channel):
    """Explicit approval only: the active exact version, with three original live Preview receipts,
    becomes the approved SKILL.md. Strategy generation or fixture tests never graduate."""
    from app.config import ROOT
    from learning.skill_storage.registry import SkillStore
    if approved is not True:
        raise PermissionError(f'{channel.name} graduation requires explicit approval')
    strategy = load_generic_strategy(root=root, channel=channel)
    if strategy.metadata['version'] != version or strategy.digest != digest:
        raise PermissionError(f'{channel.name} graduation requires the active exact strategy digest')
    store = SkillStore(channel.store_root() if root is None else root)
    with store.lock():
        skill = channel.load_skill(candidates=store.root / 'candidates')
        records = json.loads((receipt_folder(version, root, channel=channel) / 'live-preview-receipts.json').read_bytes())
        group = {}
        for row in records:
            if row['strategy_sha256'] != digest or row['skill_sha256'] != skill.digest:
                continue
            if not re.fullmatch(r'[a-f0-9]{32}', row['run_id']):
                continue
            artifact = ROOT / 'outputs' / 'human-assisted' / f'login-whatsapp-{row["run_id"]}'
            result = json.loads((artifact / channel.result_file).read_bytes())
            sealed = (artifact / channel.sealed_evidence).read_bytes()
            if (hashlib.sha256(sealed).hexdigest() == row['evidence_sha256']
                    and result.get('status') == f'{channel.code}_PREVIEW_VERIFIED'
                    and result.get('cleanup') == 'CLOSED_AND_PROFILE_REMOVED'):
                group[row['independent_attempt_id']] = row
        if len(group) < 3 or len({row['run_id'] for row in group.values()}) < 3:
            raise PermissionError('Three fresh live runs with full Observer and procedure evidence are required')
        raw = strategy.content.encode('utf-8')
        revision = hashlib.sha256(raw).hexdigest()
        target = store.version_path('versions', revision)
        target.mkdir(parents=True, exist_ok=True)
        meta = {'version': revision, 'content_sha256': revision, 'source': f'{channel.code}_LIVE_GRADUATION',
                'explicit_approval': True, 'parent_skill_sha256': skill.digest, 'strategy_version': version,
                'strategy_sha256': digest, 'runs': list(group.values())}
        _atomic_write(target / 'SKILL.md', raw)
        _atomic_write(target / 'graduation.json', json.dumps(meta, indent=2).encode('utf-8'))
        _atomic_write(store.root / 'approved-skill.json',
                      json.dumps({'version': revision, 'content_sha256': revision}).encode('utf-8'))
    return revision
