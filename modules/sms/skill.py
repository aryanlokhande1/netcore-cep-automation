"""Load an immutable baseline or an explicitly pinned SMS candidate."""

import hashlib
import json
import re
from pathlib import Path

from app.config import PRIVATE_STATE, ROOT
from learning.skill_storage.backend import SkillSnapshot
from modules.whatsapp.contract import V2Stop


TASK_PROMPT = 'Create the SMS campaign from the approved payload and stop at Preview.'
SKILL_PATH = ROOT / 'skills' / 'sms' / 'SKILL.md'
CANDIDATES = PRIVATE_STATE / 'skill_history' / 'sms' / 'candidates'


def load_skill(*, version=None, expected_digest=None, task_digest=None, candidates=CANDIDATES):
    try:
        if version is None:
            raw = SKILL_PATH.read_bytes()
            metadata = {'version': 'baseline', 'source': 'BASELINE'}
            active = candidates.parent / 'approved-skill.json'
            if active.exists():
                from learning.skill_storage.registry import SkillStore

                pointer = json.loads(active.read_bytes())
                folder = SkillStore(candidates.parent).version_path('versions', pointer['version'])
                raw = (folder / 'SKILL.md').read_bytes()
                metadata = json.loads((folder / 'graduation.json').read_bytes())
                if (pointer != {'version': metadata['version'], 'content_sha256': metadata['content_sha256']}
                        or metadata['source'] != 'SMS_LIVE_GRADUATION'
                        or metadata['explicit_approval'] is not True
                        or len({row['run_id'] for row in metadata['runs']}) < 3
                        or hashlib.sha256(raw).hexdigest() != pointer['content_sha256']):
                    raise ValueError('SMS graduated skill provenance mismatch')
        else:
            if not expected_digest or not re.fullmatch(r'[0-9a-f]{64}', version):
                raise ValueError
            root = candidates.resolve()
            folder = (root / version).resolve()
            if folder.parent != root:
                raise ValueError
            metadata = json.loads((folder / 'version.json').read_bytes())
            raw = (folder / 'SKILL.md').read_bytes()
            if (metadata.get('version') != version or metadata.get('task_sha256') != task_digest
                    or metadata.get('approved') is not False or not metadata.get('lessons')
                    or metadata.get('validation') != 'VERIFIED_ACTION_READBACK'):
                raise ValueError
            metadata = {**metadata, 'source': 'TEACHER_CANDIDATE'}
        digest = hashlib.sha256(raw).hexdigest()
        if ((expected_digest and digest != expected_digest.lower())
                or (version and metadata.get('content_sha256') != digest)):
            raise ValueError
        return SkillSnapshot(raw.decode('utf-8'), digest, metadata, metadata.get('explicit_approval') is True)
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        raise V2Stop('SMS_SKILL_HASH_OR_PROVENANCE_UNVERIFIED', owner='authorization') from None


STRATEGY_HEADER = '# SMS working strategy\n'
STRATEGY_ROOT = CANDIDATES.parent
GENERIC_STRATEGY_PATH = SKILL_PATH.with_name('strategy.generic.md')
GENERIC_STRATEGY_SHA256 = 'aec165b4bd86c8048b7946a5ced09eb09a91dbeced7e24fc315eaa65276de277'
STRATEGY_RECOVERIES = {
    'scoped_scroll': 'Use browser_dom to find the matching offscreen candidate. Bring its current reference into view with browser_scroll and obtain fresh browser_dom evidence before the approved shortcut.',
    'semantic': 'Use observe_sms_stage with approach=semantic to resolve the scoped accessible label.',
    'dom': 'Use observe_sms_stage with approach=dom to check the currently bound controls.',
    'inspect_tag': 'Use inspect_sms_tag to distinguish the current combobox binding, owned popup, exact existing option, and selected chip.',
    'dom_tag': 'After a safe owned-option miss, use inspect_sms_tag and select_sms_tag_dom when scoped_dom_exact_add is true.',
    'visual_tag': 'After a safe owned-option miss, use view_sms_tag_popup and click_sms_tag_add on the separate plus beside the exact approved tag.',
    'audience_label': 'Use select_sms_audience_label with field=audience_type when the exact visible associated label is bound.',
    'audience_picker_semantic': 'Use inspect_sms_audience_picker and open_sms_audience_picker with approach=semantic when the exact AX target is bound. Use search_sms_audience_picker for the owned search, then select_sms_audience_option.',
}

VERIFIED_PREPARATION = ('audience', 'browser_search', 'include_audience')


def _render_strategy(steps):
    from modules.sms.executor import CAPABILITIES
    from modules.whatsapp.contract import V2_ACTION_ARGUMENTS

    lines = []
    keys = set()
    for step in steps:
        stage, action, field = key = tuple(step[name] for name in ('stage', 'action', 'field'))
        recovery = step['recovery']
        if recovery == 'verified_inclusion' and key == ('audience', 'browser_select', 'include_audience') and key not in keys:
            keys.add(key)
            lines.append('- Verified Audience inclusion: select the exact existing option once. Require an '
                         'independent exact-value match. If the owned picker stays open, refresh the trigger '
                         'reference with browser_dom and use browser_click once to dismiss. Require the exact '
                         'value to remain independently verified before advancing.')
            continue
        if recovery == 'verified_preparation' and key == VERIFIED_PREPARATION and key not in keys:
            keys.add(key)
            lines.append('- Verified Audience preparation after Segments/Lists is checked: use browser_dom, '
                         'then browser_click on the owned inclusion control, then browser_search on the owned '
                         'search reference returned by the click. Skip extra semantic and picker inspections '
                         'when each operation returns the required owned reference. Search only establishes the '
                         'exact result. Follow the stage procedure for one selection and independent readback.')
            continue
        if recovery == 'verified_channel_picker' and key == ('content', 'browser_select', 'channel') and key not in keys:
            keys.add(key)
            lines.append('- Verified Content Channel picker: use browser_dom. When the stage shows three comboboxes '
                         'and Sender ID and Custom domain are uniquely associated, use the remaining Channel-cued '
                         'control only when the binder confirms its ownership. Open the closed owned picker once. '
                         'Use browser_search with its owned search reference, then browser_options. Select the '
                         'unique exact existing option with its current reference and require independent Channel readback.'
                         + (' That readback can also show the approved Sender ID already selected. Verify that state '
                            'before any Sender ID interaction and skip the write when it already matches.'
                            if step.get('sender_already_matched') is True else ''))
            continue
        if recovery == 'verified_action' and key in CAPABILITIES and key not in keys:
            keys.add(key)
            lines.append(f'- Verified in {stage}: use {action} with field={field} when the approved value '
                         'is unresolved and the current owned control is actionable. Require independent readback.')
            continue
        if (key not in CAPABILITIES or key in keys or recovery not in STRATEGY_RECOVERIES and recovery != 'shared_sequence'
                or recovery == 'scoped_scroll' and action not in {'use_sms_template', 'apply_sms_schedule'}
                or recovery == 'audience_label' and key != ('audience', 'set_sms_field', 'audience_type')
                or recovery == 'audience_picker_semantic' and key != ('audience', 'set_sms_field', 'include_audience')
                or recovery in {'inspect_tag', 'dom_tag', 'visual_tag'} and key != ('setup', 'set_sms_field', 'tag')):
            raise ValueError('Invalid working procedure')
        keys.add(key)
        if recovery == 'shared_sequence':
            operations = []
            for operation in step['steps']:
                tool, part = operation['tool'], operation['target']
                name = tool.removeprefix('browser_')
                if name not in V2_ACTION_ARGUMENTS or name in {'navigate', 'screenshot'}:
                    raise ValueError('Invalid shared strategy operation')
                required = V2_ACTION_ARGUMENTS[name][0]
                args = []
                if 'reference' in required:
                    if part not in {'control', 'search', 'option'}:
                        raise ValueError('Invalid shared strategy reference role')
                    args.append(f'fresh {field} {part} reference')
                if 'field' in required:
                    args.append('field=' + field)
                operations.append(tool + '(' + ', '.join(args) + ')')
            prefix = ('When the current state satisfies the conditions below, use ' if step.get('state_guards')
                      else 'Use these actions in order: ')
            procedure = prefix + ' then '.join(operations) + '.'
            if step.get('state_guards'):
                procedure += (' Recheck state before each action. Open only a closed and unobstructed owned picker. '
                              'Inspect an open picker. Replace the query only when it differs from the approved value. '
                              'Select only a unique exact existing option that is not already selected. '
                              'If the value is selected, verify it and continue. Stop this procedure if ownership, '
                              'the exact result or any prerequisite cannot be established.')
        else:
            procedure = STRATEGY_RECOVERIES[recovery]
        learning = ''
        if step.get('guidance_state') == 'UNTESTED_HYPOTHESIS':
            predicate = step['failed_predicate']
            if not re.fullmatch(r'[A-Z][A-Z0-9_]{0,100}', predicate):
                raise ValueError('SMS_WORKING_STRATEGY_PREDICATE_INVALID')
            learning = f'Experimental recovery after observed {predicate}. '
        lines.append(f'- {learning}In {stage}, before {action} with field={field}: {procedure} '
                     'Proceed only when the current owned target and prerequisites are established. '
                     'Require independent readback of the approved value, and stop on uncertainty.')
    return STRATEGY_HEADER + ('\n' + '\n'.join(lines) + '\n' if lines else '')


def _baseline_strategy():
    digest = hashlib.sha256(STRATEGY_HEADER.encode('utf-8')).hexdigest()
    return SkillSnapshot(STRATEGY_HEADER, digest, {'version': 'baseline', 'source': 'BASELINE',
                                                 'source_run': None, 'steps': []}, False)


def _atomic_write(path, raw):
    from uuid import uuid4

    temporary = path.with_name(path.name + '.' + uuid4().hex + '.tmp')
    try:
        temporary.write_bytes(raw)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _strategy_directory(store, version):
    path = store.version_path('candidates', version)
    if path.parent != store.root / 'candidates':
        raise ValueError('SMS strategy path is not in its registry namespace')
    return path


def _journal(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def _write_journal(path, events):
    _atomic_write(path, ''.join(json.dumps(event) + '\n' for event in events).encode('utf-8'))


def load_strategy(*, root=STRATEGY_ROOT, generic_only=False):
    """Resolve the latest usable version, retaining rejected versions for rollback."""
    from learning.skill_storage.registry import SkillStore

    if generic_only:
        # The existing pointer describes the legacy procedure vocabulary. Keep
        # its provenance and history for compatible callers while validating the
        # exact guidance-only seed shipped for this tool contract.
        parent = load_strategy(root=root)
        from browser.capabilities import TOOLS

        try:
            raw = GENERIC_STRATEGY_PATH.read_bytes()
            text = raw.decode('utf-8')
            digest = hashlib.sha256(raw).hexdigest()
            names = set(re.findall(r'`((?:browser_\w+|\w+_sms_\w+))`', text))
            if digest != GENERIC_STRATEGY_SHA256 or names != TOOLS | {
                    'open_sms_campaign', 'observe_sms_stage', 'advance_sms_stage'}:
                raise ValueError
        except (OSError, ValueError):
            raise V2Stop('SMS_GENERIC_WORKING_STRATEGY_UNVERIFIED', owner='authorization', unsafe=True) from None
        return SkillSnapshot(text, digest, {'version': 'generic-catalog-v1', 'source': 'GENERIC_CATALOG_BASELINE',
                                             'status': 'VALIDATED_FOR_USE', 'steps': [],
                                             'legacy_parent_sha256': parent.digest}, False)

    store = SkillStore(root)
    baseline = _baseline_strategy()
    try:
        active = store.root / 'working-strategy.json'
        if not active.exists():
            return baseline
        pointer = json.loads(active.read_bytes())
        version, digest = pointer['version'], pointer['sha256']
        visited = set()
        while version != 'baseline':
            if version in visited:
                raise ValueError('Working strategy lineage contains a cycle')
            visited.add(version)
            directory = _strategy_directory(store, version)
            raw = (directory / 'strategy.md').read_bytes()
            meta = json.loads((directory / 'strategy-provenance.json').read_bytes())
            states = _journal(directory / 'strategy-journal.jsonl')
            if (meta['version'] != version or meta['content_sha256'] != digest
                    or hashlib.sha256(raw).hexdigest() != digest or meta['approved'] is not False
                    or meta['validation'] != 'VALIDATED_FOR_USE' or not meta['steps']
                    or raw != _render_strategy(meta['steps']).encode('utf-8')
                    or [row['state'] for row in states[:2]] != ['PROPOSED', 'VALIDATED_FOR_USE']):
                raise ValueError('Working strategy lacks validation or exact provenance')
            disposition = next((row['state'] for row in reversed(states)
                                if row['state'] in {'VERIFIED', 'REJECTED'}), 'VALIDATED_FOR_USE')
            from modules.sms.executor import FIELD_PREREQUISITES

            # Earlier Content proposals did not prove a dependent picker's prerequisite.
            # Keep their exact historical bytes and resolve the supported parent.
            unsupported = any(step['stage'] == 'content' and FIELD_PREREQUISITES.get(step['field'])
                              and not step.get('prerequisite_readback_refs') for step in meta['steps'])
            if disposition != 'REJECTED' and not unsupported:
                return SkillSnapshot(raw.decode('utf-8'), digest, {**meta, 'status': disposition}, False)
            version, digest = meta['parent_version'], meta['parent_sha256']
        if digest != baseline.digest:
            raise ValueError('Baseline strategy digest mismatch')
        return baseline
    except (OSError, PermissionError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise V2Stop('SMS_WORKING_STRATEGY_UNVERIFIED', owner='authorization', unsafe=True) from None


def save_working_strategy(trace, task_digest, step, *, parent, root=STRATEGY_ROOT):
    """Publish one validated procedure atomically, without activating stable skills."""
    import difflib

    from learning.skill_storage.registry import SkillStore

    store = SkillStore(root)
    with store.lock():
        latest = load_strategy(root=root)
        if latest.digest != parent.digest or latest.metadata['version'] != parent.metadata['version']:
            raise ValueError('SMS_WORKING_STRATEGY_PARENT_CHANGED')
        key = tuple(step[name] for name in ('stage', 'action', 'field'))
        prior = parent.metadata['steps']
        if any(key == tuple(old[name] for name in ('stage', 'action', 'field')) for old in prior):
            return None
        pointer_path = store.root / 'working-strategy.json'
        previous_versions = json.loads(pointer_path.read_bytes())['versions'] if pointer_path.exists() else []
        for previous_version in previous_versions:
            previous_meta = _strategy_directory(store, previous_version) / 'strategy-provenance.json'
            previous = json.loads(previous_meta.read_bytes())['steps'][-1]
            if all(previous[name] == step[name] for name in ('stage', 'action', 'field', 'recovery')) and (
                    step['recovery'] != 'shared_sequence' or previous.get('steps') == step.get('steps')):
                return None
        steps = [*prior, step]
        proposed = _render_strategy(steps)
        if len(proposed.encode('utf-8')) > 4096:
            raise ValueError('SMS_WORKING_STRATEGY_SIZE_LIMIT')
        raw = proposed.encode('utf-8')
        digest = hashlib.sha256(raw).hexdigest()
        version = hashlib.sha256((parent.digest + trace.run_id + digest).encode('utf-8')).hexdigest()
        directory = _strategy_directory(store, version)
        directory.mkdir(parents=True, exist_ok=False)
        (directory / 'strategy.md').write_bytes(raw)
        diff = ''.join(difflib.unified_diff(parent.content.splitlines(keepends=True),
                                           proposed.splitlines(keepends=True),
                                           fromfile='parent/strategy.md', tofile='working/strategy.md'))
        (directory / 'strategy.diff').write_bytes(diff.encode('utf-8'))
        provenance = {'version': version, 'source': 'TEACHER_WORKING_STRATEGY', 'source_run': trace.run_id,
                      'content_sha256': digest, 'parent_sha256': parent.digest,
                      'parent_version': parent.metadata['version'], 'task_sha256': task_digest,
                      'validation': 'VALIDATED_FOR_USE', 'approved': False,
                      'evidence_refs': step['evidence_refs'], 'steps': steps}
        (directory / 'strategy-provenance.json').write_bytes(json.dumps(provenance, indent=2).encode('utf-8'))
        _write_journal(directory / 'strategy-journal.jsonl', [
            {'state': state, 'run_id': trace.run_id, 'strategy_sha256': digest}
            for state in ('PROPOSED', 'VALIDATED_FOR_USE')
        ])
        pointer = {'version': version, 'sha256': digest, 'versions': [*previous_versions, version]}
        _atomic_write(pointer_path, json.dumps(pointer).encode('utf-8'))
    trace.agent_event('sms_working_strategy_validated', role='teacher', version=version,
                      strategy_sha256=digest, parent_sha256=parent.digest, evidence_refs=step['evidence_refs'])
    return {key: provenance[key] for key in ('version', 'source_run', 'content_sha256',
                                            'parent_sha256', 'evidence_refs', 'validation')} | {'status': 'VALIDATED_FOR_USE'}


def record_strategy_loaded(strategy, trace, *, root=STRATEGY_ROOT):
    from learning.skill_storage.registry import SkillStore

    if strategy.metadata['version'] == 'baseline' or strategy.metadata.get('source') == 'GENERIC_CATALOG_BASELINE':
        return
    store = SkillStore(root)
    row = {'state': 'LOADED', 'run_id': trace.run_id, 'strategy_sha256': strategy.digest}
    with store.lock():
        path = _strategy_directory(store, strategy.metadata['version']) / 'strategy-journal.jsonl'
        events = _journal(path)
        if row not in events:
            _write_journal(path, [*events, row])
    trace.agent_event('sms_working_strategy_loaded', role='doer', version=strategy.metadata['version'],
                      strategy_sha256=strategy.digest, source_run=strategy.metadata['source_run'])


def record_strategy_outcome(strategy, trace, *, root=STRATEGY_ROOT, step=None, exercise_only=False):
    """Verify a tested procedure using a linked, later Observer field readback."""
    from learning.skill_storage.registry import SkillStore

    events = [event['agent_execution'] for event in trace.events if 'agent_execution' in event]
    steps = strategy.metadata['steps']
    if not steps:
        return None
    step = step or steps[-1]
    preparation = step if step['recovery'] == 'verified_preparation' else None
    if preparation:
        from modules.sms.review import VerifiedPreparation, validate_verified_preparation

        def latest(kind, **checks):
            return next((event for event in reversed(events) if event.get('kind') == kind
                         and event.get('stage') == 'audience'
                         and all(event.get(key) == value for key, value in checks.items())), {})

        searched = latest('browser_action', action='search', ok=True, field='include_audience')
        opened = latest('browser_action', action='click', ok=True, field='include_audience', target_part='control')
        if searched and opened:
            opened = next((item for item in reversed(events[:events.index(searched)])
                           if item.get('kind') == 'browser_action' and item.get('action') == 'click'
                           and item.get('field') == 'include_audience' and item.get('ok') is True), {})
        dom = next((item for item in reversed(events[:events.index(opened)])
                    if item.get('kind') == 'browser_action' and item.get('action') == 'dom'
                    and item.get('stage') == 'audience' and item.get('ok') is True), {}) if opened else {}
        observed = latest('sms_audience_selection_observation', checkpoint='after-search')
        refs = [item.get('id') for item in (dom, opened, searched, observed)]
        if all(refs):
            proposal = VerifiedPreparation(dom_ref=refs[0], open_ref=refs[1], search_ref=refs[2], observed_ref=refs[3])
            try:
                validate_verified_preparation(proposal, events, refs)
            except ValueError:
                pass
            else:
                if exercise_only:
                    return {'action_refs': refs[:3], 'readback_ref': refs[3]}
                trace.agent_event('sms_working_strategy_applied', role='observer', status='VERIFIED_PREPARATION',
                                  strategy_sha256=strategy.digest, evidence_refs=refs,
                                  selection_verified=False)
        return None
    if not exercise_only and strategy.metadata.get('status') not in {'VALIDATED_FOR_USE', 'VERIFIED'}:
        return None
    store = SkillStore(root)
    recovery = step['recovery']
    if recovery == 'verified_channel_picker':
        from modules.sms.review import verified_content_procedures

        procedures = verified_content_procedures(events)
        if not procedures:
            return None
        proof = procedures[0]
        if exercise_only:
            return {'action_refs': [ref for ref in proof['evidence_refs'] if ref != proof['readback_ref']],
                    'readback_ref': proof['readback_ref']}
        trace.agent_event('sms_working_strategy_applied', role='observer', status='VERIFIED_CHANNEL_PICKER',
                          strategy_sha256=strategy.digest, evidence_refs=proof['evidence_refs'])
        return None

    if recovery == 'verified_inclusion':
        selection = next((event for event in events if event.get('kind') == 'browser_action'
                          and event.get('stage') == 'audience' and event.get('action') == 'select'
                          and event.get('field') == 'include_audience' and event.get('ok') is True
                          and event.get('attempted') is True), None)
        dismissal = next((event for event in events[events.index(selection) + 1:]
                          if event.get('kind') == 'sms_audience_dismissal_verified'
                          and event.get('selection_verified') is True and event.get('picker_closed') is True), None) if selection else None
        if dismissal:
            if exercise_only:
                return {'action_refs': [selection['id']], 'readback_ref': dismissal['id']}
            trace.agent_event('sms_working_strategy_applied', role='observer', status='VERIFIED_INCLUSION',
                              strategy_sha256=strategy.digest, evidence_refs=[selection['id'], dismissal['id']])
        return None
    executed_action = {'dom_tag': 'select_sms_tag_dom', 'visual_tag': 'click_sms_tag_add',
                       'audience_label': 'select_sms_audience_label',
                       'audience_picker_semantic': 'select_sms_audience_option'}.get(recovery, step['action'])
    observed = False
    attempts = []
    rejection_reason = None
    if recovery == 'shared_sequence':
        executed_action = step['effect']
        position = 0
        action_ref = None
        for event in events:
            if (event.get('kind') != 'browser_action' or event.get('stage') != step['stage']
                    or event.get('role') != 'doer' or event.get('ok') is not True):
                continue
            expected = step['steps'][position]
            if 'browser_' + event['action'] != expected['tool']:
                continue
            if expected['target'] is not None and (event.get('field') != step['field']
                    or event.get('target_part') != expected['target'] or event.get('basis') != step['basis']):
                continue
            if expected['tool'] == executed_action:
                action_ref = event.get('observer_action_ref')
            position += 1
            if position == len(step['steps']):
                break
        if position != len(step['steps']) or not action_ref:
            if exercise_only:
                return None
            loaded = next((i for i, event in enumerate(events)
                           if event.get('kind') == 'sms_working_strategy_loaded'
                           and event.get('strategy_sha256') == strategy.digest), None)
            if loaded is None:
                return None
            stage, field = step['stage'], step['field']
            scoped = [event for event in events[loaded + 1:] if event.get('stage') == stage]
            proof = next((event for event in scoped if event.get('kind') == 'browser_action'
                          and 'browser_' + event.get('action', '') == executed_action
                          and event.get('field') == field and event.get('basis') == step.get('basis')
                          and event.get('attempted') is False and event.get('unsafe') is False
                          and event.get('error')), None)
            if proof is None:
                return None
            attempts = [(events.index(proof), proof)]
            rejection_reason = proof['error']
        else:
            attempts = [(index, event) for index, event in enumerate(events) if event.get('id') == action_ref]
    for index, event in enumerate(events):
        if recovery == 'shared_sequence':
            break
        if event.get('stage') != step['stage'] or event.get('role') != 'doer':
            continue
        if recovery == 'scoped_scroll':
            observed |= (event['kind'] == 'browser_action' and event.get('action') == 'scroll'
                         and event.get('ok') is True and (event.get('scroll_sample') or {}).get('scrolled') is True)
        elif recovery == 'inspect_tag':
            observed |= event['kind'] == 'sms_doer_tag_inspection'
        elif recovery == 'dom_tag':
            observed |= event['kind'] == 'sms_doer_tag_inspection' and event.get('scoped_dom_exact_add') is True
        elif recovery == 'visual_tag':
            observed |= event['kind'] == 'sms_tag_visual_evidence' and event.get('status') == 'CAPTURED'
        elif recovery == 'audience_label':
            observed |= event.get('action') == executed_action and event.get('field') == step['field']
        elif recovery == 'audience_picker_semantic':
            observed |= (event['kind'] == 'sms_audience_picker_binding_attempt' and event.get('approach') == 'semantic'
                         and event.get('status') == 'BOUND')
        else:
            observed |= (event['kind'] == 'sms_doer_approach' and event.get('approach') == recovery
                         and event.get('status') == 'VALID_OBSERVATION')
        if ((observed or recovery == 'verified_action') and event['kind'] in {'sms_task_action', 'sms_task_action_blocked'}
                and event.get('action') == executed_action and event.get('field') == step['field']):
            attempts.append((index, event))
    if not attempts:
        return None
    verified = next((readback for index, action in attempts for readback in events[index + 1:]
                     if action.get('status') == 'EXECUTED' and readback['kind'] == 'sms_task_readback'
                     and readback.get('role') == 'observer' and readback.get('status') == 'VERIFIED'
                     and readback.get('action_ref') == action['id']
                     and readback.get('action') == executed_action
                     and all(readback.get(name) == step[name] for name in ('stage', 'field'))), None)
    state = 'VERIFIED' if verified else 'REJECTED'
    tested = {'state': 'TESTED', 'run_id': trace.run_id, 'strategy_sha256': strategy.digest,
              'action_refs': [event['id'] for _, event in attempts]}
    outcome = {**tested, 'state': state, 'readback_ref': verified['id'] if verified else None,
               **({'reason': rejection_reason} if rejection_reason else {})}
    if exercise_only:
        return {'action_refs': tested['action_refs'], 'readback_ref': verified['id']} if verified else None
    with store.lock():
        path = _strategy_directory(store, strategy.metadata['version']) / 'strategy-journal.jsonl'
        journal = _journal(path)
        if not any(row['state'] == 'LOADED' and row['run_id'] == trace.run_id
                   and row['strategy_sha256'] == strategy.digest for row in journal):
            raise ValueError('SMS_WORKING_STRATEGY_LOAD_NOT_RECORDED')
        if any(row['state'] in {'VERIFIED', 'REJECTED'} and row['run_id'] == trace.run_id for row in journal):
            return None
        if recovery == 'verified_action' and not verified:
            return None
        _write_journal(path, [*journal, tested, outcome])
    trace.agent_event('sms_working_strategy_outcome', role='observer', status=state,
                      version=strategy.metadata['version'], strategy_sha256=strategy.digest,
                      readback_ref=outcome['readback_ref'], reason=rejection_reason)
    return state


def graduation_summary(attempt, *, root=STRATEGY_ROOT):
    """Count original, authorized live Preview receipts for the loaded version."""
    from learning.skill_storage.registry import SkillStore
    from modules.sms.contract import CREATE_URL
    from modules.sms.workflow import STAGES, independent_attempt_claim_path, verified_stage, campaign_login_authorized

    evidence = attempt.get('dashboard_handoff_evidence') or {}
    strategy = evidence.get('loaded_strategy') or {}
    version = strategy.get('version')
    if not version or version == 'baseline':
        return {'state': 'NO_CANDIDATE', 'required': 3, 'verified_runs': 0}
    store = SkillStore(root)
    folder = _strategy_directory(store, version)
    with store.lock():
        receipts = folder / 'live-preview-receipts.json'
        records = json.loads(receipts.read_bytes()) if receipts.exists() else []
        artifact = Path(attempt['artifact_directory'])
        grant = evidence.get('payload_approval') or {}
        readbacks = evidence.get('stage_readbacks') or {}
        proof = evidence.get('attempt_evidence') or {}
        exercises = (evidence.get('guidance_application') or {}).get('exercises', [])
        run_id = attempt.get('run_id')
        independent_id = attempt.get('independent_attempt_id')
        tool_usage = attempt.get('task_doer_usage') or {}
        login_usage = attempt.get('login_doer_usage') or {}
        eligible = (
            run_id and re.fullmatch(r'[a-f0-9]{32}', run_id)
            and artifact.resolve() == (ROOT / 'outputs' / 'human-assisted' / f'login-whatsapp-{run_id}').resolve()
            and independent_id and attempt.get('status') == 'SMS_PREVIEW_VERIFIED'
            and not evidence.get('operator_assisted')
            and attempt.get('cleanup') == 'CLOSED_AND_PROFILE_REMOVED'
            and campaign_login_authorized(attempt) and attempt.get('login_submissions') == 1
            and login_usage.get('provider_responses', 0) > 0 and tool_usage.get('provider_responses', 0) > 0
            and grant.get('accepted') is True and grant.get('independent_attempt_id') == independent_id
            and grant.get('payload_sha256') == attempt['payload_sha256'] and proof.get('sha256')
            and all(stage in readbacks and verified_stage(readbacks[stage]) for stage in STAGES)
            and bool(strategy.get('steps'))
            and {row['step'] for row in exercises} == set(range(len(strategy['steps'])))
        )
        if eligible:
            claim = independent_attempt_claim_path(PRIVATE_STATE, independent_id)
            reservation = json.loads(claim.with_suffix('.reserved').read_bytes())
            mutation = json.loads(claim.read_bytes())
            source = (artifact / 'sms-attempt-evidence.json').read_bytes()
            if (reservation.get('create_url') == CREATE_URL and reservation.get('payload_sha256') == attempt['payload_sha256']
                    and mutation.get('run_id') == run_id and mutation.get('payload_sha256') == attempt['payload_sha256']
                    and hashlib.sha256(source).hexdigest() == proof['sha256']):
                package = json.loads(source)
                events = {row['id']: row for row in package['execution']}
                transitions = [row.get('destination') for row in events.values()
                               if row.get('kind') == 'sms_transition_authorized']
                independent_proof = all(row['readback_ref'] in events and events[row['readback_ref']].get('role') == 'observer'
                                        and all(ref in events for ref in row['action_refs']) for row in exercises)
                if (package['run_id'] == run_id and package['strategy']['sha256'] == strategy['sha256']
                        and not package.get('operator_assisted')
                        and package['guidance_application']['exercises'] == exercises and independent_proof
                        and transitions == ['audience', 'content', 'schedule', 'preview']
                        and not any(row.get('independent_attempt_id') == independent_id or row['run_id'] == run_id
                                    for row in records)):
                    records.append({'run_id': run_id, 'independent_attempt_id': independent_id,
                                    'payload_sha256': attempt['payload_sha256'], 'strategy_sha256': strategy['sha256'],
                                    'skill_sha256': evidence['loaded_skill']['sha256'],
                                    'evidence_sha256': proof['sha256'], 'exercises': exercises})
                    _atomic_write(receipts, json.dumps(records, indent=2).encode('utf-8'))
        matches = [row for row in records if row['strategy_sha256'] == strategy['sha256']
                   and row['payload_sha256'] == attempt['payload_sha256']
                   and row['skill_sha256'] == evidence['loaded_skill']['sha256']]
    return {'state': 'GRADUATION_READY' if len(matches) >= 3 else 'PENDING_LIVE_EVIDENCE',
            'strategy_version': version, 'strategy_sha256': strategy['sha256'],
            'verified_runs': len(matches), 'required': 3, 'run_ids': [row['run_id'] for row in matches]}


def promote_sms_strategy(version, digest, *, approved=False, root=STRATEGY_ROOT):
    """Explicit approval of the exact strategy whose live receipts meet graduation."""
    from learning.skill_storage.registry import SkillStore

    if approved is not True:
        raise PermissionError('SMS graduation requires explicit approval')
    store = SkillStore(root)
    source = _strategy_directory(store, version)
    with store.lock():
        strategy = load_strategy(root=root)
        skill = load_skill(candidates=store.root / 'candidates')
        if strategy.metadata['version'] != version or strategy.digest != digest:
            raise PermissionError('SMS graduation requires the active exact strategy digest')
        if skill.metadata.get('strategy_sha256') == digest:
            return skill.digest
        records = json.loads((source / 'live-preview-receipts.json').read_bytes())
        groups = {}
        for row in records:
            if row['strategy_sha256'] != digest or row['skill_sha256'] != skill.digest:
                continue
            run_id = row['run_id']
            if not re.fullmatch(r'[a-f0-9]{32}', run_id):
                continue
            artifact = ROOT / 'outputs' / 'human-assisted' / f'login-whatsapp-{run_id}'
            sealed = (artifact / 'sms-attempt-evidence.json').read_bytes()
            result = json.loads((artifact / 'sms-result.json').read_bytes())
            if (hashlib.sha256(sealed).hexdigest() != row['evidence_sha256']
                    or result.get('status') != 'SMS_PREVIEW_VERIFIED' or result.get('run_id') != run_id
                    or result.get('cleanup') != 'CLOSED_AND_PROFILE_REMOVED'
                    or result.get('independent_attempt_id') != row['independent_attempt_id']):
                continue
            groups.setdefault(row['payload_sha256'], {})[row['independent_attempt_id']] = row
        group = next((list(rows.values()) for rows in groups.values()
                      if len(rows) >= 3 and len({row['run_id'] for row in rows.values()}) >= 3), None)
        if group is None:
            raise PermissionError('Three fresh live runs with full Observer and procedure evidence are required')
        graduated_steps = [{key: value for key, value in step.items()
                            if key not in {'evidence_refs', 'guidance_state', 'failed_predicate'}}
                           for step in strategy.metadata['steps']]
        prior_steps = skill.metadata.get('graduated_steps', [])
        new_steps = [step for step in graduated_steps if step not in prior_steps]
        text = (skill.content.rstrip() + '\n\n## Graduated procedures\n\n'
                + f'Strategy version: {version}. SHA-256: {digest}.\n\n'
                + 'Verified runs: ' + ', '.join(row['run_id'] for row in group) + '.\n\n'
                + _render_strategy(new_steps).split('\n', 1)[1].strip() + '\n')
        raw = text.encode('utf-8')
        revision = hashlib.sha256(raw).hexdigest()
        target = store.version_path('versions', revision)
        target.mkdir(parents=True, exist_ok=True)
        meta = {'version': revision, 'content_sha256': revision, 'source': 'SMS_LIVE_GRADUATION',
                'explicit_approval': True, 'parent_skill_sha256': skill.digest,
                'strategy_version': version, 'strategy_sha256': digest, 'runs': group,
                'graduated_steps': [*prior_steps, *new_steps]}
        _atomic_write(target / 'SKILL.md', raw)
        _atomic_write(target / 'graduation.json', json.dumps(meta, indent=2).encode('utf-8'))
        _atomic_write(store.root / 'approved-skill.json',
                      json.dumps({'version': revision, 'content_sha256': revision}).encode('utf-8'))
    return revision


def recent_strategy_history(*, root=STRATEGY_ROOT):
    """Supply disposition and provenance without loading unrelated run artifacts."""
    from learning.skill_storage.registry import SkillStore

    store = SkillStore(root)
    pointer = store.root / 'working-strategy.json'
    if not pointer.exists():
        return []
    result = []
    for version in json.loads(pointer.read_bytes())['versions'][-4:]:
        folder = _strategy_directory(store, version)
        provenance = json.loads((folder / 'strategy-provenance.json').read_bytes())
        steps = provenance['steps']
        result.append({'version': version, 'sha256': provenance['content_sha256'],
                       'parent_sha256': provenance['parent_sha256'], 'source_run': provenance['source_run'],
                       'latest_procedure': steps[-1], 'outcomes': [row for row in _journal(folder / 'strategy-journal.jsonl')
                                                                  if row['state'] in {'VERIFIED', 'REJECTED'}][-4:]})
    return result
