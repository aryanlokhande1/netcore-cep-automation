"""SMS campaigns on the shared regular-campaign runtime (``modules/rcs``), like RCS and WhatsApp.

Any payload the automation API accepts, granted by its own SHA-256. The legacy SMS route (``modules/sms/workflow.py``)
is bound to fixed historical campaigns and stays as it is; this module does not use it, nor its state or strategies.
"""
import hashlib
from pathlib import Path

from app.config import PRIVATE_STATE, ConfigurationError
from browser.capabilities import ChannelContract
from learning.skill_storage.backend import SkillSnapshot
from modules.rcs.channel_profile import RegularChannel
from modules.rcs.contract import FIELDS as RCS_FIELDS, Field, tenant_route
from modules.sms.contract import CREATE_URL
from modules.whatsapp.campaign_contract import SHARED_PREVIEW_PATH
from modules.whatsapp.destination import campaign_step_route
from urllib.parse import parse_qs, urlsplit

STATE = PRIVATE_STATE / 'sms-campaign'           # attempts, claims, locks (redirected by tests)
SKILL_PATH = Path(__file__).with_name('campaign_skill') / 'SKILL.md'

FIELDS = {
    'campaign_name': RCS_FIELDS['campaign_name'],
    'tags': RCS_FIELDS['tags'],
    'google_analytics_tracking': RCS_FIELDS['google_analytics_tracking'],
    # Live (SKILL.md of the legacy route): the radio is "Segments/Lists".
    'audience_type': Field('audience', 'radio', ('Segments/Lists', 'Segments / Lists', 'Lists/Segments',
                                                 'Lists / Segments')),
    'include': Field('audience', 'picker', RCS_FIELDS['include'].labels + (
        'Target audience', 'Included audience', 'Include lists', 'Include segments', 'Include lists/segments')),
    'exclude_enabled': RCS_FIELDS['exclude_enabled'],
    'exclude': RCS_FIELDS['exclude'],
    'sms_channel': Field('content', 'picker', ('Channel', 'SMS channel', 'Channel name', 'Select channel',
                                               'Select SMS channel')),
    'sender_id': Field('content', 'picker', ('Sender ID', 'Select Sender ID')),
    'custom_domain': Field('content', 'picker', ('Custom domain', 'Select custom domain')),
    'template_name': Field('content', 'gallery', ('Template',)),
    'send_later': RCS_FIELDS['send_later'],
    'schedule': RCS_FIELDS['schedule'],
}
FIELD_PREREQUISITES = {
    'include': ('audience_type',),
    'exclude': ('audience_type', 'exclude_enabled'),
    'sender_id': ('sms_channel',),
    'custom_domain': ('sms_channel',),
    'template_name': ('sms_channel', 'sender_id', 'custom_domain'),
    'schedule': ('send_later',),
}
STAGES = {stage: tuple(name for name, spec in FIELDS.items() if spec.stage == stage)
          for stage in ('setup', 'audience', 'content', 'schedule', 'preview')}

SMS_CONTRACT = ChannelContract(
    channel='SMS',
    objective=('Create the approved regular SMS campaign from the fixed create route and reach the independently '
               'identified Preview screen with every payload value applied and verified.'),
    stages=(
        ('Setup', STAGES['setup'], 'campaign name entered, every approved existing tag shown as a chip and Google '
                                   'Analytics tracking in its approved state'),
        ('Audience', STAGES['audience'], 'Segments/Lists selected and the approved audience chosen; close an owned '
                                         'popup before advancing'),
        ('Content', STAGES['content'], 'the approved SMS channel, Sender ID and custom domain selected, then the '
                                       'approved template chosen from the gallery by its name and Template ID; never '
                                       'create or edit templates'),
        ('Schedule', STAGES['schedule'], 'Send later selected and the approved date and time applied'),
        ('Preview', (), 'reached only through advance_sms; the Observer identifies Preview and checks the displayed '
                        'values; stop there'),
    ),
    field_hints={name: ' / '.join(field.labels) for name, field in FIELDS.items()},
    verification=('A field counts only when the independent Observer readback reports it true (write results with '
                  'field=..., observe_sms, or advance_sms). Prerequisites: ' + '; '.join(
                      f'{field} after {", ".join(needs)}' for field, needs in FIELD_PREREQUISITES.items()) + '.'),
    boundary=('Only advance_sms presses Next Step or Save and Preview. Never click Save & Publish, publish, send, '
              'send test, activate, launch, finish later or save a draft; never create tags or templates or change '
              'unrelated settings. Navigation is limited to open_sms_campaign.'),
)


def campaign_route(url, stage):
    if not tenant_route(url):
        return False
    actual, expected = urlsplit(url), urlsplit(CREATE_URL)
    if stage == 'setup' and actual.path == expected.path and not actual.query and actual.fragment in ('', 'setup'):
        return True
    if (stage == 'preview' and actual.path == SHARED_PREVIEW_PATH and not actual.fragment
            and {'channel', 'id'} <= set(parse_qs(actual.query))):
        return True                              # live: SMS Preview uses Netcore's shared Preview page
    return campaign_step_route(url, stage, CREATE_URL)


def load_skill():
    raw = SKILL_PATH.read_bytes()
    return SkillSnapshot(raw.decode('utf-8'), hashlib.sha256(raw).hexdigest(),
                         {'version': 'sms-campaign-skill-v1'}, approved=False)


def doer_prompt(attempt):
    from modules.whatsapp import campaign_channel as whatsapp

    # The same runtime and the same browser tools: the shared working method, with this channel's names.
    method = whatsapp.WORKING_METHOD.replace(whatsapp.WABA_NOTE, (
        '- The SMS template is a gallery of cards: search it, hover the exact card, open its menu and click Use once. '
        'owned_targets and target_conditions for template_name say which of these steps comes next.\n'))
    for theirs, ours in (('WHATSAPP_', 'SMS_'), ('_whatsapp', '_sms'), ('WhatsApp', 'SMS')):
        method = method.replace(theirs, ours)
    return whatsapp.doer_prompt(attempt, 'SMS', method)


def _refuse(*_):
    raise ConfigurationError('SMS campaigns run only for one job and its payload (modules/campaign_job.py)')


class _LearningProxy:
    """Resolve the learning binding at use (it imports this module for its contract)."""

    def __getattr__(self, name):
        from modules.sms import campaign_learning

        return getattr(campaign_learning, name)


SMS = RegularChannel(
    name='SMS', code='SMS', slug='sms', fields=FIELDS, route=CREATE_URL, campaign_route=campaign_route,
    approved_values=_refuse, setup_anchor=('campaign_name',), preview_required=('campaign_name',),
    prerequisites=FIELD_PREREQUISITES,
    summary_labels={'sms_channel': ['Channel', 'SMS channel', 'Channel name'], 'sender_id': ['Sender ID'],
                    'custom_domain': ['Custom domain'], 'template_id': ['Template ID'],
                    'audience_type': ['Audience type', 'Audience mode', 'Send to']},
    preview_headings=('Campaign details', 'SMS Campaign Preview', 'SMS Preview'),
    ttl=False, shortcuts=False, preview_name_scope=True,
    tool_names={'open_rcs_campaign': 'open_sms_campaign', 'observe_rcs': 'observe_sms', 'advance_rcs': 'advance_sms',
                'set_rcs_field': 'set_sms_field'},
    state_root=lambda: STATE, learning=_LearningProxy(), contract=SMS_CONTRACT, contract_values=_refuse,
    load_payload=_refuse, load_skill=load_skill, doer_prompt=doer_prompt, handoff_command='sms-campaign',
)
