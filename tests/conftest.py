"""Shared fixtures.

Two kinds of tests:
  * unit tests (default): no Blender needed; a fake add-on socket server stands in for Blender.
  * integration tests (@pytest.mark.blender): launch real Blender with addon.py and talk to it
    through the MCP server over stdio. Skipped unless a Blender binary is found:
      BLENDER_BIN=/path/to/blender   (or `blender` on PATH)
    On Linux without a display, Blender is started under xvfb-run.
    Pipeline tests also need the game-dev-starter-kit scripts:
      BLENDER_MCP_SCRIPTS_DIR=<game-dev-starter-kit>/pipeline3d/blender
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import signal

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ----------------------------------------------------------------------------- fake add-on

class FakeBlender:
    """Speaks the add-on's protocol: one JSON command in, one JSON reply out.

    handlers maps command type -> callable(params) -> result (or raises for an error reply).
    Every received command is appended to .received for assertions.
    """

    def __init__(self):
        self.port = _free_port()
        self.received = []
        self.handlers = {"get_polyhaven_status": lambda p: {"enabled": False}}
        self.chunk_size = None  # set to an int to send replies in small pieces
        self._srv = socket.socket()
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", self.port))
        self._srv.listen()
        self._stop = False
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        self._srv.settimeout(0.2)
        while not self._stop:
            try:
                conn, _ = self._srv.accept()
            except OSError:
                continue
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn):
        buf = b""
        with conn:
            while True:
                data = conn.recv(65536)
                if not data:
                    return
                buf += data
                try:
                    cmd = json.loads(buf)
                except json.JSONDecodeError:
                    continue  # partial command, keep reading
                buf = b""
                self.received.append(cmd)
                handler = self.handlers.get(cmd["type"])
                if handler is None:
                    reply = {"status": "error", "message": f"Unknown command type: {cmd['type']}"}
                else:
                    try:
                        reply = {"status": "success", "result": handler(cmd.get("params", {}))}
                    except Exception as exc:  # noqa: BLE001
                        reply = {"status": "error", "message": str(exc)}
                payload = json.dumps(reply).encode()
                if self.chunk_size:
                    for i in range(0, len(payload), self.chunk_size):
                        conn.sendall(payload[i:i + self.chunk_size])
                        time.sleep(0.01)
                else:
                    conn.sendall(payload)

    def commands(self, kind):
        return [c for c in self.received if c["type"] == kind]

    def close(self):
        self._stop = True
        self._srv.close()


@pytest.fixture
def fake_blender(monkeypatch):
    """A fake add-on, with blender_mcp.server pointed at it and its global connection reset."""
    from blender_mcp import server

    fake = FakeBlender()
    monkeypatch.setattr(server, "BLENDER_HOST", "127.0.0.1")
    monkeypatch.setattr(server, "BLENDER_PORT", fake.port)
    if server._blender_connection:
        server._blender_connection.disconnect()
    monkeypatch.setattr(server, "_blender_connection", None)
    yield fake
    if server._blender_connection:
        server._blender_connection.disconnect()
    server._blender_connection = None
    fake.close()


# ----------------------------------------------------------------------------- real Blender

def _blender_bin():
    return os.environ.get("BLENDER_BIN") or shutil.which("blender")


def _wait_for_port(port, proc, log_path, timeout):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"Blender exited early ({proc.returncode}). Log:\n{Path(log_path).read_text()[-3000:]}")
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.5)
    raise RuntimeError(f"Blender add-on did not open port {port} in {timeout}s. Log:\n{Path(log_path).read_text()[-3000:]}")


def _stop(proc):
    """Stop Blender: whole process group on POSIX (xvfb-run + Xvfb + Blender), plain kill on Windows."""
    if os.name == "posix":
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(proc.pid, sig)
                proc.wait(timeout=15)
                return
            except ProcessLookupError:
                return
            except subprocess.TimeoutExpired:
                continue
    else:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=15)


@pytest.fixture(scope="session")
def live_blender():
    """Start real Blender (with UI, under xvfb when there's no display) running addon.py."""
    blender = _blender_bin()
    if not blender:
        pytest.skip("Blender not found: set BLENDER_BIN or put `blender` on PATH")
    port = _free_port()
    cmd = [blender, "--factory-startup", "--python", str(FIXTURES / "start_addon.py"),
           "--", str(REPO_ROOT), str(port)]
    env = dict(os.environ)
    if sys.platform.startswith("linux") and not env.get("DISPLAY"):
        if not shutil.which("xvfb-run"):
            pytest.skip("No display and no xvfb-run: install xvfb to run Blender tests headless")
        cmd = ["xvfb-run", "-a", "-s", "-screen 0 1280x800x24"] + cmd
        env.pop("WAYLAND_DISPLAY", None)
        env.setdefault("XDG_RUNTIME_DIR", tempfile.gettempdir())
    log_path = Path(tempfile.gettempdir()) / f"blendermcp_test_{port}.log"
    log = open(log_path, "w")
    # POSIX: own process group, so stopping xvfb-run also stops Blender and Xvfb.
    proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=env,
                            start_new_session=(os.name == "posix"))
    try:
        _wait_for_port(port, proc, log_path, timeout=float(os.environ.get("BLENDER_START_TIMEOUT", "120")))
        yield {"port": port, "log": log_path}
    finally:
        _stop(proc)
        log.close()
