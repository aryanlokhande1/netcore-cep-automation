"""Operator-supplied strategy revisions for any channel, through the existing versioned strategy mechanism.

The operator's patch (``skills/<channel>/operator/*.json``) is applied to the channel's active working strategy
exactly as a Teacher patch is: every new or changed item must cite events of a sealed live run of that channel,
the complete result passes the same validation, new or changed procedures start ``untested`` (a contract-aligned
procedure keeps its status, see ``learning.procedural.contract_aligned``), and the version records its provenance
(source ``OPERATOR_EVIDENCE_REVISION``, the live run, and the operator's basis and evidence). Earlier versions
stay on disk; ``rollback`` restores the parent.

    python -m learning.operator_revision skills/<channel>/operator/<patch>.json
"""

import hashlib
import importlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

RUNS = Path('outputs/human-assisted')
BINDINGS = {'sms': 'modules.sms.learning', 'rcs': 'modules.rcs.learning',
            'whatsapp': 'modules.whatsapp.campaign_learning'}


def binding(channel):
    return importlib.import_module(BINDINGS[channel])


def sealed_events(run_id, *, learning, runs=RUNS):
    """Events of the sealed run (the retained folder prefix is ``login-whatsapp-`` for every channel)."""
    directory = Path(runs) / f'login-whatsapp-{run_id}'
    result = json.loads((directory / learning.CHANNEL.result_file).read_bytes())
    if result.get('run_id') != run_id or not result.get('payload_sha256'):
        raise ValueError(f'{learning.CHANNEL.code}_OPERATOR_REVISION_RUN_EVIDENCE_INVALID')
    events = json.loads((directory / 'agent-trace.json').read_bytes())['events']
    return {event['id']: event for event in events if event.get('run_id') == run_id}, result['payload_sha256']


def revise(patch, *, learning=None, root=None, runs=RUNS):
    """Validate the operator patch against the active strategy and activate it as a new version."""
    learning = learning or binding(patch.get('channel', 'sms'))
    events, task_digest = sealed_events(patch['source_run'], learning=learning, runs=runs)
    parent = learning.load_generic_strategy(root=root)
    parent_document, parent_statuses = learning.strategy_document(parent, root=root)
    document, origins = learning.apply_revision(parent_document, patch['revision'], patch['retired'])
    try:
        document = learning.validate_revision(document, parent_document, parent_statuses, patch['retired'],
                                              exercises=[], events_by_id=events)
    except learning.StrategyValidationError as error:
        raise learning.StrategyValidationError(str(error), origins.get(error.location, error.location)) from None
    statuses = learning.merge_statuses(parent_document, parent_statuses, [], document, channel=learning.CHANNEL)
    revision = patch['revision']
    cited = sorted({ref for item in revision['add_procedures'] + revision['replace_procedures']
                    + revision['add_notes'] + revision['replace_notes'] for ref in item['evidence_refs']}
                   | set(patch.get('evidence_refs') or ()))
    if any(ref not in events for ref in patch.get('evidence_refs') or ()):
        raise ValueError(f'{learning.CHANNEL.code}_OPERATOR_REVISION_EVIDENCE_NOT_IN_RUN')
    trace = SimpleNamespace(run_id=patch['source_run'], agent_event=lambda kind, **data: None)
    return learning.save_revision(
        trace, task_digest, document, parent=parent, statuses=statuses,
        review_sha256=hashlib.sha256(json.dumps(patch, sort_keys=True).encode()).hexdigest(),
        evidence_refs=cited, retired=patch['retired'], root=root, source='OPERATOR_EVIDENCE_REVISION',
        extra_provenance={'operator_basis': patch['basis'], 'operator_evidence': patch['operator_evidence'],
                          'operator_patch': revision})


if __name__ == '__main__':
    print(json.dumps(revise(json.loads(Path(sys.argv[1]).read_bytes())), indent=2))
