"""Segment binding of the shared procedural learning engine (``learning/procedural.py``).

The segment agent has its own seed, store and journals under ``PRIVATE_STATE/segment/strategies``, and takes no
part in the knowledge base the campaign channels share: what it learns reaches no campaign, and the reverse.
"""
import functools
import hashlib
import re
import sys

from app.config import PRIVATE_STATE, ROOT
from learning import procedural as _engine
from learning.procedural import *  # noqa: F401,F403
from learning.procedural import BROWSER_TOOL_SUMMARY, LearningChannel, StrategyValidationError, _notes  # noqa: F401

SHARED_KNOWLEDGE = False
STRATEGY_ROOT = PRIVATE_STATE / 'segment' / 'strategies'  # redirected by tests
SKILL_FOLDER = ROOT / 'modules' / 'segment' / 'skill'
SEED_PATH = SKILL_FOLDER / 'strategy.seed.json'
SEED_RENDERED_PATH = SKILL_FOLDER / 'strategy.seed.md'
SEED_VERSION = 'segment-generic-seed-v1'
SEED_SHA256 = '266b7c455bc992c212e0b141dee5764a56239968b93092402d9495672fc1d97d'
SAVING_TOOLS = {
    'create_segment_list': 'saves the create form once: creates the list.',
    'upload_segment_csv': 'gives the approved CSV file to the upload page once.',
    'save_upload_options': 'presses NEXT STEP on the upload page once: saves the options, opens the mapping.',
    'submit_segment_upload': 'presses NEXT STEP on the mapping page once: submits the upload.',
}
TOOL_SUMMARY = {
    'open_segment_lists': 'entry only: open the lists page once.',
    'observe_segment': 'what the Observer verifies now, where the page is, and the next step.',
    'advance_segment': 'the moves that save nothing: open the create form, confirm the drawer, NEXT, and DONE.',
    **SAVING_TOOLS,
    **{name: text for name, text in BROWSER_TOOL_SUMMARY.items()
       if name not in ('browser_select', 'browser_screenshot', 'browser_pointer')},
}
TOOL_PATTERN = re.compile(r'\b(?:browser_[a-z_]+|(?:open|observe|advance|create|upload|submit|save)_segment[a-z_]*'
                          r'|save_upload[a-z_]*)\b')


def _stages():
    from modules.segment.contract import stage_fields

    return stage_fields('ANY')


def _prerequisites():
    from modules.segment.contract import PREREQUISITES

    return PREREQUISITES


def _contract():
    from modules.segment.contract import segment_contract

    return segment_contract('ANY')


def load_skill(**_):
    """The stable SKILL.md that ships with the module."""
    raw = (SKILL_FOLDER / 'SKILL.md').read_bytes()
    from learning.skill_storage.backend import SkillSnapshot

    return SkillSnapshot(raw.decode('utf-8'), hashlib.sha256(raw).hexdigest(), {'version': 'segment-skill-v1'}, False)


def no_shared_knowledge():
    from learning.knowledge import KnowledgeStore

    return KnowledgeStore([], base_sha256='0' * 64)


SEGMENT = LearningChannel(
    name='Segment', code='SEGMENT', event='segment',
    store_root=lambda: sys.modules[__name__].STRATEGY_ROOT, store_subdir='generic',
    seed_path=SEED_PATH, seed_rendered_path=SEED_RENDERED_PATH, seed_version=SEED_VERSION, seed_sha256=SEED_SHA256,
    entry_tool='open_segment_lists', observe_tool='observe_segment', advance_tool='advance_segment',
    tool_summary=TOOL_SUMMARY, tool_pattern=TOOL_PATTERN, stage_fields=_stages, prerequisites=_prerequisites,
    contract=_contract, readback_kind='segment_stage_readback', transition_kind='segment_transition_dispatched',
    sealed_evidence='segment-attempt-evidence.json', result_file='segment-result.json', load_skill=load_skill,
    shortcut_tools=frozenset(SAVING_TOOLS),
)

for _name in ('apply_revision', '_stage_fields', 'allowed_tools', 'check_text', 'validate_document',
              'validate_revision', 'contract_sentences', 'supported_without_citation', 'render', 'generic_root',
              '_writable', '_version_dir', 'receipt_folder', 'load_seed', 'load_generic_strategy',
              '_skip_quarantined', 'quarantine', 'live_exercises', 'rederive', 'strategy_document',
              '_journal_path', '_append', 'save_revision', 'rollback', 'record_loaded', 'exercises',
              'record_application', 'promote', 'stage_view'):
    globals()[_name] = functools.wraps(getattr(_engine, _name))(
        functools.partial(getattr(_engine, _name), channel=SEGMENT))
del _name

CHANNEL = SEGMENT
