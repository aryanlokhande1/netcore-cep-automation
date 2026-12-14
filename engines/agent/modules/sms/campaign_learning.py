"""SMS binding of the shared procedural learning engine for campaigns on the shared runtime.

Its own seed, store and lineage: nothing is shared with the legacy SMS route (``modules/sms/learning.py``), whose field
and tool names differ. Every procedure starts untested.
"""

import functools
import re
import sys

from app.config import PRIVATE_STATE
from learning import procedural as _engine
from learning.procedural import *  # noqa: F401,F403
from learning.procedural import BROWSER_TOOL_SUMMARY, LearningChannel, StrategyValidationError, _notes  # noqa: F401
from modules.sms.campaign_channel import SKILL_PATH

SHARED_KNOWLEDGE = False                         # its SMS entries use the legacy route's field names
STRATEGY_ROOT = PRIVATE_STATE / 'sms-campaign' / 'strategies'  # redirected by tests
SEED_PATH = SKILL_PATH.with_name('strategy.generic.json')
SEED_RENDERED_PATH = SEED_PATH.with_suffix('.md')
SEED_VERSION = 'sms-campaign-seed-v1'
SEED_SHA256 = 'b27312c40f5efeba11a4eee280a10577501c1d1acb4b73c531b73d1694d1ce54'
TOOL_SUMMARY = {
    'open_sms_campaign': 'entry only: open the fixed approved SMS create route once.',
    'observe_sms': 'current stage readback: which approved values the Observer verifies (DOM or accessibility).',
    'advance_sms': 'the only way to press Next Step / Save and Preview; requires every field of the stage verified.',
    **BROWSER_TOOL_SUMMARY,
    'set_sms_field': 'the field procedure, used first: one call per field enters every approved value and returns '
                      'the Observer readback; if it fails on a field, use the generic tools for that field.',
}


def _stages():
    from modules.sms.campaign_channel import STAGES

    return STAGES


def _prerequisites():
    from modules.sms.campaign_channel import FIELD_PREREQUISITES

    return FIELD_PREREQUISITES


def _contract():
    from modules.sms.campaign_channel import SMS_CONTRACT

    return SMS_CONTRACT


def _load_skill(**_):
    from modules.sms.campaign_channel import load_skill

    return load_skill()


SMS = LearningChannel(
    # Not "SMS" alone: the shared Teacher review takes that name for the legacy route.
    name='SMS campaign', code='SMS', event='sms',
    store_root=lambda: sys.modules[__name__].STRATEGY_ROOT, store_subdir='generic',
    seed_path=SEED_PATH, seed_rendered_path=SEED_RENDERED_PATH, seed_version=SEED_VERSION, seed_sha256=SEED_SHA256,
    entry_tool='open_sms_campaign', observe_tool='observe_sms', advance_tool='advance_sms',
    tool_summary=TOOL_SUMMARY, tool_pattern=re.compile(r'\b(?:browser_[a-z_]+|[a-z]+_sms(?:_[a-z_]+)?)\b'),
    stage_fields=_stages, prerequisites=_prerequisites, contract=_contract,
    readback_kind='sms_stage_readback', transition_kind='sms_transition_dispatched',
    sealed_evidence='sms-attempt-evidence.json', result_file='sms-result.json', load_skill=_load_skill,
    shortcut_tools=frozenset({'set_sms_field'}),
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
