"""SMS channel campaign contract: objective, payload fields, stages and verification.

This describes WHAT the Campaign Doer must achieve. It is not an execution
script; the Doer chooses procedures with the shared browser capabilities.
"""

from browser.capabilities import ChannelContract
from modules.sms.executor import FIELD_PREREQUISITES, STAGES


SMS_CONTRACT = ChannelContract(
    channel='SMS',
    objective=('Create the approved regular SMS campaign from the fixed create route and reach the independently '
               'verified Preview screen with every payload value applied.'),
    stages=(
        ('Setup', tuple(STAGES['setup']), 'campaign name entered and the existing approved tag shown as a chip'),
        ('Audience', tuple(STAGES['audience']),
         'audience mode selected and the approved existing list/segment included; close its popup before advancing'),
        ('Content', tuple(STAGES['content']),
         'channel, sender ID and custom domain selected in that order, then the approved existing template '
         '(name and ID) chosen with its Use action; never create or edit templates'),
        ('Schedule', tuple(STAGES['schedule']),
         'Send later selected, then the approved date and time applied in the tenant timezone (Asia/Kolkata)'),
        ('Preview', (), 'reached only through advance_sms_stage; Observer verifies the summary; stop there'),
    ),
    field_hints={name: ' / '.join(field.labels) for stage in STAGES.values() for name, field in stage.items()},
    verification=('A field counts only when the independent Observer readback reports it true (write results with '
                  'field=..., observe_sms_stage, or advance_sms_stage). Prerequisites: ' + '; '.join(
                      f'{field} after {", ".join(needs)}' for field, needs in FIELD_PREREQUISITES.items()) + '.'),
    boundary=('Only advance_sms_stage presses Next Step or Save and Preview. Never publish, send, activate, '
              'finally schedule, save a draft, finish later, create tags or templates, or change unrelated settings. '
              'Navigation is limited to open_sms_campaign.'),
)
