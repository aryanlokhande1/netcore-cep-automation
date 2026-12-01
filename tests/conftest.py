"""Test isolation for persistent learning state."""

import pytest


@pytest.fixture(autouse=True)
def isolated_generic_strategy_store(tmp_path_factory, monkeypatch):
    # A test never reads or writes the live procedural strategy store. modules/sms/learning.py also
    # refuses live-store writes under pytest, so a missed redirection fails instead of contaminating.
    from modules.sms import learning

    monkeypatch.setattr(learning, 'STRATEGY_ROOT', tmp_path_factory.mktemp('strategy-store'))
