"""What a segment job must achieve: payload, approval digest, stages, fields and public page words.

Standard library only, so the host can test it; ``SEGMENT_CONTRACT`` is built on first use.
"""
import hashlib
import json
import re
from pathlib import Path

TENANT = 'bajajfinservmarket'
HOST = 'tprappin2r.netcoresmartech.com'
ROOT_URL = f'https://{HOST}/{TENANT}/admin/index.php'
LISTS_PATH = '/data/lists'
UPLOAD_PATH = '/data/all_contacts/upload_file'
LOGS_PATH = '/data/all_contacts/view_logs'

OPERATION = 'create_list_bulk_upload'
COLUMNS = ('CUSTID', 'EMAIL', 'MOBILE', 'FIRSTNAME')
REQUIRED = {'operation', 'list_name', 'audience_type', 'upload_method', 'fix_typos', 'columns', 'attribute_mapping'}
OPTIONAL = {'list_description', 's3_uri', 'default_values'}
LIST_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9 _&\-]{0,99}')
ATTRIBUTE = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_ .\-]{0,99}')
S3_URI = re.compile(r's3://[^\s/]+/[^\x00-\x1f]*[^\x00-\x1f/]')
MAX_PAYLOAD_BYTES = 64 * 1024

STAGES = ('setup', 'audience', 'content', 'schedule', 'preview')    # the shared engine's fixed names
# Stage -> what it is in this workflow.
STAGE_MEANING = {'setup': 'lists page', 'audience': 'add contacts and choose the file',
                 'content': 'upload options and attribute mapping', 'schedule': 'upload confirmation',
                 'preview': 'final read-only check'}
FIELDS = {
    'list_search': ('setup', 'the search on the lists page settled on this list name'),
    'list_name': ('setup', 'List name in the create form'),
    'list_description': ('setup', 'List description in the create form'),
    'add_contacts': ('setup', "Add contacts, in the actions menu of the job's own list"),
    'contact_type': ('audience', 'Identified contacts'),
    'upload_method': ('audience', 'Bulk upload'),
    'csv_file': ('audience', 'the approved CSV file, accepted by the upload page'),
    'fix_typos': ('content', 'Fix typos switch'),
    'selected_list': ('content', 'the only list selected for the upload'),
    'attribute_mapping': ('content', 'the attribute mapping Netcore filled in'),
    'upload_request': ('schedule', 'Upload request successful'),
    'final_list': ('preview', 'the list on the lists page'),
}
STAGE_FIELDS = {stage: tuple(name for name, (where, _) in FIELDS.items() if where == stage) for stage in STAGES}
PREREQUISITES = {'list_name': ('list_search',), 'list_description': ('list_name',), 'add_contacts': ('list_search',),
                 'upload_method': ('contact_type',), 'csv_file': ('contact_type', 'upload_method'),
                 'attribute_mapping': ('fix_typos', 'selected_list')}
# Fields the generic browser tools may act on; the others are read, or belong to a segment tool.
WRITABLE = frozenset({'list_search', 'list_name', 'list_description', 'add_contacts', 'contact_type',
                      'upload_method', 'fix_typos'})

PUBLIC_LABELS = frozenset({
    'lists', 'list', 'list info', 'created on', 'modified on', 'user count', 'email', 'sms', 'app push', 'web push',
    'whatsapp', 'rcs', 'search', 'search by name or id', 'create new', 'create list', 'list name', 'list description',
    'description', 'save & add contact', 'cancel', 'close', 'add contacts', 'identified', 'identified contacts',
    'anonymous', 'anonymous contacts', 'bulk upload', 'upload bulk', 'single contact', 'next', 'next step',
    'do this later', 'upload file', 'change file', 'choose file', 'browse', 'fix typos', 'map attributes', 'status',
    'attribute', 'default value', 'mapped attribute', 'upload request successful', 'done', 'more_vert', 'refresh',
    'move', 'edit', 'download', 'delete', 'button', 'icon', 'form', 'page', 'control', 'overlay', 'switch', 'radio',
    'on', 'off', 'yes', 'no', 'menu', 'dialog', 'listbox', 'combobox', 'text', 'textbox', 'label', 'message',
    'publish', 'setup', 'audience', 'content', 'schedule', 'preview', 'all contacts', 'contact logs',
})


class PayloadError(ValueError):
    """The payload is invalid. Messages name fields, never values."""


def _unique(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise PayloadError('duplicate field: ' + key)
        data[key] = value
    return data


def _text(errors, name, value, pattern=None, limit=100, required=True):
    if not isinstance(value, str):
        errors.append(f'{name}: must be a string')
    elif value != value.strip() or '  ' in value:
        errors.append(f'{name}: no leading, trailing or repeated spaces')
    elif required and not value:
        errors.append(f'{name}: must not be empty')
    elif len(value) > limit or any(ord(ch) < 32 for ch in value):
        errors.append(f'{name}: at most {limit} printable characters')
    elif re.fullmatch(r'<[^<>]+>', value):
        errors.append(f'{name}: replace the placeholder')
    elif pattern and value and not pattern.fullmatch(value):
        errors.append(f'{name}: contains characters that are not allowed')


def validate(payload):
    """The same rules as the verified script's segment/payload.py (a test holds them together)."""
    errors = []
    if not isinstance(payload, dict):
        raise PayloadError('payload: must be a JSON object')
    errors += [f'{key}: unknown field' for key in sorted(set(payload) - REQUIRED - OPTIONAL)]
    errors += [f'{key}: required' for key in sorted(REQUIRED - set(payload))]
    if errors:
        raise PayloadError('; '.join(errors))
    if payload['operation'] != OPERATION:
        errors.append(f'operation: must be "{OPERATION}"')
    _text(errors, 'list_name', payload['list_name'], LIST_NAME)
    if 'list_description' in payload:
        _text(errors, 'list_description', payload['list_description'], limit=500, required=False)
    if 's3_uri' in payload and not (isinstance(payload['s3_uri'], str) and S3_URI.fullmatch(payload['s3_uri'].strip())):
        errors.append('s3_uri: must be s3://<bucket>/<key>')
    if payload['audience_type'] != 'identified':
        errors.append('audience_type: must be "identified"')
    if payload['upload_method'] != 'bulk_upload':
        errors.append('upload_method: must be "bulk_upload"')
    if not isinstance(payload['fix_typos'], bool):
        errors.append('fix_typos: must be true or false')
    if payload['columns'] != list(COLUMNS):
        errors.append('columns: must be exactly ' + ', '.join(COLUMNS) + ' in this order')
    mapping = payload['attribute_mapping']
    if not isinstance(mapping, dict) or set(mapping) != set(COLUMNS):
        errors.append('attribute_mapping: must map each of ' + ', '.join(COLUMNS))
    else:
        for column in COLUMNS:
            _text(errors, 'attribute_mapping.' + column, mapping[column], ATTRIBUTE)
    defaults = payload.get('default_values', {})
    if not isinstance(defaults, dict) or not set(defaults) <= set(COLUMNS):
        errors.append('default_values: keys must be among ' + ', '.join(COLUMNS))
    else:
        for column, value in defaults.items():
            _text(errors, 'default_values.' + column, value, required=False)
    if errors:
        raise PayloadError('; '.join(errors))
    return {**payload, 'default_values': dict(defaults)}


def load_payload(path):
    """(validated payload, SHA-256 of the exact file bytes)."""
    try:
        raw = Path(path).read_bytes()
    except OSError:
        raise PayloadError('payload: file cannot be read') from None
    if len(raw) > MAX_PAYLOAD_BYTES:
        raise PayloadError('payload: file is too large')
    try:
        payload = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique)
    except PayloadError:
        raise
    except (UnicodeDecodeError, ValueError):
        raise PayloadError('payload: not valid UTF-8 JSON') from None
    return validate(payload), hashlib.sha256(raw).hexdigest()


def approval_digest(payload_sha256, csv_sha256):
    """What the operator approves: this payload with this exact CSV file."""
    for value in (payload_sha256, csv_sha256):
        if not re.fullmatch(r'[0-9a-f]{64}', value or ''):
            raise PayloadError('approval: a SHA-256 is missing')
    return hashlib.sha256(f'netcore-segment-v1\n{payload_sha256}\n{csv_sha256}\n'.encode()).hexdigest()


def stage_fields(route='CREATE', *, description=False):
    """Stage -> the fields this route must verify."""
    if route == 'ANY':                           # the working strategy covers every route
        return dict(STAGE_FIELDS)
    entry = ('list_search', 'list_name') + (('list_description',) if description else ())
    if route != 'CREATE':
        entry = ('list_search', 'add_contacts')
    return {**STAGE_FIELDS, 'setup': entry}


def approved_texts(payload, *, list_id=None):
    """(field, text) the Doer may type and is shown as matching the payload. Never a contact value."""
    texts = [('list_search', payload['list_name']), ('list_name', payload['list_name'])]
    if list_id:
        texts.append(('list_search', list_id))
    if payload.get('list_description'):
        texts.append(('list_description', payload['list_description']))
    texts += [('contact_type', 'Identified'), ('upload_method', 'Bulk upload'), ('add_contacts', 'Add contacts')]
    return texts


def doer_values(payload, *, route, list_id=None):
    """The contract values shown to the Doer. No default value and no contact data."""
    return {'list_search': list_id or payload['list_name'], 'list_name': payload['list_name'],
            'list_description': payload.get('list_description', ''), 'add_contacts': payload['list_name'],
            'contact_type': 'Identified', 'upload_method': 'Bulk upload', 'csv_file': 'the prepared CSV file',
            'fix_typos': 'on' if payload['fix_typos'] else 'off', 'selected_list': payload['list_name'],
            'attribute_mapping': 'as approved (checked by the Observer)',
            'upload_request': 'accepted once', 'final_list': payload['list_name']}


def teacher_payload(payload, *, route):
    """What the Teacher sees: no default values (they may be personal), no S3 location."""
    return {'operation': payload['operation'], 'route': route, 'list_name': payload['list_name'],
            'audience_type': payload['audience_type'], 'upload_method': payload['upload_method'],
            'fix_typos': 'on' if payload['fix_typos'] else 'off'}


def page_route(url):
    """lists | upload | logs | other, for a URL already known to be the tenant's."""
    path = url.split('?')[0].split('#')[0]
    for kind, suffix in (('lists', LISTS_PATH), ('upload', UPLOAD_PATH), ('logs', LOGS_PATH)):
        if path.rstrip('/') == ROOT_URL + suffix:
            return kind
    return 'other'


_CONTRACT = {}


def segment_contract(route='CREATE', *, description=False):
    key = (route, description)
    if key not in _CONTRACT:
        from browser.capabilities import ChannelContract

        fields = stage_fields(route, description=description)
        entry = ('the list is proved unused and created, or the existing list is found' if route == 'ANY' else
                 'the name is proved unused and entered in the create form' if route == 'CREATE' else
                 "the job's list is found by its List ID and name, and Add contacts is open for it")
        _CONTRACT[key] = ChannelContract(
            channel='Segment',
            objective=('Fill one Netcore list with the approved CSV file: exactly one list, exactly one submitted upload. '
                       + {'CREATE': 'Create the list first. ', 'ANY': 'Follow the route in the current state. '}.get(
                           route, 'The list already exists; never create another. ')
                       + 'Stop when the upload request is accepted and the list is found again.'),
            stages=(('Setup (lists page)', fields['setup'], entry),
                    ('Audience (add contacts)', fields['audience'],
                     'Identified and Bulk upload are selected, and the upload page accepted the file'),
                    ('Content (options and mapping)', fields['content'],
                     'Fix typos matches the payload, only this list is selected, and the mapping matches'),
                    ('Schedule (confirmation)', fields['schedule'], 'the page says the upload request was successful'),
                    ('Preview (final check)', fields['preview'], 'the list is on the lists page; read only')),
            field_hints={name: hint for name, (_, hint) in FIELDS.items()},
            verification=('A field counts only when the independent Observer readback reports it true. The four saving tools '
                          'check the server answer and the page themselves.'),
            boundary=('Only create_segment_list, upload_segment_csv, save_upload_options and submit_segment_upload save '
                      'anything, each at most once. Never use Edit, Move, Refresh, Download, Delete or Do this later, never '
                      'change the attribute mapping or its default values, and never repeat an uncertain action.'))
    return _CONTRACT[key]
