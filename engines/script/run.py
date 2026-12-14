import argparse
import json
import re
import signal
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


ENV_FILE = Path(__file__).resolve().with_name(".env")
STAGES = ("setup", "audience", "content", "schedule", "preview")
REQUIRED_SETTINGS = (
    "NETCORE_LOGIN_URL",
    "NETCORE_ACCOUNT_NAME",
    "NETCORE_USERNAME",
    "NETCORE_PASSWORD",
)


class InputError(Exception):
    pass


@dataclass(frozen=True, repr=False)
class Settings:
    login_url: str
    account_name: str
    username: str
    password: str
    chromium_path: Path | None


def unique_json_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields: dict[str, object] = {}
    for key, value in pairs:
        if key in fields:
            raise InputError("the payload has a duplicate JSON field")
        fields[key] = value
    return fields


def text_error(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return "must be a nonempty string"
    if re.fullmatch(r"<[^<>]+>", value.strip()):
        return "replace the placeholder with an approved value"
    return None


def text_list_errors(name: str, value: object, low: int, high: int) -> list[str]:
    if not isinstance(value, list) or not low <= len(value) <= high:
        return [f"{name}: must be a JSON array of {low} to {high} existing names"]
    errors, seen = [], set()
    for index, item in enumerate(value):
        if error := text_error(item):
            errors.append(f"{name}[{index}]: {error}")
        elif item in seen:
            errors.append(f"{name}[{index}]: duplicates an earlier value")
        else:
            seen.add(item)
    return errors


def check_keys(errors: list[str], name: str, value: object, required: set, optional: set | frozenset = frozenset()) -> dict:
    if not isinstance(value, dict):
        errors.append(f"{name}: must be a JSON object")
        return {}
    if missing := sorted(required - value.keys()):
        errors.append(f"{name}: missing {', '.join(missing)}")
    if unknown := sorted(value.keys() - required - optional):
        errors.append(f"{name}: unsupported fields {', '.join(unknown)}")
    return value


ANALYTICS = ("google_analytics_tracking", "utm_source", "use_case_name")


def validate_whatsapp(payload: dict, now: datetime | None = None) -> None:
    """The agent's WhatsApp campaign payload format plus "channel"."""
    validate_regular(payload, ("waba", "business_number"), {*ANALYTICS, "delivery_controls"},
                     frozenset(), now)


def validate_rcs(payload: dict, now: datetime | None = None) -> None:
    """The agent's RCS payload format (Netcore_agent/modules/rcs/payload.json) plus "channel".
    schedule.ttl may only be "preserve_default": the Time to live is read, never edited."""
    validate_regular(payload, ("bot_name",), set(ANALYTICS), frozenset({"ttl"}), now)


SMS_CONTENT = ("sms_channel", "sender_id", "custom_domain", "template_name", "template_id")


def validate_sms(payload: dict, now: datetime | None = None) -> None:
    """The agent's SMS payload (Netcore_agent/modules/sms/payload.json) in this script's format:
    Setup has only the name and tags; Content holds the SMS channel, sender ID, custom domain and
    the existing template by name and ID. Exclusion is optional (the agent never changed it)."""
    validate_regular(payload, (), set(ANALYTICS), frozenset(), now, content_fields=SMS_CONTENT,
                     audience_optional=frozenset({"exclude_enabled"}))


def validate_regular(payload: dict, setup_fields: tuple, optional: set, schedule_optional: frozenset,
                     now: datetime | None = None, *, content_fields: tuple = ("template_name",),
                     audience_optional: frozenset = frozenset()) -> None:
    """Shared Netcore regular-campaign payload checks; the channel adds its Setup and Content fields."""
    errors: list[str] = []
    check_keys(errors, "payload", payload,
               {"channel", "campaign_name", *setup_fields, "tags", "audience", "content", "schedule"}, optional)
    for field in ("campaign_name", *setup_fields):
        if field in payload and (error := text_error(payload[field])):
            errors.append(f"{field}: {error}")
    name = payload.get("campaign_name")
    # Chromium text inputs count supplementary characters as two units.
    if isinstance(name, str) and len(name) + sum(ord(c) > 0xFFFF for c in name) > 100:
        errors.append("campaign_name: must fit the 100-character input limit")
    if "tags" in payload:
        errors += text_list_errors("tags", payload["tags"], 1, 5)
    if "google_analytics_tracking" in payload and not isinstance(payload["google_analytics_tracking"], bool):
        errors.append("google_analytics_tracking: must be true or false")
    utm = [field for field in ("utm_source", "use_case_name") if field in payload]
    for field in utm:
        if error := text_error(payload[field]):
            errors.append(f"{field}: {error}")
    if len(utm) == 1:
        errors.append("utm_source, use_case_name: send both or neither")
    if utm and payload.get("google_analytics_tracking") is not True:
        errors.append("utm_source, use_case_name: need google_analytics_tracking to be true")

    if "audience" in payload:
        audience = check_keys(errors, "audience", payload["audience"],
                              {"type", "include", "exclude_enabled"} - audience_optional,
                              {"exclude"} | audience_optional)
        # SMS names the same radio "Segments/Lists" (agent sms/contract.py).
        if audience.get("type", "Lists/Segments") not in ("Lists/Segments", "Segments/Lists"):
            errors.append('audience.type: only "Lists/Segments" is supported')
        if "include" in audience:
            errors += text_list_errors("audience.include", audience["include"], 1, 10)
        enabled = audience.get("exclude_enabled")
        if "exclude_enabled" in audience and not isinstance(enabled, bool):
            errors.append("audience.exclude_enabled: must be true or false")
        elif enabled:
            errors += text_list_errors("audience.exclude", audience.get("exclude"), 1, 10)
        elif audience.get("exclude"):
            errors.append("audience.exclude: must be empty when exclude_enabled is false")

    if "content" in payload:
        content = check_keys(errors, "content", payload["content"], set(content_fields))
        for field in content_fields:
            if field == "template_id":
                if field in content and (isinstance(content[field], bool) or not isinstance(content[field], int)
                                         or content[field] <= 0):
                    errors.append("content.template_id: must be the template's positive whole-number ID")
            elif field in content and (error := text_error(content[field])):
                errors.append(f"content.{field}: {error}")
        domain = content.get("custom_domain")
        if isinstance(domain, str) and not text_error(domain) and not re.fullmatch(r"https?://[^\s/]+/?", domain):
            errors.append('content.custom_domain: must be an absolute root URL such as "http://example.in/"')

    if "schedule" in payload:
        schedule = check_keys(errors, "schedule", payload["schedule"], {"type", "date", "time", "timezone"},
                              schedule_optional)
        if schedule.get("ttl", "preserve_default") != "preserve_default":
            errors.append('schedule.ttl: only "preserve_default" is supported (the TTL is never edited)')
        if schedule.get("type", "send_later") != "send_later":
            errors.append('schedule.type: only "send_later" is supported')
        if {"date", "time", "timezone"} <= schedule.keys():  # missing ones are reported above
            try:
                zone = ZoneInfo(schedule["timezone"])
                send = datetime.strptime(f"{schedule['date']} {schedule['time']}", "%Y-%m-%d %H:%M")
                if send.replace(tzinfo=zone) <= (now or datetime.now(zone)):
                    errors.append("schedule: the send date and time must be in the future")
            except (TypeError, ValueError, ZoneInfoNotFoundError):
                errors.append('schedule: use date "YYYY-MM-DD", time "HH:MM" (24-hour) and an IANA timezone')

    if "delivery_controls" in payload:
        controls = check_keys(errors, "delivery_controls", payload["delivery_controls"], set(),
                              {"frequency_cap_enabled", "contact_limit_enabled"})
        for key, value in controls.items():
            if not isinstance(value, bool):
                errors.append(f"delivery_controls.{key}: must be true or false")

    for path, value in walk_strings(payload):
        if re.fullmatch(r"<[^<>]+>", value.strip()):
            errors.append(f"{path}: replace the placeholder with an approved value")
    if errors:
        raise InputError("\n".join(dict.fromkeys(errors)))


def walk_strings(value: object, path: str = "payload"):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from walk_strings(item, f"{path}.{key}" if path != "payload" else key)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from walk_strings(item, f"{path}[{index}]")


# Channel -> payload validator. A channel is runnable only when it is listed
# here and in campaign.CHANNELS (same keys).
CHANNEL_VALIDATORS = {"whatsapp": validate_whatsapp, "rcs": validate_rcs, "sms": validate_sms}
PLANNED_CHANNELS: dict[str, str] = {}


def load_payload(path: Path, data: bytes | None = None) -> dict:
    """data: the payload bytes already read (so the validated bytes are the hashed bytes)."""
    try:
        text = (path.read_bytes() if data is None else data).decode("utf-8-sig")
        payload = json.loads(text, object_pairs_hook=unique_json_fields)
    except (OSError, ValueError, RecursionError):
        raise InputError("the payload must be a readable UTF-8 JSON file") from None
    if not isinstance(payload, dict):
        raise InputError("payload: must be a JSON object")
    return payload


def validate_payload(path: Path, mode: str, data: bytes | None = None) -> dict:
    payload = load_payload(path, data)
    channel = payload.get("channel")
    if channel in PLANNED_CHANNELS:
        raise InputError(f"channel: {PLANNED_CHANNELS[channel]} is not implemented yet (supported: "
                         f"{', '.join(sorted(CHANNEL_VALIDATORS))})")
    if channel not in CHANNEL_VALIDATORS:
        raise InputError(f'channel: must be one of {", ".join(sorted(CHANNEL_VALIDATORS))}')
    if mode == "verify-setup":
        if channel != "whatsapp":
            raise InputError("verify-setup opens WhatsApp via the menu; it is not available for this channel")
        if payload.keys() != {"channel"}:
            raise InputError('the verify-setup payload must contain exactly one field, "channel"')
    else:
        CHANNEL_VALIDATORS[channel](payload)
    return payload


def load_settings(path: Path) -> Settings:
    if not path.is_file():
        raise InputError("create a local .env from .env.example and fill in the required settings")
    try:
        from dotenv import dotenv_values
    except ImportError:
        raise InputError("install the packages from requirements.txt") from None

    try:
        values = dotenv_values(path, encoding="utf-8-sig", interpolate=False)
    except (OSError, UnicodeError):
        raise InputError("the local .env must be readable UTF-8 text") from None

    missing = [key for key in REQUIRED_SETTINGS if not (values.get(key) or "").strip()]
    if missing:
        raise InputError(f"missing required .env fields: {', '.join(missing)}")

    login_url = values["NETCORE_LOGIN_URL"]
    try:
        url = urlsplit(login_url)
        port = url.port
        valid_url = (
            url.scheme == "https"
            and bool(url.hostname)
            and url.username is None
            and url.password is None
            and (port is None or port > 0)
            and not any(character.isspace() or ord(character) < 32 for character in login_url)
            and "\\" not in login_url
        )
    except ValueError:
        valid_url = False
    if not valid_url:
        raise InputError("NETCORE_LOGIN_URL must be an absolute HTTPS URL without embedded credentials")

    chromium_path = None
    if configured_path := values.get("NETCORE_CHROMIUM_PATH"):
        chromium_path = path.parent / Path(configured_path)
        if chromium_path.suffix.lower() != ".exe" or not chromium_path.is_file():
            raise InputError("NETCORE_CHROMIUM_PATH must point to an existing Chromium .exe")

    return Settings(
        login_url=login_url,
        account_name=values["NETCORE_ACCOUNT_NAME"],
        username=values["NETCORE_USERNAME"],
        password=values["NETCORE_PASSWORD"],
        chromium_path=chromium_path,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Configure a Netcore campaign from a JSON payload. The payload's \"channel\" selects "
                    "the workflow. Stops at Preview; never clicks Save and Publish, publishes or sends.")
    parser.add_argument("--payload", type=Path, required=True, help="local campaign JSON file")
    parser.add_argument("--mode", choices=("configure", "verify-setup"), default="configure",
                        help="configure (default) fills the campaign; verify-setup only opens Setup via the menu")
    parser.add_argument("--stop-after", choices=STAGES, default="preview",
                        help="last stage to configure and verify (default: preview; "
                             "schedule stops before Save and Preview)")
    parser.add_argument("--entry", choices=("direct", "menu"), default="direct",
                        help="open Setup by its create route (default) or via CREATE > Engage with users")
    parser.add_argument("--keep-trace", action="store_true",
                        help="keep the Playwright trace after a successful run (always kept on failure)")
    parser.add_argument("--hold", action="store_true",
                        help="keep the browser open at the end until Enter is pressed")
    parser.add_argument("--validate-only", action="store_true",
                        help="check the payload locally without loading .env or launching Chromium")
    parser.add_argument("--result-file", type=Path, default=None,
                        help="also write one versioned JSON execution result here, atomically "
                             "(schema: docs/EXECUTION_RESULT.md)")
    return parser.parse_args(argv)


def execute(args: argparse.Namespace, report: dict) -> int:
    """The run itself. report collects what --result-file needs; it never changes behaviour."""
    try:
        data = args.payload.read_bytes()
    except OSError:
        data = None
    else:
        from hashlib import sha256
        report["payload_sha256"] = sha256(data).hexdigest()
    try:
        payload = validate_payload(args.payload, args.mode, data)
        report["channel"] = payload["channel"]
        if args.validate_only:
            print(f"Payload valid for {payload['channel']} {args.mode}.")
            return 0
        settings = load_settings(ENV_FILE)
    except InputError as exc:
        report["failure"] = {"classification": "invalid_input", "reason": "input validation failed",
                             "error_type": "InputError", "stage": None, "op": None, "step": "validate inputs"}
        print(f"Failed step: validate inputs. Last verified step: none.\n{exc}", file=sys.stderr)
        return 2

    print("Verified: validate inputs", flush=True)
    try:
        from netcore import run_campaign, run_verification
    except ImportError:
        report["failure"] = {"classification": "before_dispatch", "reason": "Playwright could not be loaded",
                             "error_type": "ImportError", "stage": None, "op": None, "step": "load Playwright"}
        print(
            "Failed step: load Playwright (install requirements.txt). "
            "Last verified step: validate inputs.",
            file=sys.stderr,
        )
        return 1
    if args.mode == "verify-setup":
        return run_verification(settings, report)
    return run_campaign(settings, payload, {
        "stop_after": args.stop_after, "entry": args.entry, "keep_trace": args.keep_trace, "hold": args.hold,
    }, report)


class Terminated(KeyboardInterrupt):
    """SIGTERM, handled like Ctrl+C (exit 130) so the result file is still written."""


def on_sigterm(signum, frame) -> None:
    raise Terminated()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.result_file is None:
        return execute(args, {})  # unchanged command line behaviour

    import result
    if reason := result.check_destination(args.result_file):
        print(f"Failed step: validate inputs. Last verified step: none.\n{reason}", file=sys.stderr)
        return 2
    previous = signal.signal(signal.SIGTERM, on_sigterm)
    report: dict = {}
    started = result.now()
    mode = "validate-only" if args.validate_only else args.mode
    options = {"stop_after": args.stop_after, "entry": args.entry}

    def finish(code: int, **extra) -> None:
        # A SIGTERM now must not interrupt the write; the controller's later SIGKILL still can.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        try:
            document = result.build(exit_code=code, mode=mode, options=options, channel=report.get("channel"),
                                    payload_sha256=report.get("payload_sha256"), started_at=started,
                                    progress=report.get("progress"), failure=report.get("failure"), **extra)
            result.write_atomic(args.result_file, document)
        except OSError as exc:
            # The run's own outcome stands; a missing result file means "unknown" to the controller.
            print(f"Result file could not be written ({type(exc).__name__}).", file=sys.stderr)
        finally:
            signal.signal(signal.SIGTERM, previous)

    try:
        code = execute(args, report)
    except KeyboardInterrupt as exc:  # outside the browser phase (run_campaign handles its own)
        report.setdefault("failure", {"classification": "interrupted", "reason": "interrupted",
                                      "error_type": type(exc).__name__, "stage": None, "op": None, "step": None})
        finish(130, interrupted_by="SIGTERM" if isinstance(exc, Terminated) else "SIGINT")
        return 130
    except BaseException as exc:
        progress = report.get("progress")
        report["failure"] = {"classification": "internal_error", "reason": "unexpected engine error",
                             "error_type": type(exc).__name__,
                             "dispatch_context": progress.classify("failed") if progress else "before_dispatch",
                             "stage": getattr(progress, "stage", None), "op": getattr(progress, "op", None),
                             "step": getattr(progress, "current", None)}
        finish(1, internal_error=True)
        raise
    interrupted = getattr(report.get("progress"), "failure", None) or {}
    finish(code, interrupted_by=("SIGTERM" if interrupted.get("error_type") == "Terminated" else "SIGINT")
           if code == 130 else None)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
