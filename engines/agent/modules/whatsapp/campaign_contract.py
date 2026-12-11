"""WhatsApp regular campaign on the shared continuous runtime: exact grant, fields and route.

The continuous WhatsApp Campaign Doer, the independent Observer, transitions, claims and the
shared Teacher are those of ``modules/rcs`` (the Netcore regular-campaign shell), bound through
``modules/whatsapp/campaign_channel.WHATSAPP``. This module holds only WhatsApp facts.

Evidence basis for field labels and kinds:
- Setup: live WhatsApp observation ``d51093cd386243ee8599067d80e55fc6`` (campaign name text input,
  WABA and Business number ``mat-select`` comboboxes, tag combobox input, GA ``role=switch``) and
  the reviewed WhatsApp labels in ``modules/whatsapp/contract.py`` (``LABELS``/``FIELD_ALIASES``).
- Audience, Content, Schedule: no live WhatsApp run reached them. They use the same Netcore shell
  labels that RCS verified live (Lists/Segments, include list, exclusion switch and list, Template,
  Send later, calendar). Frequency cap / Contact limit labels come from the WhatsApp contract's
  schedule vocabulary and are unverified live.
- Preview: SMS live ``37642105354d4ca085fe107af0414dea`` showed Netcore's shared Preview page
  (``campaign/email_campaign/preview`` with query ``channel,id``, heading ``Campaign details``,
  ``Label:`` rows). The WhatsApp-specific ``whatsapp_campaign/preview`` route is also admitted.
"""

import hashlib
import hmac
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from app.config import ConfigurationError, ROOT
from modules.rcs.contract import HOST, TENANT, Field, schedule_time, tenant_route  # noqa: F401 (re-exported)
from modules.whatsapp.destination import campaign_step_route

ROUTE = f'https://{HOST}/{TENANT}/admin/index.php/campaign/whatsapp_campaign/create/whatsapp/regular'
SHARED_PREVIEW_PATH = f'/{TENANT}/admin/index.php/campaign/email_campaign/preview'
# Private, operator-approved payload (credentials/ is git-ignored, as for the earlier WhatsApp payload).
PAYLOAD_FILE = ROOT / 'credentials' / 'whatsapp-campaign-payload.json'
# Values carried over unchanged from credentials/whatsapp-v2-payload.json (schedule renewed to
# 2026-12-04 16:00 Asia/Kolkata, matching the SMS/RCS renewal); normalized to the shared structure.
APPROVED_DIGEST = 'c8980aaadc38eef6e634f166579c029f705c0118da5b2b31c4076abc7e455481'
SCHEDULE_RENEWAL_FROM = frozenset()

FIELDS = {
    'campaign_name': Field('setup', 'text', ('Campaign name',)),
    'waba': Field('setup', 'picker', ('WABA ID', 'WABA', 'WhatsApp Business Account', 'WhatsApp Business Account ID')),
    'business_number': Field('setup', 'picker', ('Business number',)),
    'tags': Field('setup', 'tag', ('Add tags', 'Tags')),
    'google_analytics_tracking': Field('setup', 'switch', ('Google Analytics tracking', 'GA tracking',
                                                           'Enable Google Analytics tracking')),
    'audience_type': Field('audience', 'radio', ('Lists/Segments', 'Lists / Segments')),
    'include': Field('audience', 'picker', ('Include list/segment', 'Include list/segments', 'Include audience')),
    'exclude_enabled': Field('audience', 'switch', ('Exclude list/segment', 'Exclude list/segments')),
    'exclude': Field('audience', 'picker', ('Exclude list/segment', 'Exclude list/segments', 'Exclude audience')),
    'template_name': Field('content', 'picker', ('Template', 'Select Template')),
    'send_later': Field('schedule', 'radio', ('Send later',)),
    'schedule': Field('schedule', 'calendar', ('Select date and time',)),
    'frequency_cap': Field('schedule', 'switch', ('Frequency cap',)),
    'contact_limit': Field('schedule', 'switch', ('Contact limit',)),
}
FIELD_PREREQUISITES = {
    'business_number': ('waba',),  # WhatsApp SKILL.md: Business Number options depend on the selected WABA
    'include': ('audience_type',),
    'exclude': ('audience_type', 'exclude_enabled'),
    'schedule': ('send_later',),
}
SUMMARY_LABELS = {
    'waba': ['WABA ID', 'WABA', 'WhatsApp Business Account'],
    'business_number': ['Business number'],
    'frequency_cap': ['Frequency cap'],
    'contact_limit': ['Contact limit'],
}


def load_payload(path, digest):
    raw = Path(path).read_bytes()
    actual = hashlib.sha256(raw).hexdigest()
    if not isinstance(digest, str) or not hmac.compare_digest(actual, digest):
        raise ConfigurationError('WhatsApp payload SHA-256 does not match the supplied grant')
    if not hmac.compare_digest(actual, APPROVED_DIGEST):
        raise ConfigurationError('WhatsApp payload differs from the approved campaign values')
    return json.loads(raw), actual


def approved_values(payload):
    audience, controls = payload['audience'], payload['delivery_controls']
    return {
        'campaign_name': payload['campaign_name'], 'waba': payload['waba'],
        'business_number': payload['business_number'], 'tags': payload['tags'][0],
        'google_analytics_tracking': payload['google_analytics_tracking'],
        'audience_type': audience['type'], 'include': audience['include'][0],
        'exclude_enabled': audience['exclude_enabled'], 'exclude': audience['exclude'][0],
        'template_name': payload['content']['template_name'], 'send_later': True,
        'frequency_cap': controls['frequency_cap_enabled'], 'contact_limit': controls['contact_limit_enabled'],
    }


def contract_values(payload):
    schedule = payload['schedule']
    return {**approved_values(payload), 'send_later': 'Send later',
            'schedule': f'{schedule["date"]} {schedule["time"]} ({schedule["timezone"]})'}


def campaign_route(url, stage):
    if not tenant_route(url):
        return False
    actual, expected = urlsplit(url), urlsplit(ROUTE)
    if stage == 'setup' and actual.path == expected.path and not actual.query and actual.fragment in ('', 'setup'):
        return True
    if (stage == 'preview' and actual.path == SHARED_PREVIEW_PATH and not actual.fragment
            and {'channel', 'id'} <= set(parse_qs(actual.query))):
        # Reached only through the Observer-owned Save and Preview dispatch (stage becomes 'preview').
        return True
    return campaign_step_route(url, stage, ROUTE)
