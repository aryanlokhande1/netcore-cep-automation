"""RCS baseline and a readable projection of validated working guidance."""
import hashlib
import json
import os
from contextlib import contextmanager
from uuid import uuid4

from app.config import PRIVATE_STATE, ROOT
from learning.skill_storage.backend import SkillSnapshot
from modules.rcs.contract import FIELDS, STAGES
from modules.whatsapp.unattended import claim_write

BASELINE = ROOT / 'skills' / 'rcs'
STORE = PRIVATE_STATE / 'rcs' / 'strategies'
STAGE_TARGETS = frozenset(f'stage:{stage}' for stage in STAGES[:-1])
RECOVERY = {
    'inspect_accessibility': 'Inspect accessibility to resolve the current field or stage before another action.',
    'inspect_visual': 'Obtain a fresh privacy-filtered screenshot to resolve current control geometry or layout.',
    'split_picker': 'Use the individual owned picker operations. Open before searching, and search before exact selection when available.',
    'ga_tracking_section': 'After a safe binding miss, scroll toward the Google Analytics section and inspect it once. Use the bound Advanced recovery, verify the exact switch and preserve an already-Off value.',
    'keyboard_picker': 'Experimental hypothesis. If inspection proves the exact picker remains closed after the opener click, use keyboard_open once and verify the popup before searching or selecting.',
    'live_bot_keyboard': 'Live-observed in run e907c246e0774412988a0a88830bbdbe. When the Bot opener click leaves the exact combobox verified closed, use keyboard_open once, verify the owned popup and unchanged selection, search the approved Bot name, then select and independently verify it.',
    'dismiss_picker': 'Read back the selected value, dismiss the owned popup with Escape when focus is verified, then read back again.',
    'verified_schedule_stabilization': 'After opening Schedule, allow the mode control to settle, confirm that loading has cleared, and check Send later. Select it only if needed, then wait passively for independent selected-state verification before opening the calendar.',
    'verified_transition_rebind': 'When a pre-dispatch transition target becomes stale or an owned popup consumes the click, use advance_rcs for a fresh binding and verified progression. Preserve the pending-dispatch stop.',
    'advance_when_ready': 'When independent readback confirms the current stage is ready, request advance_rcs and verify the destination before continuing.',
    'avoid_repeating_verified_field': 'Skip reapplying an approved value already independently verified in the current field and stage. Retain required stage and transition verification.',
    'verified_composed_field': 'Prefer set_rcs_field for this field while its current controls support the established composed procedure. Use independent readback before continuing.',
    'verified_keyboard_picker': 'If inspection proves the exact picker remains closed after the opener click, use keyboard_open once. Verify the owned popup and unchanged selection, use the approved-value search when supported, then select and independently verify the exact option.',
}
STAGE_APPROACHES = frozenset(('advance_when_ready', 'verified_transition_rebind', 'verified_schedule_stabilization'))
EVIDENCE_KINDS = {
    'verified_schedule_stabilization': {'successful_procedure'},
    'verified_transition_rebind': {'successful_procedure'},
    'advance_when_ready': {'successful_procedure', 'efficiency'},
    'avoid_repeating_verified_field': {'efficiency'},
    'verified_keyboard_picker': {'successful_procedure'},
    'verified_composed_field': {'successful_procedure'},
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def snapshot(path, version):
    raw = path.read_bytes()
    return SkillSnapshot(raw.decode('utf-8'), sha(raw), {'version': version}, approved=False)


def _metadata():
    metadata = json.loads((BASELINE / 'version.json').read_bytes())
    if metadata.get('identity') != 'netcore-rcs' or metadata.get('graduated') is not False:
        raise ValueError('Invalid RCS baseline metadata')
    return metadata


def _eligible_version(version, digest, metadata):
    if version == 'baseline':
        seed = snapshot(BASELINE / 'strategy.seed.md', version)
        if seed.digest != digest or seed.digest != metadata['seed_strategy_sha256']:
            raise ValueError('RCS baseline rollback digest mismatch')
        return seed
    if not isinstance(version, str) or len(version) != 32 or any(c not in '0123456789abcdef' for c in version):
        raise ValueError('Invalid RCS working strategy version')
    directory = STORE / 'versions' / version
    working = snapshot(directory / 'strategy.md', version)
    record = json.loads((directory / 'provenance.json').read_bytes())
    if (working.digest != digest or record['sha256'] != digest or record['version'] != version
            or record['state'] != 'VALIDATED'):
        raise ValueError('RCS working strategy integrity check failed')
    lesson = {key: record[key] for key in ('field', 'approach') if key in record}
    return SkillSnapshot(working.content, working.digest, {**working.metadata, **lesson}, approved=False)


@contextmanager
def _strategy_lock():
    STORE.mkdir(parents=True, exist_ok=True)
    # Closing the descriptor releases this lock even if the process exits mid-update.
    with (STORE / '.selection.lock').open('a+b') as stream:
        if os.name == 'nt':
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        yield


def _replace_bytes(path, raw):
    temporary = path.with_name(f'.{path.name}.{uuid4().hex}.tmp')
    try:
        with temporary.open('xb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _project(eligible):
    path = BASELINE / 'strategy.md'
    raw = eligible.content.encode('utf-8')
    if not path.exists() or path.read_bytes() != raw:
        _replace_bytes(path, raw)
    current = snapshot(path, eligible.metadata['version'])
    if current.digest != eligible.digest:
        raise ValueError('RCS readable strategy integrity check failed')
    return SkillSnapshot(current.content, current.digest, eligible.metadata, approved=False)


def _current(metadata):
    pointer = STORE / 'active.json'
    version, digest = 'baseline', metadata['seed_strategy_sha256']
    if pointer.exists():
        state = json.loads(pointer.read_bytes())
        version, digest = state['version'], state['sha256']
    return _project(_eligible_version(version, digest, metadata))


def _stable_skill(metadata):
    skill = snapshot(BASELINE / 'SKILL.md', metadata['version'])
    if skill.digest != metadata['content_sha256']:
        raise ValueError('RCS stable skill integrity check failed')
    return skill


def load():
    metadata = _metadata()
    skill = _stable_skill(metadata)
    with _strategy_lock():
        return skill, _current(metadata)


def export_preview_strategy(run_id, loaded):
    metadata = _metadata()
    with _strategy_lock():
        stable = _stable_skill(metadata)
        active = _current(metadata)
        path = BASELINE / 'strategy-version.json'
        _replace_bytes(path, (json.dumps({'preview_run_id': run_id,
            'stable_skill': {'version': stable.metadata['version'], 'sha256': stable.digest},
            'loaded_at_start': {'version': loaded.metadata['version'], 'sha256': loaded.digest},
            'active_export': {'version': active.metadata['version'], 'sha256': active.digest},
            'graduated': False}, indent=2) + '\n').encode('utf-8'))
        return path


def _activate(working):
    state = {'version': working.metadata['version'], 'sha256': working.digest}
    # A crash before pointer commit leaves the prior version selected. The next
    # load regenerates the readable projection from that immutable version.
    _project(working)
    _replace_bytes(STORE / 'active.json', json.dumps(state).encode('utf-8'))


def select_version(version, digest):
    with _strategy_lock():
        _activate(_eligible_version(version, digest, _metadata()))


def guidance_text(field, approach, evidence_kind):
    label = 'recovery' if evidence_kind == 'failed_approach' else 'guidance'
    return f'{field} {label}. {RECOVERY[approach]}'


def install(*, parent, field, approach, citations, evidence_sha, run_id, evidence_kind='failed_approach'):
    stage_target = approach in STAGE_APPROACHES or (
        field in STAGE_TARGETS and approach in ('inspect_accessibility', 'inspect_visual'))
    target_supported = field in (STAGE_TARGETS if stage_target else FIELDS)
    if approach == 'verified_schedule_stabilization':
        target_supported = field == 'stage:schedule'
    expected_evidence = EVIDENCE_KINDS.get(approach, {'failed_approach'})
    if (not target_supported or approach not in RECOVERY or not citations
            or evidence_kind not in expected_evidence):
        raise ValueError('Unsupported RCS strategy guidance')
    phrase = guidance_text(field, approach, evidence_kind)
    if any(len(line) > 1200 for line in parent.content.splitlines()) or len(parent.content) > 5000 or phrase in parent.content:
        raise ValueError('Duplicate or oversized RCS working strategy')
    if (approach in ('split_picker', 'dismiss_picker', 'keyboard_picker', 'live_bot_keyboard', 'verified_keyboard_picker')
            and FIELDS[field].kind not in ('picker', 'tag')):
        raise ValueError('Picker recovery requires an approved picker field')
    if approach == 'live_bot_keyboard' and field != 'bot_name':
        raise ValueError('The live keyboard lesson is scoped to the Bot picker')
    version = uuid4().hex
    content = (parent.content.rstrip() + '\n\n' + phrase + '\n').encode('utf-8')
    digest = sha(content)
    record = {'version': version, 'sha256': digest, 'parent': parent.metadata['version'],
              'parent_sha256': parent.digest, 'state': 'VALIDATED', 'evidence_sha256': evidence_sha,
              'run_id': run_id, 'citations': citations, 'field': field, 'approach': approach,
              'added_guidance': phrase, 'evidence_kind': evidence_kind,
              'live_observed': approach == 'live_bot_keyboard'}
    with _strategy_lock():
        metadata = _metadata()
        _stable_skill(metadata)
        current = _current(metadata)
        if current.digest != parent.digest or current.metadata['version'] != parent.metadata['version']:
            raise ValueError('RCS working strategy changed during review')
        directory = STORE / 'versions' / version
        directory.mkdir(parents=True)
        _replace_bytes(directory / 'strategy.md', content)
        claim_write(directory / 'provenance.json', record, 'RCS_STRATEGY_VERSION_EXISTS')
        _activate(_eligible_version(version, digest, metadata))
    return record


def journal(run_id, state, strategy, **facts):
    claim_write(STORE / 'journal' / (run_id + '-' + state.lower() + '.json'),
                {'run_id': run_id, 'state': state, 'version': strategy.metadata['version'],
                 'sha256': strategy.digest, **facts}, 'RCS_STRATEGY_JOURNAL_EXISTS')
