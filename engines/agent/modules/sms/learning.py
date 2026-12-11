"""SMS binding of the shared procedural learning engine (``learning/procedural.py``).

The engine is channel-agnostic; this module supplies the SMS seed, store, tool catalog,
contract and event kinds, and exposes the engine API bound to SMS so existing callers,
strategy versions and hashes are unchanged.
"""

import functools
import re
import sys

from learning import procedural as _engine
from learning.procedural import *  # noqa: F401,F403  (models, constants and channel-free helpers)
from learning.procedural import (  # noqa: F401  (private helpers used by SMS callers and tests)
    BROWSER_TOOL_SUMMARY, LearningChannel, StrategyValidationError, _identity, _located_notes, _notes, _sentences,
)
from modules.sms.skill import SKILL_PATH, STRATEGY_ROOT  # noqa: F401  (STRATEGY_ROOT is redirected by tests)


SEED_PATH = SKILL_PATH.with_name('strategy.generic.json')
SEED_RENDERED_PATH = SKILL_PATH.with_name('strategy.generic.md')
SEED_VERSION = 'generic-seed-v2'
SEED_SHA256 = 'e6b2ffc8c2348631ca0a8eb6d3ae1fd2ab3dc4058a468dcc80af6c0a5df39a6a'
CHANNEL_TOOLS = frozenset({'open_sms_campaign', 'observe_sms_stage', 'advance_sms_stage'})
# One line per registered tool; a test keeps this aligned with the actual catalog.
TOOL_SUMMARY = {
    'open_sms_campaign': 'entry only: open the fixed approved SMS create route once.',
    'observe_sms_stage': 'current stage, bound payload controls and which approved values the Observer verifies.',
    'advance_sms_stage': 'the only way to press Next Step / Save and Preview; requires every field of the stage verified.',
    **BROWSER_TOOL_SUMMARY,
}
READ_ONLY_TOOLS = frozenset({'browser_observe', 'browser_inspect', 'browser_screenshot', 'browser_scroll',
                             'browser_wait', 'observe_sms_stage'})


def _stages():
    from modules.sms.executor import STAGES

    return STAGES


def _prerequisites():
    from modules.sms.executor import FIELD_PREREQUISITES

    return FIELD_PREREQUISITES


def _contract():
    from modules.sms.channel_contract import SMS_CONTRACT

    return SMS_CONTRACT


def _load_skill(**kwargs):
    from modules.sms.skill import load_skill

    return load_skill(**kwargs)


SMS = LearningChannel(
    name='SMS', code='SMS', event='sms',
    store_root=lambda: sys.modules[__name__].STRATEGY_ROOT, store_subdir='generic',
    seed_path=SEED_PATH, seed_rendered_path=SEED_RENDERED_PATH, seed_version=SEED_VERSION, seed_sha256=SEED_SHA256,
    entry_tool='open_sms_campaign', observe_tool='observe_sms_stage', advance_tool='advance_sms_stage',
    tool_summary=TOOL_SUMMARY, tool_pattern=re.compile(r'\b(?:browser_[a-z_]+|[a-z]+_sms_[a-z_]+)\b'),
    stage_fields=_stages, prerequisites=_prerequisites, contract=_contract,
    readback_kind='sms_stage_readback', transition_kind='sms_transition_authorized',
    sealed_evidence='sms-attempt-evidence.json', result_file='sms-result.json', load_skill=_load_skill,
)

for _name in ('apply_revision', '_stage_fields', 'allowed_tools', 'check_text', 'validate_document',
              'validate_revision', 'contract_sentences', 'supported_without_citation', 'render', 'generic_root',
              '_writable', '_version_dir', 'receipt_folder', 'load_seed', 'load_generic_strategy',
              '_skip_quarantined', 'quarantine', 'live_exercises', 'rederive', 'strategy_document',
              '_journal_path', '_append', 'save_revision', 'rollback', 'record_loaded', 'exercises',
              'record_application', 'promote', 'stage_view'):
    globals()[_name] = functools.wraps(getattr(_engine, _name))(
        functools.partial(getattr(_engine, _name), channel=SMS))
del _name

CHANNEL = SMS
