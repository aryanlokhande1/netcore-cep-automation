"""Launcher entry for the migrated WhatsApp campaign (``app.cli whatsapp-campaign``).

The lifecycle is the shared regular-campaign workflow (``modules/rcs/workflow.run``): LangGraph runs up to
three authorized iterations, each with fresh owned headed Chromium, the Login Doer and independent Login
verification, an exact expiring launch grant, one continuous WhatsApp Campaign Doer, the independent
Observer, sealed evidence, confirmed cleanup and then the shared Teacher. This module only binds the
WhatsApp channel and its isolated private state.
"""

from app.config import PRIVATE_STATE

STATE = PRIVATE_STATE / 'whatsapp' / 'campaign'  # attempts, claims, locks (redirected by tests)


async def run(args):
    from modules.rcs.workflow import run as run_regular_campaign
    from modules.whatsapp.campaign_channel import WHATSAPP

    if getattr(args, 'autonomous_login_only', False):
        from app.config import ConfigurationError

        raise ConfigurationError('Use the RCS launcher -LoginOnly for the Login-only diagnostic')
    return await run_regular_campaign(args, channel=WHATSAPP)
