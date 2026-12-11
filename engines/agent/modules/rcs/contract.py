"""Exact RCS grant and stage-to-capability contract."""
import hashlib
import hmac
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo

from app.config import ConfigurationError
from modules.whatsapp.contract import V2Stop
from modules.whatsapp.destination import campaign_step_route

TENANT = 'bajajfinservmarket'
HOST = 'tprappin2r.netcoresmartech.com'
ROUTE = f'https://{HOST}/{TENANT}/admin/index.php/campaign/campaign/create/rcs/regular#setup'
PAYLOAD_FILE = Path(__file__).with_name('payload.json')
STAGES = ('setup', 'audience', 'content', 'schedule', 'preview')
APPROVED_DIGEST = '6f273785278ba63a91dc8736239e48109330bfcff9974c4786a05acc9eaa99c6'  # schedule-only renewal to 2026-12-05 16:00 Asia/Kolkata
SCHEDULE_RENEWAL_FROM = frozenset({
    'a63d849b70e80213a657686cf2e3b7652891a66ec99ad9edca755b2f2d7dbf3f',
    '6b102144ec2a7bb208b488504880dc662b5ce0f22016d2f59f9477d5f1af38fe',
    'fa4fe9b1a96c2923d403650781298dff717570792169d06070da9083cc54d89f',
    'd1d6290894497a74f7e370d327a5a2a9146344f056e1583c133362e7f49cc72d',
})
FIRST_ATTEMPT = UUID('0c197905-ea25-44f4-9785-715074ff7db7')


@dataclass(frozen=True)
class Field:
    stage: str
    kind: str
    labels: tuple[str, ...]


FIELDS = {
    'campaign_name': Field('setup', 'text', ('Campaign name',)),
    'bot_name': Field('setup', 'picker', ('Bot name',)),
    'tags': Field('setup', 'tag', ('Add tags', 'Tags')),
    'google_analytics_tracking': Field('setup', 'switch', ('Google Analytics tracking',)),
    'audience_type': Field('audience', 'radio', ('Lists/Segments', 'Lists / Segments')),
    'include': Field('audience', 'picker', ('Include list/segment', 'Include list/segments', 'Include audience')),
    'exclude_enabled': Field('audience', 'switch', ('Exclude list/segment', 'Exclude list/segments')),
    'exclude': Field('audience', 'picker', ('Exclude list/segment', 'Exclude list/segments', 'Exclude audience')),
    'template_name': Field('content', 'picker', ('Template', 'Select Template')),
    'send_later': Field('schedule', 'radio', ('Send later',)),
    'schedule': Field('schedule', 'calendar', ('Select date and time',)),
    'ttl': Field('schedule', 'read', ('Time to live', 'TTL')),
}
STAGE_FIELDS = {stage: {key: asdict(spec) for key, spec in FIELDS.items() if spec.stage == stage}
                for stage in STAGES}


def load_payload(path, digest):
    raw = Path(path).read_bytes()
    actual = hashlib.sha256(raw).hexdigest()
    if not isinstance(digest, str) or not hmac.compare_digest(actual, digest):
        raise ConfigurationError('RCS payload SHA-256 does not match the supplied grant')
    data = json.loads(raw)
    if not hmac.compare_digest(actual, APPROVED_DIGEST):
        raise ConfigurationError('RCS payload differs from the approved campaign values')
    return data, actual


def schedule_time(payload, now=None):
    schedule = payload['schedule']
    zone = ZoneInfo(schedule['timezone'])
    send = datetime.fromisoformat(f'{schedule["date"]}T{schedule["time"]}').replace(tzinfo=zone)
    if send <= (now if now is not None else datetime.now(zone)):
        raise V2Stop('RCS_SCHEDULE_NOT_IN_FUTURE', owner='authorization', unsafe=True)
    return send


def approved_values(payload):
    return {
        'campaign_name': payload['campaign_name'], 'bot_name': payload['bot_name'],
        'tags': payload['tags'][0], 'google_analytics_tracking': payload['google_analytics_tracking'],
        'exclude_enabled': payload['audience']['exclude_enabled'], 'audience_type': payload['audience']['type'],
        'include': payload['audience']['include'][0], 'exclude': payload['audience']['exclude'][0],
        'template_name': payload['content']['template_name'], 'send_later': True,
    }


def tenant_route(url):
    parsed = urlsplit(url)
    decoded = unquote(parsed.path)
    prefix = '/' + TENANT + '/admin/index.php'
    return (parsed.scheme == 'https' and parsed.netloc == HOST
            and (parsed.path == prefix or parsed.path.startswith(prefix + '/'))
            and not any(part in ('.', '..') for part in decoded.split('/'))
            and '\\' not in decoded and not any(ord(char) < 32 for char in url))


def campaign_route(url, stage):
    actual, expected = urlsplit(url), urlsplit(ROUTE)
    if not tenant_route(url):
        return False
    return ((stage == 'setup' and actual.path == expected.path and not actual.query and not actual.fragment)
            or campaign_step_route(url, stage, ROUTE))
