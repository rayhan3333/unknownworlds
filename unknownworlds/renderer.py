"""Client for the Godot low-poly renderer (godot/ project).

Protocol: 4-byte big-endian length + UTF-8 JSON, both directions.
Commands: load_world, render (returns base64 PNG), quit.
"""
from __future__ import annotations

import base64
import glob
import json
import os
import shutil
import socket
import struct
import subprocess
import time
from pathlib import Path

GODOT_PROJECT = Path(__file__).resolve().parent.parent / "godot"


def find_godot(explicit: str | None = None) -> str:
    candidates = [explicit, os.environ.get("UW_GODOT"), shutil.which("godot"), shutil.which("godot4")]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates += sorted(glob.glob(os.path.join(local, "Microsoft", "WinGet", "Packages",
                                                    "GodotEngine*", "Godot_v4*_win64.exe")), reverse=True)
    for c in candidates:
        if c and os.path.exists(c) and not c.endswith("_console.exe"):
            return c
    raise FileNotFoundError("Godot 4 not found. Install it or set UW_GODOT to the executable path.")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class GodotRenderer:
    def __init__(self, width: int = 384, height: int = 288, godot: str | None = None,
                 log_path: str | Path | None = None, startup_timeout: float = 90,
                 window: tuple = (1280, 720)):
        """width/height: the agent camera resolution. window: the spectator window size."""
        self.width, self.height = width, height
        self.window = window
        self.godot = godot
        self.log_path = log_path
        self.startup_timeout = startup_timeout
        self.proc = None
        self.sock = None

    def start(self) -> "GodotRenderer":
        exe = find_godot(self.godot)
        port = _free_port()
        log = open(self.log_path, "w") if self.log_path else subprocess.DEVNULL
        self.proc = subprocess.Popen(
            [exe, "--path", str(GODOT_PROJECT), "--resolution", f"{self.window[0]}x{self.window[1]}",
             "--", f"--port={port}", f"--agent-size={self.width}x{self.height}"],
            stdout=log, stderr=subprocess.STDOUT)
        deadline = time.time() + self.startup_timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"Godot exited early (code {self.proc.returncode})")
            try:
                self.sock = socket.create_connection(("127.0.0.1", port), timeout=2)
                self.sock.settimeout(60)
                return self
            except OSError:
                time.sleep(0.5)
        self.close()
        raise TimeoutError("Godot renderer did not start in time")

    def _recv(self, n: int) -> bytes:
        data = bytearray()
        while len(data) < n:
            chunk = self.sock.recv(n - len(data))
            if not chunk:
                raise ConnectionError("renderer closed the connection")
            data.extend(chunk)
        return bytes(data)

    def call(self, msg: dict) -> dict:
        payload = json.dumps(msg).encode()
        self.sock.sendall(struct.pack(">I", len(payload)) + payload)
        (n,) = struct.unpack(">I", self._recv(4))
        reply = json.loads(self._recv(n))
        if not reply.get("ok"):
            raise RuntimeError(f"renderer error: {reply.get('error')}")
        return reply

    def load_world(self, world) -> None:
        self.call({"cmd": "load_world", **world.render_payload()})

    def render(self, sim, hud: str | None = None, spectator: bool = False, cam: float | None = None) -> tuple:
        """Returns (agent_png, spectator_png or None). `cam` (seconds of video time) switches the
        spectator window to cinematic replay shots instead of the plain chase camera."""
        msg = {"cmd": "render", **sim.render_state(), "spectator": spectator}
        if cam is not None:
            msg["cam"] = cam
        if hud is not None:
            msg["hud"] = hud
        reply = self.call(msg)
        spec = reply.get("spectator_png")
        return base64.b64decode(reply["png"]), (base64.b64decode(spec) if spec else None)

    def close(self) -> None:
        if self.sock:
            try:
                self.call({"cmd": "quit"})
            except Exception:
                pass
            self.sock.close()
            self.sock = None
        if self.proc:
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.proc = None

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.close()
