"""Minimal RFB 3.8 client for the viewer tests (security type None, raw encoding only)."""
from __future__ import annotations

import socket
import struct
from pathlib import Path

RAW, EXTENDED_DESKTOP_SIZE = 0, -308
REASON_CLIENT = 1
STATUS = {0: "accepted", 1: "prohibited", 2: "out_of_resources", 3: "invalid"}


class RFB:
    def __init__(self, path: str, timeout: float = 10.0) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(timeout)
        self.sock.connect(path)
        self.version = self.recv(12)
        if not self.version.startswith(b"RFB 003."):
            raise AssertionError(f"not an RFB server: {self.version!r}")
        self.sock.sendall(b"RFB 003.008\n")
        count = self.recv(1)[0]
        if count == 0:
            raise AssertionError("server refused the connection")
        types = self.recv(count)
        if 1 not in types:
            raise AssertionError(f"security type None not offered: {list(types)}")
        self.sock.sendall(b"\x01")
        if struct.unpack(">I", self.recv(4))[0] != 0:
            raise AssertionError("security handshake failed")
        self.sock.sendall(b"\x01")  # ClientInit: shared
        self.width, self.height = struct.unpack(">HH", self.recv(4))
        pixel_format = self.recv(16)
        self.bytes_per_pixel = pixel_format[0] // 8
        self.name = self.recv(struct.unpack(">I", self.recv(4))[0])

    def __enter__(self) -> "RFB":
        return self

    def __exit__(self, *exc) -> None:
        self.sock.close()

    def recv(self, n: int) -> bytes:
        data = b""
        while len(data) < n:
            chunk = self.sock.recv(n - len(data))
            if not chunk:
                raise ConnectionError("RFB server closed the connection")
            data += chunk
        return data

    def pointer(self, x: int, y: int, buttons: int = 0) -> None:
        self.sock.sendall(struct.pack(">BBHH", 5, buttons, x, y))

    def key(self, keysym: int, down: bool) -> None:
        self.sock.sendall(struct.pack(">BBxxI", 4, 1 if down else 0, keysym))

    def cut_text(self, text: bytes) -> None:
        self.sock.sendall(struct.pack(">BxxxI", 6, len(text)) + text)

    def set_encodings(self, encodings: list) -> None:
        self.sock.sendall(struct.pack(">BxH", 2, len(encodings)) + b"".join(struct.pack(">i", e) for e in encodings))

    def update_request(self, incremental: bool) -> None:
        self.sock.sendall(struct.pack(">BBHHHH", 3, 1 if incremental else 0, 0, 0, 1, 1))

    def read_update(self):
        """Read server messages until one FramebufferUpdate; return its ExtendedDesktopSize rect or None."""
        while True:
            kind = self.recv(1)[0]
            if kind == 0:
                self.recv(1)
                layout = None
                for _ in range(struct.unpack(">H", self.recv(2))[0]):
                    x, y, w, h, encoding = struct.unpack(">HHHHi", self.recv(12))
                    if encoding == RAW:
                        self.recv(w * h * self.bytes_per_pixel)
                    elif encoding == EXTENDED_DESKTOP_SIZE:
                        screens = self.recv(4)[0]
                        layout = {"reason": x, "status": y, "width": w, "height": h,
                                  "screens": [struct.unpack(">IHHHHI", self.recv(16)) for _ in range(screens)]}
                    else:
                        raise AssertionError(f"unexpected encoding {encoding}")
                return layout
            if kind == 1:   # colour map
                self.recv(3)
                self.recv(6 * struct.unpack(">H", self.recv(2))[0])
            elif kind == 2:  # bell
                continue
            elif kind == 3:  # server cut text
                self.recv(3)
                self.recv(struct.unpack(">I", self.recv(4))[0])
                raise AssertionError("the server sent clipboard text")
            else:
                raise AssertionError(f"unexpected server message {kind}")

    def request_resize(self, width: int, height: int) -> str:
        """Ask the server to resize the desktop; return its verdict for this client's request."""
        self.set_encodings([RAW, EXTENDED_DESKTOP_SIZE])
        self.update_request(False)
        layout = self.read_update()
        screen_id, flags = (layout["screens"][0][0], layout["screens"][0][5]) if layout and layout["screens"] else (0, 0)
        self.sock.sendall(struct.pack(">BxHHBx", 251, width, height, 1)
                          + struct.pack(">IHHHHI", screen_id, 0, 0, width, height, flags))
        for _ in range(20):
            self.update_request(True)
            layout = self.read_update()
            if layout and layout["reason"] == REASON_CLIENT:
                return STATUS.get(layout["status"], str(layout["status"]))
        raise AssertionError("no answer to the resize request")


def xvnc_commandlines() -> list:
    found = []
    for proc in Path("/proc").iterdir():
        if proc.name.isdigit():
            try:
                if (proc / "comm").read_text().strip() == "Xvnc":
                    found.append((proc / "cmdline").read_bytes().split(b"\0"))
            except OSError:
                pass
    return [[part.decode() for part in args if part] for args in found]
