"""The tests leave the persistent learning state alone (tests/conftest.py)."""
from app.config import ROOT
from app.state import Result
from deep_agents import controller


def test_login_teacher_notes_stay_out_of_the_persistent_folder():
    run = 'f' * 32
    path = controller.write_candidate(
        {'outcome': 'success', 'change_required': False, 'finding': 'Synthetic.', 'proposed_change': '',
         'evidence_events': [0], 'analysis_kind': 'no_change', 'worked': 'x', 'inefficiency': 'x', 'comparison': 'x'},
        [{}], Result.AUTHENTICATED_AND_VERIFIED, run)
    assert path.is_file() and not (ROOT / 'learning' / 'pass1_candidates' / path.name).exists()
