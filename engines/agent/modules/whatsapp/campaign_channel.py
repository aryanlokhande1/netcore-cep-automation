"""WhatsApp campaign channel on the shared continuous regular-campaign runtime (``modules/rcs``).

One continuous WhatsApp Campaign Doer per iteration drives Setup, Audience, Content, Schedule and
Preview with the shared generic browser capabilities (``browser/capabilities.py``); the independent
Observer verifies every field and stage transition; after owned cleanup the shared Teacher updates the
WhatsApp working strategy, which the next Doer loads automatically. The legacy page-by-page WhatsApp
graphs (``modules/whatsapp/workflow.py``) remain for their separately authorized diagnostic and draft
routes; this module does not use them.
"""

import json

from browser.capabilities import ChannelContract
from learning.skill_storage.backend import SkillSnapshot
from modules.rcs.channel_profile import RegularChannel
from modules.whatsapp import campaign_contract as contract

SKILL_PATH = contract.ROOT / 'skills' / 'whatsapp' / 'campaign' / 'SKILL.md'
STAGES = {stage: tuple(name for name, spec in contract.FIELDS.items() if spec.stage == stage)
          for stage in ('setup', 'audience', 'content', 'schedule', 'preview')}

WHATSAPP_CONTRACT = ChannelContract(
    channel='WhatsApp',
    objective=('Create the approved regular WhatsApp campaign from the fixed create route and reach the '
               'independently identified Preview screen with every payload value applied and verified.'),
    stages=(
        ('Setup', STAGES['setup'],
         'campaign name entered, the exact approved WABA selected, then the exact approved Business number '
         '(its options depend on the selected WABA), the existing approved tag shown as a chip and Google '
         'Analytics tracking in its approved state'),
        ('Audience', STAGES['audience'],
         'Lists/Segments selected, the approved include list chosen, exclusion enabled and the approved exclude '
         'list chosen; close an owned popup before advancing'),
        ('Content', STAGES['content'],
         'the exact approved existing template selected and its rendered preview populated; never create or edit '
         'templates'),
        ('Schedule', STAGES['schedule'],
         'Send later selected, the approved date and time applied in the tenant timezone, and Frequency cap and '
         'Contact limit in their approved states'),
        ('Preview', (), 'reached only through advance_whatsapp; the Observer identifies Preview and checks the '
                        'displayed values; stop there'),
    ),
    field_hints={name: ' / '.join(field.labels) for name, field in contract.FIELDS.items()},
    verification=('A field counts only when the independent Observer readback reports it true (write results with '
                  'field=..., observe_whatsapp, or advance_whatsapp). Prerequisites: ' + '; '.join(
                      f'{field} after {", ".join(needs)}' for field, needs in contract.FIELD_PREREQUISITES.items())
                  + '. Reaching Preview and verifying its displayed values are recorded separately.'),
    boundary=('Only advance_whatsapp presses Next Step or Save and Preview. Never click Save & Publish, publish, '
              'send, send test, activate, launch, finish later or save a draft; never create tags or templates or '
              'change unrelated settings. Navigation is limited to open_whatsapp_campaign.'),
)


def load_skill():
    raw = SKILL_PATH.read_bytes()
    import hashlib

    return SkillSnapshot(raw.decode('utf-8'), hashlib.sha256(raw).hexdigest(),
                         {'version': 'whatsapp-campaign-skill-v1'}, approved=False)


WABA_NOTE = '- After the WABA changes, observe again before Business number: its options depend on the WABA.\n'


WORKING_METHOD = (
    'Working method:\n'
    '- Start with open_whatsapp_campaign once. observe_whatsapp reports the stage and which payload fields '
    'currently verify. Work on the earliest unverified field whose prerequisites are verified.\n'
    '- For each field, call set_whatsapp_field(field) first. It is the proven procedure the deterministic script '
    'uses: it enters the approved text, sets a switch or radio, or opens the field\'s own picker, searches and clicks '
    'the exact approved option (every value, when the field has several), closes the panel with Escape and returns '
    'the independent Observer readback. One call per field; the result\'s execution_state.next names the next one. '
    'If it fails, read its code and last_unresolved_failure and continue that field with the generic tools below; '
    'do not call it again unchanged on the same field.\n'
    '- Discover the real page with browser_observe (mode=dom for rendered controls, overlays, dropdown panels, '
    'chips, menus and calendars; mode=accessibility for the AX tree; query=<text>; within=<ref>). owned_targets '
    'list the refs a field write may target now and target_conditions name what its other parts await. Use '
    'browser_inspect on a ref for subtree, options, chips, entered text, errors and obstruction.\n'
    '- Interact with browser_click, browser_type (fill replaces; type sends keystrokes), browser_select, '
    'browser_hover, browser_key, browser_scroll and browser_wait. Typed text must be an approved value or part '
    'of one. Pass field=<payload field> and approach=<procedure id or short label> on every action aimed at a '
    'field: the result carries the Observer readback. A click or typed search text is not a selected value.\n'
    + WABA_NOTE +
    '- When every field of a stage verifies, close any open popup and call advance_whatsapp; it is the only '
    'way to press Next Step or Save and Preview and it stops at Preview. advance_whatsapp already waits a '
    'bounded time for a covering application overlay to go. If it returns WHATSAPP_NEXT_STEP_OBSTRUCTED '
    '(nothing was dispatched), read transition_obstruction, inspect the cover with browser_observe, dismiss an '
    'ordinary application popup with its own close control or browser_key Escape, or browser_wait, then call '
    'advance_whatsapp again. Never interact with authentication or security frames.\n\n'
    'A picker or autocomplete panel left open covers other controls and Next Step: close it (Escape on the field, or '
    'its own close control) once its values verify. advance_whatsapp also closes an open picker of the stage, checking '
    'its selection is unchanged, before it presses Next Step.\n\n'
    'Recovery: after a failed or ineffective action, read fresh DOM or accessibility evidence and choose a '
    'genuinely different method (another control or part of the widget, keyboard instead of pointer, '
    'search-then-select, scroll an overlay). Never repeat an identical operation that had no effect. Stop on any '
    'terminal result and on uncertain writes.\n'
)


def doer_prompt(attempt, name='WhatsApp', method=WORKING_METHOD):
    return (
        f'You are the autonomous {name} Campaign Doer. One continuous session takes the approved campaign from '
        'the verified Netcore dashboard to the Preview screen. The payload defines WHAT to achieve; you decide HOW '
        'using the browser tools. An independent Observer verifies results.\n\n'
        + attempt.channel.contract.render(attempt.channel.contract_values(attempt.payload)) + '\n\n' + method +
        '\nApproved payload: ' + json.dumps(attempt.payload) + f'\n\n{name} SKILL.md:\n' + attempt.skill.content
        + '\n\nWorking strategy.md (apply eligible matching procedures):\n' + attempt.strategy.content
        + ('\n\nShared Netcore campaign knowledge (KNOWLEDGE.md):\n' + attempt.knowledge
           if getattr(attempt, 'knowledge', '') else '')
    )


def _state():
    from modules.whatsapp import campaign_workflow

    return campaign_workflow.STATE


def _learning():
    from modules.whatsapp import campaign_learning

    return campaign_learning


class _LearningProxy:
    """Resolve the learning binding at use (it imports this module for its contract)."""

    def __getattr__(self, name):
        return getattr(_learning(), name)


WHATSAPP = RegularChannel(
    name='WhatsApp', code='WHATSAPP', slug='whatsapp', fields=contract.FIELDS, route=contract.ROUTE,
    campaign_route=contract.campaign_route, approved_values=contract.approved_values,
    setup_anchor=('campaign_name',),  # live d51093cd: the WABA mat-select exposed no accessible label
    # Preview identity needs the exact campaign name; every other displayed value must match and an
    # undisplayed one keeps its earlier independent stage readback (SMS live 37642105 principle).
    preview_required=('campaign_name',),
    preview_optional=tuple(name for name in contract.FIELDS if name != 'campaign_name') + ('timezone',),
    prerequisites=contract.FIELD_PREREQUISITES, summary_labels=contract.SUMMARY_LABELS,
    preview_headings=('Campaign details', 'WhatsApp Campaign Preview', 'WhatsApp Preview'),
    ttl=False, shortcuts=False, preview_name_scope=True,
    tool_names={'open_rcs_campaign': 'open_whatsapp_campaign', 'observe_rcs': 'observe_whatsapp',
                'advance_rcs': 'advance_whatsapp',
                'set_rcs_field': 'set_whatsapp_field'},
    state_root=_state, learning=_LearningProxy(), contract=WHATSAPP_CONTRACT,
    contract_values=contract.contract_values, load_payload=contract.load_payload,
    approved_digest=contract.APPROVED_DIGEST, renewal_from=contract.SCHEDULE_RENEWAL_FROM,
    load_skill=load_skill, doer_prompt=doer_prompt, handoff_command='whatsapp-campaign',
)
