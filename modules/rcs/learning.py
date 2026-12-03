"""RCS binding of the shared procedural learning engine (``learning/procedural.py``).

RCS keeps its own seed, store, lineage and journals under ``PRIVATE_STATE/rcs/strategies/generic``.
Procedures imported from SMS carry their SMS provenance in the seed and start ``untested``
for RCS; only an RCS Observer readback in a live RCS run can verify them. The historical RCS
approach-store (``modules/rcs/skill.py``) is preserved unchanged as evidence.
"""

import functools
import re
import sys

from app.config import PRIVATE_STATE, ROOT
from learning import procedural as _engine
from learning.procedural import *  # noqa: F401,F403
from learning.procedural import BROWSER_TOOL_SUMMARY, LearningChannel, StrategyValidationError, _notes  # noqa: F401


STRATEGY_ROOT = PRIVATE_STATE / 'rcs' / 'strategies'  # redirected by tests
SEED_PATH = ROOT / 'skills' / 'rcs' / 'strategy.generic.json'
SEED_RENDERED_PATH = SEED_PATH.with_suffix('.md')
SEED_VERSION = 'rcs-generic-seed-v1'
SEED_SHA256 = 'ad4881922acd1b9c94009d91ef0e86b8ac43f65d8ed7aec24ac496c4c1275c33'
TOOL_SUMMARY = {
    'open_rcs_campaign': 'entry only: open the fixed approved RCS create route once.',
    'observe_rcs': 'current stage readback: which approved values the Observer verifies (DOM, accessibility or visual).',
    'advance_rcs': 'the only way to press Next Step / Save and Preview; requires every field of the stage verified.',
    **BROWSER_TOOL_SUMMARY,
    'set_rcs_field': 'optional composed shortcut for one field with Observer readback; if it fails, use the generic tools.',
    'rcs_picker': 'optional picker step (inspect, open, keyboard_open, search, select, dismiss) for an owned picker.',
}


def _stages():
    from modules.rcs.channel_contract import STAGES

    return STAGES


def _prerequisites():
    from modules.rcs.channel_contract import FIELD_PREREQUISITES

    return FIELD_PREREQUISITES


def _contract():
    from modules.rcs.channel_contract import RCS_CONTRACT

    return RCS_CONTRACT


def _load_skill(**_):
    from modules.rcs.skill import load

    return load()[0]


RCS = LearningChannel(
    name='RCS', code='RCS', event='rcs',
    store_root=lambda: sys.modules[__name__].STRATEGY_ROOT, store_subdir='generic',
    seed_path=SEED_PATH, seed_rendered_path=SEED_RENDERED_PATH, seed_version=SEED_VERSION, seed_sha256=SEED_SHA256,
    entry_tool='open_rcs_campaign', observe_tool='observe_rcs', advance_tool='advance_rcs',
    tool_summary=TOOL_SUMMARY, tool_pattern=re.compile(r'\b(?:browser_[a-z_]+|[a-z]+_rcs(?:_[a-z_]+)?|rcs_[a-z_]+)\b'),
    stage_fields=_stages, prerequisites=_prerequisites, contract=_contract,
    readback_kind='rcs_stage_readback', transition_kind='rcs_transition_dispatched',
    sealed_evidence='rcs-attempt-evidence.json', result_file='rcs-result.json', load_skill=_load_skill,
    shortcut_tools=frozenset({'set_rcs_field', 'rcs_picker', 'rcs_pointer'}),
)

for _name in ('apply_revision', '_stage_fields', 'allowed_tools', 'check_text', 'validate_document',
              'validate_revision', 'contract_sentences', 'supported_without_citation', 'render', 'generic_root',
              '_writable', '_version_dir', 'receipt_folder', 'load_seed', 'load_generic_strategy',
              '_skip_quarantined', 'quarantine', 'live_exercises', 'rederive', 'strategy_document',
              '_journal_path', '_append', 'save_revision', 'rollback', 'record_loaded', 'exercises',
              'record_application', 'promote', 'stage_view'):
    globals()[_name] = functools.wraps(getattr(_engine, _name))(
        functools.partial(getattr(_engine, _name), channel=RCS))
del _name

CHANNEL = RCS
