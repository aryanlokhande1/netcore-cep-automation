"""Human-readable presentation for the existing sanitized agent event stream."""

import os
import re
import sys
from collections.abc import Mapping


CONSOLE_VERBOSITIES = ('compact', 'normal', 'verbose')

_MILESTONES = {
    'login_doer_started': ('Login Doer', 'Starting protected sign-in'),
    'login_doer_yielded_for_confirmation': ('Login Doer', 'Waiting for operator confirmation'),
    'login_doer_yielded_for_verification': ('Login Doer', 'Checking the protected dashboard'),
    'task_doer_initialized': ('Campaign Doer', 'Starting campaign execution'),
    'task_doer_started': ('Campaign Doer', 'Starting campaign execution'),
    'sms_campaign_doer_invoked': ('Campaign Doer', 'Starting continuous execution through Preview'),
    'sms_reconciliation_started': ('Controller', 'Checking a prior campaign mutation claim'),
    'sms_teacher_evidence_prepared': ('Teacher', 'Reviewing the failed attempt'),
    'sms_baseline_strategy_loaded': ('Learning', 'Loaded baseline guidance'),
    'sms_working_strategy_loaded': ('Learning', 'Loaded validated working strategy'),
    'sms_working_strategy_validated': ('Learning', 'Validated working strategy for the next eligible iteration'),
}
_STRATEGY_EVENTS = {
    'rcs_strategy_change': 'Working strategy updated',
    'rcs_strategy_loaded': 'Working strategy loaded',
    'rcs_strategy_applied': 'Working strategy used',
    'skill_selected': 'Skill selected',
    'skill_loaded': 'Skill loaded',
    'candidate_update': 'Candidate update',
}
_TEACHER_EVENTS = {'rcs_teacher_review', 'teacher_assessment', 'sms_teacher_result', 'mcp_teacher_evidence_unavailable'}
_OBSERVER_EVENTS = {'rcs_observer_result', 'sms_stage_readback', 'deterministic_readback', 'observer_verdict'}
_BROWSER_EVENTS = {'browser_action', 'browser_action_started', 'browser_action_rejected', 'rcs_browser_operation'}
_TOOL_EVENTS = {'tool_invocation', 'tool_result', 'rcs_tool_started', 'rcs_tool_finished'}
_REGULAR_CAMPAIGN_KINDS = (set(_STRATEGY_EVENTS) | _TEACHER_EVENTS | _OBSERVER_EVENTS | _BROWSER_EVENTS | _TOOL_EVENTS
                           | {'rcs_document_coherence'})
_SAFE_ARGUMENTS = {
    'action', 'approach', 'destination', 'field', 'gesture', 'key', 'method', 'part', 'reference',
    'screenshot_id', 'scope', 'strategy', 'focus', 'step', 'x', 'y', 'delta_y', 'milliseconds', 'argument_count',
    'unrecorded_arguments', 'values',
}
_WARNINGS = {
    'graph_aborted', 'graph_failed', 'graph_node_failed', 'operator_run_rejected',
    'campaign_creation_blocked', 'sms_task_action_blocked', 'sms_setup_read_failed',
    'sms_setup_diagnostic_unavailable', 'sms_setup_diagnostic_read_failed',
}
_RECOVERY_ACTIONS = {
    'failed_predicate', 'ga_advanced_recovery', 'ga_section_scroll', 'picker_keyboard_dispatched',
    'picker_open_unresolved', 'progression_fallback', 'setup_popup_dismiss', 'summary_discrepancy',
    'transition_popup_closed', 'transition_popup_dismissed', 'transition_popup_settled',
    'transition_popup_unconfirmed', 'transition_pickers_closed', 'transition_rebind',
}
_COLORS = {
    'Login Doer': '36', 'Campaign Doer': '36', 'Browser': '34', 'Observer': '32', 'Controller': '36',
    'Warning': '33', 'Recovery': '33', 'Teacher': '35', 'Learning': '35',
}
_BROWSER_LABELS = {
    'approved RCS Setup', 'approved WhatsApp Setup', 'Important Update banner close', 'Setup readiness', 'owned dropdown',
    'stage observation', 'audience readiness', 'content readiness', 'schedule readiness', 'preview readiness',
}
_CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]')


def add_console_verbosity(parser):
    parser.add_argument('--console-verbosity', type=str.lower, choices=CONSOLE_VERBOSITIES, default='normal',
                        help='Show milestones, readable progress, or sanitized diagnostics')


def _plain(value):
    return _CONTROL.sub(' ', str(value))


def _identifier(value):
    return value if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}', value) else ''


def _approved_text(value):
    if type(value) is bool:
        return 'On' if value else 'Off'
    return value if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_ ./-]{1,80}', value) else ''


def _keys(value):
    if isinstance(value, (list, tuple, Mapping)):
        return sorted({name for item in value if (name := _identifier(item))})
    return []


def _code(event):
    failure = event.get('failure')
    result = event.get('result')
    candidates = (
        event.get('code'), event.get('error'), failure.get('code') if isinstance(failure, Mapping) else None,
        result.get('error') if isinstance(result, Mapping) else None,
        event.get('status'), event.get('reason'), event.get('verification'),
    )
    return next((safe for value in candidates if (safe := _identifier(value))), '')


def _arguments(arguments):
    if not isinstance(arguments, Mapping):
        return ''
    safe = []
    for key, value in arguments.items():
        if key not in _SAFE_ARGUMENTS:
            continue
        if _identifier(value) or type(value) in (int, float, bool):
            safe.append(f'{key}={value}')
    return ' '.join(safe)


def _duration(event):
    seconds = event.get('duration_seconds')
    if type(seconds) in (float, int) and seconds >= 0:
        return f'{seconds:.2f}s'
    milliseconds = event.get('duration_ms')
    if type(milliseconds) in (float, int) and milliseconds >= 0:
        return f'{milliseconds / 1000:.2f}s'
    return ''


def _color_enabled(stream):
    if not getattr(stream, 'isatty', lambda: False)() or 'NO_COLOR' in os.environ:
        return False
    term = os.getenv('TERM', '')
    if term == 'dumb':
        return False
    if os.name == 'nt':
        return bool(os.getenv('WT_SESSION') or os.getenv('ANSICON') or os.getenv('ConEmuANSI') == 'ON')
    return bool(term)


class ConsolePresenter:
    """Present sanitized facts while the existing trace retains the complete event."""

    def __init__(self, verbosity='normal', *, stream=None, redact=None):
        self.verbosity = verbosity
        self.stream = stream if stream is not None else sys.stdout
        self.redact = redact
        self.color = _color_enabled(self.stream)
        self.observations = {}

    def _print(self, line):
        encoding = getattr(self.stream, 'encoding', None)
        if encoding:
            line = line.encode(encoding, errors='backslashreplace').decode(encoding)
        print(line, file=self.stream, flush=True)

    def write(self, label, message, stage=''):
        prefix = f'[{label}]'
        if self.color and label in _COLORS:
            prefix = f'\033[{_COLORS[label]}m{prefix}\033[0m'
        safe_message = self.redact(message) if self.redact else message
        context = f'{stage.title()} | ' if stage else ''
        timestamp = getattr(self, 'timestamp', '')
        self._print(f'{timestamp}{prefix} {context}{_plain(safe_message)}')

    def _observer(self, kind, stage, event):
        facts = event.get('facts') or event.get('verdict') or event
        if not isinstance(facts, Mapping):
            return
        stage = _identifier(facts.get('stage')) or stage
        fields = facts.get('fields')
        verified = _keys(facts.get('verified_fields'))
        unresolved = _keys(facts.get('unresolved_fields') or facts.get('unresolved') or facts.get('unverified_fields'))
        if isinstance(fields, Mapping):
            verified = sorted(name for name, match in fields.items() if match is True and _identifier(name))
            if not unresolved:
                unresolved = sorted(name for name, match in fields.items() if match is False and _identifier(name))
        field = _identifier(facts.get('field'))
        if field and (facts.get('readback') == 'MATCH' or facts.get('status') == 'VERIFIED'):
            verified = [field]
        status = _code(facts)
        if facts.get('preview_verified') is True:
            status = 'PREVIEW_VERIFIED'
        elif status == 'VISIBLE' or not status and (facts.get('visible') or facts.get('stage_visible')):
            status = 'Stage visible'
        values = facts.get('verified_fields')
        if kind == 'rcs_observer_result' and isinstance(values, Mapping):
            verified = [f'{name}={value}' if (value := _approved_text(values.get(name))) else name
                        for name in verified]
        summary = facts.get('summary_status')
        summary = summary if isinstance(summary, Mapping) else {}
        mismatches = [name for name in _keys(summary) if summary[name] == 'MISMATCH']
        missing = [name for name in _keys(summary) if summary[name] in {'UNREADABLE', 'UNAVAILABLE', 'MISSING'}]
        details = [status, f'verified={", ".join(verified)}' if verified else '',
                   f'unresolved={", ".join(unresolved)}' if unresolved else '',
                   f'Summary mismatch={", ".join(mismatches)}' if mismatches else '',
                   f'Summary unreadable={", ".join(missing)}' if missing else '']
        message = ' | '.join(detail for detail in details if detail)
        key = (kind, stage, field)
        if message and message != self.observations.get(key):
            self.observations[key] = message
            if self.verbosity != 'compact' or status == 'PREVIEW_VERIFIED' or mismatches or (verified and not unresolved):
                self.write('Observer', message, stage)

    def emit(self, event, *, raw_line=None, fallback=None):
        kind = event.get('kind')
        if isinstance(kind, str) and kind.startswith('whatsapp_') and 'rcs_' + kind[9:] in _REGULAR_CAMPAIGN_KINDS:
            # WhatsApp runs on the shared regular-campaign runtime; display its events like RCS's.
            kind = 'rcs_' + kind[9:]
            event = {**event, 'kind': kind, 'phase': 'rcs_campaign' if event.get('phase') == 'whatsapp_campaign' else event.get('phase')}
        stamp = re.search(r'(?<!\d)\d{2}:\d{2}:\d{2}(?!\d)', str(event.get('timestamp', '')))
        self.timestamp = stamp.group() + ' ' if stamp else ''
        stage = _identifier(event.get('stage'))
        code = _code(event)
        if self.verbosity == 'verbose' and raw_line:
            # The caller supplies only the existing, independently sanitized log projection.
            self._print(_plain(raw_line.rstrip()))
        if kind in _MILESTONES:
            self.write(*_MILESTONES[kind])
        elif kind == 'login_verification' and event.get('verification') == 'OPERATOR_CONFIRMED':
            self.write('Login Doer', 'Operator confirmed Login and tenant')
        elif kind in _WARNINGS:
            self.write('Warning', code or kind.replace('_', ' '), stage)
        elif kind in _TEACHER_EVENTS:
            detail = event.get('detail')
            if isinstance(detail, Mapping):
                facts = [f'{key}={value}' for key in ('owner', 'field', 'approach')
                         if (value := _identifier(detail.get(key)))]
                if citations := _keys(detail.get('citations')):
                    facts.append(f'evidence={", ".join(citations)}')
                detail = ' '.join(facts)
            message = ' | '.join(part for part in (code, detail if isinstance(detail, str) else '') if part)
            self.write('Teacher', message or kind.replace('_', ' '), stage)
        elif kind in _STRATEGY_EVENTS:
            previous = _identifier(event.get('previous'))
            version = _identifier(event.get('version'))
            guidance = event.get('added_guidance')
            if isinstance(guidance, (list, tuple)):
                guidance = ' / '.join(value for value in guidance if isinstance(value, str))
            path = event.get('path')
            change = ' -> '.join(part for part in (previous, version) if part)
            attachments = (guidance if isinstance(guidance, str) else '', path if isinstance(path, str) else '')
            details = [_STRATEGY_EVENTS[kind], change, code]
            details.extend(_identifier(event.get(key)) for key in ('field', 'approach'))
            if self.verbosity != 'compact':
                details.extend(attachments)
            self.write('Learning', ' | '.join(part for part in details if part))
        elif kind == 'rcs_document_coherence':
            if code in {'WAIT_READ_ONLY', 'STABILIZED', 'STOP'}:
                failed = ', '.join(_keys(event.get('failed_predicates') or event.get('previous_failed_predicates')))
                self.write('Warning' if code == 'STOP' else 'Recovery',
                           ' | '.join(part for part in (code, failed) if part), stage)
        elif kind in _OBSERVER_EVENTS or kind in {'sms_task_readback', 'page1_field_result'}:
            self._observer(kind, stage, event)
        elif kind in _TOOL_EVENTS:
            tool = _identifier(event.get('tool'))
            if event.get('phase') == 'rcs_campaign' and kind in {'tool_invocation', 'tool_result'}:
                return  # RCS MCP emits its own tool events with validated arguments and the actual source.
            if not tool:
                return
            start = kind in {'tool_invocation', 'rcs_tool_started'}
            result = event.get('result')
            failed = (event.get('ok') is False or event.get('status') in {'DENIED', 'FAILED'}
                      or isinstance(result, Mapping) and result.get('ok') is False)
            if self.verbosity != 'compact' or failed:
                label = ('Warning' if failed else 'Login Doer' if event.get('phase') == 'login_doer'
                         else 'Observer' if event.get('role') == 'observer'
                         else 'Teacher' if event.get('role') == 'teacher' else 'Campaign Doer')
                source = _identifier(event.get('source'))
                if source and source not in {'model', 'doer', 'model_selected'} and not failed:
                    label = 'Controller' if source in {'controller', 'workflow', 'progression_fallback'} else 'Browser'
                outcome = code or ('OK' if event.get('ok') is True else '')
                parts = ['Calling' if start else 'Returned', tool, _arguments(event.get('arguments'))]
                if not start:
                    parts.extend((outcome, 'dispatch uncertain' if event.get('dispatch_uncertain') else '',
                                  _duration(event)))
                self.write(label, ' '.join(part for part in parts if part), stage)
        elif kind in _BROWSER_EVENTS or kind == 'sms_task_action':
            action = _identifier(event.get('action')) or kind
            if action == 'readback':
                return  # RCS publishes a dedicated Observer result for this read.
            elif kind == 'rcs_browser_operation' and isinstance(event.get('arguments'), Mapping):
                return  # The matching start/result events report actual MCP calls.
            else:
                failed = event.get('ok') is False or kind == 'browser_action_rejected'
                recovery = action in _RECOVERY_ACTIONS
                if self.verbosity != 'compact' or failed or recovery:
                    details = [action.replace('_', ' ')]
                    for key in ('operation', 'field', 'part', 'method', 'approach', 'destination', 'disposition',
                                'dispatch_source', 'dispatch_status'):
                        value = event.get(key)
                        details.append(value if isinstance(value, str) and value in _BROWSER_LABELS else _identifier(value))
                    if kind == 'rcs_browser_operation':
                        details.append(_approved_text(event.get('approved_value')))
                    details.extend(_keys(event.get('fields')))
                    details.extend(_keys(event.get('failed_predicates')))
                    distance = event.get('delta_y')
                    if type(distance) is int:
                        details.append(f'delta={distance}px')
                    details.extend((code, _duration(event)))
                    label = 'Warning' if failed else 'Recovery' if recovery else 'Browser'
                    self.write(label, ' | '.join(part for part in details if part), stage)
        elif kind in {'workflow_finished', 'campaign_reconciliation_result'}:
            outcome = code or _identifier(event.get('cleanup'))
            if outcome:
                self.write('Controller', outcome, stage)
        elif self.verbosity == 'verbose' and not raw_line:
            details = ' '.join(part for part in (_identifier(kind), code) if part)
            if details:
                self.write('Controller', details, stage)
        elif fallback:
            self._print(_plain(fallback))


def print_token_table(rows, *, title='Provider usage', stream=None):
    """Display actual usage, with cached input and reasoning shown as subsets."""
    stream = stream if stream is not None else sys.stdout
    columns = (
        ('iteration', 'Iteration'), ('role', 'Role'), ('requests', 'Requests'), ('input_tokens', 'Input'),
        ('output_tokens', 'Output'), ('total_tokens', 'Total'), ('cached_input_tokens', 'Cached input'),
        ('reasoning_tokens', 'Reasoning'),
    )
    rows = list(rows)
    if not any(row.get('iteration') is not None for row in rows):
        columns = columns[1:]

    def display(value):
        if type(value) is int:
            return f'{value:,}'
        return 'unavailable' if value is None else _plain(value)

    headings = tuple(header for _, header in columns)
    table = [tuple(display(row.get(key)) for key, _ in columns) for row in rows]
    widths = [max(len(value) for value in column) for column in zip(headings, *table, strict=True)]
    for index, row in enumerate((headings, *table)):
        if index == 0:
            print(_plain(title), file=stream)
        print('  '.join(
            value.ljust(width) if columns[position][0] == 'role' else value.rjust(width)
            for position, (value, width) in enumerate(zip(row, widths, strict=True))), file=stream, flush=True)
