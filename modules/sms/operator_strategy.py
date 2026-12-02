"""Operator-supplied procedural knowledge, stored through the existing strategy mechanism.

The operator's patch is applied to the active working strategy exactly as a Teacher patch is: every
new or changed item must cite events of a sealed live run, the complete result passes the same
validation, new procedures start ``untested``, and the version records its provenance (source
``OPERATOR_EVIDENCE_REVISION``, the live run, and digests of the operator's evidence files).

Usage: python -m modules.sms.operator_strategy skills/sms/operator/<patch>.json
"""

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from modules.sms import learning

RUNS = Path('outputs/human-assisted')


def sealed_events(run_id, *, runs=RUNS):
    directory = runs / f'login-whatsapp-{run_id}'
    result = json.loads((directory / 'sms-result.json').read_bytes())
    if result.get('run_id') != run_id or not result.get('payload_sha256'):
        raise ValueError('SMS_OPERATOR_REVISION_RUN_EVIDENCE_INVALID')
    events = json.loads((directory / 'agent-trace.json').read_bytes())['events']
    return {event['id']: event for event in events if event.get('run_id') == run_id}, result['payload_sha256']


def revise(patch, *, root=None, runs=RUNS):
    """Validate the operator patch against the active strategy and activate it as a new version."""
    events, task_digest = sealed_events(patch['source_run'], runs=runs)
    parent = learning.load_generic_strategy(root=root)
    parent_document, parent_statuses = learning.strategy_document(parent, root=root)
    document, origins = learning.apply_revision(parent_document, patch['revision'], patch['retired'])
    try:
        document = learning.validate_revision(document, parent_document, parent_statuses, patch['retired'],
                                              exercises=[], events_by_id=events)
    except learning.StrategyValidationError as error:
        raise learning.StrategyValidationError(str(error), origins.get(error.location, error.location)) from None
    statuses = learning.merge_statuses(parent_document, parent_statuses, [], document)
    cited = sorted({ref for item in patch['revision']['add_procedures'] + patch['revision']['replace_procedures']
                    + patch['revision']['add_notes'] + patch['revision']['replace_notes'] for ref in item['evidence_refs']})
    trace = SimpleNamespace(run_id=patch['source_run'], agent_event=lambda kind, **data: None)
    return learning.save_revision(
        trace, task_digest, document, parent=parent, statuses=statuses,
        review_sha256=hashlib.sha256(json.dumps(patch, sort_keys=True).encode()).hexdigest(),
        evidence_refs=cited, retired=patch['retired'], root=root, source='OPERATOR_EVIDENCE_REVISION',
        extra_provenance={'operator_basis': patch['basis'], 'operator_evidence': patch['operator_evidence'],
                          'operator_patch': patch['revision']})


if __name__ == '__main__':
    print(json.dumps(revise(json.loads(Path(sys.argv[1]).read_bytes())), indent=2))
