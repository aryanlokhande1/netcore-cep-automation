"""Live stage progress of one API job (docs/FALLBACK.md), for the service's GET /jobs/{job_id}.

The service names a job-scoped file and a token in the environment:
    NETCORE_AGENT_PROGRESS_FILE   where to append, one JSON object per line
    NETCORE_AGENT_PROGRESS_ID     echoed in every line, so the service never reads another run's events

The agent's own trace events (app/trace.py, already redacted) are translated here into a few fixed facts. Nothing
else from an event is copied: no field values, page text, prompts, model output or URLs. Observation only: the
writer never raises and never changes what the agent does.

Line: {"schema": "netcore.agent.progress", "schema_version": 1, "progress_id", "operation", "payload_sha256",
       "iteration", "seq", "ts", "event", "stage", "verification", "source"}
event: attempt_started | stage_started | stage_verified | login_operator_confirmed
stage: the service's names: login, setup, audience, content, schedule, preview_verified; segment

What verifies a stage (and nothing else does):
  login       authentication_verified (INDEPENDENTLY_VERIFIED) or unattended_tenant_verified: the independent
              verifier's two current observations of the tenant. An operator's confirmation is reported as
              login_operator_confirmed, never as verified.
  a campaign  transition_verified (DESTINATION_VERIFIED): the Observer read every required field of the stage
  stage       before Next Step and saw the next stage afterwards; for Preview, the Observer's Preview check.
              preview_reached verifies the Schedule source fields only: Preview itself stays unverified.
  segment     the list's create write resolved as verified (one request, accepted status, page confirmed).
Teacher events are never progress.
"""
import json
import os
from datetime import datetime, timezone

SCHEMA = 'netcore.agent.progress'
CAMPAIGN_STAGES = ('setup', 'audience', 'content', 'schedule', 'preview')
SERVICE_STAGE = {'login': 'login', 'entry': 'setup', 'setup': 'setup', 'audience': 'audience', 'content': 'content',
                 'schedule': 'schedule', 'preview': 'preview_verified'}


def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


class ProgressWriter:
    def __init__(self, path, progress_id, operation, payload_sha256):
        self.path, self.progress_id, self.operation, self.payload_sha256 = path, progress_id, operation, payload_sha256
        self.segment = operation == 'segment'
        self.seq, self.iterations, self.started, self.broken = 0, {}, set(), False
        self.stream = open(path, 'a', encoding='utf-8')
        self.write('attempt_started', None, None, 'campaign_job', None)

    def __call__(self, event):
        """Trace sink: one redacted agent event."""
        if self.broken or not isinstance(event, dict):
            return
        try:
            iteration = self.iteration(event.get('iteration_id'))
            for kind, stage, verification in self.translate(event):
                if kind == 'stage_started':
                    if (iteration, stage) in self.started:
                        continue
                    self.started.add((iteration, stage))
                self.write(kind, stage, verification, source(event), iteration)
        except Exception:                                   # progress must never cost the run
            self.broken = True

    def iteration(self, ident):
        if not isinstance(ident, str):
            return None
        return self.iterations.setdefault(ident, len(self.iterations) + 1)

    def translate(self, event):
        kind, role = event.get('kind'), event.get('role')
        if role == 'teacher' or event.get('phase') == 'teacher' or not isinstance(kind, str):
            return []
        if kind == 'authentication_verified' and event.get('result') == 'INDEPENDENTLY_VERIFIED' or (
                kind == 'unattended_tenant_verified' and event.get('authentication_verified') is True):
            return [] if self.segment else [('stage_verified', 'login', 'independent_authentication')]
        if kind == 'login_verification' and event.get('verification') == 'OPERATOR_CONFIRMED':
            return [] if self.segment else [('login_operator_confirmed', 'login', 'operator_confirmed')]
        found = []
        action = event.get('action') if kind.endswith('_browser_operation') else None
        if self.segment:
            if action == 'create' and event.get('ok') is True and event.get('dispatch_status') == 'DISPATCHED':
                found.append(('stage_verified', 'segment', 'write_verified'))
            return found or [('stage_started', 'segment', None)]
        if action == 'transition_verified' and event.get('ok') is True \
                and event.get('dispatch_status') == 'DESTINATION_VERIFIED':
            source_stage, destination = event.get('from_stage'), event.get('destination')
            if source_stage in CAMPAIGN_STAGES:
                found.append(('stage_verified', SERVICE_STAGE[source_stage], 'observer'))
            if destination == 'preview':                    # reached only with the Observer's Preview check
                found.append(('stage_verified', 'preview_verified', 'observer'))
            elif destination in CAMPAIGN_STAGES:
                found.append(('stage_started', SERVICE_STAGE[destination], None))
            return found
        if action == 'preview_reached' and event.get('from_stage') in CAMPAIGN_STAGES:
            return [('stage_verified', SERVICE_STAGE[event['from_stage']], 'observer'),
                    ('stage_started', 'preview_verified', None)]
        stage = event.get('stage')
        if stage in SERVICE_STAGE and role in ('doer', 'observer', 'controller', None):
            return [('stage_started', SERVICE_STAGE[stage], None)]
        return []

    def write(self, kind, stage, verification, origin, iteration):
        self.seq += 1
        line = {'schema': SCHEMA, 'schema_version': 1, 'progress_id': self.progress_id, 'operation': self.operation,
                'payload_sha256': self.payload_sha256, 'iteration': iteration, 'seq': self.seq, 'ts': now(),
                'event': kind, 'stage': stage, 'verification': verification, 'source': origin}
        self.stream.write(json.dumps(line, separators=(',', ':')) + '\n')
        self.stream.flush()


def source(event):
    """The agent event that caused a line: its kind, and its action for a browser operation. Names only."""
    kind, action = str(event.get('kind'))[:60], event.get('action')
    return f'{kind}:{action}'[:100] if isinstance(action, str) else kind


def install(operation, payload_sha256, environ=None):
    """Called once by modules.campaign_job. Without both variables (a run outside the API), nothing happens."""
    environ = os.environ if environ is None else environ
    path, progress_id = environ.get('NETCORE_AGENT_PROGRESS_FILE'), environ.get('NETCORE_AGENT_PROGRESS_ID')
    if not path or not progress_id:
        return None
    try:
        from app import trace

        writer = ProgressWriter(path, progress_id, operation, payload_sha256)
        trace.PROGRESS_SINK = writer
        return writer
    except Exception as error:
        print(f'[FALLBACK] live progress is off ({type(error).__name__})', flush=True)
        return None
