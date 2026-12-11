"""Operator-supplied procedural knowledge, stored through the existing strategy mechanism.

The operator's patch is applied to the active working strategy exactly as a Teacher patch is: every
new or changed item must cite events of a sealed live run, the complete result passes the same
validation, new procedures start ``untested``, and the version records its provenance (source
``OPERATOR_EVIDENCE_REVISION``, the live run, and digests of the operator's evidence files).

Usage: python -m modules.sms.operator_strategy skills/sms/operator/<patch>.json
(The channel-generic implementation is ``learning.operator_revision``.)
"""

import json
import sys
from pathlib import Path

from learning import operator_revision
from modules.sms import learning

RUNS = operator_revision.RUNS


def sealed_events(run_id, *, runs=RUNS):
    return operator_revision.sealed_events(run_id, learning=learning, runs=runs)


def revise(patch, *, root=None, runs=RUNS):
    """Validate the operator patch against the active strategy and activate it as a new version."""
    return operator_revision.revise(patch, learning=learning, root=root, runs=runs)


if __name__ == '__main__':
    print(json.dumps(revise(json.loads(Path(sys.argv[1]).read_bytes())), indent=2))
