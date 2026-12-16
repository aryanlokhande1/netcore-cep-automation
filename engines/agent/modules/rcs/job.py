"""The campaign channel of one job: the shared regular-campaign channel, narrowed to exactly one payload.

The base channels (RCS, WhatsApp, SMS) describe what their page can hold; a job fills what its payload names. The
grant is the payload's own SHA-256, so nothing here is tied to a fixed historical payload. The base channels, their
learning lineage and their pinned digests are not changed.
"""
import hashlib
import hmac
import json
from dataclasses import replace
from pathlib import Path

from app.config import ConfigurationError
from modules.rcs.contract import Field

STAGES = ('setup', 'audience', 'content', 'schedule', 'preview')
# The inputs Google Analytics tracking shows on every channel's Setup. Medium keeps Netcore's own value; only RCS may
# fill it, with RCS_MEDIUM, when it is still blank after the bot is selected.
UTM_FIELDS = {
    'utm_source': Field('setup', 'text', ('Source (utm_source)',)),
    'utm_medium': Field('setup', 'retained', ('Medium (utm_medium)',)),
    'utm_campaign': Field('setup', 'text', ('Campaign (utm_campaign)',)),
    'utm_content': Field('setup', 'text', ('Content (utm_content)',)),
    'utm_term': Field('setup', 'text', ('Term (utm_term)',)),
}
RCS_MEDIUM = 'RCS'
DEFAULT_UTM_SOURCE = 'INT_CAMP'
DEFAULT_USE_CASE_NAME = 'usecase01'
UTM_SUMMARY = {'utm_source': ['Source'], 'utm_medium': ['Medium'], 'utm_campaign': ['Campaign tracking'],
               'utm_content': ['Content tracking'], 'utm_term': ['Term']}


def base_channel(name):
    if name == 'rcs':
        from modules.rcs.channel_profile import RCS

        return RCS._factory()
    if name == 'whatsapp':
        from modules.whatsapp.campaign_channel import WHATSAPP

        return WHATSAPP
    if name == 'sms':
        from modules.sms.campaign_channel import SMS

        return SMS
    raise ConfigurationError('The payload names no supported campaign channel')


def one_or_all(values):
    """One value alone, several as a list: the Observer then needs all of them and nothing else."""
    return values[0] if len(values) == 1 else list(values)


def values_of(payload):
    """Field -> approved value, for every field this payload names and no other."""
    audience, content, controls = payload['audience'], payload['content'], payload.get('delivery_controls') or {}
    values = {'campaign_name': payload['campaign_name']}
    for name in ('bot_name', 'waba', 'business_number'):
        if name in payload:
            values[name] = payload[name]
    values['tags'] = one_or_all(payload['tags'])
    if 'google_analytics_tracking' in payload:
        values['google_analytics_tracking'] = payload['google_analytics_tracking']
    if payload.get('google_analytics_tracking') is True:
        values.update(utm_source=payload.get('utm_source', DEFAULT_UTM_SOURCE),
                      utm_campaign=payload['campaign_name'], utm_content='',
                      utm_term=payload.get('use_case_name', DEFAULT_USE_CASE_NAME))
    values.update(audience_type=audience['type'], include=one_or_all(audience['include']))
    if 'exclude_enabled' in audience:
        values['exclude_enabled'] = audience['exclude_enabled']
        if audience['exclude_enabled']:
            values['exclude'] = one_or_all(audience['exclude'])
    values.update(content)
    if 'template_id' in values:
        values['template_id'] = str(values['template_id'])
    values['send_later'] = True
    for name in ('frequency_cap', 'contact_limit'):
        if name + '_enabled' in controls:
            values[name] = controls[name + '_enabled']
    return values


KNOWN = {'audience': {'type', 'include', 'exclude_enabled', 'exclude'},
         'schedule': {'type', 'date', 'time', 'timezone', 'ttl'},
         'delivery_controls': {'frequency_cap_enabled', 'contact_limit_enabled'}}
TOP = {'channel', 'campaign_name', 'bot_name', 'waba', 'business_number', 'tags', 'google_analytics_tracking',
       'utm_source', 'use_case_name', 'content', *KNOWN}


def refuse_dropped_fields(payload):
    """A field this module does not read must stop the job: silently leaving it out would build another campaign."""
    dropped = sorted(payload.keys() - TOP)
    for part, known in KNOWN.items():
        dropped += sorted(f'{part}.{name}' for name in (payload.get(part) or {}).keys() - known)
    if dropped:
        raise ConfigurationError('The agent does not support these fields: ' + ', '.join(dropped))


def job_channel(payload, digest):
    """(channel, its approved values). The channel accepts this payload's exact bytes and nothing else."""
    base = base_channel(payload['channel'])
    refuse_dropped_fields(payload)
    fills_medium = payload['channel'] == 'rcs'
    values = values_of(payload)
    known = {**base.fields, **UTM_FIELDS}
    unsupported = sorted(values.keys() - known.keys() - {'template_id'})
    if unsupported:
        raise ConfigurationError('The agent does not support these fields: ' + ', '.join(unsupported))
    # "read" and "calendar" fields have their value in the schedule or on the page, not in values_of.
    wanted = values.keys() | {name for name, spec in base.fields.items() if spec.kind in ('read', 'calendar')}
    wanted |= {'utm_medium'} if payload.get('google_analytics_tracking') is True else set()
    fields = {name: spec for name, spec in base.fields.items() if name in wanted}
    fields.update((name, spec) for name, spec in UTM_FIELDS.items() if name in wanted)
    by_stage = {stage: tuple(n for n, spec in fields.items() if spec.stage == stage) for stage in STAGES}

    def contract_values(_payload):
        schedule = payload['schedule']
        shown = {**values, 'send_later': 'Send later',
                 'schedule': f'{schedule["date"]} {schedule["time"]} ({schedule["timezone"]})'}
        if 'ttl' in fields:
            shown['ttl'] = 'retain the displayed default (never edit)'
        if 'utm_medium' in fields:
            shown['utm_medium'] = ('keep the value Netcore shows; only if it is blank after the bot is selected, '
                                   f'fill {RCS_MEDIUM}' if fills_medium else
                                   'keep the value Netcore shows (never edit)')
        return shown

    def load_payload(path, supplied):
        raw = Path(path).read_bytes()
        actual = hashlib.sha256(raw).hexdigest()
        if not (isinstance(supplied, str) and hmac.compare_digest(actual, supplied)
                and hmac.compare_digest(actual, digest)):
            raise ConfigurationError('The payload is not the one this job was started for')
        return json.loads(raw), actual

    contract = base.contract
    notes = ' Fields not listed here are not part of this campaign: leave them as they are.'
    if 'utm_source' in values:
        notes += (' The utm fields appear once Google Analytics tracking is on; utm_content stays empty and utm_medium '
                  'keeps any value Netcore shows.')
    if any(isinstance(value, list) for value in values.values()):
        notes += ' A field with several values needs all of them selected, one after the other, and nothing else.'
    prerequisites = {name: tuple(n for n in needs if n in fields) for name, needs in base.prerequisites.items()
                     if name in fields}
    prerequisites.update((name, ('google_analytics_tracking',)) for name in UTM_FIELDS if name in fields)
    if 'utm_medium' in fields and fills_medium:
        prerequisites['utm_medium'] = ('google_analytics_tracking', 'bot_name')
    return replace(
        base, fields=fields, approved_values=lambda _payload: values, contract_values=contract_values,
        preview_optional=tuple(name for name in fields if name != 'campaign_name') + ('timezone',)
        + (('template_id',) if 'template_id' in values else ()),
        read_only_fields=frozenset(base.read_only_fields) | (set() if fills_medium else {'utm_medium'} & fields.keys()),
        prerequisites=prerequisites,
        summary_labels={**base.summary_labels, **{k: v for k, v in UTM_SUMMARY.items() if k in fields}},
        # The composed field procedure chooses every approved value of a field (each one verified as it is added).
        shortcuts=base.shortcuts,
        contract=replace(contract,
                         stages=tuple((title, by_stage[stage], text)
                                      for stage, (title, _, text) in zip(STAGES, contract.stages)),
                         field_hints={name: ' / '.join(spec.labels) for name, spec in fields.items()},
                         verification=contract.verification + notes),
        load_payload=load_payload, approved_digest=digest, renewal_from=frozenset())
