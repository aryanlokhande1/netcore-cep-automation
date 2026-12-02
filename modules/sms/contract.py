"""Fixed approval for the first SMS Preview validation."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from modules.whatsapp.contract import load_v2_payload


CREATE_URL = ('https://tprappin2r.netcoresmartech.com/bajajfinservmarket/admin/index.php/'
              'campaign/sms_campaign/create/sms/regular')
CAMPAIGN_NAME = '25nov_testing'
ENGINEERING_CAMPAIGN_NAME = '25nov_sms_final_testing'
TIMEZONE = 'Asia/Kolkata'
HISTORICAL_SCHEDULE = '2026-11-25T16:00:00+05:30'
PRIOR_PREVIEW_SCHEDULE = '2026-11-27T16:00:00+05:30'
RENEWED_FROM_SCHEDULE = '2026-12-02T16:00:00+05:30'
SCHEDULE = '2026-12-04T16:00:00+05:30'  # operator-approved schedule-only renewal, 2 December 2026
DUPLICATE_CHECK_UNAVAILABLE = frozenset({
    'CAMPAIGN_LIST_READINESS_FAILED', 'CAMPAIGN_SEARCH_CONTROL_NOT_ACTIONABLE',
    'CAMPAIGN_SEARCH_INPUT_NOT_VISIBLE', 'CAMPAIGN_SEARCH_TRIGGER_NOT_ACTIONABLE',
    'CAMPAIGN_SEARCH_RESULTS_NOT_VERIFIED', 'CAMPAIGN_NAME_AVAILABILITY_UNCONFIRMED',
    'CAMPAIGN_NAME_CHECK_REQUIRES_POPULATED_UNFILTERED_LIST', 'CAMPAIGN_SEARCH_INPUT_READBACK_FAILED',
})


class SMSPreviewPayload(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)

    tenant: Literal['bajajfinservmarket']
    create_url: Literal[CREATE_URL]
    campaign_name: Literal[CAMPAIGN_NAME, '25nov_sms_testing', ENGINEERING_CAMPAIGN_NAME]
    tag: Literal['test']
    audience_type: Literal['Segments/Lists']
    include_audience: Literal['agent_test']
    channel: Literal['bajajfinservmarket_bajajfinservdir',
                     'bajajfinservmarket_bajajfinservdirect']
    sender_id: Literal['BFDLPS']
    custom_domain: Literal['http://m.bmkts.in/']
    template: Literal['LP_SEC_HLF_SMS_RTCS_SEPT_24NOV']
    template_id: Literal[16683]
    send_type: Literal['Send later']
    schedule_datetime: Literal[SCHEDULE, RENEWED_FROM_SCHEDULE, '2026-11-28T16:00:00+05:30', PRIOR_PREVIEW_SCHEDULE, HISTORICAL_SCHEDULE, '2026-11-29T16:00:00+05:30']
    timezone: Literal[TIMEZONE]
    final_action: Literal['Preview']


def load_sms_payload(path, *, approved_digest):
    return load_v2_payload(path, approved_digest=approved_digest, model=SMSPreviewPayload)
