"""Behavioral tests for the ACPs-native PilotDeck FunASR connector.

Fake boundaries: a local runtime CLI that prints SRT, and a loopback HTTP
fixture implementing the documented ``POST /transcribe`` contract.  No real
FunASR runtime is installed on the authoring host (see docs/acceptance).
"""

from __future__ import annotations

import json
import os
import socket
import stat
import sys
from pathlib import Path

import pytest

import acps_connector_funasr as connector_module
from acps_connector_funasr import (
    CONNECTOR,
    ConnectorError,
    ConnectorInputError,
    ConnectorUnavailableError,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((REPO_ROOT / "acps-connector.json").read_text(encoding="utf-8"))
TRANSCRIBE = "pilotdeck.funasr.transcribe_audio"


def _configured_audio(project: Path) -> Path:
    audio = project / "audio.wav"
    audio.write_bytes(b"RIFF....WAVEfmt fake audio")
    return audio


def _unused_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _clear_runtime_env(monkeypatch: pytest.MonkeyPatch, project: Path) -> None:
    monkeypatch.setenv("FUNASR_PROJECT_ROOT", str(project))
    for name in (
        "FUNASR_RUNTIME_URL",
        "FUNASR_RUNTIME_ROOT",
        "FUNASR_BIN",
        "FUNASR_MODEL",
        "FUNASR_VAD",
        "FUNASR_ALLOWED_ROOTS",
        "FUNASR_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)


def test_manifest_and_connector_capabilities_are_identical():
    declared = CONNECTOR.capabilities()
    assert declared == MANIFEST["capabilities"]
    assert [item["id"] for item in declared] == [TRANSCRIBE]
    assert declared[0]["id"].startswith("pilotdeck.funasr.")
    assert len(declared[0]["allowed_purposes"]) >= 2
    assert MANIFEST["connector_id"] == "pilotdeck.funasr"
    assert MANIFEST["entrypoint"] == "acps_connector_funasr:CONNECTOR"
    assert set(MANIFEST) == {
        "schema",
        "api_version",
        "connector_id",
        "version",
        "entrypoint",
        "provider_aic",
        "capabilities",
    }


def test_capabilities_returns_a_defensive_copy():
    first = CONNECTOR.capabilities()
    first[0]["id"] = "mutated"
    assert CONNECTOR.capabilities()[0]["id"] == TRANSCRIBE


def test_cli_mode_transcribes_with_the_fake_runtime(funasr_cli_env):
    result = CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "audio.wav"})
    assert result["source"] == "runtime-cli"
    assert result["language"] == "auto"
    assert result["text"] == "你好，世界\n这是测试"
    assert result["segments"] == [
        {"start": 0.0, "end": 1.5, "text": "你好，世界"},
        {"start": 1.5, "end": 3.0, "text": "这是测试"},
    ]
    entries = [
        json.loads(line)
        for line in funasr_cli_env.log.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert entries[0]["argv"] == [
        "-m",
        str(funasr_cli_env.model),
        "--vad",
        str(funasr_cli_env.vad),
        "-a",
        str(funasr_cli_env.audio.resolve()),
        "--srt",
    ]


def test_runtime_root_discovers_the_bundled_layout(funasr_cli_env, monkeypatch):
    root = funasr_cli_env.root / "runtime-install"
    nested = root / "runtime" / "v0.2.0" / "macos-arm64" / "bin"
    nested.mkdir(parents=True)
    discovered = nested / "llama-funasr-sensevoice"
    discovered.write_bytes(funasr_cli_env.binary.read_bytes())
    discovered.chmod(discovered.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    models = root / "models"
    models.mkdir()
    (models / "sensevoice-small-q8.gguf").write_bytes(b"m")
    (models / "fsmn-vad.gguf").write_bytes(b"v")

    for name in ("FUNASR_BIN", "FUNASR_MODEL", "FUNASR_VAD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FUNASR_RUNTIME_ROOT", str(root))

    result = CONNECTOR.invoke(TRANSCRIBE, {"audio_path": str(funasr_cli_env.audio)})
    assert result["text"] == "你好，世界\n这是测试"
    recorded = json.loads(funasr_cli_env.log.read_text(encoding="utf-8").splitlines()[0])
    assert recorded["executable"] == str(discovered)
    assert recorded["argv"][0] == "-m"


def test_http_mode_posts_audio_path_to_transcribe(funasr_cli_env, http_server, monkeypatch):
    captured: list[dict] = []

    def responder(_n, request):
        captured.append(request)
        return 200, {
            "text": "http transcript",
            "segments": [{"start": 0.0, "end": 1.25, "text": "http transcript"}],
        }

    server = http_server(responder)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    for name in ("FUNASR_BIN", "FUNASR_MODEL", "FUNASR_VAD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FUNASR_RUNTIME_URL", base)

    result = CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "audio.wav"})
    assert result == {
        "text": "http transcript",
        "segments": [{"start": 0.0, "end": 1.25, "text": "http transcript"}],
        "language": "auto",
        "source": "http",
    }
    assert len(captured) == 1
    request = captured[0]
    assert request["method"] == "POST"
    assert request["path"] == "/transcribe"
    assert request["headers"]["content-type"].startswith("application/json")
    body = json.loads(request["body"].decode("utf-8"))
    assert body == {"audio_path": str(funasr_cli_env.audio.resolve()), "language": "auto"}
    assert not funasr_cli_env.log.exists()


def test_http_url_with_transcribe_suffix_is_used_as_is(funasr_cli_env, http_server, monkeypatch):
    def responder(_n, request):
        return 200, {"text": "ok", "segments": []}

    server = http_server(responder)
    base = f"http://127.0.0.1:{server.server_address[1]}/transcribe"
    for name in ("FUNASR_BIN", "FUNASR_MODEL", "FUNASR_VAD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FUNASR_RUNTIME_URL", base)
    result = CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "audio.wav"})
    assert result["text"] == "ok"
    assert server.requests[0]["path"] == "/transcribe"


def test_http_invalid_body_is_a_connector_error(funasr_cli_env, http_server, monkeypatch):
    for name in ("FUNASR_BIN", "FUNASR_MODEL", "FUNASR_VAD"):
        monkeypatch.delenv(name, raising=False)
    server = http_server(lambda _n, _r: (200, {"segments": []}))
    monkeypatch.setenv("FUNASR_RUNTIME_URL", f"http://127.0.0.1:{server.server_address[1]}")
    with pytest.raises(ConnectorError) as excinfo:
        CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "audio.wav"})
    assert "text" in str(excinfo.value)


def test_http_500_is_a_connector_error(funasr_cli_env, http_server, monkeypatch):
    for name in ("FUNASR_BIN", "FUNASR_MODEL", "FUNASR_VAD"):
        monkeypatch.delenv(name, raising=False)
    server = http_server(lambda _n, _r: (500, {"error": "boom"}))
    monkeypatch.setenv("FUNASR_RUNTIME_URL", f"http://127.0.0.1:{server.server_address[1]}")
    with pytest.raises(ConnectorError) as excinfo:
        CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "audio.wav"})
    assert "500" in str(excinfo.value)


def test_http_connection_refused_is_capability_unavailable(funasr_cli_env, monkeypatch):
    for name in ("FUNASR_BIN", "FUNASR_MODEL", "FUNASR_VAD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FUNASR_RUNTIME_URL", f"http://127.0.0.1:{_unused_port()}")
    with pytest.raises(ConnectorUnavailableError) as excinfo:
        CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "audio.wav"})
    assert excinfo.value.code == "CAPABILITY_UNAVAILABLE"
    assert str(excinfo.value).startswith("CAPABILITY_UNAVAILABLE:")


def test_missing_runtime_configuration_is_capability_unavailable(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    _configured_audio(project)
    _clear_runtime_env(monkeypatch, project)
    with pytest.raises(ConnectorUnavailableError) as excinfo:
        CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "audio.wav"})
    assert "FUNASR_RUNTIME_URL" in str(excinfo.value)


def test_incomplete_cli_configuration_is_capability_unavailable(funasr_cli_env, monkeypatch):
    monkeypatch.delenv("FUNASR_MODEL", raising=False)
    monkeypatch.delenv("FUNASR_VAD", raising=False)
    with pytest.raises(ConnectorUnavailableError) as excinfo:
        CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "audio.wav"})
    assert "incomplete" in str(excinfo.value)


def test_nonexistent_binary_is_capability_unavailable(funasr_cli_env, monkeypatch):
    monkeypatch.setenv("FUNASR_BIN", str(funasr_cli_env.root / "no-such-binary"))
    with pytest.raises(ConnectorUnavailableError) as excinfo:
        CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "audio.wav"})
    assert "not executable" in str(excinfo.value)


def test_runtime_root_without_binary_is_capability_unavailable(
    funasr_cli_env, monkeypatch, tmp_path
):
    for name in ("FUNASR_BIN", "FUNASR_MODEL", "FUNASR_VAD"):
        monkeypatch.delenv(name, raising=False)
    empty = tmp_path / "empty-runtime"
    empty.mkdir()
    monkeypatch.setenv("FUNASR_RUNTIME_ROOT", str(empty))
    with pytest.raises(ConnectorUnavailableError) as excinfo:
        CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "audio.wav"})
    assert "binary not found" in str(excinfo.value)


def test_missing_audio_file_is_input_error(funasr_cli_env):
    with pytest.raises(ConnectorInputError) as excinfo:
        CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "missing.wav"})
    assert "does not exist" in str(excinfo.value)


def test_audio_outside_project_root_is_rejected(funasr_cli_env, tmp_path):
    outside = tmp_path / "outside.wav"
    outside.write_bytes(b"audio")
    with pytest.raises(ConnectorInputError):
        CONNECTOR.invoke(TRANSCRIBE, {"audio_path": str(outside)})
    with pytest.raises(ConnectorInputError):
        CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "../outside.wav"})


def test_symlink_escaping_the_project_root_is_rejected(funasr_cli_env, tmp_path):
    target = tmp_path / "secret.wav"
    target.write_bytes(b"audio")
    link = funasr_cli_env.project / "link.wav"
    link.symlink_to(target)
    with pytest.raises(ConnectorInputError):
        CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "link.wav"})


def test_directory_audio_path_and_url_are_rejected(funasr_cli_env):
    with pytest.raises(ConnectorInputError):
        CONNECTOR.invoke(TRANSCRIBE, {"audio_path": str(funasr_cli_env.project)})
    with pytest.raises(ConnectorInputError):
        CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "https://example.invalid/a.wav"})


def test_allowed_roots_can_add_a_second_project_directory(funasr_cli_env, tmp_path, monkeypatch):
    second = tmp_path / "second-project"
    second.mkdir()
    audio = _configured_audio(second)
    monkeypatch.setenv("FUNASR_ALLOWED_ROOTS", os.pathsep.join([str(funasr_cli_env.project), str(second)]))
    result = CONNECTOR.invoke(TRANSCRIBE, {"audio_path": str(audio)})
    assert result["text"] == "你好，世界\n这是测试"
    assert result["source"] == "runtime-cli"


def test_missing_allowed_root_is_capability_unavailable(funasr_cli_env, monkeypatch):
    monkeypatch.setenv("FUNASR_ALLOWED_ROOTS", str(funasr_cli_env.root / "no-such-dir"))
    with pytest.raises(ConnectorUnavailableError) as excinfo:
        CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "audio.wav"})
    assert "allowed root" in str(excinfo.value)


def test_language_other_than_auto_is_rejected(funasr_cli_env):
    with pytest.raises(ConnectorInputError) as excinfo:
        CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "audio.wav", "language": "zh"})
    assert "auto" in str(excinfo.value)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"audio_path": ""},
        {"audio_path": 5},
        {"audio_path": "audio.wav", "extra": 1},
        {"audio_path": "audio.wav", "language": None},
        {"audio_path": "a\x00b.wav"},
        {"audio_path": "x" * 4097},
    ],
)
def test_input_validation_rejects_bad_payloads(payload, funasr_cli_env):
    with pytest.raises(ConnectorInputError):
        CONNECTOR.invoke(TRANSCRIBE, payload)


def test_non_object_payload_and_unknown_capability_are_rejected(funasr_cli_env):
    with pytest.raises(ConnectorInputError):
        CONNECTOR.invoke(TRANSCRIBE, ["audio.wav"])
    with pytest.raises(ConnectorInputError):
        CONNECTOR.invoke("pilotdeck.funasr.not_a_capability", {"audio_path": "audio.wav"})


def test_cli_nonzero_exit_is_a_connector_error(funasr_cli_env, monkeypatch):
    monkeypatch.setenv("FAKE_FUNASR_MODE", "crash")
    with pytest.raises(ConnectorError) as excinfo:
        CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "audio.wav"})
    assert not isinstance(excinfo.value, ConnectorUnavailableError)
    assert "exit 2" in str(excinfo.value)


def test_cli_without_srt_segments_is_a_connector_error(funasr_cli_env, monkeypatch):
    monkeypatch.setenv("FAKE_FUNASR_MODE", "empty")
    with pytest.raises(ConnectorError) as excinfo:
        CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "audio.wav"})
    assert "no SRT segments" in str(excinfo.value)


def test_cli_timeout_is_capability_unavailable(funasr_cli_env, monkeypatch):
    monkeypatch.setenv("FAKE_FUNASR_MODE", "hang")
    monkeypatch.setenv("FUNASR_TIMEOUT_SECONDS", "0.4")
    with pytest.raises(ConnectorUnavailableError) as excinfo:
        CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "audio.wav"})
    assert "did not finish" in str(excinfo.value)


def test_invalid_timeout_env_is_capability_unavailable(funasr_cli_env, monkeypatch):
    monkeypatch.setenv("FUNASR_TIMEOUT_SECONDS", "soon")
    with pytest.raises(ConnectorUnavailableError) as excinfo:
        CONNECTOR.invoke(TRANSCRIBE, {"audio_path": "audio.wav"})
    assert "FUNASR_TIMEOUT_SECONDS" in str(excinfo.value)


def test_module_exposes_the_connector_object_and_error_hierarchy():
    assert connector_module.CONNECTOR is CONNECTOR
    assert issubclass(ConnectorUnavailableError, ConnectorError)
    assert issubclass(ConnectorInputError, ConnectorError)
    assert issubclass(ConnectorInputError, ValueError)
    assert sys.modules[__name__] is not None
