"""ACPs-native connector: PilotDeck local FunASR audio transcription.

A direct ACPs-native rewrite of PilotDeck's ``funasr-local-mcp`` tool
(``transcribe_audio``).  The connector uses a **local FunASR SenseVoice
runtime** in one of two native modes:

* ``runtime-cli`` - the llama.cpp FunASR binary the original plugin shipped
  (``llama-funasr-sensevoice -m <model> --vad <vad> -a <audio> --srt``), found
  through explicit env paths or the bundled runtime layout under
  ``FUNASR_RUNTIME_ROOT``; or
* ``http`` - a locally configured HTTP transcription endpoint
  (``FUNASR_RUNTIME_URL``) implementing ``POST /transcribe``.

Audio is read from an allowed local directory only (no URLs, no cloud upload).
The shared runtime imports this module in-process and calls
``CONNECTOR.invoke``; there is no protocol server, SDK or port of its own.

Environment (read on each invocation, never accepted as payload fields):

* ``FUNASR_RUNTIME_URL`` - base URL of a local transcription service; the
  connector POSTs ``{"audio_path": <absolute path>, "language": "auto"}`` to
  ``<base>/transcribe`` (a URL already ending in ``/transcribe`` is used as
  is) and expects ``{"text": str, "segments": [{"start", "end", "text"}]}``.
  When set, HTTP mode takes precedence over the CLI mode.
* ``FUNASR_RUNTIME_ROOT`` - FunASR runtime root: the connector searches it for
  ``llama-funasr-sensevoice`` and reads ``models/sensevoice-small-q8.gguf`` and
  ``models/fsmn-vad.gguf`` unless the explicit variables below are set.
* ``FUNASR_BIN``, ``FUNASR_MODEL``, ``FUNASR_VAD`` - explicit CLI paths.
* ``FUNASR_PROJECT_ROOT`` / ``FUNASR_ALLOWED_ROOTS`` (``os.pathsep``-separated)
  - directories audio files may be read from.  Relative ``audio_path`` values
  resolve against the first root; with neither variable set the current
  working directory is the only allowed root.
* ``FUNASR_TIMEOUT_SECONDS`` - per-invocation timeout, default 300.

Missing runtime configuration or runtime files raise a
``CAPABILITY_UNAVAILABLE`` error.  The connector never fakes a transcript.
"""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

CONNECTOR_ID = "pilotdeck.funasr"
VERSION = "0.1.0"
TRANSCRIBE_CAPABILITY = "pilotdeck.funasr.transcribe_audio"

SENSEVOICE_MODEL = "sensevoice-small-q8.gguf"
FSMN_VAD_MODEL = "fsmn-vad.gguf"
RUNTIME_BINARY_NAMES = ("llama-funasr-sensevoice", "llama-funasr-sensevoice.exe")
DEFAULT_TIMEOUT_SECONDS = 300.0
MAX_TIMEOUT_SECONDS = 3600.0
MAX_RESPONSE_BYTES = 8_000_000
USER_AGENT = f"zhangruiyi-felix-acps-connector-funasr/{VERSION}"

CAPABILITIES: list[dict[str, Any]] = [
    {
        "id": TRANSCRIBE_CAPABILITY,
        "title": "本地 FunASR 音频转写",
        "description": (
            "用本地 FunASR SenseVoice runtime（llama.cpp CLI）或已配置的本地 HTTP 转写端点，"
            "转写允许目录内的音频文件，返回文本与时间戳分段；不上传云端，不接受 URL。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "audio_path": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 4096,
                    "description": "当前项目/允许目录内音频文件的绝对或相对路径；不接受 URL",
                },
                "language": {
                    "type": "string",
                    "enum": ["auto"],
                    "default": "auto",
                    "description": "本地 SenseVoice runtime 自动检测语言，仅支持 auto",
                },
            },
            "required": ["audio_path"],
            "additionalProperties": False,
        },
        "allowed_purposes": ["tool-invocation", "audio-transcription"],
        "max_data_class": "sensitive_personal",
        "allow_raw_sensitive": False,
        "retention_days": 30,
    }
]


class ConnectorError(RuntimeError):
    """A transcription call could not complete; the runtime records it and fails closed."""


class ConnectorInputError(ConnectorError, ValueError):
    """The payload or capability id violates the declared contract."""


class ConnectorUnavailableError(ConnectorError):
    """The local FunASR runtime configuration or dependency is unavailable."""

    code = "CAPABILITY_UNAVAILABLE"

    def __init__(self, message: str) -> None:
        super().__init__(f"CAPABILITY_UNAVAILABLE: {message}")


# ---------------------------------------------------------------------------
# Payload validation
# ---------------------------------------------------------------------------


def _validate_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ConnectorInputError("payload must be a JSON object")
    unknown = sorted(set(payload) - {"audio_path", "language"})
    if unknown:
        raise ConnectorInputError(f"unknown field(s): {', '.join(unknown)}")
    audio_path = payload.get("audio_path")
    if not isinstance(audio_path, str) or not audio_path.strip():
        raise ConnectorInputError("audio_path must be a non-empty string")
    audio_path = audio_path.strip()
    if len(audio_path) > 4096:
        raise ConnectorInputError("audio_path exceeds 4096 characters")
    if "\x00" in audio_path:
        raise ConnectorInputError("audio_path contains a NUL byte")
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", audio_path):
        raise ConnectorInputError("audio_path must be a local file, not a URL")
    language = payload.get("language", "auto")
    if language != "auto":
        raise ConnectorInputError('language only supports "auto" for the local SenseVoice runtime')
    return {"audio_path": audio_path, "language": "auto"}


# ---------------------------------------------------------------------------
# Environment and file scoping
# ---------------------------------------------------------------------------


def _timeout_seconds() -> float:
    raw = os.environ.get("FUNASR_TIMEOUT_SECONDS", "").strip()
    if not raw:
        return DEFAULT_TIMEOUT_SECONDS
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConnectorUnavailableError(
            "FUNASR_TIMEOUT_SECONDS must be a positive number"
        ) from exc
    if not 0 < value <= MAX_TIMEOUT_SECONDS:
        raise ConnectorUnavailableError(
            f"FUNASR_TIMEOUT_SECONDS must be between 0 and {MAX_TIMEOUT_SECONDS:g}"
        )
    return value


def _allowed_roots() -> list[Path]:
    roots: list[Path] = []
    project = os.environ.get("FUNASR_PROJECT_ROOT", "").strip()
    if project:
        roots.append(Path(project).expanduser())
    raw_roots = os.environ.get("FUNASR_ALLOWED_ROOTS", "").strip()
    if raw_roots:
        for part in raw_roots.split(os.pathsep):
            part = part.strip()
            if part:
                roots.append(Path(part).expanduser())
    if not roots:
        roots.append(Path.cwd())
    resolved: list[Path] = []
    for root in roots:
        try:
            candidate = root.resolve(strict=True)
        except OSError as exc:
            raise ConnectorUnavailableError(f"FunASR allowed root does not exist: {root}") from exc
        if not candidate.is_dir():
            raise ConnectorUnavailableError(f"FunASR allowed root is not a directory: {root}")
        resolved.append(candidate)
    return resolved


def _resolve_audio(audio_path: str, roots: list[Path]) -> str:
    raw = Path(audio_path).expanduser()
    candidate = raw if raw.is_absolute() else roots[0] / raw
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise ConnectorInputError(
            f"audio file does not exist or is inaccessible: {audio_path}"
        ) from exc
    if not resolved.is_file():
        raise ConnectorInputError("audio_path must resolve to a regular file")
    if not any(resolved.is_relative_to(root) for root in roots):
        raise ConnectorInputError("audio_path must resolve inside the allowed project root(s)")
    return str(resolved)


def _find_runtime_binary(root: Path) -> Path | None:
    for name in RUNTIME_BINARY_NAMES:
        try:
            candidates = sorted(root.rglob(name))
        except OSError:
            candidates = []
        for candidate in candidates:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return candidate
    return None


def _runtime_config() -> dict[str, Any]:
    """Resolve the configured transcription backend or raise unavailable."""
    url = os.environ.get("FUNASR_RUNTIME_URL", "").strip()
    if url:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ConnectorUnavailableError("FUNASR_RUNTIME_URL must be an http(s) URL")
        return {"mode": "http", "url": url.rstrip("/")}

    root = os.environ.get("FUNASR_RUNTIME_ROOT", "").strip()
    binary = os.environ.get("FUNASR_BIN", "").strip()
    model = os.environ.get("FUNASR_MODEL", "").strip()
    vad = os.environ.get("FUNASR_VAD", "").strip()
    if not (root or binary or model or vad):
        raise ConnectorUnavailableError(
            "no FunASR runtime configured: set FUNASR_RUNTIME_URL, or "
            "FUNASR_RUNTIME_ROOT / FUNASR_BIN with FUNASR_MODEL and FUNASR_VAD"
        )
    if root:
        root_path = Path(root).expanduser()
        if not root_path.is_dir():
            raise ConnectorUnavailableError(f"FUNASR_RUNTIME_ROOT is not a directory: {root}")
        if not binary:
            found = _find_runtime_binary(root_path)
            if found is None:
                raise ConnectorUnavailableError(
                    f"FunASR runtime binary not found under FUNASR_RUNTIME_ROOT: {root}"
                )
            binary = str(found)
        if not model:
            candidate = root_path / "models" / SENSEVOICE_MODEL
            if candidate.is_file():
                model = str(candidate)
        if not vad:
            candidate = root_path / "models" / FSMN_VAD_MODEL
            if candidate.is_file():
                vad = str(candidate)
    if not binary or not model or not vad:
        raise ConnectorUnavailableError(
            "FunASR runtime configuration is incomplete: set FUNASR_BIN, FUNASR_MODEL and "
            "FUNASR_VAD (or FUNASR_RUNTIME_ROOT with the bundled layout)"
        )
    binary_path = Path(binary).expanduser()
    if not binary_path.is_file() or not os.access(binary_path, os.X_OK):
        raise ConnectorUnavailableError(f"FunASR runtime binary is not executable: {binary}")
    for label, value in (("FUNASR_MODEL", model), ("FUNASR_VAD", vad)):
        if not Path(value).expanduser().is_file():
            raise ConnectorUnavailableError(f"{label} file not found: {value}")
    return {
        "mode": "cli",
        "binary": str(binary_path),
        "model": str(Path(model).expanduser()),
        "vad": str(Path(vad).expanduser()),
    }


# ---------------------------------------------------------------------------
# SRT parsing (same shape as the original local runtime output)
# ---------------------------------------------------------------------------

_TIMESTAMP = r"(\d{2}:\d{2}:\d{2}[,.]\d{1,3})"
_SRT_LINE_RE = re.compile(rf"^{_TIMESTAMP}\s+-->\s+{_TIMESTAMP}")


def _srt_seconds(value: str) -> float:
    hours, minutes, seconds = value.replace(",", ".").split(":")
    return round(int(hours) * 3600 + int(minutes) * 60 + float(seconds), 3)


def _parse_srt(output: str) -> list[dict[str, Any]]:
    normalized = output.replace("\r\n", "\n").replace("\r", "\n")
    segments: list[dict[str, Any]] = []
    for block in re.split(r"\n\s*\n", normalized):
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        timestamp_index = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if timestamp_index is None:
            continue
        match = _SRT_LINE_RE.match(lines[timestamp_index])
        if match is None:
            continue
        text = " ".join(lines[timestamp_index + 1 :]).strip()
        if text:
            segments.append(
                {
                    "start": _srt_seconds(match.group(1)),
                    "end": _srt_seconds(match.group(2)),
                    "text": text,
                }
            )
    return segments


# ---------------------------------------------------------------------------
# Backends
# ---------------------------------------------------------------------------


def _cli_transcribe(config: dict[str, Any], audio: str, timeout: float) -> dict[str, Any]:
    argv = [
        config["binary"],
        "-m",
        config["model"],
        "--vad",
        config["vad"],
        "-a",
        audio,
        "--srt",
    ]
    try:
        completed = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise ConnectorUnavailableError(
            f"FunASR runtime did not finish within {timeout:g}s"
        ) from exc
    except OSError as exc:
        raise ConnectorUnavailableError(
            f"FunASR runtime could not be started ({type(exc).__name__})"
        ) from exc
    if completed.returncode != 0:
        detail = (
            completed.stderr.strip() or completed.stdout.strip() or "no diagnostic output"
        )[-2000:]
        raise ConnectorError(
            f"FunASR transcription failed (exit {completed.returncode}): {detail}"
        )
    segments = _parse_srt(completed.stdout)
    if not segments:
        raise ConnectorError("FunASR completed but produced no SRT segments")
    return {
        "text": "\n".join(segment["text"] for segment in segments),
        "segments": segments,
        "language": "auto",
        "source": "runtime-cli",
    }


def _normalize_http_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ConnectorError("FunASR HTTP endpoint returned a non-object JSON body")
    text = payload.get("text")
    if not isinstance(text, str):
        raise ConnectorError("FunASR HTTP endpoint response is missing a string 'text'")
    raw_segments = payload.get("segments", [])
    if not isinstance(raw_segments, list):
        raise ConnectorError("FunASR HTTP endpoint 'segments' must be a list")
    segments: list[dict[str, Any]] = []
    for item in raw_segments:
        if not isinstance(item, dict):
            raise ConnectorError("FunASR HTTP endpoint segments must be objects")
        start = item.get("start")
        end = item.get("end")
        segment_text = item.get("text")
        for name, value in (("start", start), ("end", end)):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ConnectorError(f"FunASR HTTP endpoint segment {name} must be a number")
        if not isinstance(segment_text, str):
            raise ConnectorError("FunASR HTTP endpoint segment text must be a string")
        segments.append({"start": float(start), "end": float(end), "text": segment_text})
    return {"text": text, "segments": segments, "language": "auto", "source": "http"}


def _http_transcribe(base_url: str, audio: str, timeout: float) -> dict[str, Any]:
    endpoint = base_url
    if not endpoint.endswith("/transcribe"):
        endpoint = endpoint + "/transcribe"
    body = json.dumps({"audio_path": audio, "language": "auto"}).encode("utf-8")
    request = urllib.request.Request(
        endpoint,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise ConnectorError(
            f"FunASR HTTP endpoint returned HTTP {exc.code}"
        ) from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise ConnectorUnavailableError(
            f"FunASR HTTP endpoint is unavailable: {endpoint} ({type(exc).__name__})"
        ) from exc
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ConnectorError(
            f"FunASR HTTP endpoint response exceeds {MAX_RESPONSE_BYTES} bytes"
        )
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConnectorError("FunASR HTTP endpoint returned invalid JSON") from exc
    return _normalize_http_payload(payload)


class Connector:
    """The ACPs connector object referenced by the manifest entrypoint."""

    connector_id = CONNECTOR_ID
    version = VERSION

    def capabilities(self) -> list[dict[str, Any]]:
        """Return a defensive copy of the declared capabilities."""
        return copy.deepcopy(CAPABILITIES)

    def invoke(self, capability_id: str, payload: dict) -> dict[str, Any]:
        """Transcribe one local audio file with the configured FunASR backend."""
        if capability_id != TRANSCRIBE_CAPABILITY:
            raise ConnectorInputError(f"unknown capability: {capability_id!r}")
        args = _validate_payload(payload)
        config = _runtime_config()
        roots = _allowed_roots()
        audio = _resolve_audio(args["audio_path"], roots)
        timeout = _timeout_seconds()
        if config["mode"] == "http":
            return _http_transcribe(config["url"], audio, timeout)
        return _cli_transcribe(config, audio, timeout)


CONNECTOR = Connector()
