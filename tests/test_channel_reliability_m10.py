"""Channel reliability corrections after the 4 December third set of live runs (doubles; not live evidence).

- WhatsApp f0b60549: right after Setup navigation the application swapped the owned tab's document; the first
  read-only Observer sample saw two different protected documents and stopped the run as unsafe.
- SMS 3610874e: the active Teacher version no longer equalled a re-render by changed code and stopped the channel
  before the Doer started (covered in test_sms_procedural_learning).
- RCS fa0a8f92 / SMS a3d65904: Preview displayed labels whose values could not be read (Time to live:, When to
  send:) and RCS required schedule/timezone/TTL rows the Preview never displays, although every one of those fields
  had verified at its stage before Save and Preview was allowed.
"""

import json
from types import SimpleNamespace

import pytest
from stagehand.rpc_client import RPCError

from modules.rcs import contract as rcs_contract
from modules.rcs.channel_profile import RCS
from modules.rcs.observer import SAMPLE_ATTEMPTS, Observer
from modules.sms.workflow import verified_stage
from modules.whatsapp.campaign_channel import WHATSAPP
from modules.whatsapp.contract import V2Stop

from test_whatsapp_campaign_channel import PAYLOAD as WA_PAYLOAD  # noqa: E402

PAYLOAD = json.loads(rcs_contract.PAYLOAD_FILE.read_bytes())


def rpc_error(message):
    return RPCError(SimpleNamespace(code=-32000, data=None, message=message))
A = ('t', 's', 1, 1, 'f', 'loader-a', 'https://x/#setup')
B = ('t', 's', 1, 2, 'f', 'loader-b', 'https://x/#setup')


def observer(documents, evaluations, channel=RCS):
    """An Observer whose protect() yields ``documents`` in order and whose page read yields ``evaluations``."""
    events = []
    obs = Observer.__new__(Observer)
    documents, evaluations = list(documents), list(evaluations)

    async def protect(allow_source=None):
        return documents.pop(0)

    async def evaluate(script):
        result = evaluations.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    trace = SimpleNamespace(agent_event=lambda kind, **data: events.append((kind, data)) or len(events))
    obs.__dict__.update(channel=channel, stage='setup', payload=PAYLOAD if channel is RCS else WA_PAYLOAD, coherence=[], protect=protect,
                        browser=SimpleNamespace(page=SimpleNamespace(evaluate=evaluate), trace=trace))
    return obs, events


FACTS = {'duplicate': False, 'visible_stage': True}


@pytest.mark.asyncio
async def test_a_document_swap_during_a_read_only_sample_is_read_again_not_a_stop():
    obs, events = observer([A, B, B, B], [FACTS, {**FACTS, 'second': True}])
    facts, document = await obs.sample()
    assert document == B and facts['second'] is True
    assert [row['failed_predicates'] for row in obs.coherence] == [['document_stable_during_observation']]


@pytest.mark.asyncio
async def test_a_lost_execution_context_is_read_again_but_other_errors_still_raise():
    lost = rpc_error('Execution context was destroyed, most likely because of a navigation')
    obs, _ = observer([A, B, B], [lost, FACTS])
    assert (await obs.sample())[1] == B
    obs, _ = observer([A], [rpc_error('Protocol error: something else')])
    with pytest.raises(RPCError):
        await obs.sample()


@pytest.mark.asyncio
async def test_a_document_that_never_settles_still_stops_after_the_bound():
    documents = [doc for index in range(SAMPLE_ATTEMPTS) for doc in (('d', index), ('d', index, 'moved'))]
    obs, _ = observer(documents, [FACTS] * SAMPLE_ATTEMPTS, channel=WHATSAPP)
    with pytest.raises(V2Stop) as stop:
        await obs.sample()
    assert stop.value.code == 'WHATSAPP_OBSERVATION_DOCUMENT_CHANGED' and stop.value.unsafe


@pytest.mark.asyncio
async def test_a_duplicate_campaign_name_is_still_terminal():
    obs, _ = observer([A, A], [{**FACTS, 'duplicate': True}])
    with pytest.raises(V2Stop, match='RCS_DUPLICATE_CAMPAIGN_NAME'):
        await obs.sample()


def test_rcs_and_whatsapp_share_one_preview_rule():
    """Identity by the exact campaign name; every other field verified at Preview only when displayed readably."""
    for channel in (RCS, WHATSAPP):
        assert channel.preview_required == ('campaign_name',)
        assert set(channel.stage_fields['schedule']) | {'timezone'} <= set(channel.preview_optional) | {'timezone'}
    assert {'send_later', 'schedule', 'ttl', 'timezone', 'bot_name', 'tags', 'exclude',
            'template_name'} <= set(RCS.preview_optional)


def rcs_preview(rows, *, original_ttl=None):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    obs = Observer.__new__(Observer)
    obs.__dict__.update(channel=RCS, payload={'schedule': {'timezone': 'Asia/Kolkata'}},
                        original_ttl=original_ttl, original_ttl_mode=None)
    facts = {'preview': rows, 'visible_stage': True, 'preview_ready': True, 'preview_diagnostics': None}
    return obs.preview(facts, datetime(2026, 12, 4, 16, 0, tzinfo=ZoneInfo('Asia/Kolkata')))


def test_rcs_preview_rests_undisplayed_schedule_fields_on_their_stage_readback():
    displayed = {'campaign_name': True, 'bot_name': True, 'tags': True, 'exclude': True, 'template_name': True,
                 'send_later': None, 'schedule': None, 'timezone': None, 'ttl': None}
    verdict = rcs_preview(displayed)
    assert verdict['preview_verified'] is True and verdict['campaign_identity_verified'] is True
    assert {'send_later', 'schedule', 'timezone', 'ttl'} <= set(verdict['not_displayed_at_preview'])
    # Displayed but different values still fail closed.
    assert rcs_preview({**displayed, 'bot_name': False})['unverified_fields'] == ['bot_name']
    assert rcs_preview({**displayed, 'schedule': 'Dec 05, 2026 04:00 PM'})['unverified_fields'] == ['schedule']
    assert rcs_preview({**displayed, 'campaign_name': None})['preview_verified'] is False
    # Section text read under the "Schedule" heading is not a schedule value: unreadable, not a mismatch.
    heading = rcs_preview({**displayed, 'schedule': 'When to send:Send laterTime to live:Dec 06, 2026 04:00 PM'})
    assert heading['preview_verified'] is True and heading['unreadable_at_preview'] == ['schedule']


def sms_preview(**states):
    base = {'displayed': True, 'readable': True, 'matched': True, 'mismatched': False}
    preview = {'campaign_name': dict(base), 'campaign_id': '123',
               **{key: {**base, **value} for key, value in states.items()}}
    return {'stage': 'preview', 'stage_visible': True, 'preview': preview}


def test_sms_preview_unreadable_value_rests_on_stage_readback_and_a_mismatch_fails():
    from modules.sms.executor import STAGES

    prior = {name: True for stage, fields in STAGES.items() if stage != 'preview' for name in fields}
    prior.update(template_id=True, timezone=True)
    unreadable = sms_preview(send_type={'readable': False, 'matched': False})
    assert verified_stage({**unreadable, 'prior_verified_fields': prior})
    assert not verified_stage({**unreadable, 'prior_verified_fields': {**prior, 'send_type': False}})
    assert not verified_stage({**sms_preview(send_type={'matched': False, 'mismatched': True}),
                               'prior_verified_fields': prior})
    assert not verified_stage({**sms_preview(campaign_name={'readable': False, 'matched': False}),
                               'prior_verified_fields': prior})
    # A readback without the newer predicate keeps the earlier strict rule.
    legacy = sms_preview(send_type={'matched': False})
    for state in legacy['preview'].values():
        if isinstance(state, dict):
            del state['mismatched'], state['readable']
    assert not verified_stage({**legacy, 'prior_verified_fields': prior})


async def entry_tools(documents, guard_results):
    """CampaignTools.open() with doubles: protect() yields ``documents``; guard_writes yields ``guard_results``."""
    from test_stage_route_m9 import tools_for

    visible = {'stage': 'setup', 'visible': True, 'fields': {}}
    tools = tools_for(WHATSAPP, [visible])
    documents, guard_results, installed = list(documents), list(guard_results), []

    async def protect(*args, **kwargs):
        return documents.pop(0) if len(documents) > 1 else documents[0]

    async def guard(document):
        outcome = guard_results.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        installed.append(document)

    async def false(*args, **kwargs):
        return False
    tools.browser.navigate = false
    tools.observer.protect = tools.protect = protect
    tools.guard_writes = guard
    tools.dismiss_update_banner, tools.dismiss_setup_popup = false, false
    return tools, installed


@pytest.mark.asyncio
async def test_entry_rebinds_a_setup_document_swapped_while_the_commit_guard_was_installed():
    guard_lost = V2Stop('WHATSAPP_COMMIT_GUARD_UNAVAILABLE', owner='authorization', unsafe=True)
    # source, bound A, (guard fails) check sees B, bound B, guard installed on B.
    tools, installed = await entry_tools([A, A, B, B], [guard_lost, None])
    assert (await tools.open())['ok'] and installed == [B]
    assert any(event['action'] == 'setup_document_rebound' for event in tools.events)
    # The guard failed on a document that did not change: still a stop, before any write.
    tools, installed = await entry_tools([A, A, A], [guard_lost])
    with pytest.raises(V2Stop, match='WHATSAPP_COMMIT_GUARD_UNAVAILABLE'):
        await tools.open()
    assert installed == []


def test_a_stop_after_payload_approval_but_before_the_campaign_doer_does_not_block_the_next_attempt(tmp_path):
    """Live 3610874e stopped at strategy load after payload approval: a reservation, handoff evidence with zero
    mutations, no sealed attempt evidence. Its trace never left the Login phase and opened no MCP scope. That
    reservation must not block the next fresh SMS attempt; a copy showing any campaign activity still does."""
    import shutil
    from pathlib import Path

    from app.config import PRIVATE_STATE
    from modules.sms import eligibility

    run = '3610874e1c944a5c9a9069a8e3a52ed4'
    artifact = Path('outputs/human-assisted') / f'login-whatsapp-{run}'
    if not artifact.exists():
        pytest.skip('retained live evidence is not present in this checkout')
    attempt = json.loads((artifact / 'sms-result.json').read_text())['independent_attempt_id']
    reserved = PRIVATE_STATE / 'sms-preview' / 'independent-attempts' / f'{attempt}.reserved'
    payload, digest = eligibility.load_sms_payload(eligibility.PAYLOAD_FILE, approved_digest=eligibility.APPROVED_DIGEST)
    identity = {key: getattr(payload, key) for key in ('tenant', 'campaign_name', 'create_url')}
    link = eligibility.unclaimed_reservation_link(reserved, expected_digest=digest, expected_identity=identity)
    assert link['run_id'] == run and link['claimed'] is False and 'execution_trace_sha256' in link

    def copy(mutate):
        root = tmp_path / mutate.__name__
        (root / 'outputs' / 'human-assisted').mkdir(parents=True)
        shutil.copytree(artifact, root / 'outputs' / 'human-assisted' / artifact.name)
        shutil.copy(Path('outputs') / f'{run}-summary.json', root / 'outputs')
        mutate(root / 'outputs' / 'human-assisted' / artifact.name)
        with pytest.raises(Exception, match='unclaimed reservation'):
            eligibility.unclaimed_reservation_link(reserved, root=root, expected_digest=digest,
                                                   expected_identity=identity)

    def possible_persistence(directory):
        outcome = json.loads((directory / 'sms-result.json').read_text())
        outcome['dashboard_handoff_evidence']['possible_persistence'] = True
        (directory / 'sms-result.json').write_text(json.dumps(outcome))

    def trace_changed(directory):  # no longer the manifest-bound trace
        (directory / 'agent-trace.json').write_bytes((directory / 'agent-trace.json').read_bytes() + b' ')

    copy(possible_persistence)
    copy(trace_changed)
