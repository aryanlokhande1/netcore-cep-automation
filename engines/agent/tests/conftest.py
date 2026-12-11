"""Test isolation for persistent learning state."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# The folders whose content tools/private_state.py verifies. They are persistent volumes in the container.
PERSISTENT = ('.runtime-state', 'learning/strategies', 'learning/attempts', 'learning/cycles',
              'learning/whatsapp_setup', 'learning/pass1_candidates')


def persistent_files():
    found = {}
    for top in PERSISTENT:
        for path in (ROOT / top).rglob('*'):
            if path.is_file() and '__pycache__' not in path.parts:
                stat = path.stat()
                found[path.relative_to(ROOT).as_posix()] = (stat.st_size, stat.st_mtime_ns)
    return found


def pytest_sessionstart(session):
    session.config.persistent_before = persistent_files()


def pytest_sessionfinish(session):
    """A run that changed the persistent state fails, and names the files."""
    before, after = session.config.persistent_before, persistent_files()
    session.config.persistent_changes = sorted(
        name for name in before.keys() | after.keys() if before.get(name) != after.get(name))
    if session.config.persistent_changes:
        session.exitstatus = 1


def pytest_terminal_summary(terminalreporter):
    changes = getattr(terminalreporter.config, 'persistent_changes', [])
    if changes:
        terminalreporter.section('PERSISTENT STATE CHANGED BY THE TESTS')
        for name in changes:
            terminalreporter.line(name)


@pytest.fixture(autouse=True)
def isolated_generic_strategy_store(tmp_path_factory, monkeypatch):
    # A test never reads or writes the live procedural strategy store. modules/sms/learning.py also
    # refuses live-store writes under pytest, so a missed redirection fails instead of contaminating.
    # Each channel keeps its own store; RCS is redirected separately.
    from modules.rcs import learning as rcs_learning
    from modules.sms import learning

    monkeypatch.setattr(learning, 'STRATEGY_ROOT', tmp_path_factory.mktemp('strategy-store'))
    monkeypatch.setattr(rcs_learning, 'STRATEGY_ROOT', tmp_path_factory.mktemp('rcs-strategy-store'))
    from modules.whatsapp import campaign_learning, campaign_workflow

    monkeypatch.setattr(campaign_learning, 'STRATEGY_ROOT', tmp_path_factory.mktemp('whatsapp-strategy-store'))
    monkeypatch.setattr(campaign_workflow, 'STATE', tmp_path_factory.mktemp('whatsapp-campaign-state'))
    # Learned knowledge overlay: tests never touch the private runtime store.
    monkeypatch.setenv('NETCORE_KNOWLEDGE_STATE', str(tmp_path_factory.mktemp('knowledge-state')))
    from modules.segment import learning as segment_learning, workflow as segment_workflow

    monkeypatch.setattr(segment_learning, 'STRATEGY_ROOT', tmp_path_factory.mktemp('segment-strategy-store'))
    monkeypatch.setattr(segment_workflow, 'STATE', tmp_path_factory.mktemp('segment-state'))
    # The Login Teacher's notes otherwise go to learning/pass1_candidates, a persistent volume.
    from deep_agents import controller

    write, notes = controller.write_candidate, tmp_path_factory.mktemp('pass1-candidates')
    monkeypatch.setattr(controller, 'write_candidate',
                        lambda proposal, events, verification, run_id, directory=None:
                        write(proposal, events, verification, run_id, directory or notes))
