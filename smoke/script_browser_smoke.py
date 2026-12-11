"""Script-engine browser smoke: environment compatibility only, no Netcore access.

Launches Chromium exactly as engines/script/netcore.py run_campaign does (Playwright's bundled
Chromium, headless=False, a fresh non-persistent context with no_viewport, tracing), loads a
loopback page, saves and scrubs a trace with the engine's own scrub_browser_trace, closes the
browser and verifies that no browser process and no temporary profile directory remain.
Run under Xvfb with the script venv: netcore-xvfb /opt/venv/script/bin/python smoke/script_browser_smoke.py
"""

import json
import os
import sys
import tempfile
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

SCRIPT_ROOT = Path(os.environ.get("NETCORE_SCRIPT_ROOT", "/opt/netcore/script"))
sys.path.insert(0, str(SCRIPT_ROOT))

import campaign  # noqa: E402,F401  (engine modules must import in this venv)
import run  # noqa: E402,F401
from netcore import scrub_browser_trace  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

PAGE = (b"<!doctype html><title>netcore smoke</title>"
        b"<h1 id=ready>script engine fixture</h1><button>Next Step</button>")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002  (silence request logging)
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(PAGE)


@contextmanager
def loopback_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/"
    finally:
        server.shutdown()


def browser_processes() -> list[list[str]]:
    """Command lines of running Playwright Chromium processes in this container."""
    root = os.environ["PLAYWRIGHT_BROWSERS_PATH"]
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            argv = (entry / "cmdline").read_bytes().decode(errors="replace").split("\0")
        except OSError:
            continue
        if argv and argv[0].startswith(root):
            found.append(argv)
    return found


def flag_value(argv: list[str], name: str) -> str | None:
    return next((a.split("=", 1)[1] for a in argv if a.startswith(name + "=")), None)


def main() -> None:
    assert os.environ.get("DISPLAY"), "run under Xvfb (netcore-xvfb): the engine launches headed Chromium"
    assert browser_processes() == [], "a browser was already running before the smoke"
    with tempfile.TemporaryDirectory() as tmp, loopback_server() as url:
        trace_path = Path(tmp) / "trace.zip"
        with sync_playwright() as playwright:
            with playwright.chromium.launch(headless=False, executable_path=None) as browser:
                version = browser.version
                with browser.new_context(no_viewport=True) as context:
                    page = context.new_page()
                    context.tracing.start(screenshots=True, snapshots=True, sources=False)
                    page.goto(url, wait_until="domcontentloaded")
                    heading = page.locator("#ready").inner_text()
                    assert heading == "script engine fixture", heading
                    assert page.get_by_role("button", name="Next Step").count() == 1
                    running = browser_processes()
                    main_argv = next(a for a in running if flag_value(a, "--user-data-dir"))
                    assert not any(a.startswith("--headless") for a in main_argv), "browser is not headed"
                    profile = flag_value(main_argv, "--user-data-dir")
                    assert profile and Path(profile).is_dir()
                    context.tracing.stop(path=trace_path)
        scrub_browser_trace(trace_path)
        trace_bytes = trace_path.stat().st_size
    deadline = time.monotonic() + 10
    while browser_processes() and time.monotonic() < deadline:
        time.sleep(0.2)
    leftover = browser_processes()
    assert leftover == [], f"{len(leftover)} browser processes remained after close"
    assert not Path(profile).exists(), "the temporary browser profile was not removed"
    print(json.dumps({
        "engine": "script", "browser": f"playwright-chromium {version}", "headed": True,
        "loopback_page_verified": True, "trace_scrubbed_bytes": trace_bytes,
        "browser_processes_after_close": 0, "profile_removed": True,
        "sandbox": "--no-sandbox" not in main_argv,
    }), flush=True)


if __name__ == "__main__":
    main()
