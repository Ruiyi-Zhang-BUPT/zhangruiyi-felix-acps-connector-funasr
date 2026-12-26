"""Local fixtures for the FunASR connector tests.

Two seams are faked at the boundary:

* a fake FunASR runtime binary (a Python script printing SRT) for the CLI mode;
* a loopback ``http.server`` double for the ``FUNASR_RUNTIME_URL`` mode.

Neither is a real FunASR run (see docs/acceptance/README.md).
"""

from __future__ import annotations

import json
import stat
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import pytest

FAKE_FUNASR = r'''
import json
import os
import sys
import time

args = sys.argv[1:]
log_path = os.environ.get("FAKE_FUNASR_LOG")
if log_path:
    with open(log_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({"argv": args, "executable": sys.argv[0]}) + "\n")
mode = os.environ.get("FAKE_FUNASR_MODE", "ok")
if mode == "crash":
    sys.stderr.write("fake funasr runtime failed\n")
    sys.exit(2)
if mode == "hang":
    time.sleep(30)
    sys.exit(0)
if mode == "empty":
    sys.stdout.write("fake funasr runtime produced no SRT segments\n")
    sys.exit(0)
sys.stdout.write(
    "1\n00:00:00,000 --> 00:00:01,500\n你好，世界\n\n"
    "2\n00:00:01,500 --> 00:00:03,000\n这是测试\n"
)
'''


@pytest.fixture
def funasr_cli_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """A fake FunASR runtime binary, model files and a project directory."""
    binary = tmp_path / "llama-funasr-sensevoice"
    binary.write_text(f"#!{sys.executable}\n{FAKE_FUNASR}", encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    model = tmp_path / "models" / "sensevoice-small-q8.gguf"
    vad = tmp_path / "models" / "fsmn-vad.gguf"
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"fake-model")
    vad.write_bytes(b"fake-vad")
    project = tmp_path / "project"
    project.mkdir()
    audio = project / "audio.wav"
    audio.write_bytes(b"RIFF....WAVEfmt fake audio")
    log = tmp_path / "funasr-log.jsonl"

    monkeypatch.setenv("FUNASR_BIN", str(binary))
    monkeypatch.setenv("FUNASR_MODEL", str(model))
    monkeypatch.setenv("FUNASR_VAD", str(vad))
    monkeypatch.setenv("FUNASR_PROJECT_ROOT", str(project))
    monkeypatch.setenv("FAKE_FUNASR_LOG", str(log))
    for name in (
        "FUNASR_RUNTIME_URL",
        "FUNASR_RUNTIME_ROOT",
        "FUNASR_ALLOWED_ROOTS",
        "FUNASR_TIMEOUT_SECONDS",
        "FAKE_FUNASR_MODE",
    ):
        monkeypatch.delenv(name, raising=False)
    return SimpleNamespace(
        binary=binary,
        model=model,
        vad=vad,
        project=project,
        audio=audio,
        log=log,
        root=tmp_path,
    )


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        request = {
            "method": self.command,
            "path": self.path,
            "headers": {key.lower(): value for key, value in self.headers.items()},
            "body": body,
        }
        status, payload = self.server.responder(len(self.server.requests) + 1, request)
        self.server.requests.append(request)
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = _handle
    do_POST = _handle

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        pass


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, responder):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.responder = responder
        self.requests: list[dict[str, Any]] = []

    def handle_error(self, request, client_address):
        pass


@pytest.fixture
def http_server():
    """Start loopback HTTP servers; ``http_server(responder)`` returns the server."""
    servers: list[_Server] = []

    def start(responder: Callable[[int, dict[str, Any]], tuple[int, Any]]) -> _Server:
        server = _Server(responder)
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        thread.start()
        servers.append(server)
        return server

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()
