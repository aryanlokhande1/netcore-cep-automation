"""Campaign run metrics from trace events, without a model.

Works on the in-run trace (``trace.events`` rows wrapping ``agent_execution``) and on a retained
``terminal-events.jsonl``, so live runs and historical baselines are measured the same way.

Token rules: provider-reported usage only. ``cached_input_tokens`` and ``reasoning_tokens`` are subsets of input
and output; ``uncached_input_tokens`` = input - cached. A request without reported usage is counted in
``usage_missing`` and contributes nothing (missing is unavailable, never zero). Local estimates
(``provider_dispatch_ready`` components) are reported separately as prompt composition, never as usage.

    python -m learning.run_metrics <artifact directory or terminal-events.jsonl> [...]
"""

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

STAGES = ('entry', 'setup', 'audience', 'content', 'schedule', 'preview')
USAGE = ('input_tokens', 'cached_input_tokens', 'output_tokens', 'reasoning_tokens')
DISPATCHED = frozenset({'DISPATCHED', 'OUTCOME_UNVERIFIED', 'PERFORMED'})


def _rows(events):
    for row in events:
        yield row.get('agent_execution', row) if isinstance(row, dict) else {}


def _blank():
    return {'requests': 0, 'usage_missing': 0, **dict.fromkeys(USAGE, 0)}


def _add(bucket, usage):
    bucket['requests'] += 1
    if not usage or not isinstance(usage.get('input_tokens'), int):
        bucket['usage_missing'] += 1
        return
    for key in USAGE:
        if isinstance(usage.get(key), int):
            bucket[key] += usage[key]


def _finish(bucket):
    bucket['uncached_input_tokens'] = bucket['input_tokens'] - bucket['cached_input_tokens']
    return bucket


def campaign_metrics(events):
    rows = list(_rows(events))
    stage = 'entry'
    invocation_stage, invocation_role, started = {}, {}, {}
    roles, doer_stages = defaultdict(_blank), defaultdict(_blank)
    components = defaultdict(lambda: defaultdict(int))
    browser_calls, operations, readbacks = Counter(), Counter(), Counter()
    observations = Counter()
    dispatches = uncertain = 0
    guidance, windows = [], Counter()
    first_seen, last_seen = {}, {}
    for row in rows:
        kind = str(row.get('kind') or '')
        recorded = row.get('task_stage') or row.get('stage')
        if recorded in STAGES and row.get('role') != 'teacher' and 'login' not in str(row.get('phase') or ''):
            stage = recorded  # legacy traces stamp Doer requests 'login'; the campaign stage comes from events
        if kind == 'model_invocation':
            invocation_stage[row.get('id')] = stage
            role = row.get('role') or 'unknown'
            # The Login Doer and the task Doer share the role name; the phase separates them.
            invocation_role[row.get('id')] = 'login_doer' if 'login' in str(row.get('phase') or '') else role
            started[row.get('id')] = row.get('timestamp')
        elif kind == 'model_result':
            ref = row.get('invocation_id')
            role = invocation_role.get(ref, row.get('role') or 'unknown')
            _add(roles[role], row.get('usage'))
            if role == 'doer':
                at = invocation_stage.get(ref, stage)
                _add(doer_stages[at], row.get('usage'))
                first_seen.setdefault(at, started.get(ref) or row.get('timestamp'))
                last_seen[at] = row.get('timestamp')
        elif kind == 'provider_dispatch_ready' and invocation_role.get(row.get('invocation_id')) == 'doer':
            at = invocation_stage.get(row.get('invocation_id'), stage)
            for name, value in (row.get('components') or {}).items():
                if isinstance(value, int):
                    components[at][name] += value
            components[at]['estimated_requests'] += 1
        elif kind == 'browser_capability':
            browser_calls[row.get('tool')] += 1
            if row.get('dispatch_status') in DISPATCHED:
                dispatches += 1
            if row.get('dispatch_status') == 'OUTCOME_UNVERIFIED':
                uncertain += 1
            if row.get('tool') == 'browser_observe':
                observations['unchanged' if row.get('unchanged') else 'new'] += 1
        elif kind.endswith('_browser_operation'):
            operations[row.get('action') or row.get('operation')] += 1
        elif kind.endswith('_stage_readback'):
            readbacks[row.get('stage')] += 1
        elif kind.endswith('_doer_stage_guidance') and row.get('view_bytes'):
            guidance.append({key: row.get(key) for key in ('stage', 'view_bytes', 'full_strategy_bytes',
                                                           'view_sha256', 'knowledge_ids')})
        elif kind.endswith('_doer_context_window'):
            windows['requests'] += 1
            windows['prefix_stable'] += bool(row.get('prefix_stable'))
    doer = {name: _finish(value) for name, value in doer_stages.items()}
    return {
        'requests_by_role': {name: _finish(value) for name, value in roles.items()},
        'doer_by_stage': {name: {**doer[name], 'first_request_at': first_seen.get(name),
                                 'last_request_at': last_seen.get(name)} for name in STAGES if name in doer},
        'doer_prompt_composition_estimate': {name: dict(value) for name, value in components.items()},
        'browser_calls': dict(browser_calls), 'channel_operations': dict(operations),
        'dispatches': dispatches, 'uncertain_dispatches': uncertain,
        'observer_readbacks_by_stage': dict(readbacks), 'observations': dict(observations),
        'stage_guidance': guidance, 'context_window': dict(windows),
    }


def load(path):
    path = Path(path)
    if path.is_dir():
        path = path / 'terminal-events.jsonl'
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


if __name__ == '__main__':
    for argument in sys.argv[1:]:
        print(json.dumps({'source': Path(argument).name, **campaign_metrics(load(argument))}, indent=1))
