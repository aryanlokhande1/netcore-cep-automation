"""WhatsApp binding of the shared procedural learning engine (``learning/procedural.py``).

WhatsApp keeps its own seed, store, lineage and journals under ``PRIVATE_STATE/whatsapp/strategies/generic``
(separate from the legacy V2 state in ``PRIVATE_STATE/whatsapp-v2``). Seed procedures are adapted from the
RCS seed (itself derived from live-verified SMS procedures) plus WhatsApp SKILL.md knowledge (WABA before
Business number); every procedure starts ``untested`` for WhatsApp until a WhatsApp Observer readback in a
live WhatsApp run verifies it. The Teacher updates this lineage; the next Doer loads its latest validated
version automatically.
"""

import functools
import re
import sys

from app.config import PRIVATE_STATE, ROOT
from learning import procedural as _engine
from learning.procedural import *  # noqa: F401,F403
from learning.procedural import BROWSER_TOOL_SUMMARY, LearningChannel, StrategyValidationError, _notes  # noqa: F401

STRATEGY_ROOT = PRIVATE_STATE / 'whatsapp' / 'strategies'  # redirected by tests
SEED_PATH = ROOT / 'skills' / 'whatsapp' / 'campaign' / 'strategy.generic.json'
SEED_RENDERED_PATH = SEED_PATH.with_suffix('.md')
SEED_VERSION = 'whatsapp-generic-seed-v1'
SEED_SHA256 = '304af590a2e5199cb357781387f9b8591d1b8fac505428568f9565eb95125249'
TOOL_SUMMARY = {
    'open_whatsapp_campaign': 'entry only: open the fixed approved WhatsApp create route once.',
    'observe_whatsapp': 'current stage readback: which approved values the Observer verifies (DOM or accessibility).',
    'advance_whatsapp': 'the only way to press Next Step / Save and Preview; requires every field of the stage verified.',
    **BROWSER_TOOL_SUMMARY,
    'set_whatsapp_field': 'the field procedure, used first: one call per field enters every approved value and returns '
                      'the Observer readback; if it fails on a field, use the generic tools for that field.',
}


def _stages():
    from modules.whatsapp.campaign_channel import WHATSAPP

    return WHATSAPP.stages


def _prerequisites():
    from modules.whatsapp.campaign_contract import FIELD_PREREQUISITES

    return FIELD_PREREQUISITES


def _contract():
    from modules.whatsapp.campaign_channel import WHATSAPP_CONTRACT

    return WHATSAPP_CONTRACT


def _load_skill(**_):
    from modules.whatsapp.campaign_channel import load_skill

    return load_skill()


WHATSAPP = LearningChannel(
    name='WhatsApp', code='WHATSAPP', event='whatsapp',
    store_root=lambda: sys.modules[__name__].STRATEGY_ROOT, store_subdir='generic',
    seed_path=SEED_PATH, seed_rendered_path=SEED_RENDERED_PATH, seed_version=SEED_VERSION, seed_sha256=SEED_SHA256,
    entry_tool='open_whatsapp_campaign', observe_tool='observe_whatsapp', advance_tool='advance_whatsapp',
    tool_summary=TOOL_SUMMARY, tool_pattern=re.compile(r'\b(?:browser_[a-z_]+|[a-z]+_whatsapp(?:_[a-z_]+)?)\b'),
    stage_fields=_stages, prerequisites=_prerequisites, contract=_contract,
    readback_kind='whatsapp_stage_readback', transition_kind='whatsapp_transition_dispatched',
    sealed_evidence='whatsapp-attempt-evidence.json', result_file='whatsapp-result.json', load_skill=_load_skill,
    shortcut_tools=frozenset({'set_whatsapp_field'}),
)

for _name in ('apply_revision', '_stage_fields', 'allowed_tools', 'check_text', 'validate_document',
              'validate_revision', 'contract_sentences', 'supported_without_citation', 'render', 'generic_root',
              '_writable', '_version_dir', 'receipt_folder', 'load_seed', 'load_generic_strategy',
              '_skip_quarantined', 'quarantine', 'live_exercises', 'rederive', 'strategy_document',
              '_journal_path', '_append', 'save_revision', 'rollback', 'record_loaded', 'exercises',
              'record_application', 'promote', 'stage_view'):
    globals()[_name] = functools.wraps(getattr(_engine, _name))(
        functools.partial(getattr(_engine, _name), channel=WHATSAPP))
del _name

CHANNEL = WHATSAPP
