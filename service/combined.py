"""The combined request: one segment (created from an S3 CSV, or reused) and one campaign. Pure functions.

A combined request goes to a campaign endpoint and is told apart from a campaign-only payload by its "segment" and
"campaign" fields. It is turned into the engines' own payloads, which stay unchanged: the make_segment payload,
and the make_campaign_<channel> payload whose audience includes exactly the segment's list. Description:
docs/WORKFLOW.md.
"""
import json
import re
from dataclasses import dataclass

# campaign endpoint -> the operation name its combined jobs are stored under
WORKFLOWS = {"campaign_whatsapp": "workflow_whatsapp", "campaign_sms": "workflow_sms", "campaign_rcs": "workflow_rcs"}
CAMPAIGN_OF = {workflow: campaign for campaign, workflow in WORKFLOWS.items()}
AUDIENCE_TYPE = {"whatsapp": "Lists/Segments", "sms": "Segments/Lists", "rcs": "Lists/Segments"}
SEGMENT_MODES = ("create", "reuse")
REFERENCE = ("segment_id", "list_name", "list_id")
SEGMENT_ID = re.compile(r"[0-9a-f]{32}")


class Invalid(ValueError):
    def __init__(self, details: list) -> None:
        super().__init__("; ".join(details))
        self.details = details


def is_combined(payload: dict) -> bool:
    return "segment" in payload or "campaign" in payload


def target(name: str) -> str:
    """What makes two names the same name."""
    return " ".join(name.casefold().split())


def encode(payload: dict) -> bytes:
    """The bytes an engine gets. Deterministic, so the worker regenerates exactly what was validated."""
    return json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8") + b"\n"


@dataclass(frozen=True)
class Plan:
    channel: str
    segment_mode: str           # create | reuse
    list_name: str              # the list the campaign's audience includes
    segment: dict | None        # create: the make_segment payload
    reference: dict | None      # reuse: segment_id, list_name, list_id
    campaign: dict              # the make_campaign_<channel> payload

    def segment_bytes(self) -> bytes:
        return encode(self.segment)

    def campaign_bytes(self) -> bytes:
        return encode(self.campaign)


def plan(channel: str, payload: dict) -> Plan:
    """The engines' payloads from a combined request. Raises Invalid with one message per problem. The engines'
    own validators then check the generated payloads; this checks only what is new in the combined form."""
    problems = [f"{key}: not a field of a combined request" for key in payload if key not in
                ("channel", "segment", "campaign")]
    segment, campaign = payload.get("segment"), payload.get("campaign")
    if not isinstance(segment, dict):
        problems.append("segment: must be an object")
        segment = {}
    if not isinstance(campaign, dict):
        problems.append("campaign: must be an object")
        campaign = {}
    mode = segment.get("mode")
    if mode not in SEGMENT_MODES:
        problems.append('segment.mode: must be "create" or "reuse"')
    fields = {k: v for k, v in segment.items() if k != "mode"}
    list_name = fields.get("list_name")
    if not isinstance(list_name, str) or not list_name.strip():
        problems.append("segment.list_name: must be a name")
    reference = None
    if mode == "create":
        if "operation" in fields:
            problems.append("segment.operation: set by the service; leave it out")
        if not isinstance(fields.get("s3_uri"), str):
            problems.append("segment.s3_uri: required, as s3://bucket/key.csv")
    elif mode == "reuse":
        problems += [f"segment.{key}: not a field of a reused segment" for key in fields if key not in REFERENCE]
        if not (isinstance(fields.get("segment_id"), str) and SEGMENT_ID.fullmatch(fields["segment_id"])):
            problems.append("segment.segment_id: required, as an earlier job's result gave it")
        if not isinstance(fields.get("list_id"), str) or not fields["list_id"].strip():
            problems.append("segment.list_id: required, as an earlier job's result gave it")
        reference = {key: fields.get(key) for key in REFERENCE}
    if "channel" in campaign:
        problems.append("campaign.channel: give the channel once, at the top level")
    audience = campaign.get("audience")
    if not isinstance(audience, dict):
        problems.append("campaign.audience: must be an object")
        audience = {}
    if "include" in audience:
        problems.append("campaign.audience.include: leave it out; the audience is the segment's list")
    if problems:
        raise Invalid(problems)
    generated = {"channel": channel, **campaign,
                 "audience": {"type": AUDIENCE_TYPE[channel], **audience, "include": [list_name]}}
    return Plan(channel, mode, list_name, {"operation": "create_list_bulk_upload", **fields} if mode == "create"
                else None, reference, generated)


def reference_problem(found: dict | None, reference: dict, mode: str) -> str | None:
    """Why a reused segment may not be used, or None. found: the registry's record (Store.segment)."""
    if found is None or found["mode"] != mode:
        return "segment.segment_id: no verified segment has this ID"
    if found["list_name"] != reference["list_name"]:
        return "segment.list_name: not the list of this segment"
    if found["list_id"] is None or found["list_id"] != reference["list_id"]:
        return "segment.list_id: not the list ID of this segment"
    if not found["record"].get("upload_accepted"):
        return "segment.segment_id: Netcore did not accept this segment's upload"
    return None
