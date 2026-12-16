"""The four operations: endpoint, and the payload as Swagger shows it. The campaign endpoints also take the
combined request (service/combined.py); combined_schema shows it.

The schemas below are documentation. The engine's own validators decide (engines/script/run.py and
segment/payload.py); tests/test_contracts.py checks that the two agree.
"""
import copy
import json
from dataclasses import dataclass
from pathlib import Path

EXAMPLES = Path(__file__).with_name("examples")


@dataclass(frozen=True)
class Operation:
    path: str
    selector: str               # the payload field that names the workflow, and its value for this endpoint
    value: str
    name_field: str             # what Netcore calls the thing; one job per name
    summary: str
    schema: dict

    @property
    def example(self) -> dict:
        return json.loads((EXAMPLES / f"{self.path.removeprefix('/')}.json").read_text(encoding="utf-8"))

    @property
    def combined_example(self) -> dict:
        """Campaign endpoints: a combined request for this channel."""
        return json.loads((EXAMPLES / f"combined_{self.value}.json").read_text(encoding="utf-8"))


def _object(properties: dict, optional: tuple = ()) -> dict:
    return {"type": "object", "properties": properties, "additionalProperties": False,
            "required": [key for key in properties if key not in optional]}


def _text(description: str | None = None, **more) -> dict:
    return {"type": "string", **({"description": description} if description else {}), **more}


def _names(low: int, high: int, description: str) -> dict:
    return {"type": "array", "items": {"type": "string"}, "minItems": low, "maxItems": high, "description": description}


BOOL = {"type": "boolean"}


def _campaign(channel: str, setup: dict, content: dict, optional: dict, audience_type: str, ttl: bool = False,
              exclude_required: bool = True) -> dict:
    audience = _object({"type": _text(enum=[audience_type]),
                        "include": _names(1, 10, "Existing lists or segments"),
                        "exclude_enabled": BOOL,
                        "exclude": {"type": "array", "items": {"type": "string"}, "maxItems": 10,
                                    "description": "Required when exclude_enabled is true, otherwise empty"}},
                       ("exclude",) if exclude_required else ("exclude", "exclude_enabled"))
    schedule = {"type": _text(enum=["send_later"]), "date": _text("YYYY-MM-DD"), "time": _text("HH:MM, 24-hour"),
                "timezone": _text("IANA name; the time must be in the future")}
    if ttl:
        schedule["ttl"] = _text(enum=["preserve_default"])
    return _object({"channel": _text(enum=[channel]), "campaign_name": _text("At most 100 characters"), **setup,
                    "tags": _names(1, 5, "Existing tags"), "audience": audience, "content": _object(content),
                    "schedule": _object(schedule, ("ttl",)), **optional}, tuple(optional))


TEMPLATE = {"template_name": _text("Existing template")}
ANALYTICS = {"google_analytics_tracking": BOOL,
             "utm_source": _text("Source. Send with use_case_name, and google_analytics_tracking true"),
             "use_case_name": _text("Term. Send with utm_source. Campaign becomes campaign_name, Content blank; "
                                    "Medium keeps Netcore's value; a blank RCS Medium becomes RCS")}
COLUMNS = ("CUSTID", "EMAIL", "MOBILE", "FIRSTNAME")

OPERATIONS = {
    "segment": Operation(
        "/make_segment", "operation", "create_list_bulk_upload", "list_name",
        "Create a list and upload a CSV from S3 into it",
        _object({
            "operation": _text(enum=["create_list_bulk_upload"]),
            "list_name": _text("New name: letters, digits, space, _ - &; at most 100 characters (30 or fewer is best)"),
            "list_description": _text(maxLength=500),
            "s3_uri": _text("s3://bucket/key.csv; the configured default when absent"),
            "audience_type": _text(enum=["identified"]), "upload_method": _text(enum=["bulk_upload"]), "fix_typos": BOOL,
            "columns": {"type": "array", "items": {"type": "string"}, "enum": [list(COLUMNS)],
                        "description": "Exactly these columns, in this order"},
            "attribute_mapping": {**_object({c: _text() for c in COLUMNS}),
                                  "description": "What Netcore's mapping screen must show. It is checked, not set."},
            "default_values": {**_object({c: _text() for c in COLUMNS}, COLUMNS),
                               "description": "The default values that screen must show, by column"},
        }, ("list_description", "s3_uri", "default_values"))),
    "campaign_sms": Operation(
        "/make_campaign_sms", "channel", "sms", "campaign_name", "Configure an SMS campaign up to Preview",
        _campaign("sms", {}, {"sms_channel": _text(), "sender_id": _text(), "custom_domain": _text("Root URL"), **TEMPLATE,
                              "template_id": {"type": "integer", "minimum": 1}}, dict(ANALYTICS), "Segments/Lists",
                  exclude_required=False)),
    "campaign_whatsapp": Operation(
        "/make_campaign_whatsapp", "channel", "whatsapp", "campaign_name", "Configure a WhatsApp campaign up to Preview",
        _campaign("whatsapp", {"waba": _text("As listed in Netcore"), "business_number": _text("As listed in Netcore")},
                  TEMPLATE, {**ANALYTICS, "delivery_controls": _object(
                      {"frequency_cap_enabled": BOOL, "contact_limit_enabled": BOOL},
                      ("frequency_cap_enabled", "contact_limit_enabled"))}, "Lists/Segments")),
    "campaign_rcs": Operation(
        "/make_campaign_rcs", "channel", "rcs", "campaign_name", "Configure an RCS campaign up to Preview",
        _campaign("rcs", {"bot_name": _text("As listed in Netcore")}, TEMPLATE, dict(ANALYTICS), "Lists/Segments",
                  ttl=True)),
}


def combined_schema(operation: str) -> dict:
    """The combined request of a campaign endpoint: the channel, a segment to create or reuse, and the campaign
    without its channel and with no audience.include (the segment's list is the audience)."""
    campaign = copy.deepcopy(OPERATIONS[operation].schema)
    channel = campaign["properties"].pop("channel")
    campaign["required"].remove("channel")
    audience = campaign["properties"]["audience"]
    del audience["properties"]["include"]
    audience["required"] = [k for k in audience["required"] if k not in ("include", "type")]
    audience["description"] = "include is the segment's list; type is optional (Netcore's label for this channel)"
    create = copy.deepcopy(OPERATIONS["segment"].schema)
    del create["properties"]["operation"]
    create["properties"] = {"mode": _text(enum=["create"]), **create["properties"]}
    create["required"] = ["mode", *[k for k in create["required"] if k != "operation"], "s3_uri"]
    create["description"] = "A new list from a prepared CSV in S3: the fields of POST /make_segment"
    reuse = _object({"mode": _text(enum=["reuse"]),
                     "segment_id": _text("result.segment.segment_id (or result.segment_id) of the job that made it"),
                     "list_name": _text("That segment's list_name, exactly"),
                     "list_id": _text("That segment's list_id, exactly")})
    reuse["description"] = "A list this service created earlier and Netcore accepted the upload of"
    return {**_object({"channel": channel, "segment": {"oneOf": [create, reuse]}, "campaign": campaign}),
            "description": "Combined request: a segment, then this campaign up to Preview, as one job"}
