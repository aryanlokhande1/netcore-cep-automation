"""netcore-display and netcore-xvfb: server-side view-only policy, no TCP, one session, cleanup.

Container tests (need Xvnc, xvfb-run and the script venv's Playwright); run with an init process
(docker run --init) so a killed session's orphans are reaped, as in compose (init: true).
They use only temporary folders under /tmp.
"""
import fcntl
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
VIEWER = HERE.parent
sys.path.insert(0, str(VIEWER))
sys.path.insert(0, str(HERE))

import netcore_display as nd  # noqa: E402
from rfb import RFB, xvnc_commandlines  # noqa: E402

PYTHON = "/usr/local/bin/python3" if Path("/usr/local/bin/python3").exists() else sys.executable
WRAPPER = [PYTHON, "-I", str(VIEWER / "netcore_display.py")]
# Only inside the image: the host may have its own Xvnc, which these tests must not start.
IN_IMAGE = Path("/opt/netcore/viewer/netcore_display.py").is_file()
HAVE_XVNC = IN_IMAGE and shutil.which("Xvnc") is not None
POLICY = ["-nolisten", "tcp", "-SecurityTypes", "None", "-AcceptSetDesktopSize=0", "-AcceptCutText=0",
          "-SendCutText=0", "-SetPrimary=0", "-SendPrimary=0"]


TCP_TABLE = """  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 00000000:176F 00000000:0000 0A 00000000:00000000 00:00000000 00000000 10001        0 4242 1 0 100 0 0 10 0
   1: 0100007F:A2C4 0100007F:176F 01 00000000:00000000 00:00000000 00000000 10001        0 4343 1 0 20 4 30 10 -1
"""
TCP6_TABLE = """  sl  local_address                         remote_address                        st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 00000000000000000000000000000000:176F 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000 10001        0 4444 1 0 100 0 0 10 0
"""

DNS_TABLE = TCP_TABLE.splitlines()[0] + """
   0: 0B00007F:8E2B 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 5555 1 0 100 0 0 10 0
"""
ON_DOCKER_DNS = "127.0.0.11" in Path("/etc/resolv.conf").read_text() if Path("/etc/resolv.conf").exists() else False


class ListenerTests(unittest.TestCase):
    """Regression for the exit-70 failure: only real LISTEN entries count, and they are named."""

    def tables(self, *contents):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        paths = []
        for i, text in enumerate(contents):
            path = Path(tmp.name) / f"t{i}"
            path.write_text(text)
            paths.append(str(path))
        return paths

    def test_headers_and_non_listening_entries_are_not_counted(self):
        header_only = TCP_TABLE.splitlines()[0] + "\n"
        established = "\n".join(TCP_TABLE.splitlines()[::2]) + "\n"
        self.assertEqual(nd.tcp_listeners(self.tables(header_only, header_only)), [])
        self.assertEqual(nd.tcp_listeners(self.tables(established)), [])
        self.assertEqual(nd.tcp_listeners(self.tables("")), [])

    def test_listeners_are_reported_with_address_and_port(self):
        found = nd.tcp_listeners(self.tables(TCP_TABLE, TCP6_TABLE))
        self.assertEqual([entry.split(" (")[0] for entry in found], ["0.0.0.0:5999", "[::]:5999"])

    # Docker's embedded DNS on a user-defined network (seen as "127.0.0.11:36395 (owner unknown)").
    def fake_proc(self, sockets=(), readable=True):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        pid = Path(tmp.name) / "7"
        (pid / "fd").mkdir(parents=True)
        (pid / "comm").write_text("python3\n")
        os.symlink("/dev/null", pid / "fd" / "0")
        for n, inode in enumerate(sockets, start=3):
            os.symlink(f"socket:[{inode}]", pid / "fd" / str(n))
        if not readable:
            os.chmod(pid / "fd", 0)
            self.addCleanup(os.chmod, pid / "fd", 0o700)
        return Path(tmp.name)

    def dns(self, table=DNS_TABLE, resolv="nameserver 127.0.0.11\noptions ndots:0\n", **proc):
        tables = self.tables(table, TCP6_TABLE.splitlines()[0] + "\n")
        resolv_path = Path(self.tables(resolv)[0])
        return nd.docker_dns_listeners(tables, self.fake_proc(**proc), resolv_path), tables

    def test_docker_embedded_dns_listener_is_identified(self):
        allowed, tables = self.dns()
        self.assertEqual(allowed, frozenset({"5555"}))
        self.assertEqual(nd.tcp_listeners(tables, allowed, self.fake_proc()), [])

    def test_dns_address_is_not_allowed_unless_every_condition_holds(self):
        self.assertEqual(self.dns(resolv="nameserver 10.0.0.2\n")[0], frozenset())    # not the resolver
        self.assertEqual(self.dns(sockets=["5555"])[0], frozenset())                    # held in the container
        if os.geteuid() != 0:
            self.assertEqual(self.dns(readable=False)[0], frozenset())                  # owners not verifiable
        two = DNS_TABLE + DNS_TABLE.splitlines()[1].replace("0:", "1:").replace("8E2B", "8E2C").replace(
            " 5555 ", " 5556 ") + "\n"
        self.assertEqual(self.dns(table=two)[0], frozenset())                           # more than one
        loopback = DNS_TABLE.replace("0B00007F", "0100007F")
        self.assertEqual(self.dns(table=loopback)[0], frozenset())                      # 127.0.0.1, not DNS

    def test_new_listeners_are_still_refused_next_to_the_dns_listener(self):
        allowed, _ = self.dns()
        after = self.tables(DNS_TABLE + TCP_TABLE.splitlines()[1] + "\n", TCP6_TABLE)
        found = nd.tcp_listeners(after, allowed, self.fake_proc())
        self.assertEqual([entry.split(" (")[0] for entry in found], ["0.0.0.0:5999", "[::]:5999"])


class ArgumentTests(unittest.TestCase):
    def test_view_mode_refuses_input_resize_and_clipboard(self):
        args = nd.xvnc_args("view", Path("/d/vnc.sock"), Path("/a"))
        for flag in POLICY + ["-AcceptPointerEvents=0", "-AcceptKeyEvents=0"]:
            self.assertIn(flag, args)
        self.assertEqual(args[args.index("-rfbunixpath") + 1], "/d/vnc.sock")
        self.assertEqual(args[args.index("-rfbunixmode") + 1], "0660")
        # Regression: -rfbunixpath alone left Xvnc listening on TCP 5900+display (0.0.0.0 and ::).
        self.assertEqual(args[args.index("-rfbport") + 1], "-1")

    def test_interact_mode_accepts_input_only(self):
        args = nd.xvnc_args("interact", Path("/d/vnc.sock"), Path("/a"))
        for flag in POLICY + ["-AcceptPointerEvents=1", "-AcceptKeyEvents=1"]:
            self.assertIn(flag, args)

    def test_unknown_mode_is_rejected(self):
        with self.assertRaises(ValueError):
            nd.xvnc_args("full", Path("/d"), Path("/a"))


@unittest.skipUnless(HAVE_XVNC, "container test (needs the image's Xvnc)")
class DisplayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.sock = self.dir / "vnc.sock"
        self.env = {k: v for k, v in os.environ.items() if k not in ("NETCORE_VIEWER", "DISPLAY", "XAUTHORITY")}
        self.env.update(NETCORE_DISPLAY_DIR=str(self.dir), NETCORE_VIEWER="view")
        self.wait_no_xvnc()

    def wrapper(self, command, mode="view", timeout=120, **env):
        return subprocess.run(WRAPPER + command, env={**self.env, "NETCORE_VIEWER": mode, **env},
                              capture_output=True, text=True, timeout=timeout)

    def start(self, command, mode="view"):
        process = subprocess.Popen(WRAPPER + command, env={**self.env, "NETCORE_VIEWER": mode},
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        self.addCleanup(lambda: process.poll() is None and os.killpg(process.pid, signal.SIGKILL))
        deadline = time.monotonic() + 20
        while not self.sock.is_socket():
            self.assertIsNone(process.poll(), "the session ended before its display was ready")
            self.assertLess(time.monotonic(), deadline, "the display did not become ready")
            time.sleep(0.1)
        return process

    def wait_no_xvnc(self, seconds=10):
        deadline = time.monotonic() + seconds
        while xvnc_commandlines():
            if time.monotonic() > deadline:
                self.fail("an Xvnc process is still present (run the tests with docker run --init)")
            time.sleep(0.1)

    def probe(self, mode):
        done = self.wrapper([sys.executable, str(HERE / "display_probe.py")], mode)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        line = next(l for l in done.stdout.splitlines() if l.startswith("PROBE "))
        return json.loads(line[6:])

    def assert_session_cleaned(self):
        self.assertFalse(os.path.lexists(self.sock), "the VNC socket was left behind")
        self.wait_no_xvnc()
        with open(self.dir / "session.lock") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)   # raises if a session still holds it

    def assert_policy(self, result, mode):
        self.assertEqual(result["display"], nd.DISPLAY)
        self.assertEqual(result["viewer"], mode)
        self.assertEqual(result["socket_mode"], "0o660")
        self.assertEqual(result["tcp_listeners"], [])
        self.assertEqual(len(result["xvnc"]), 1)
        for flag in POLICY:
            self.assertIn(flag, result["xvnc"][0])
        self.assertEqual(result["size_before"], [1920, 1080])
        self.assertEqual(result["resize"], "prohibited")
        self.assertEqual(result["size_after"], [1920, 1080])

    def test_view_mode_ignores_pointer_keyboard_and_resize(self):
        result = self.probe("view")
        self.assert_policy(result, "view")
        self.assertEqual(result["mouse_events"], 0)
        self.assertEqual(result["key_events"], 0)
        self.assert_session_cleaned()

    def test_interact_mode_accepts_input_but_not_resize(self):
        result = self.probe("interact")
        self.assert_policy(result, "interact")
        self.assertGreater(result["mouse_events"], 0)
        self.assertGreater(result["key_events"], 0)
        self.assert_session_cleaned()

    def test_resize_check_detects_an_allowed_resize(self):
        """Control for the two tests above: the same request succeeds when the server allows it."""
        sock = self.dir / "control.sock"
        auth = nd.make_auth(self.dir, ":98")
        args = [a.replace("-AcceptSetDesktopSize=0", "-AcceptSetDesktopSize=1")
                for a in nd.xvnc_args("view", sock, auth, ":98")]
        xvnc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 15
            while not sock.is_socket():
                self.assertIsNone(xvnc.poll())
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.1)
            with RFB(str(sock)) as viewer:
                self.assertEqual(viewer.request_resize(1280, 720), "accepted")
            with RFB(str(sock)) as viewer:
                self.assertEqual([viewer.width, viewer.height], [1280, 720])
        finally:
            nd.stop(xvnc)

    def test_second_session_is_refused_and_a_crash_is_recovered(self):
        first = self.start([sys.executable, "-c", "import time; time.sleep(120)"])
        second = self.wrapper(["true"])
        self.assertEqual(second.returncode, nd.EX_BUSY, second.stderr)
        self.assertIn("another viewer session is active", second.stderr)
        os.killpg(first.pid, signal.SIGKILL)   # the whole session dies, as when a container is killed
        first.wait()
        self.wait_no_xvnc()
        self.assertTrue(self.sock.is_socket(), "expected the crashed session's socket to remain")
        third = self.wrapper([sys.executable, "-c", "pass"])
        self.assertEqual(third.returncode, 0, third.stderr)
        self.assert_session_cleaned()

    def test_sigterm_is_forwarded_and_the_session_cleans_up(self):
        # The display socket appears before the command starts, so the command reports when its
        # handler is installed; a SIGTERM sent earlier terminates it by default (143), which is correct.
        ready = Path(tempfile.mkdtemp(dir="/tmp")) / "handler-installed"
        self.addCleanup(shutil.rmtree, ready.parent, True)
        child = ("import signal, sys, time; signal.signal(signal.SIGTERM, lambda *a: sys.exit(42)); "
                 f"open({str(ready)!r}, 'x').close(); time.sleep(120)")
        session = self.start([sys.executable, "-c", child])
        deadline = time.monotonic() + 20
        while not ready.exists():
            self.assertIsNone(session.poll(), "the session ended before the command was ready")
            self.assertLess(time.monotonic(), deadline, "the command did not install its handler")
            time.sleep(0.05)
        session.send_signal(signal.SIGTERM)   # to the wrapper only; it must forward it to the command
        self.assertEqual(session.wait(20), 42)   # the command's own handler ran
        self.assert_session_cleaned()

    # Integration on the real user-defined network (run the image with --network netcore-explore).
    NEEDS_DOCKER_DNS = "integration test: run the image on a user-defined Docker network (--network netcore-explore)"

    @unittest.skipUnless(ON_DOCKER_DNS, NEEDS_DOCKER_DNS)
    def test_docker_dns_listener_is_identified_and_the_display_starts(self):
        allowed = nd.docker_dns_listeners()              # no Xvnc is running yet
        self.assertEqual(len(allowed), 1, nd.tcp_listeners())
        listed = [e for e in nd.tcp_listeners() if e.startswith("127.0.0.11:")]
        self.assertEqual(len(listed), 1)
        self.assertIn("owner unknown", listed[0])        # held by dockerd, outside the container
        done = self.wrapper([sys.executable, "-c", "import socket; socket.getaddrinfo('localhost', 0)"])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("allowed Docker embedded DNS listener 127.0.0.11:", done.stderr)
        self.assertEqual(nd.docker_dns_listeners(), allowed)
        self.assert_session_cleaned()

    @unittest.skipUnless(ON_DOCKER_DNS, NEEDS_DOCKER_DNS)
    def test_docker_dns_address_listener_from_the_container_is_refused(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.11", 0))
            listener.listen()
            done = self.wrapper(["true"])
        self.assertEqual(done.returncode, nd.EX_SECURITY, done.stderr)
        self.assertIn("before Xvnc starts", done.stderr)
        self.assertFalse(os.path.lexists(self.sock))
        self.wait_no_xvnc()

    def test_an_unexpected_listener_is_refused_before_xvnc_starts(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            done = self.wrapper(["true"])
        self.assertEqual(done.returncode, nd.EX_SECURITY, done.stderr)
        self.assertIn("before Xvnc starts", done.stderr)
        self.assertIn(f"127.0.0.1:{port} (", done.stderr)
        self.assertFalse(os.path.lexists(self.sock))
        self.wait_no_xvnc()

    def test_exit_code_is_passed_through(self):
        self.assertEqual(self.wrapper(["sh", "-c", "exit 7"]).returncode, 7)
        self.assert_session_cleaned()

    def test_missing_display_folder_is_refused(self):
        done = self.wrapper(["true"], NETCORE_DISPLAY_DIR="/nonexistent")
        self.assertEqual(done.returncode, nd.EX_UNAVAILABLE)

    def test_a_non_socket_in_place_of_the_socket_is_refused(self):
        self.sock.write_text("x")
        done = self.wrapper(["true"])
        self.assertEqual(done.returncode, nd.EX_SECURITY, done.stderr)
        self.assertTrue(self.sock.is_file())


@unittest.skipUnless(IN_IMAGE and shutil.which("netcore-xvfb"), "container test (needs the image wrappers)")
class XvfbWrapperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(self.tmp.cleanup)
        self.env = {k: v for k, v in os.environ.items() if k not in ("NETCORE_VIEWER", "DISPLAY", "XAUTHORITY")}
        self.env["NETCORE_DISPLAY_DIR"] = self.tmp.name

    def test_unattended_runs_keep_xvfb_when_the_viewer_is_unset(self):
        check = 'test -n "$DISPLAY" && test -z "${NETCORE_VIEWER_ACTIVE:-}" && ! ps -eo comm= | grep -qx Xvnc'
        for value in (None, ""):
            env = dict(self.env) if value is None else {**self.env, "NETCORE_VIEWER": value}
            done = subprocess.run(["netcore-xvfb", "sh", "-c", check], env=env, capture_output=True, text=True,
                                  timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(os.listdir(self.tmp.name), [])

    def test_viewer_mode_uses_the_viewer_display(self):
        done = subprocess.run(["netcore-xvfb", "sh", "-c", 'test "$NETCORE_VIEWER_ACTIVE" = view -a "$DISPLAY" = :99'],
                              env={**self.env, "NETCORE_VIEWER": "view"}, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_unknown_viewer_mode_is_refused(self):
        done = subprocess.run(["netcore-xvfb", "true"], env={**self.env, "NETCORE_VIEWER": "full"},
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 64)




if __name__ == "__main__":
    unittest.main()
