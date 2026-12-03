"""Authoritative field outcomes and deterministic implementation findings from sealed run evidence.

The Teacher is a model: it can misread compacted evidence (live WhatsApp ``cefbef90``: a preset, verified
Audience exclusion was reported unverified because its procedure was "not exercised"), and it cannot be
relied upon to notice contract violations that code can check exactly (the same run hid three
implementation defects behind a ``MODEL_STRATEGY`` classification). This module derives, without any
model, (1) the Observer's per-stage, per-field outcome and (2) findings whose cause is the implementation
rather than the Doer's strategy. It reads only the chronological trace events and the sealed final
readback; it never touches the browser and never changes a recorded outcome.
"""

# Read-only browser capabilities: they cannot change an applied field value.
READ_ONLY_CAPABILITIES = frozenset({'browser_observe', 'browser_inspect', 'browser_scroll', 'browser_wait',
                                    'browser_screenshot'})
# Channel tool internals that only read, bind, wait or record a verification. Every other channel
# operation (dispatches, transitions, composed writes, pickers, popups, operator steps) is a write boundary.
READ_ONLY_OPERATIONS = frozenset({
    'readback', 'browser_dom', 'accessibility', 'tool_started', 'browser_bind', 'browser_wait', 'browser_scroll',
    'ttl_diagnostic', 'schedule_controls_stable', 'schedule_readback_predicates', 'schedule_send_later_verified',
    'schedule_target_refresh', 'failed_predicate', 'picker_state', 'picker_open_verified', 'picker_open_unresolved',
    'visual_mask_check', 'transition_verified', 'verified_composed_field', 'transition_obstruction',
    'transition_obstruction_wait', 'transition_stale_before_dispatch'})
FORM_STAGES = ('setup', 'audience', 'content', 'schedule')


def _is_write_boundary(event, operation_kind, observe_tools):
    """Where a write may have changed applied values. On the channel runtime every write is preceded by its
    channel operation event (``dispatch``, transitions, composed writes) before its own readback; the
    ``browser_capability`` row is logged only after that readback, so it would misplace the boundary. Without
    a channel operation stream (SMS), any non-read-only capability call is a boundary."""
    kind = event.get('kind')
    if operation_kind:
        if kind != operation_kind:
            return False
        action = event.get('action')
        return action not in READ_ONLY_OPERATIONS and action not in observe_tools
    return kind == 'browser_capability' and event.get('tool') not in READ_ONLY_CAPABILITIES


def _write_field(event):
    """The payload field a write names, if any (generic capabilities and composed channel writes)."""
    field = event.get('field')
    if field is None:
        field = (event.get('arguments') or {}).get('field')
    return field


def field_outcomes(events, *, readback_kind, stage_fields, operation_kind=None, observe_tools=()):
    """Per stage and contract field: the Observer's final value, the first readback that verified it and
    whether the Doer wrote to that field before it verified (``action_needed`` false: the application
    already showed the approved value, so no procedure was required)."""
    outcomes = {}
    written = set()  # (stage, field) named by a write before its first verification
    for event in events:
        kind = event.get('kind')
        if kind == readback_kind:
            stage = event.get('stage')
            if stage not in stage_fields or not event.get('visible', True):
                continue
            rows = outcomes.setdefault(stage, {})
            for name in stage_fields[stage]:
                value = (event.get('fields') or {}).get(name)
                if value is None:
                    continue
                row = rows.setdefault(name, {'final': False, 'verified_ref': None, 'action_needed': None})
                row['final'] = value is True
                if value is True and row['verified_ref'] is None:
                    row['verified_ref'] = event.get('id')
                    row['action_needed'] = (stage, name) in written
        elif _is_write_boundary(event, operation_kind, observe_tools):
            field = _write_field(event)
            if field is not None and event.get('stage') in stage_fields:
                written.add((event['stage'], field))
    return outcomes


def deterministic_findings(events, *, readback_kind, stage_fields, operation_kind=None, observe_tools=(),
                           final_readback=None):
    """Implementation defects detectable without a model.

    ``confirmed`` findings are contract violations (an Observer predicate outside the channel contract; an
    applied, verified value that became unverified when only read-only operations ran). A ``candidate``
    names a required field whose control the Observer never recognized at the stop: the cause may be the
    recognizer or a section the Doer did not reveal, so it is evidence for the Teacher, not a verdict.
    """
    findings = []
    outside = set()
    verified_at = {}  # (stage, field) -> readback id where it verified, since the last write boundary
    regressed = set()
    current_stage = None
    for event in events:
        kind = event.get('kind')
        if kind == readback_kind:
            stage = event.get('stage')
            if stage != current_stage:
                verified_at, current_stage = {}, stage
            if stage not in FORM_STAGES or not event.get('visible', True):
                continue
            fields = event.get('fields') or {}
            for name in fields:
                if name not in stage_fields.get(stage, ()) and (stage, name) not in outside:
                    outside.add((stage, name))
                    findings.append({'code': 'OBSERVER_PREDICATE_OUTSIDE_CONTRACT', 'confirmed': True,
                                     'owner': 'observer', 'stage': stage, 'field': name, 'evidence_refs': [event.get('id')],
                                     'detail': (f'The Observer required {name} on {stage}, but the channel contract has '
                                                f'no such field: no Doer action can satisfy it.')})
            for name, value in fields.items():
                key = (stage, name)
                if value is True:
                    # The first verification of the span: later identical readbacks are compacted away.
                    verified_at.setdefault(key, event.get('id'))
                elif value is False and key in verified_at and key not in regressed:
                    regressed.add(key)
                    findings.append({'code': 'VERIFIED_FIELD_REGRESSED_WITHOUT_WRITE', 'confirmed': True,
                                     'owner': 'observer', 'stage': stage, 'field': name,
                                     'evidence_refs': [verified_at[key], event.get('id')],
                                     'detail': (f'{name} verified, then read unverified with only read-only operations '
                                                f'in between: an applied value cannot change without a write, so the '
                                                f'readback or recognition is at fault.')})
        elif _is_write_boundary(event, operation_kind, observe_tools):
            verified_at = {}  # a write may legitimately change any value; compare only within read-only spans
    final = final_readback or {}
    stage = final.get('stage')
    if stage in FORM_STAGES and final.get('visible'):
        bound: set[str] = set(final.get('bound_controls') or ())
        if final.get('schedule_check'):
            bound.add('schedule')
        for name in stage_fields.get(stage, ()):
            if (final.get('fields') or {}).get(name) is False and name not in bound:
                findings.append({'code': 'REQUIRED_CONTROL_UNRECOGNIZED_AT_STOP', 'confirmed': False,
                                 'owner': 'recognition', 'stage': stage, 'field': name, 'evidence_refs': [],
                                 'detail': (f'At the stop the Observer recognized no control for {name} on the visible '
                                            f'{stage} page, so the Doer had no owned target for it. Either the '
                                            f'recognizer misses the live control or the Doer never revealed it.')})
    return findings


def has_confirmed(findings):
    return any(finding.get('confirmed') for finding in findings or ())
