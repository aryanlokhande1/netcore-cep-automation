"""Create one Netcore list and fill it by CSV upload (netcore-segment in the image).

    netcore-segment --payload FILE --validate-only
    netcore-segment --payload FILE [--stop-after input|login|lists]
    netcore-segment --payload FILE --stop-after complete --confirm-create --result-file FILE

Stages: input (S3 download and CSV check, no browser), login, lists (name check; the default; writes
nothing), complete (creates the list and submits the upload; needs --confirm-create).

Exit codes: 0 verified, 1 failed, 2 invalid input, 3 uncertain (a write may have happened; never
retry it blindly), 4 the list name is already in use, 130 interrupted.

No Playwright trace is recorded: it could hold contact data. The run directory gets events.jsonl and,
with --capture-dom-on-failure, a sanitized page structure.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import traceback
from contextlib import ExitStack, contextmanager
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # run with python -I

from segment import engine, payload as segment_payload, run_result, s3_input  # noqa: E402
from segment.csv_check import CsvInputError, check_file  # noqa: E402
from segment.lists import ListsPageError  # noqa: E402
from segment.ui import Ui, UiAmbiguous, UiEvidenceRequired  # noqa: E402
import netcore  # noqa: E402
import result as engine_result  # noqa: E402
import run as engine_run  # noqa: E402
from campaign import StageError, UncertainOutcome  # noqa: E402
from playwright.sync_api import Error, TimeoutError as PlaywrightTimeout, sync_playwright  # noqa: E402
from segment.workflow import ListConflict, Outcome, SegmentWorkflow  # noqa: E402

STAGES = ("input", "login", "lists", "complete")
DEFAULT_RUNS = engine.DIR / "runs"


@contextmanager
def browser_context(settings):
    """A fresh headed Chromium, launched as the script engine launches it."""
    with sync_playwright() as playwright:
        with playwright.chromium.launch(headless=False, executable_path=settings.chromium_path) as browser:
            with browser.new_context(no_viewport=True) as context:
                yield context


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="netcore-segment", description=__doc__.splitlines()[0])
    parser.add_argument("--payload", type=Path, required=True, help="segment payload (segment/payload.py)")
    parser.add_argument("--stop-after", choices=STAGES, default="lists",
                        help="last stage to run (default: lists, which writes nothing)")
    parser.add_argument("--confirm-create", action="store_true",
                        help="required with --stop-after complete: creates a list and uploads contacts")
    parser.add_argument("--validate-only", action="store_true", help="check the payload only (no S3, no browser)")
    parser.add_argument("--result-file", type=Path, help="write the structured result here, atomically")
    parser.add_argument("--run-root", type=Path,
                        default=Path(os.environ.get("NETCORE_SEGMENT_RUNS") or DEFAULT_RUNS),
                        help="parent of the run directory")
    parser.add_argument("--capture-dom-on-failure", action="store_true",
                        help="save the sanitized page structure if a step fails after sign-in")
    args = parser.parse_args(argv)
    if args.stop_after == "complete" and not args.confirm_create and not args.validate_only:
        parser.error("--stop-after complete changes data in Netcore; add --confirm-create once it is approved")
    return args


def capture_failure(page, progress, settings, csv_path: Path, report: dict) -> None:
    """Sanitized structure of the page at the failure. Never replaces the original error."""
    try:
        if "login.submit" not in progress.completed_ops:
            return                               # never capture the sign-in page
        import authenticated
        import explore
        document = authenticated.redact(explore.capture_dom(page),
                                        authenticated.secrets_of(settings, netcore.TENANT_URL.pattern))
        pattern = authenticated.contact_pattern(authenticated.csv_values(csv_path)[0])
        if pattern:
            document = authenticated.redact_contacts(document, pattern)
        (progress.run_dir / "failure-dom.json").write_text(json.dumps(document, indent=1), encoding="utf-8")
        report["failure_dom"] = "failure-dom.json"
    except Exception as exc:
        print(f"The failure page was not captured ({type(exc).__name__}).", file=sys.stderr)


def run_browser(args, settings, payload: dict, csv_path: Path, progress, report: dict) -> None:
    progress.current = "launch headed Chromium with a fresh context"
    with browser_context(settings) as context:
        with progress.step("launch headed Chromium with a fresh context", op="browser.launch"):
            page = context.new_page()
            page.set_default_timeout(netcore.UI_TIMEOUT)
            page.set_default_navigation_timeout(netcore.NAVIGATION_TIMEOUT)
        try:
            netcore.login(page, settings, progress)
            if args.stop_after == "login":
                return
            netcore.install_overlay_handlers(page, progress)
            SegmentWorkflow(page, Ui(), payload, csv_path, progress, report["outcome"]).run(args.stop_after)
        except Exception:
            if args.capture_dom_on_failure:
                capture_failure(page, progress, settings, csv_path, report)
            raise


def run_stages(args, settings, location, region: str, payload: dict, progress, report: dict) -> None:
    with ExitStack() as cleanup:                 # removes the downloaded CSV, whatever happens
        with progress.step("download the CSV from S3", op="input.fetch") as facts:
            obj = cleanup.enter_context(s3_input.downloaded(location, s3_input.make_client(region)))
            report["temporary_dir"] = obj.path.parent
            report["source"] = {"bucket": location.bucket, "key": location.key, "region": region,
                                "size_bytes": obj.size, "etag": obj.etag, "version_id": obj.version_id,
                                "sha256": obj.sha256}
            facts["size_bytes"] = obj.size
        with progress.step("check the CSV", op="input.validate") as facts:
            csv_report = check_file(obj.path)
            report["csv"] = csv_report.as_dict()
            facts["rows"] = csv_report.rows
            if not csv_report.valid:
                raise CsvInputError("the CSV is not valid: " + "; ".join(csv_report.errors[:5]))
        if args.stop_after != "input":
            run_browser(args, settings, payload, obj.path, progress, report)


def invalid(report: dict, message: str, error_type: str) -> int:
    report["failure"] = {"classification": "invalid_input", "reason": message, "error_type": error_type,
                         "stage": None, "op": None, "step": "validate inputs"}
    print(f"Failed step: validate inputs.\n{message}", file=sys.stderr)
    return 2


def execute(args, report: dict) -> int:
    try:
        payload, report["payload_sha256"] = segment_payload.load(args.payload)
        report["payload"] = payload
        if args.validate_only:
            print("Segment payload valid.")
            return 0
        settings = engine_run.load_settings(engine_run.ENV_FILE)
        s3 = s3_input.load_settings(engine_run.ENV_FILE, require_uri="s3_uri" not in payload)
        location = s3_input.parse_s3_uri(payload.get("s3_uri") or s3["uri"])
        run_id = "segment-" + datetime.now().strftime("%Y%m%d-%H%M%S")
        run_dir = args.run_root / run_id
        run_dir.mkdir(parents=True)
    except (segment_payload.PayloadError, engine_run.InputError, s3_input.SettingsError) as exc:
        return invalid(report, str(exc), type(exc).__name__)
    except OSError as exc:
        return invalid(report, f"the run directory cannot be created ({type(exc).__name__})", type(exc).__name__)
    if missing := Ui().missing():                # never start a run that cannot finish
        return invalid(report, "UI elements without a selector: " + ", ".join(missing), "UiEvidenceRequired")

    progress = report["progress"] = netcore.Progress(run_dir / "events.jsonl", run_id, run_dir)
    report["outcome"] = Outcome()
    progress.record("run_started", stop_after=args.stop_after)
    code = 1
    try:
        run_stages(args, settings, location, s3["region"], payload, progress, report)
        code = 0
    except UncertainOutcome as exc:
        progress.report_failure(f"outcome uncertain, not retried: {exc}", "uncertain", type(exc).__name__)
        code = 3
    except ListConflict as exc:
        progress.report_failure(str(exc), error=type(exc).__name__)
        code = 4
    except CsvInputError as exc:
        progress.report_failure(str(exc), error=type(exc).__name__)
        code = 2
    except (StageError, netcore.CreateBlocked, s3_input.S3InputError, ListsPageError, UiAmbiguous,
            UiEvidenceRequired) as exc:
        progress.report_failure(str(exc), error=type(exc).__name__)
    except PlaywrightTimeout as exc:
        blocker = netcore.pointer_blocker(exc)
        progress.report_failure("browser operation timed out" + (f"; blocked by {blocker}" if blocker else ""),
                                error="TimeoutError")
    except AssertionError:
        progress.report_failure("expected UI state did not match", error="AssertionError")
    except Error:
        progress.report_failure("Playwright browser operation failed", error="Error")
    except KeyboardInterrupt as exc:
        progress.report_failure("interrupted", "interrupted", type(exc).__name__)
        code = 130
    except Exception as exc:                     # raw messages may hold page text: only where, not what
        where = " < ".join(f"{Path(f.filename).name}:{f.lineno}" for f in reversed(traceback.extract_tb(exc.__traceback__)[-4:]))
        progress.report_failure(f"internal error at {where}", error=type(exc).__name__)
        report["internal_error"] = True
    finally:
        progress.record("run_finished", exit_code=code, last_verified_op=progress.last_verified_op)
        progress.close()
    outcome = report["outcome"]
    for warning in outcome.warnings:
        print(f"Warning: {warning}", file=sys.stderr)
    if code == 0 and args.stop_after == "complete":
        print(f"Result: list created and upload submitted. List ID: {outcome.list_id()[0]}; "
              f"Upload Request ID: {outcome.request_id}.")
    elif code == 0:
        print(f"Result: verified through '{args.stop_after}'. Nothing was created in Netcore.")
    return code


def main(argv=None) -> int:
    args = parse_args(argv)
    os.umask(0o007)                              # run files are readable through the host folder's ACL
    for name in ("DEBUG", "PWDEBUG", "DEBUG_FILE"):   # Playwright logs can contain typed values
        os.environ.pop(name, None)
    if args.result_file and (reason := engine_result.check_destination(args.result_file)):
        print(f"Failed step: validate inputs.\n{reason}", file=sys.stderr)
        return 2
    previous = signal.signal(signal.SIGTERM, engine_run.on_sigterm)
    report: dict = {}
    started = run_result.now()
    interrupt = None
    try:
        code = execute(args, report)
    except KeyboardInterrupt as exc:             # outside run_stages
        code, interrupt = 130, type(exc).__name__
        report.setdefault("failure", {"classification": "interrupted", "reason": "interrupted",
                                      "error_type": interrupt, "stage": None, "op": None, "step": None})
    signal.signal(signal.SIGTERM, signal.SIG_IGN)    # must not interrupt the write
    try:
        if args.result_file:
            interrupt = interrupt or (getattr(report.get("progress"), "failure", None) or {}).get("error_type")
            document = run_result.build(
                exit_code=code, mode="validate-only" if args.validate_only else args.stop_after, started_at=started,
                report=report, interrupted_by=("SIGTERM" if interrupt == "Terminated" else "SIGINT")
                if code == 130 else None)
            engine_result.write_atomic(args.result_file, document)
            args.result_file.chmod(0o640)
    except OSError as exc:
        print(f"Result file could not be written ({type(exc).__name__}).", file=sys.stderr)
    finally:
        signal.signal(signal.SIGTERM, previous)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
