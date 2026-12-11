"""Deterministic quality checks of a Teacher review against the evidence ledger, and the Teacher's knowledge context.

The Teacher is a model; the ledger is computed without one. A review that contradicts the ledger is rejected
with a located error and returned to the Teacher for correction (the existing bounded correction loop), so no
separate model evaluator is needed. Checks are conservative: they reject only claims the ledger disproves.
"""

import re

from learning.evidence_ledger import engineering_diagnosis
from learning.procedural import IMPLEMENTATION_ROOT_CAUSES

VERIFIED = frozenset({'VERIFIED', 'VERIFIED_WITHOUT_INTERACTION'})
READ_TOOLS = re.compile(r'^(browser_observe|browser_inspect|browser_screenshot|browser_wait|observe_[a-z_]+|'
                        r'[a-z]+_observe[a-z_]*)$')
# A claim that a field is not verified (or failed to apply).
UNVERIFIED_CLAIM = re.compile(r'\b(unverified|not verified|never verified|remained unresolved|unresolved|'
                              r'failed to (?:verify|select|apply|set)|could not (?:verify|select|apply|set)|'
                              r'did not (?:verify|select|apply)|was not (?:selected|applied|set)|not (?:selected|applied))\b',
                              re.I)


PREVIEW_CLAIM = re.compile(r'\bpreview\b', re.I)  # a finding about the Preview page


class TeacherCheckError(ValueError):
    def __init__(self, code, location=None):
        super().__init__(code)
        self.location = location


def _field_rows(ledger):
    rows = {}
    for stage, fields in (ledger or {}).get('fields', {}).items():
        for name, row in fields.items():
            rows.setdefault(name, []).append((stage, row))
    return rows


def _mentioned(finding, names):
    if finding.get('field'):
        return [finding['field']] if finding['field'] in names else []
    text = finding.get('summary') or ''
    return [name for name in names if re.search(rf'(?<![\w-]){re.escape(name)}(?![\w-])', text)]


def check_review(data, *, ledger, findings, failure, parent_statuses=None):
    """Raise TeacherCheckError when the review contradicts established facts. ``data`` is the citation-resolved
    review dict."""
    if not ledger:
        return
    rows = _field_rows(ledger)
    final = {name: all(row['status'] in VERIFIED for _stage, row in items) and not any(
        row.get('regression') for _stage, row in items) for name, items in rows.items()}
    ever = {name: any(row['status'] in VERIFIED or row['status'] == 'PREVIOUSLY_VERIFIED' or row.get('verified_ref')
                      for _stage, row in items) for name, items in rows.items()}
    preview_read = ledger.get('preview') or None  # None: no Preview readback; stage outcomes then apply
    preview = (preview_read or {}).get('fields') or {}
    for index, finding in enumerate(data.get('observed_failures') or ()):
        # A claim about Preview is judged by the Preview readback, not by the stage outcomes (live d7961fc8: the
        # true claim "Preview did not verify campaign_name" was rejected because Setup had verified it).
        about_preview = bool(preview_read) and bool(PREVIEW_CLAIM.search(finding.get('summary') or ''))
        for name in _mentioned(finding, set(rows) | set(preview)):
            verified = preview.get(name) == 'VERIFIED' if about_preview else final.get(name)
            if verified and UNVERIFIED_CLAIM.search(finding.get('summary') or ''):
                source = 'Preview readback (execution_ledger.preview)' if about_preview else 'Observer readback (observer_field_outcomes)'
                raise TeacherCheckError('TEACHER_FAILURE_CONTRADICTS_OBSERVER',
                                        f'observed_failures[{index}]: {name} has a final verified {source}; '
                                        f'not exercised is not unverified')
    for index, finding in enumerate(data.get('verified_successes') or ()):
        named = [finding['field']] if finding.get('field') in rows else []
        for name in named:
            if not ever[name]:
                raise TeacherCheckError('TEACHER_SUCCESS_CONTRADICTS_OBSERVER',
                                        f'verified_successes[{index}]: the Observer never verified {name}')
    defects = data.get('capability_defects') or ()
    for finding in (row for row in findings or () if row.get('confirmed')):
        covered = any(row.get('field') == finding.get('field') or finding['code'] in (row.get('summary') or '')
                      or (finding.get('field') and re.search(rf'\b{re.escape(finding["field"])}\b', row.get('summary') or ''))
                      for row in defects)
        if not covered:
            raise TeacherCheckError('TEACHER_OMITTED_CONFIRMED_DEFECT',
                                    f'capability_defects: report {finding["code"]} for {finding.get("stage")}.'
                                    f'{finding.get("field")} citing its evidence_refs')
    cause = data.get('root_cause')
    uncertain = bool((ledger.get('dispatches') or {}).get('uncertain')) or bool(
        (ledger.get('dispatches') or {}).get('attempt_uncertain'))
    if cause == 'UNCERTAIN_PERSISTENCE' and not uncertain:
        raise TeacherCheckError('TEACHER_ROOT_CAUSE_WITHOUT_UNCERTAIN_DISPATCH', 'root_cause')
    if cause == 'AUTHORIZATION_SECURITY' and (failure or {}).get('owner') not in {
            'authorization', 'authentication', 'security'}:
        raise TeacherCheckError('TEACHER_ROOT_CAUSE_CONTRADICTS_FAILURE_OWNER', 'root_cause')
    if cause in IMPLEMENTATION_ROOT_CAUSES and data.get('classification') in {'MODEL_STRATEGY', 'NO_CHANGE'}:
        raise TeacherCheckError('TEACHER_ROOT_CAUSE_CLASSIFICATION_MISMATCH',
                                'classification: an implementation root cause is CODE_FIX_REQUIRED or '
                                'ORCHESTRATION_DEFECT, not a strategy change')
    # Preview is read-only: when every stage field verified and the identified Preview did not, no Doer step can
    # change the outcome (live d7961fc8: a rejected review classified this MODEL_STRATEGY and proposed an
    # unsupported overlay note). It is an Observer/evidence question, never a strategy change.
    if (preview_read and preview_read.get('identified') and not preview_read.get('verified') and rows
            and all(row['status'] in VERIFIED for items in rows.values() for _stage, row in items)
            and data.get('classification') == 'MODEL_STRATEGY'):
        raise TeacherCheckError('TEACHER_PREVIEW_VERIFICATION_IS_NOT_STRATEGY',
                                'classification: every stage field verified and the identified Preview did not; '
                                'Preview is read-only, so this is CODE_FIX_REQUIRED (Observer) or UI_EVIDENCE_GAP')
    revision = data.get('revision') or {}
    statuses = parent_statuses or {}
    failed = {(row['field'], row['approach']) for row in ledger.get('approaches', ())
              if row['dispatched'] and not row['verified']}
    for key in ('add_procedures', 'replace_procedures'):
        for index, procedure in enumerate(revision.get(key) or ()):
            location = f'revision.{key}[{index}] {procedure.get("id")}'
            if (key == 'replace_procedures' and statuses.get(procedure.get('id'), {}).get('status') == 'verified'
                    and all(READ_TOOLS.match(step.get('tool') or '') for step in procedure.get('steps') or ())):
                raise TeacherCheckError('TEACHER_GENERIC_ADVICE_REPLACES_VERIFIED_PROCEDURE', location)
            if key == 'add_procedures' and (procedure.get('field'), procedure.get('id')) in failed:
                raise TeacherCheckError('TEACHER_REPEATS_EXHAUSTED_APPROACH', location)


def teacher_context(ledger, store, *, channel, failure, findings):
    """The Teacher's knowledge context: entries in scope of the failure and the unresolved fields, matching
    defect signatures, the engineering diagnosis of implementation findings and the success facts."""
    from learning import knowledge

    context = {}
    unresolved = [(stage, name) for stage, rows in (ledger or {}).get('fields', {}).items()
                  for name, row in rows.items() if row['status'] in {'UNRESOLVED', 'PREVIOUSLY_VERIFIED'}]
    if store is not None:
        stages = {stage for stage, _name in unresolved} | ({failure.get('stage')} if (failure or {}).get('stage') else set())
        codes = {str((failure or {}).get('code') or '')} | {row['code'] for row in findings or ()}
        # Channel-prefixed codes (RCS_TARGET_OBSTRUCTED) match their generic entries (TARGET_OBSTRUCTED).
        codes |= {code.split('_', 1)[1] for code in codes if code.split('_', 1)[0] in {'SMS', 'RCS', 'WHATSAPP'}}
        entries = knowledge.retrieve(store, channel=channel, stages=stages, fields=[name for _stage, name in unresolved],
                                     codes=codes, audience='teacher', limit=10, require_scope=False)
        context['knowledge'] = knowledge.teacher_view(entries, channel)
        context['knowledge_provenance'] = store.provenance()
        signatures = knowledge.known_signatures(store, findings, channel)
        if signatures:
            context['known_defect_signatures'] = signatures
    diagnosis = engineering_diagnosis(findings)
    if diagnosis:
        context['engineering_diagnosis'] = diagnosis
    if ledger:
        from learning.knowledge import success_observations

        facts = success_observations(ledger)
        if any(facts.values()):
            context['success_observations'] = facts
    return context
