"""The four edits to shared files leave the campaign channels as they were."""
import inspect
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from modules.login import autonomous
from modules.login.autonomous import CampaignLaunchGrant
from modules.whatsapp.contract import V2Stop

DIGEST = 'a' * 64


def args(**changes):
    values = dict(autonomous_campaign=True, authorized_live=True, authorized_inference=True, accept_test_drafts=True,
                  launch_tenant='bajajfinservmarket', approve_payload_sha256=DIGEST,
                  launch_expires_at=(datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat())
    return NS(**{**values, **changes})


def segment(scope, **changes):
    return args(**{'segment_scope': scope, 'accept_segment_upload': True, 'accept_test_drafts': False, **changes})


def grant(arguments, channel):
    return CampaignLaunchGrant.from_args(arguments, channel=channel, digest=DIGEST, attempt_id=uuid4())


@pytest.mark.parametrize('channel', ['sms', 'rcs', 'whatsapp'])
def test_campaign_grants_are_unchanged(channel):
    assert grant(args(), channel).scope == autonomous.PREVIEW_SCOPE
    # The segment's acceptance and scope mean nothing to a campaign.
    assert grant(args(segment_scope=autonomous.SEGMENT_UPLOAD_SCOPE), channel).scope == autonomous.PREVIEW_SCOPE
    for changes in (dict(accept_test_drafts=False), dict(accept_test_drafts=False, accept_segment_upload=True),
                    dict(authorized_live=False), dict(authorized_inference=False), dict(autonomous_campaign=False),
                    dict(launch_tenant='other'), dict(approve_payload_sha256='b' * 64), dict(launch_expires_at='bad'),
                    dict(launch_expires_at='2099-01-01T00:00:00'), dict(launch_expires_at='2020-01-01T00:00:00+00:00')):
        with pytest.raises(V2Stop):
            grant(args(**changes), channel)


def test_segment_grants():
    assert grant(segment(autonomous.SEGMENT_UPLOAD_SCOPE), 'segment').scope == autonomous.SEGMENT_UPLOAD_SCOPE
    assert grant(segment(autonomous.SEGMENT_READ_ONLY_SCOPE, accept_segment_upload=False),
                 'segment').scope == autonomous.SEGMENT_READ_ONLY_SCOPE
    for arguments in (segment(autonomous.SEGMENT_UPLOAD_SCOPE, accept_segment_upload=False), args(),
                      segment(None), segment(autonomous.PREVIEW_SCOPE), segment(autonomous.LOGIN_ONLY_SCOPE),
                      segment(autonomous.SEGMENT_UPLOAD_SCOPE, authorized_live=False)):
        with pytest.raises(V2Stop):
            grant(arguments, 'segment')


@pytest.mark.asyncio
async def test_only_named_scopes_may_carry_a_payload():
    binding, browser, ident = NS(require_current=AsyncMock()), NS(), uuid4()
    for scope, allowed in ((autonomous.PREVIEW_SCOPE, True), (autonomous.SEGMENT_UPLOAD_SCOPE, True),
                           (autonomous.SEGMENT_READ_ONLY_SCOPE, True), (autonomous.LOGIN_ONLY_SCOPE, False),
                           ('ANYTHING_ELSE', False)):
        found = CampaignLaunchGrant('segment', DIGEST, str(ident), 'bajajfinservmarket',
                                    datetime.now(timezone.utc) + timedelta(minutes=5), scope)
        await found.bind(browser, binding)
        if allowed:
            await found.require(browser, binding, DIGEST, ident)
        else:
            with pytest.raises(V2Stop, match='SCOPE_EXCEEDED'):
                await found.require(browser, binding, DIGEST, ident)


def test_campaign_learning_still_shares_knowledge():
    from modules.rcs import learning as rcs
    from modules.segment import learning as segment_learning
    from modules.sms import learning as sms, review
    from modules.whatsapp import campaign_learning as whatsapp

    for learning in (sms, rcs, whatsapp):
        assert getattr(learning, 'SHARED_KNOWLEDGE', True) is True
    assert segment_learning.SHARED_KNOWLEDGE is False
    assert "getattr(learning, 'SHARED_KNOWLEDGE', True)" in inspect.getsource(review.review_generic_campaign)


def test_the_command_line():
    from app.cli import build_parser

    parsed = build_parser().parse_args(['segment', 'status'])
    assert (parsed.command, parsed.action, parsed.segment_scope) == ('segment', 'status', None)
    parsed = build_parser().parse_args(['rcs', '--approve-payload-sha256', DIGEST])
    assert parsed.command == 'rcs' and not hasattr(parsed, 'segment_scope')
