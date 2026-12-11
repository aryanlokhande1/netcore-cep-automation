"""Viewer display for one container execution (Phase 2C): TigerVNC Xvnc in place of Xvfb.

netcore-xvfb hands over to this wrapper only when NETCORE_VIEWER is "view" or "interact". It runs
one command on a private Xvnc display and exports the screen as RFB on a Unix socket in the
mounted display directory (/run/netcore-display, a host folder). The host's websockify gateway
(tools/netcore-viewer) relays it to noVNC over SSH. Nothing listens on TCP.

Server-side policy (Xvnc parameters, not client settings):
  view      keyboard and pointer input ignored
  interact  keyboard and pointer input accepted
  both      no remote resizing, no clipboard in either direction, no X11 or VNC TCP listener

One session at a time: an exclusive flock on <display dir>/session.lock. The descriptor is
inherited by Xvnc and the command, so the lock is held while any process of the session lives
and the kernel releases it on any exit, including SIGKILL. A socket left by a crashed session is
removed only while holding the lock.

Standard library only; runs with the image's /usr/local/bin/python3 -I.
"""
from __future__ import annotations

import fcntl
import json
import os
import secrets
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

MODES = ("view", "interact")
DISPLAY = ":99"
GEOMETRY = "1920x1080"
DEFAULT_DIR = "/run/netcore-display"
SOCKET_NAME = "vnc.sock"
LOCK_NAME = "session.lock"
SOCKET_MODE = 0o660   # owner (container user) + the host user's ACL entry, through the ACL mask
LOCK_MODE = 0o660
START_TIMEOUT = 15.0
STOP_TIMEOUT = 5.0
FORWARDED = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGQUIT)

EX_USAGE, EX_UNAVAILABLE, EX_SECURITY, EX_BUSY = 64, 69, 70, 75


class DisplayError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def xvnc_args(mode: str, rfb_socket: Path, auth: Path, display: str = DISPLAY) -> list[str]:
    if mode not in MODES:
        raise ValueError(mode)
    accept = "1" if mode == "interact" else "0"
    return [
        "Xvnc", display,
        "-geometry", GEOMETRY, "-depth", "24",
        "-nolisten", "tcp",                       # no X11 TCP listener
        "-rfbunixpath", str(rfb_socket),           # RFB on this Unix socket
        "-rfbport", "-1",                          # and not on TCP: the Unix path alone does not
                                                   # disable the default 5900+display listener
        "-rfbunixmode", "0" + format(SOCKET_MODE, "o"),
        "-SecurityTypes", "None",                  # access control is the socket's file permissions
        "-auth", str(auth),                        # X11 clients need the session cookie
        "-desktop", f"netcore-{mode}",
        f"-AcceptPointerEvents={accept}",
        f"-AcceptKeyEvents={accept}",
        "-AcceptSetDesktopSize=0",                 # no remote resizing in either mode
        "-AcceptCutText=0", "-SendCutText=0",      # no clipboard in either direction
        "-SetPrimary=0", "-SendPrimary=0",
    ]


TCP_TABLES = ("/proc/net/tcp", "/proc/net/tcp6")
DOCKER_DNS_ADDRESS = "127.0.0.11"


def _endpoint(hex_address: str) -> tuple:
    """/proc/net/tcp{,6} local_address ("0100007F:1A0B") as ("127.0.0.1", 6667) or ("[::]", 5999)."""
    address, port = hex_address.split(":")
    raw = bytes.fromhex(address)
    words = b"".join(raw[i:i + 4][::-1] for i in range(0, len(raw), 4))   # per-word host order
    host = (socket.inet_ntop(socket.AF_INET, words) if len(raw) == 4
            else "[" + socket.inet_ntop(socket.AF_INET6, words) + "]")
    return host, int(port, 16)


def _listening(tables=TCP_TABLES) -> list:
    """(host, port, inode) of every LISTEN entry (state 0A); each table's header line is skipped."""
    found = []
    for name in tables:
        try:
            lines = Path(name).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            fields = line.split()
            if len(fields) > 9 and fields[3] == "0A":
                found.append((*_endpoint(fields[1]), fields[9]))
    return found


def _socket_owners(proc: Path = Path("/proc")) -> tuple:
    """({socket inode: "comm[pid]"} for the processes in this PID namespace, complete).

    complete is False if any process's descriptors could not be read."""
    owners: dict = {}
    complete = True
    for pid_dir in proc.glob("[0-9]*"):
        try:
            comm = (pid_dir / "comm").read_text().strip()
            fds = list((pid_dir / "fd").iterdir())
        except FileNotFoundError:   # the process has exited
            continue
        except OSError:
            complete = False
            continue
        for fd in fds:
            try:
                link = os.readlink(fd)
            except FileNotFoundError:
                continue
            except OSError:
                complete = False
                continue
            if link.startswith("socket:["):
                owners.setdefault(link[8:-1], f"{comm}[{pid_dir.name}]")
    return owners, complete


def tcp_listeners(tables=TCP_TABLES, allowed=frozenset(), proc: Path = Path("/proc")) -> list:
    """LISTEN sockets in this network namespace, except the allowed inodes, as "address:port (owner)"."""
    found = [entry for entry in _listening(tables) if entry[2] not in allowed]
    if not found:
        return []
    owners, _ = _socket_owners(proc)
    return [f"{host}:{port} ({owners.get(inode, 'owner unknown')})" for host, port, inode in found]


def docker_dns_listeners(tables=TCP_TABLES, proc: Path = Path("/proc"),
                         resolv: Path = Path("/etc/resolv.conf")) -> frozenset:
    """Inode of Docker's embedded DNS TCP listener, or nothing.

    On a user-defined network Docker's daemon listens on 127.0.0.11:<random port> inside the
    container's network namespace (127.0.0.11:53 is redirected to it). It is accepted only if all of
    these hold: 127.0.0.11 is this container's resolver, exactly one listener is on 127.0.0.11, and no
    process in this container holds it (every process's descriptors were readable). Called before
    Xvnc starts, so the listener is known to exist beforehand; Xvnc cannot add to the result."""
    try:
        nameservers = [line.split()[1] for line in resolv.read_text().splitlines()
                       if len(line.split()) > 1 and line.split()[0] == "nameserver"]
    except OSError:
        return frozenset()
    if DOCKER_DNS_ADDRESS not in nameservers:
        return frozenset()
    candidates = [inode for host, _, inode in _listening(tables) if host == DOCKER_DNS_ADDRESS]
    if len(candidates) != 1 or candidates[0] == "0":
        return frozenset()
    owners, complete = _socket_owners(proc)
    if not complete or candidates[0] in owners:
        return frozenset()
    return frozenset(candidates)


def acquire_lock(path: Path, mode: str) -> int:
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, LOCK_MODE)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        try:
            holder = json.loads(os.pread(fd, 512, 0) or b"{}")
        except ValueError:
            holder = {}
        os.close(fd)
        raise DisplayError(EX_BUSY, "another viewer session is active"
                           + (f" ({holder.get('mode')} since {holder.get('started_at')})" if holder else "")) from None
    if os.fstat(fd).st_uid == os.getuid():
        os.fchmod(fd, LOCK_MODE)
    info = json.dumps({"mode": mode, "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    os.ftruncate(fd, 0)
    os.pwrite(fd, info.encode(), 0)
    return fd


def remove_stale_socket(path: Path) -> None:
    """Called with the lock held: any socket here belongs to a session that has ended."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(st.st_mode):
        raise DisplayError(EX_SECURITY, f"{path.name} exists and is not a socket; refusing to replace it")
    os.unlink(path)


def make_auth(directory: Path, display: str = DISPLAY) -> Path:
    auth = directory / "Xauthority"
    auth.touch(mode=0o600)
    subprocess.run(["xauth", "-q", "-f", str(auth), "add", display, ".", secrets.token_hex(16)],
                   check=True, stdin=subprocess.DEVNULL)
    return auth


def wait_ready(xvnc: subprocess.Popen, rfb_socket: Path, display: str, log: Path, cancelled) -> None:
    x_socket = Path("/tmp/.X11-unix") / f"X{display.lstrip(':')}"
    deadline = time.monotonic() + START_TIMEOUT
    while time.monotonic() < deadline:
        if cancelled():
            return
        if xvnc.poll() is not None:
            raise DisplayError(EX_UNAVAILABLE, "Xvnc exited during startup:\n" + log_tail(log))
        if x_socket.exists() and rfb_socket.is_socket():
            return
        time.sleep(0.05)
    raise DisplayError(EX_UNAVAILABLE, "Xvnc did not become ready:\n" + log_tail(log))


def verify_socket(path: Path) -> None:
    st = os.lstat(path)
    if not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.getuid():
        raise DisplayError(EX_SECURITY, "the VNC socket is not a socket owned by this session")
    if stat.S_IMODE(st.st_mode) != SOCKET_MODE:
        raise DisplayError(EX_SECURITY, f"the VNC socket mode is {oct(stat.S_IMODE(st.st_mode))}, "
                                        f"expected {oct(SOCKET_MODE)}")


def log_tail(path: Path, lines: int = 15) -> str:
    try:
        return "\n".join(path.read_text(errors="replace").splitlines()[-lines:])
    except OSError:
        return "(no Xvnc log)"


def stop(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(STOP_TIMEOUT)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def exit_code(returncode: int) -> int:
    return 128 - returncode if returncode < 0 else returncode


def run(argv: list[str], environ: dict | None = None) -> int:
    environ = dict(os.environ if environ is None else environ)
    mode = environ.get("NETCORE_VIEWER", "")
    if mode not in MODES:
        raise DisplayError(EX_USAGE, 'NETCORE_VIEWER must be "view" or "interact"')
    if not argv:
        raise DisplayError(EX_USAGE, "usage: netcore-display <command> [args...]")
    directory = Path(environ.get("NETCORE_DISPLAY_DIR") or DEFAULT_DIR)
    if not directory.is_dir() or not os.access(directory, os.W_OK | os.X_OK):
        raise DisplayError(EX_UNAVAILABLE, f"{directory} is not a writable directory: mount the host display "
                                           "folder (tools/netcore-viewer setup, compose.viewer.yaml)")
    rfb_socket = directory / SOCKET_NAME
    # Listeners that exist before Xvnc: only Docker's embedded DNS listener is accepted.
    allowed = docker_dns_listeners()
    listeners = tcp_listeners(allowed=allowed)
    if listeners:
        raise DisplayError(EX_SECURITY, f"{len(listeners)} TCP listener(s) are open before Xvnc starts; "
                                        "refusing to start: " + ", ".join(listeners))

    state: dict = {"child": None, "signal": None}

    def forward(signum, frame) -> None:
        state["signal"] = state["signal"] or signum
        child = state["child"]
        if child is not None and child.poll() is None:
            child.send_signal(signum)

    previous = {sig: signal.signal(sig, forward) for sig in FORWARDED}
    lock_fd = acquire_lock(directory / LOCK_NAME, mode)
    xvnc = None
    socket_inode = None
    try:
        remove_stale_socket(rfb_socket)
        with tempfile.TemporaryDirectory(prefix="netcore-display-") as scratch:
            scratch_dir = Path(scratch)
            auth = make_auth(scratch_dir)
            log = scratch_dir / "xvnc.log"
            with log.open("wb") as log_file:
                xvnc = subprocess.Popen(xvnc_args(mode, rfb_socket, auth), stdin=subprocess.DEVNULL,
                                        stdout=log_file, stderr=subprocess.STDOUT, pass_fds=(lock_fd,))
            wait_ready(xvnc, rfb_socket, DISPLAY, log, lambda: state["signal"] is not None)
            if state["signal"] is not None:
                return 128 + state["signal"]
            verify_socket(rfb_socket)
            socket_inode = os.lstat(rfb_socket).st_ino
            listeners = tcp_listeners(allowed=allowed)   # anything new, including Xvnc's own
            if listeners:
                raise DisplayError(EX_SECURITY, f"{len(listeners)} TCP listener(s) are open; refusing to start: "
                                                + ", ".join(listeners))
            print(f"netcore-display: {mode} display {DISPLAY} ready on {rfb_socket} "
                  f"({'input accepted' if mode == 'interact' else 'view-only'}; no clipboard, no resize, "
                  "no TCP)", file=sys.stderr, flush=True)
            if allowed:
                dns = [f"{host}:{port}" for host, port, inode in _listening() if inode in allowed]
                print(f"netcore-display: allowed Docker embedded DNS listener {', '.join(dns)} "
                      "(present before Xvnc, held outside the container)", file=sys.stderr, flush=True)
            env = dict(environ, DISPLAY=DISPLAY, XAUTHORITY=str(auth), NETCORE_VIEWER_ACTIVE=mode)
            try:
                child = subprocess.Popen(argv, env=env, pass_fds=(lock_fd,))
            except OSError as exc:
                raise DisplayError(127, f"cannot run {argv[0]}: {exc.strerror}") from None
            state["child"] = child
            if state["signal"] is not None:   # arrived between the check and Popen
                child.send_signal(state["signal"])
            return exit_code(child.wait())
    finally:
        stop(state["child"])
        stop(xvnc)
        try:
            if socket_inode is not None and os.lstat(rfb_socket).st_ino == socket_inode:
                os.unlink(rfb_socket)
        except FileNotFoundError:
            pass
        os.close(lock_fd)
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def main() -> int:
    try:
        return run(sys.argv[1:])
    except DisplayError as exc:
        print(f"netcore-display: {exc}", file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    sys.exit(main())
