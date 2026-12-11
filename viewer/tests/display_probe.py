"""Runs inside netcore-display (as its command) and reports what a viewer client can do.

It opens headed Chromium on the session display, connects to the session's VNC socket as a viewer,
sends pointer, keyboard, clipboard and resize requests (clipboard policy is checked
from the Xvnc arguments), and prints one JSON line:
input events the page received, the server's resize verdict, and the display facts.
"""
import json
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from rfb import RFB, xvnc_commandlines
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from netcore_display import docker_dns_listeners, tcp_listeners  # noqa: E402

PAGE = """<body style="margin:0;height:100vh"><textarea id=t style="width:100%;height:100%"></textarea><script>
window.counts = {mouse: 0, keys: 0};
document.addEventListener('mousemove', () => counts.mouse++, true);
document.addEventListener('mousedown', () => counts.mouse++, true);
document.addEventListener('keydown', () => counts.keys++, true);
</script></body>"""

sock = str(Path(os.environ["NETCORE_DISPLAY_DIR"]) / "vnc.sock")
result = {"display": os.environ.get("DISPLAY"), "viewer": os.environ.get("NETCORE_VIEWER_ACTIVE"),
          "socket_mode": oct(os.stat(sock).st_mode & 0o777), "tcp_listeners": tcp_listeners(allowed=docker_dns_listeners()),
          "xvnc": xvnc_commandlines()}
with sync_playwright() as playwright:
    browser = playwright.chromium.launch(headless=False, args=["--window-position=0,0", "--window-size=1920,1080"])
    page = browser.new_page(no_viewport=True)
    page.set_content(PAGE)
    page.wait_for_timeout(1500)
    before = page.evaluate("() => ({...window.counts})")
    with RFB(sock) as viewer:
        result["size_before"] = [viewer.width, viewer.height]
        for x, y in ((900, 500), (960, 600), (1000, 650), (960, 600)):
            viewer.pointer(x, y)
        viewer.pointer(960, 600, 1)
        viewer.pointer(960, 600, 0)
        for keysym in (0x61, 0x62):
            viewer.key(keysym, True)
            viewer.key(keysym, False)
        viewer.cut_text(b"probe-clipboard")
        result["resize"] = viewer.request_resize(1280, 720)   # round trip: earlier input was processed
    page.wait_for_timeout(1500)
    after = page.evaluate("() => ({...window.counts})")
    result["mouse_events"] = after["mouse"] - before["mouse"]
    result["key_events"] = after["keys"] - before["keys"]
    browser.close()
with RFB(sock) as viewer:
    result["size_after"] = [viewer.width, viewer.height]
print("PROBE " + json.dumps(result), flush=True)
