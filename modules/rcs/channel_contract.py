"""RCS channel campaign contract: objective, payload fields, stages and verification.

What the continuous RCS Campaign Doer must achieve, not an execution script. Field names
are the RCS Observer's (``modules/rcs/contract.FIELDS``); the Doer chooses procedures with
the shared browser capabilities and the Observer verifies each result.
"""

from browser.capabilities import ChannelContract
from modules.rcs.contract import FIELDS, STAGE_FIELDS, approved_values

# Fields the Doer may write. TTL is read-only: the Observer verifies the retained default.
READ_ONLY_FIELDS = frozenset({'ttl'})
FIELD_PREREQUISITES = {
    'include': ('audience_type',),
    'exclude': ('audience_type', 'exclude_enabled'),
    'schedule': ('send_later',),
}
STAGES = {stage: tuple(fields) for stage, fields in STAGE_FIELDS.items()}


def unresolved_prerequisites(field, verified):
    return [name for name in FIELD_PREREQUISITES.get(field, ()) if verified.get(name) is not True]


def contract_values(payload):
    """Flat approved values in contract field names (schedule rendered in the tenant zone)."""
    schedule = payload['schedule']
    return {**approved_values(payload), 'send_later': 'Send later',
            'schedule': f'{schedule["date"]} {schedule["time"]} ({schedule["timezone"]})',
            'ttl': 'retain the displayed default (never edit)'}


RCS_CONTRACT = ChannelContract(
    channel='RCS',
    objective=('Create the approved regular RCS campaign from the fixed create route and reach the independently '
               'verified Preview screen with every payload value applied and the default TTL retained.'),
    stages=(
        ('Setup', STAGES['setup'],
         'campaign name entered, the exact approved bot selected, the existing approved tag shown as a chip and '
         'Google Analytics tracking in its approved state'),
        ('Audience', STAGES['audience'],
         'Lists/Segments selected, the approved include list chosen, exclusion enabled and the approved exclude list '
         'chosen; close an owned popup before advancing'),
        ('Content', STAGES['content'],
         'the exact approved existing template selected and its message preview populated; never create or edit templates'),
        ('Schedule', STAGES['schedule'],
         'Send later selected, the approved date and time applied in the tenant timezone, and the default TTL read '
         'back unchanged'),
        ('Preview', (), 'reached only through advance_rcs; the Observer verifies the summary; stop there'),
    ),
    field_hints={name: ' / '.join(field.labels) for name, field in FIELDS.items()},
    verification=('A field counts only when the independent Observer readback reports it true (write results with '
                  'field=..., observe_rcs, or advance_rcs). Prerequisites: ' + '; '.join(
                      f'{field} after {", ".join(needs)}' for field, needs in FIELD_PREREQUISITES.items())
                  + '. TTL is never written; its displayed default is verified.'),
    boundary=('Only advance_rcs presses Next Step or Save and Preview. Never publish, send, activate, launch, '
              'finally schedule, save a draft, finish later, create tags or templates, change TTL or tracking '
              'beyond the payload, or change unrelated settings. Navigation is limited to open_rcs_campaign.'),
)
