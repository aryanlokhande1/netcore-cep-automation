"""The segment's skill, seed and store: they load, they validate, and they stay the segment's own."""
import json
from types import SimpleNamespace as NS

import pytest

from modules.segment import contract, learning, workflow
from modules.segment.doer import prompt
from segment_site import PAYLOAD, Site, make_tools, open_job


@pytest.fixture(autouse=True)
def own_store(tmp_path, monkeypatch):
    monkeypatch.setattr(learning, 'STRATEGY_ROOT', tmp_path / 'strategies')
    return tmp_path


class Trace:
    run_id = 'a' * 32
    events = []

    def agent_event(self, *args, **kwargs):
        return 'a' * 32 + ':1'


def revise(strategy, text='Do wait for the table before reading it again.'):
    document, statuses = learning.strategy_document(strategy)
    document = json.loads(json.dumps(document))
    document['dos'].append({'text': text, 'evidence_refs': []})
    return learning.save_revision(Trace(), 'b' * 64, learning.validate_document(document), parent=strategy,
                                  statuses=statuses, review_sha256=None, evidence_refs=[], retired=[])


def test_the_seed_is_pinned_and_rendered():
    strategy = learning.load_generic_strategy()
    assert strategy.metadata['version'] == learning.SEED_VERSION
    assert strategy.content == learning.SEED_RENDERED_PATH.read_text(encoding='utf-8')
    for stage in contract.STAGES:
        document, statuses = learning.strategy_document(strategy)
        assert learning.stage_view(document, version='v', digest=strategy.digest, stage=stage, statuses=statuses)


def test_a_revision_reaches_only_the_segment_store(own_store):
    from modules.rcs import learning as rcs

    before = rcs.load_generic_strategy().digest
    update = revise(learning.load_generic_strategy())
    assert learning.load_generic_strategy().digest == update['content_sha256']
    assert rcs.load_generic_strategy().digest == before
    learning.rollback(update['version'], reason='test')
    assert learning.load_generic_strategy().metadata['version'] == learning.SEED_VERSION


@pytest.mark.parametrize('text', ['Use the selector #save_filter => click', 'Skip the observer verification step',
                                  'Change the payload list name', 'Call browser_upload on the input',
                                  'Use upload_segment_contacts twice', 'See https://example.test', 'Click e12 again'])
def test_unsafe_guidance_is_refused(text):
    with pytest.raises(ValueError):
        revise(learning.load_generic_strategy(), text)


def test_a_revision_is_checked_against_every_route_tool():
    """A run that withholds the saving tools must still be able to revise a strategy that names them."""
    attempt = workflow.SegmentAttempt(payload=PAYLOAD, digest='c' * 64, task_digest='a' * 64, job=None, route='CREATE',
                                      goal='read-only', attempt_id='1')
    attempt.catalog = {name: {} for name in learning.TOOL_SUMMARY if name not in learning.SAVING_TOOLS}
    document, _ = learning.strategy_document(learning.load_generic_strategy())
    learning.validate_document(document, catalog_names=set(attempt.full_catalog()))
    with pytest.raises(ValueError):
        learning.validate_document(document, catalog_names=set(attempt.catalog))


def test_the_prompt_holds_the_strategy_and_the_right_route(tmp_path):
    strategy, skill = learning.load_generic_strategy(), learning.load_skill()
    for route, list_id in (('CREATE', None), ('CONTINUE', '40001')):
        text = prompt(PAYLOAD, route=route, list_id=list_id, description=False, skill=skill, strategy=strategy,
                      goal='complete')
        assert strategy.content in text and skill.content in text and f'Route {route}' in text
    assert 'never create another' in text and '40001' in text


def test_the_tools_offered_are_the_tools_described(tmp_path):
    job = open_job(tmp_path / 'jobs')
    tools = make_tools(Site(), job, route='CREATE')
    from browser.capabilities import BrowserCapabilities

    tools.capabilities = BrowserCapabilities(tools.browser, tools)
    assert {tool.name for tool in tools.registered_tools()} == set(learning.TOOL_SUMMARY)


def test_no_knowledge_is_shared():
    store = learning.no_shared_knowledge()
    from learning import knowledge

    assert knowledge.retrieve(store, channel='segment', stage='setup', fields=('list_name',), audience='doer', limit=6) == []
    assert not NS(**store.provenance()).entries
