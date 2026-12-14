"""Authoritative field outcomes, execution facts and deterministic implementation findings from sealed run evidence.

The Teacher is a model: it can misread compacted evidence (live WhatsApp ``cefbef90``: a preset, verified
Audience exclusion was reported unverified because its procedure was "not exercised"), and it cannot be
relied upon to notice contract violations that code can check exactly (the same run hid three
implementation defects behind a ``MODEL_STRATEGY`` classification). This module derives, without any
model, (1) the Observer's per-stage, per-field outcome, (2) what the Doer actually attempted and what each
attempt established, and (3) findings whose cause is the implementation rather than the Doer's strategy, each
with the confidence its evidence supports. It reads only the chronological trace events and the sealed final
readback; it never touches the browser and never changes a recorded outcome.

One ledger serves SMS, RCS and WhatsApp. A ``LedgerSpec`` names the channel's event kinds; everything else is
shared (the generic browser capabilities log the same ``browser_capability`` rows on every channel).

Confidence of a finding:

- ``proven``: a contract violation established by the evidence alone (an Observer predicate outside the channel
  contract; a verified value read unverified and then verified again with no write in between, so the applied
  value never changed). ``confirmed`` is true only for these, and only these classify a review
  ``CODE_FIX_REQUIRED``.
- ``suspected``: an implementation fault is the most likely cause, but an application-side change cannot be
  excluded (a verified value read unverified after only reads, with no later re-verification).
- ``candidate``: evidence the Teacher must weigh (a required control unrecognized at the stop).
- ``informational``: an observed application-state change, not a defect (a verified value changed together with
  other fields or across a route/document change).
"""

from dataclasses import dataclass

# Read-only browser capabilities: they cannot change an applied field value. Hover reveals concealed controls
# (live cefbef90: hover at event 4915 performed, no value changed); it never commits a value.
READ_ONLY_CAPABILITIES = frozenset({'browser_observe', 'browser_inspect', 'browser_scroll', 'browser_wait',
                                    'browser_screenshot', 'browser_hover'})
# Channel tool internals that only read, bind, wait or record a verification. Every other channel
# operation (dispatches, transitions, composed writes, pickers, popups, operator steps) is a write boundary.
READ_ONLY_OPERATIONS = frozenset({
    'readback', 'browser_dom', 'accessibility', 'tool_started', 'browser_bind', 'browser_wait', 'browser_scroll',
    'ttl_diagnostic', 'schedule_controls_stable', 'schedule_readback_predicates', 'schedule_send_later_verified',
    'schedule_target_refresh', 'failed_predicate', 'picker_state', 'picker_open_verified', 'picker_open_unresolved',
    'visual_mask_check', 'transition_verified', 'verified_composed_field', 'transition_obstruction',
    'transition_obstruction_wait', 'transition_stale_before_dispatch', 'transition_popup_settled',
    'transition_popup_unconfirmed'})
# Events that show the application's own state moved (route/document settling or navigation): a value change
# observed across one of these is not, by itself, evidence of an Observer fault.
APPLICATION_STATE_EVENTS = frozenset({'browser_route_settled'})
APPLICATION_STATE_OPERATIONS = frozenset({'browser_navigation', 'transition_verified'})
FORM_STAGES = ('setup', 'audience', 'content', 'schedule')


@dataclass(frozen=True)
class LedgerSpec:
    """How one channel's trace names its Observer readbacks and write operations."""
    readback_kind: str
    stage_fields: dict                       # stage -> tuple of required contract fields
    operation_kind: str | None = None        # channel operation stream (shared runtime); None for SMS
    observe_tools: tuple = ()                # channel read tools that appear as operations
    write_kinds: frozenset = frozenset()     # extra trace kinds that are write boundaries (SMS dispatch records)
    transition_kinds: frozenset = frozenset()  # trace kinds recording an authorized stage transition

    def kwargs(self):
        return {'readback_kind': self.readback_kind, 'stage_fields': self.stage_fields,
                'operation_kind': self.operation_kind, 'observe_tools': self.observe_tools,
                'write_kinds': self.write_kinds}


def spec_for_channel(channel):
    """The shared-runtime (RCS, WhatsApp) spec from a ``RegularChannel`` profile."""
    return LedgerSpec(readback_kind=channel.kind('stage_readback'),
                      stage_fields={name: tuple(fields) for name, fields in channel.stages.items()},
                      operation_kind=channel.kind('browser_operation'),
                      observe_tools=(channel.tool('observe_rcs'),),
                      transition_kinds=frozenset({channel.kind('transition_dispatched')}))


def sms_spec():
    """SMS logs no channel operation stream: its dispatch records and generic capability writes bound spans."""
    from modules.sms.learning import SMS

    return LedgerSpec(readback_kind='sms_stage_readback',
                      stage_fields={stage: tuple(fields) for stage, fields in SMS.stage_fields().items()},
                      write_kinds=frozenset({'sms_campaign_mutation_dispatched', 'sms_transition_authorized',
                                             'sms_audience_dismissal_dispatched'}),
                      transition_kinds=frozenset({'sms_transition_authorized'}))


def _visible(event):
    """Shared-runtime readbacks say ``visible``; SMS readbacks say ``stage_visible``."""
    if 'visible' in event:
        return event.get('visible') is not False
    return event.get('stage_visible', True) is not False


def _is_write_boundary(event, operation_kind, observe_tools, write_kinds=frozenset()):
    """Where a write may have changed applied values. On the channel runtime every write is preceded by its
    channel operation event (``dispatch``, transitions, composed writes) before its own readback; the
    ``browser_capability`` row is logged only after that readback, so it would misplace the boundary. Without
    a channel operation stream (SMS), any non-read-only capability call and every dispatch record is one."""
    kind = event.get('kind')
    if kind in write_kinds:
        return True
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


def field_outcomes(events, *, readback_kind, stage_fields, operation_kind=None, observe_tools=(),
                   write_kinds=frozenset()):
    """Per stage and contract field: the Observer's final value, the first readback that verified it and
    whether the Doer wrote to that field before it verified (``action_needed`` false: the application
    already showed the approved value, so no procedure was required)."""
    outcomes = {}
    written = set()  # (stage, field) named by a write before its first verification
    first_seen = {}  # (stage, field) -> the value of the first visible readback that carried it
    for event in events:
        kind = event.get('kind')
        if kind == readback_kind:
            stage = event.get('stage')
            if stage not in stage_fields or not _visible(event):
                continue
            rows = outcomes.setdefault(stage, {})
            for name in stage_fields[stage]:
                value = (event.get('fields') or {}).get(name)
                if value is None:
                    continue
                first_seen.setdefault((stage, name), value is True)
                row = rows.setdefault(name, {'final': False, 'verified_ref': None, 'action_needed': None})
                row['final'] = value is True
                if value is True and row['verified_ref'] is None:
                    row['verified_ref'] = event.get('id')
                    # Already correct only when the stage's first reading showed the approved value and nothing
                    # wrote to the field before it. SMS logs a capability row after the readback its write
                    # triggered, so an earlier unverified reading is the reliable sign that an action was needed.
                    row['action_needed'] = (stage, name) in written or not first_seen[(stage, name)]
        elif kind == 'sms_task_readback' and event.get('field') and event.get('stage') in stage_fields:
            written.add((event['stage'], event['field']))  # an executor action that this readback verified
        elif _is_write_boundary(event, operation_kind, observe_tools, write_kinds) or (
                kind == 'browser_capability' and event.get('dispatch_status') in {'DISPATCHED', 'OUTCOME_UNVERIFIED'}):
            field = _write_field(event)
            if field is not None and event.get('stage') in stage_fields:
                written.add((event['stage'], field))
    return outcomes


def _application_change(events, start, stop, operation_kind):
    """Whether the application's own route or document moved between two event positions."""
    for event in events[start:stop]:
        if event.get('kind') in APPLICATION_STATE_EVENTS:
            return True
        if operation_kind and event.get('kind') == operation_kind and event.get('action') in APPLICATION_STATE_OPERATIONS:
            return True
    return False


def deterministic_findings(events, *, readback_kind, stage_fields, operation_kind=None, observe_tools=(),
                           write_kinds=frozenset(), final_readback=None):
    """Implementation defects and application-state changes detectable without a model (see module doc)."""
    findings = []
    outside = set()
    verified_at = {}  # (stage, field) -> (readback id, position, field values) since the last write boundary
    regressions = []  # pending regressions to classify once later evidence is known
    seen = set()
    current_stage = None
    positions = []  # (position, event) of every readback and write boundary, for look-ahead
    for position, event in enumerate(events):
        kind = event.get('kind')
        if kind == readback_kind:
            positions.append((position, event, 'readback'))
            stage = event.get('stage')
            if stage != current_stage:
                verified_at, current_stage = {}, stage
            if stage not in FORM_STAGES or not _visible(event):
                continue
            fields = event.get('fields') or {}
            for name in fields:
                if name not in stage_fields.get(stage, ()) and (stage, name) not in outside:
                    outside.add((stage, name))
                    findings.append({'code': 'OBSERVER_PREDICATE_OUTSIDE_CONTRACT', 'confirmed': True,
                                     'confidence': 'proven', 'defect': True,
                                     'owner': 'observer', 'stage': stage, 'field': name, 'evidence_refs': [event.get('id')],
                                     'detail': (f'The Observer required {name} on {stage}, but the channel contract has '
                                                f'no such field: no Doer action can satisfy it.')})
            for name, value in fields.items():
                key = (stage, name)
                if value is True:
                    # The first verification of the span: later identical readbacks are compacted away.
                    verified_at.setdefault(key, (event.get('id'), position, dict(fields)))
                elif value is False and key in verified_at and key not in seen:
                    seen.add(key)
                    regressions.append((key, verified_at[key], (event.get('id'), position, dict(fields))))
        elif _is_write_boundary(event, operation_kind, observe_tools, write_kinds):
            positions.append((position, event, 'write'))
            verified_at = {}  # a write may legitimately change any value; compare only within read-only spans
    for (stage, name), (good_ref, good_pos, good_fields), (bad_ref, bad_pos, bad_fields) in regressions:
        # Look ahead within the same stage until the next write: a re-verification there proves the applied
        # value never changed (only reads happened), so the unverified read was the Observer's fault.
        reverified = None
        for position, event, role in positions:
            if position <= bad_pos:
                continue
            if role == 'write' or event.get('stage') != stage:
                break
            if _visible(event) and (event.get('fields') or {}).get(name) is True:
                reverified = event.get('id')
                break
        others = sorted(other for other in set(good_fields) & set(bad_fields)
                        if other != name and good_fields[other] != bad_fields[other])
        base = {'owner': 'observer', 'stage': stage, 'field': name}
        if reverified is not None:
            findings.append({**base, 'code': 'VERIFIED_FIELD_REGRESSED_WITHOUT_WRITE', 'confirmed': True,
                             'confidence': 'proven', 'defect': True,
                             'evidence_refs': [good_ref, bad_ref, reverified],
                             'detail': (f'{name} verified, read unverified and verified again with only read-only '
                                        f'operations throughout: the applied value never changed, so the readback or '
                                        f'recognition flickered.')})
        elif others or _application_change(events, good_pos, bad_pos + 1, operation_kind):
            findings.append({**base, 'code': 'VERIFIED_FIELD_CHANGED_WITH_APPLICATION_STATE', 'confirmed': False,
                             'confidence': 'informational', 'defect': False, 'owner': 'application',
                             'evidence_refs': [good_ref, bad_ref], 'changed_with': others,
                             'detail': (f'{name} verified, then read unverified without a write, together with '
                                        + (f'{", ".join(others)} changing' if others else 'a route or document change')
                                        + ': consistent with the application changing state (dependent control, '
                                          'loading or navigation). Re-establish it; not by itself a defect.')})
        else:
            findings.append({**base, 'code': 'VERIFIED_FIELD_REGRESSED_WITHOUT_WRITE', 'confirmed': False,
                             'confidence': 'suspected', 'defect': True,
                             'evidence_refs': [good_ref, bad_ref],
                             'detail': (f'{name} verified, then read unverified with only read-only operations in '
                                        f'between and no other field changing. An applied value should not change '
                                        f'without a write, so a readback or recognition fault is likely; an '
                                        f'asynchronous application change is not excluded.')})
    final = final_readback or {}
    stage = final.get('stage')
    if stage in FORM_STAGES and _visible(final) and final:
        bound: set[str] = set(final.get('bound_controls') or ())
        if final.get('schedule_check'):
            bound.add('schedule')
        if 'bound_controls' in final or bound:
            for name in stage_fields.get(stage, ()):
                if (final.get('fields') or {}).get(name) is False and name not in bound:
                    findings.append({'code': 'REQUIRED_CONTROL_UNRECOGNIZED_AT_STOP', 'confirmed': False,
                                     'confidence': 'candidate', 'defect': None,
                                     'owner': 'recognition', 'stage': stage, 'field': name, 'evidence_refs': [],
                                     'detail': (f'At the stop the Observer recognized no control for {name} on the '
                                                f'visible {stage} page, so the Doer had no owned target for it. Either '
                                                f'the recognizer misses the live control or the Doer never revealed it.')})
    return findings


def has_confirmed(findings):
    """Only proven contract violations classify a review CODE_FIX_REQUIRED."""
    return any(finding.get('confirmed') for finding in findings or ())


def suspected(findings):
    return [finding for finding in findings or () if not finding.get('confirmed') and finding.get('defect')]


# ----- the complete execution ledger --------------------------------------------------------------------

def _approach_outcome(event):
    status = event.get('dispatch_status')
    if status == 'NOT_DISPATCHED' or (event.get('ok') is False and status is None and event.get('code')):
        return 'REFUSED'
    if status == 'OUTCOME_UNVERIFIED':
        return 'UNCERTAIN'
    if event.get('field_verified') is True:
        return 'VERIFIED'
    if event.get('failed_approach') is True or event.get('ok') is False:
        return 'FAILED'
    return 'DISPATCHED'  # an intermediate step (open a picker, type a search) whose field is not yet verified


def preview_outcome(events, spec):
    """The Observer's own Preview readback, kept apart from the stage outcomes (live d7961fc8: campaign_name was
    verified at Setup and unverified at Preview; both are true). Per field VERIFIED, UNRESOLVED (displayed or
    required and not verified) or NOT_DISPLAYED; None when no Preview readback exists. RCS/WhatsApp: the last
    stage readback at stage preview; SMS: its sealed sms_preview_outcome."""
    last = None
    for event in events:
        if event.get('kind') == spec.readback_kind and event.get('stage') == 'preview':
            last = event
        elif event.get('kind') == 'sms_preview_outcome':
            last = event
    if last is None:
        return None
    # Separate Preview predicates, each None when the run predates them: the destination route reached (protected
    # URL check), the page rendered and ready, the campaign identity (exact approved name), then field values.
    reached = next((event for event in reversed(events) if event.get('action') == 'preview_reached'), None) or {}
    if last.get('kind') == 'sms_preview_outcome':
        fields = {**{name: 'NOT_DISPLAYED' for name in last.get('not_displayed') or ()},
                  **{name: 'UNRESOLVED' for name in last.get('unmatched_displayed') or ()}}
        identified = last.get('preview_reached') is True and last.get('page_ready') is not False
        return {'identified': identified, 'verified': last.get('preview_fields_verified') is True,
                'route_reached': last.get('route_reached', True if last.get('preview_reached') else None),
                'page_ready': last.get('page_ready'), 'identity_verified': last.get('campaign_identity_verified'),
                'fields': fields, 'ref': last.get('id')}
    display = last.get('display') or {}
    fields = {name: 'VERIFIED' if value is True else
              'NOT_DISPLAYED' if display.get(name) == 'NOT_DISPLAYED' else 'UNRESOLVED'
              for name, value in (last.get('fields') or {}).items()}
    return {'identified': _visible(last), 'verified': _visible(last) and all(value == 'VERIFIED' for value in fields.values()),
            'route_reached': reached.get('route_reached', True if _visible(last) else None),
            'page_ready': reached.get('page_ready'), 'identity_verified': reached.get('campaign_identity_verified'),
            'fields': fields if _visible(last) else {}, 'ref': last.get('id')}


def build_ledger(events, spec, *, final_readback=None, capture_gaps=(), dispatch_uncertain=None):
    """The complete deterministic ledger of one attempt (all channels). Compact: references, codes and counts."""
    kwargs = spec.kwargs()
    outcomes = field_outcomes(events, **kwargs)
    findings = deterministic_findings(events, final_readback=final_readback, **kwargs)
    regressed = {(row['stage'], row['field']): row for row in findings
                 if row['code'] in {'VERIFIED_FIELD_REGRESSED_WITHOUT_WRITE', 'VERIFIED_FIELD_CHANGED_WITH_APPLICATION_STATE'}}
    approaches, refusals, uncertain, verified_mutations = {}, [], [], []
    dispatched = 0
    for event in events:
        if event.get('kind') != 'browser_capability' or event.get('tool') in READ_ONLY_CAPABILITIES - {'browser_hover'}:
            continue
        if 'dispatch_status' not in event and event.get('ok') is not False:
            continue
        stage, field = event.get('stage'), _write_field(event)
        outcome = _approach_outcome(event)
        label = event.get('approach_label') or event.get('approach') or event.get('tool')
        if outcome == 'REFUSED':
            refusals.append({'stage': stage, 'field': field, 'tool': event.get('tool'), 'code': event.get('code'),
                             'ref': event.get('id')})
        elif outcome == 'UNCERTAIN':
            uncertain.append({'stage': stage, 'field': field, 'tool': event.get('tool'), 'ref': event.get('id')})
        if outcome in {'VERIFIED', 'FAILED', 'DISPATCHED', 'UNCERTAIN'} and event.get('dispatch_status') != 'PERFORMED':
            dispatched += 1
        if outcome == 'VERIFIED':
            verified_mutations.append({'stage': stage, 'field': field, 'ref': event.get('id'), 'approach': label})
        if field is None:
            continue
        row = approaches.setdefault((stage, field), {}).setdefault(label, {
            'dispatched': 0, 'refused': 0, 'verified': False, 'uncertain': False, 'codes': [], 'tools': []})
        if outcome == 'REFUSED':
            row['refused'] += 1
        elif event.get('dispatch_status') != 'PERFORMED':
            row['dispatched'] += 1
        row['verified'] = row['verified'] or outcome == 'VERIFIED'
        row['uncertain'] = row['uncertain'] or outcome == 'UNCERTAIN'
        if event.get('code') and event['code'] not in row['codes']:
            row['codes'] = (row['codes'] + [event['code']])[-4:]
        if event.get('tool') not in row['tools']:
            row['tools'].append(event.get('tool'))
    # Channel composed writes (set_rcs_field and the like) dispatch through the operation stream.
    if spec.operation_kind:
        for event in events:
            if (event.get('kind') == spec.operation_kind and event.get('action') == 'dispatch'
                    and event.get('source') != 'generic_capability' and event.get('field')):
                row = approaches.setdefault((event.get('stage'), event['field']), {}).setdefault(
                    event.get('operation') or 'channel_dispatch',
                    {'dispatched': 0, 'refused': 0, 'verified': False, 'uncertain': False, 'codes': [], 'tools': []})
                row['dispatched'] += 1
                dispatched += 1
    controls, last_read = {}, {}
    for event in events:
        if event.get('kind') == spec.readback_kind and _visible(event) and event.get('stage') in spec.stage_fields:
            last_read[event['stage']] = event
    for stage, event in last_read.items():
        if 'bound_controls' not in event:
            continue
        bound = set(event.get('bound_controls') or ())
        required = spec.stage_fields.get(stage, ())
        controls[stage] = {'recognized': [name for name in required if name in bound],
                           'unrecognized': [name for name in required if name not in bound
                                            and (event.get('fields') or {}).get(name) is not True]}
    fields = {}
    for stage, required in spec.stage_fields.items():
        if not required:
            continue
        for name in required:
            outcome = (outcomes.get(stage) or {}).get(name)
            tried = approaches.get((stage, name), {})
            exercised = sum(row['dispatched'] for row in tried.values())
            if outcome is None:
                status = 'NOT_READ'
            elif outcome['final'] and outcome['verified_ref'] and outcome['action_needed'] is False and not exercised:
                status = 'VERIFIED_WITHOUT_INTERACTION'
            elif outcome['final']:
                status = 'VERIFIED'
            elif outcome['verified_ref']:
                status = 'PREVIOUSLY_VERIFIED'  # verified earlier in the attempt, unverified at the end
            else:
                status = 'UNRESOLVED'
            row = {'status': status, 'verified_ref': (outcome or {}).get('verified_ref'), 'exercised': exercised}
            if (stage, name) in regressed:
                row['regression'] = regressed[(stage, name)]['confidence']
            failed = [label for label, data in tried.items() if data['dispatched'] and not data['verified']]
            if failed:
                row['failed_approaches'] = failed
            fields.setdefault(stage, {})[name] = row
    progression, reached = [], []
    for event in events:
        if event.get('kind') == spec.readback_kind and _visible(event) and event.get('stage') not in reached:
            reached.append(event.get('stage'))
            progression.append({'stage': event.get('stage'), 'first_readback': event.get('id')})
        elif event.get('kind') in spec.transition_kinds or (
                spec.operation_kind and event.get('kind') == spec.operation_kind
                and event.get('action') == 'transition_verified'):
            progression.append({'transition': event.get('destination') or event.get('stage'), 'ref': event.get('id')})
    missing = list(capture_gaps or ())
    for stage, rows in fields.items():
        if stage in reached:
            missing += [f'{stage}.{name}:NOT_READ' for name, row in rows.items() if row['status'] == 'NOT_READ']
    return {
        'version': 2,
        'required_fields': {stage: list(names) for stage, names in spec.stage_fields.items() if names},
        'fields': fields,
        'controls': controls,
        'approaches': [{'stage': stage, 'field': field, 'approach': label, **data}
                       for (stage, field), rows in approaches.items() for label, data in rows.items()],
        'predispatch_refusals': refusals,
        'dispatches': {'count': dispatched, 'uncertain': uncertain,
                       'attempt_uncertain': dispatch_uncertain},
        'verified_mutations': verified_mutations,
        'stage_progression': progression,
        'contradictions': [row for row in findings if row['code'] in {
            'VERIFIED_FIELD_REGRESSED_WITHOUT_WRITE', 'VERIFIED_FIELD_CHANGED_WITH_APPLICATION_STATE'}],
        'findings': findings,
        'confirmed_defects': [row for row in findings if row.get('confirmed')],
        'suspected_defects': suspected(findings),
        'missing_evidence': missing,
        'preview': preview_outcome(events, spec),
    }


def ledger_view(ledger, reverse=None):
    """A compact Teacher view with trace references replaced by packet aliases (``reverse``: id -> alias). A
    reference without an alias is dropped, so the Teacher is never offered an uncitable id."""
    reverse = reverse or {}

    def ref(value):
        return reverse.get(value) if value is not None else None

    def refs(values):
        return [reverse[value] for value in values or () if value in reverse]

    fields = {stage: {name: {**row, 'verified_ref': ref(row.get('verified_ref'))} for name, row in rows.items()}
              for stage, rows in ledger['fields'].items()}
    codes = {}
    for row in ledger['predispatch_refusals']:
        key = f'{row["stage"]}.{row["field"] or "-"}:{row["code"]}'
        codes[key] = codes.get(key, 0) + 1
    return {
        'fields': fields,
        'controls': ledger['controls'],
        'approaches': [{key: value for key, value in row.items() if value not in ([], False, 0) or key in {
            'dispatched', 'verified'}} for row in ledger['approaches']][:30],
        'predispatch_refusals': codes,
        'dispatches': {'count': ledger['dispatches']['count'],
                       'uncertain': [{**row, 'ref': ref(row['ref'])} for row in ledger['dispatches']['uncertain']],
                       'attempt_uncertain': ledger['dispatches']['attempt_uncertain']},
        'stage_progression': [row.get('stage') or ('->' + str(row.get('transition'))) for row in ledger['stage_progression']],
        'missing_evidence': ledger['missing_evidence'][:12],
        **({'preview': {**ledger['preview'], 'ref': ref(ledger['preview'].get('ref'))}} if ledger.get('preview') else {}),
        'findings': [{**row, 'evidence_refs': refs(row.get('evidence_refs'))} for row in ledger['findings']],
    }


# ----- engineering diagnosis for code repair (never a Doer workaround) ------------------------------------

_DIAGNOSES = {
    'OBSERVER_PREDICATE_OUTSIDE_CONTRACT': (
        'Observer stage readback (channel profile field set)',
        'The Observer reads and requires only the fields of the channel contract for the stage.',
        'Remove the field from the stage readback predicates of this channel or scope its detection to the '
        'channel that owns it (compare the RCS TTL leak into WhatsApp fixed in 2e4ba66).'),
    'VERIFIED_FIELD_REGRESSED_WITHOUT_WRITE': (
        'Observer readback or control recognition',
        'An applied, verified value stays verified across read-only operations (observe, inspect, scroll, wait, '
        'hover).',
        'Make the readback independent of viewport and transient overlay state for this field; keep a verified '
        'value until a write or a route/document change (compare the schedule readiness fix in 2e4ba66).'),
    'REQUIRED_CONTROL_UNRECOGNIZED_AT_STOP': (
        'Field recognizer (bound_controls) for the channel',
        'Every required field of a visible stage has a recognized control once its section is revealed.',
        'Capture the live control structure for this field and extend the channel recognizer from that evidence; '
        'do not invent selectors.'),
}


def engineering_diagnosis(findings):
    """A precise code-repair brief for each confirmed or suspected implementation defect."""
    rows = []
    for finding in findings or ():
        if finding.get('defect') is False or finding['code'] not in _DIAGNOSES:
            continue
        if not finding.get('confirmed') and finding.get('confidence') == 'candidate':
            continue
        component, expected, correction = _DIAGNOSES[finding['code']]
        rows.append({'component': component, 'predicate': finding['code'], 'stage': finding.get('stage'),
                     'field': finding.get('field'), 'confidence': finding.get('confidence'),
                     'evidence_refs': finding.get('evidence_refs', []), 'observed': finding.get('detail'),
                     'expected_behavior': expected, 'suggested_correction': correction})
    return rows
