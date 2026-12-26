"""Offline tests for the FunASR runtime/model installer.

No test touches the network: downloads are either not requested (dry-run,
idempotent skip) or served by an in-memory fake downloader that writes
tar.gz/zip archives and model bytes locally.
"""

from __future__ import annotations

import io
import json
import stat
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

import acps_connector_funasr_installer as installer

RELEASE_BASE = "https://github.com/modelscope/FunASR/releases/download/runtime-llamacpp-v0.2.0"
LINUX_TAR_URL = f"{RELEASE_BASE}/funasr-llamacpp-linux-x64.tar.gz"
WIN_ZIP_URL = f"{RELEASE_BASE}/funasr-llamacpp-windows-x64.zip"
RUNTIME_SH = (
    b"#!/bin/sh\n"
    b"printf '1\\n00:00:00,000 --> 00:00:01,000\\ninstalled runtime ok\\n'\n"
)


def make_tar_gz(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as bundle:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            bundle.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def make_zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for name, data in files.items():
            bundle.writestr(name, data)
    return buffer.getvalue()


class FakeDownloader:
    """In-memory replacement for ``download_file(url, destination)``."""

    def __init__(
        self,
        files: dict[str, bytes] | None = None,
        failures: dict[str, str] | None = None,
    ) -> None:
        self.files = files or {}
        self.failures = failures or {}
        self.calls: list[str] = []

    def __call__(self, url: str, destination: Path) -> int:
        self.calls.append(url)
        if url in self.failures:
            raise installer.InstallerError(self.failures[url])
        if url not in self.files:
            raise AssertionError(f"unexpected URL requested: {url}")
        data = self.files[url]
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        return len(data)


def _model_urls(index: int, source: int = 0) -> str:
    return installer.model_sources(installer.FUNASR_MODELS[index])[source]["url"]


def _linux_payload() -> dict[str, bytes]:
    return {
        LINUX_TAR_URL: make_tar_gz(
            {
                "funasr-llamacpp-linux-x64/llama-funasr-sensevoice": RUNTIME_SH,
                "funasr-llamacpp-linux-x64/README.md": b"runtime readme",
            }
        ),
        _model_urls(0): b"SENSEVOICE-MODEL-BYTES",
        _model_urls(1): b"FSMN-VAD-MODEL-BYTES",
    }


def test_pinned_asset_table_matches_the_original_plugin():
    expected = {
        ("darwin", "arm64"): "funasr-llamacpp-macos-arm64.tar.gz",
        ("linux", "arm64"): "funasr-llamacpp-linux-arm64.tar.gz",
        ("linux", "x64"): "funasr-llamacpp-linux-x64.tar.gz",
        ("win32", "x64"): "funasr-llamacpp-windows-x64.zip",
        ("win32", "arm64"): "funasr-llamacpp-windows-x64.zip",
    }
    assert installer.FUNASR_RUNTIME_VERSION == "v0.2.0"
    assert installer.FUNASR_RELEASE_BASE == RELEASE_BASE
    for (platform, arch), filename in expected.items():
        asset = installer.resolve_runtime_asset(platform, arch)
        assert asset["file"] == filename
        assert asset["url"] == f"{RELEASE_BASE}/{filename}"
    assert installer.resolve_runtime_asset("win32", "arm64")["key"] == "win32-x64"
    assert installer.resolve_runtime_asset("linux", "x86_64")["key"] == "linux-x64"
    assert installer.resolve_runtime_asset("macos", "aarch64")["key"] == "darwin-arm64"


def test_model_source_urls_are_modelscope_first_then_hugging_face():
    assert installer.model_sources(installer.FUNASR_MODELS[0]) == [
        {
            "name": "ModelScope",
            "url": "https://www.modelscope.cn/models/FunAudioLLM/SenseVoiceSmall-GGUF/resolve/master/sensevoice-small-q8.gguf",
        },
        {
            "name": "Hugging Face",
            "url": "https://huggingface.co/FunAudioLLM/SenseVoiceSmall-GGUF/resolve/main/sensevoice-small-q8.gguf",
        },
    ]
    assert installer.model_sources(installer.FUNASR_MODELS[1]) == [
        {
            "name": "ModelScope",
            "url": "https://www.modelscope.cn/models/FunAudioLLM/fsmn-vad-GGUF/resolve/master/fsmn-vad.gguf",
        },
        {
            "name": "Hugging Face",
            "url": "https://huggingface.co/FunAudioLLM/fsmn-vad-GGUF/resolve/main/fsmn-vad.gguf",
        },
    ]


@pytest.mark.parametrize(
    ("platform", "arch"),
    [("darwin", "x64"), ("linux", "armv7"), ("solaris", "x64"), ("freebsd", "x64")],
)
def test_unsupported_platforms_are_rejected(platform, arch):
    with pytest.raises(installer.UnsupportedPlatformError) as excinfo:
        installer.resolve_runtime_asset(platform, arch)
    assert "unsupported-platform" in str(excinfo.value)


def test_plan_uses_the_discovered_layout_without_side_effects(tmp_path):
    root = tmp_path / "funasr-root"
    plan = installer.build_plan(root, platform="linux", arch="x64")
    assert not root.exists()
    assert plan["platform_key"] == "linux-x64"
    assert plan["runtime"]["destination"] == str(root / "runtime" / "v0.2.0" / "linux-x64")
    assert plan["runtime"]["url"] == LINUX_TAR_URL
    assert plan["runtime"]["installed"] is False
    assert plan["runtime"]["action"] == "download"
    assert [m["file"] for m in plan["models"]] == [
        "sensevoice-small-q8.gguf",
        "fsmn-vad.gguf",
    ]
    assert [m["destination"] for m in plan["models"]] == [
        str(root / "models" / "sensevoice-small-q8.gguf"),
        str(root / "models" / "fsmn-vad.gguf"),
    ]
    assert all(m["action"] == "download" for m in plan["models"])
    assert plan["complete"] is False


def test_cli_dry_run_and_print_plan_are_offline_and_write_nothing(tmp_path, monkeypatch, capsys):
    root = tmp_path / "funasr-root"

    def no_network(*_args, **_kwargs):
        raise AssertionError("dry run must not download")

    monkeypatch.setattr(installer, "download_file", no_network)

    assert installer.main(
        ["--root", str(root), "--platform", "linux", "--arch", "x64", "--dry-run", "--json"]
    ) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["runtime"]["url"] == LINUX_TAR_URL
    assert payload["dry_run"] is True
    assert payload["platform_key"] == "linux-x64"
    assert not root.exists()

    assert installer.main(
        ["--root", str(root), "--platform", "linux", "--arch", "x64", "--print-plan"]
    ) == 0
    text = capsys.readouterr().out
    assert LINUX_TAR_URL in text
    assert "https://www.modelscope.cn/models/FunAudioLLM/SenseVoiceSmall-GGUF/resolve/master/sensevoice-small-q8.gguf" in text
    assert "https://huggingface.co/FunAudioLLM/SenseVoiceSmall-GGUF/resolve/main/sensevoice-small-q8.gguf" in text
    assert "Dry run" not in text  # --print-plan prints the plan only
    assert not root.exists()


def test_cli_requires_a_root_and_rejects_bad_platform(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("FUNASR_RUNTIME_ROOT", raising=False)
    assert installer.main(["--dry-run"]) == 2
    assert "FUNASR_RUNTIME_ROOT" in capsys.readouterr().err

    assert installer.main(
        ["--root", str(tmp_path / "root"), "--platform", "solaris", "--arch", "x64", "--dry-run"]
    ) == 2
    assert "unsupported-platform" in capsys.readouterr().err
    assert not (tmp_path / "root").exists()

    assert installer.main(
        ["--root", str(tmp_path / "root"), "--platform", "darwin", "--arch", "x64", "--dry-run"]
    ) == 2
    assert not (tmp_path / "root").exists()


def test_install_tar_runtime_and_models_then_connector_discovers_them(tmp_path, monkeypatch):
    root = tmp_path / "funasr-root"
    project = tmp_path / "project"
    project.mkdir()
    audio = project / "a.wav"
    audio.write_bytes(b"RIFF....WAVEfmt fake audio")
    fake = FakeDownloader(_linux_payload())

    result = installer.install(
        root, platform="linux", arch="x64", download=fake, log=lambda _m: None
    )

    assert result["complete"] is True
    assert fake.calls == [LINUX_TAR_URL, _model_urls(0), _model_urls(1)]
    binary = Path(result["runtime"]["binary"])
    assert binary == (
        root / "runtime" / "v0.2.0" / "linux-x64" / "funasr-llamacpp-linux-x64" / "llama-funasr-sensevoice"
    )
    assert binary.is_file()
    assert binary.stat().st_mode & stat.S_IXUSR
    assert (root / "models" / "sensevoice-small-q8.gguf").read_bytes() == b"SENSEVOICE-MODEL-BYTES"
    assert (root / "models" / "fsmn-vad.gguf").read_bytes() == b"FSMN-VAD-MODEL-BYTES"
    assert (root / "downloads" / "funasr-llamacpp-linux-x64.tar.gz").is_file()
    assert list(root.rglob("*.staging-*")) == []
    assert list(root.rglob("*.part")) == []

    # The connector's own auto-discovery now works through the public invoke seam.
    for name in (
        "FUNASR_BIN",
        "FUNASR_MODEL",
        "FUNASR_VAD",
        "FUNASR_RUNTIME_URL",
        "FUNASR_ALLOWED_ROOTS",
        "FUNASR_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FUNASR_RUNTIME_ROOT", str(root))
    monkeypatch.setenv("FUNASR_PROJECT_ROOT", str(project))
    import acps_connector_funasr as connector_module

    outcome = connector_module.Connector().invoke(
        "pilotdeck.funasr.transcribe_audio", {"audio_path": "a.wav"}
    )
    assert outcome["source"] == "runtime-cli"
    assert outcome["text"] == "installed runtime ok"


def test_second_install_is_a_noop_and_does_not_download(tmp_path):
    root = tmp_path / "funasr-root"
    installer.install(
        root, platform="linux", arch="x64", download=FakeDownloader(_linux_payload()), log=lambda _m: None
    )
    before = {p: p.stat().st_mtime_ns for p in root.rglob("*") if p.is_file()}
    second_fake = FakeDownloader({})

    again = installer.install(
        root, platform="linux", arch="x64", download=second_fake, log=lambda _m: None
    )
    assert second_fake.calls == []
    assert again["complete"] is True
    assert again["runtime"]["action"] == "skip"
    assert all(entry["action"] == "skip" for entry in again["models"])
    after = {p: p.stat().st_mtime_ns for p in root.rglob("*") if p.is_file()}
    assert after == before


def test_zip_runtime_install_for_windows_and_arm64_key(tmp_path):
    root = tmp_path / "funasr-root"
    archive = make_zip(
        {"llama-funasr-sensevoice.exe": b"MZ fake exe", "runtime/readme.txt": b"hi"}
    )
    fake = FakeDownloader({WIN_ZIP_URL: archive})
    plan = installer.build_plan(root, platform="win32", arch="arm64")
    assert plan["platform_key"] == "win32-x64"
    assert plan["runtime"]["url"] == WIN_ZIP_URL

    result = installer.install(
        root,
        platform="win32",
        arch="arm64",
        do_models=False,
        download=fake,
        log=lambda _m: None,
    )
    assert result["complete"] is True
    assert result["runtime"]["installed"] is True
    assert Path(result["runtime"]["binary"]) == (
        root / "runtime" / "v0.2.0" / "win32-x64" / "llama-funasr-sensevoice.exe"
    )
    assert fake.calls == [WIN_ZIP_URL]


def test_model_download_falls_back_from_modelscope_to_hugging_face(tmp_path):
    root = tmp_path / "funasr-root"
    failures = {
        _model_urls(0, 0): "HTTP 503 Service Unavailable",
        _model_urls(1, 0): "HTTP 503 Service Unavailable",
    }
    files = {
        _model_urls(0, 1): b"SENSE-FROM-HF",
        _model_urls(1, 1): b"VAD-FROM-HF",
    }
    fake = FakeDownloader(files, failures)
    result = installer.install(
        root,
        platform="linux",
        arch="x64",
        do_runtime=False,
        download=fake,
        log=lambda _m: None,
    )
    assert result["complete"] is True
    assert fake.calls == [
        _model_urls(0, 0),
        _model_urls(0, 1),
        _model_urls(1, 0),
        _model_urls(1, 1),
    ]
    assert (root / "models" / "sensevoice-small-q8.gguf").read_bytes() == b"SENSE-FROM-HF"
    assert (root / "models" / "fsmn-vad.gguf").read_bytes() == b"VAD-FROM-HF"


def test_model_download_failure_reports_both_sources_and_leaves_no_file(tmp_path):
    root = tmp_path / "funasr-root"
    failures = {
        _model_urls(0, 0): "HTTP 503 Service Unavailable",
        _model_urls(0, 1): "HTTP 404 Not Found",
    }
    with pytest.raises(installer.InstallerError) as excinfo:
        installer.install(
            root,
            platform="linux",
            arch="x64",
            do_runtime=False,
            download=FakeDownloader({}, failures),
            log=lambda _m: None,
        )
    message = str(excinfo.value)
    assert "sensevoice-small-q8.gguf" in message
    assert "ModelScope" in message
    assert "Hugging Face" in message
    assert not (root / "models" / "sensevoice-small-q8.gguf").exists()
    assert list((root / "models").glob("*.part")) == []


def test_existing_files_in_runtime_dir_are_preserved_and_missing_ones_added(tmp_path):
    root = tmp_path / "funasr-root"
    runtime_dir = root / "runtime" / "v0.2.0" / "linux-x64"
    runtime_dir.mkdir(parents=True)
    (runtime_dir / "notes.txt").write_bytes(b"my local notes")
    archive = make_tar_gz(
        {
            "notes.txt": b"archive notes",
            "bin/llama-funasr-sensevoice": RUNTIME_SH,
        }
    )
    result = installer.install(
        root,
        platform="linux",
        arch="x64",
        do_models=False,
        download=FakeDownloader({LINUX_TAR_URL: archive}),
        log=lambda _m: None,
    )
    assert (runtime_dir / "notes.txt").read_bytes() == b"my local notes"
    binary = Path(result["runtime"]["binary"])
    assert binary.is_file()
    assert binary == runtime_dir / "bin" / "llama-funasr-sensevoice"
    assert binary.stat().st_mode & stat.S_IXUSR


def test_existing_nonempty_model_is_kept_but_an_empty_file_is_replaced(tmp_path):
    root = tmp_path / "funasr-root"
    models = root / "models"
    models.mkdir(parents=True)
    existing = models / "sensevoice-small-q8.gguf"
    existing.write_bytes(b"preexisting-good")
    (models / "fsmn-vad.gguf").write_bytes(b"")

    files = {
        _model_urls(0, 0): b"NEW-SHOULD-NOT-BE-USED",
        _model_urls(0, 1): b"NEW-SHOULD-NOT-BE-USED",
        _model_urls(1, 0): b"VAD-NEW",
    }
    fake = FakeDownloader(files)
    result = installer.install(
        root,
        platform="linux",
        arch="x64",
        do_runtime=False,
        download=fake,
        log=lambda _m: None,
    )
    assert existing.read_bytes() == b"preexisting-good"
    assert (models / "fsmn-vad.gguf").read_bytes() == b"VAD-NEW"
    assert fake.calls == [_model_urls(1, 0)]
    assert result["complete"] is True


def test_archive_path_traversal_is_rejected(tmp_path):
    root = tmp_path / "tar-root"
    bad_tar = make_tar_gz({"../escape.txt": b"evil"})
    with pytest.raises(installer.InstallerError):
        installer.install(
            root,
            platform="linux",
            arch="x64",
            do_models=False,
            download=FakeDownloader({LINUX_TAR_URL: bad_tar}),
            log=lambda _m: None,
        )
    assert not (tmp_path / "escape.txt").exists()
    assert not (root / "runtime" / "escape.txt").exists()

    root2 = tmp_path / "zip-root"
    bad_zip = make_zip({"../escape.txt": b"evil", "llama-funasr-sensevoice.exe": b"MZ"})
    with pytest.raises(installer.InstallerError):
        installer.install(
            root2,
            platform="win32",
            arch="x64",
            do_models=False,
            download=FakeDownloader({WIN_ZIP_URL: bad_zip}),
            log=lambda _m: None,
        )
    assert not (tmp_path / "escape.txt").exists()
    assert not (root2 / "runtime" / "escape.txt").exists()


def test_cli_install_uses_module_downloader_and_prints_env(tmp_path, monkeypatch, capsys):
    root = tmp_path / "funasr-root"
    fake = FakeDownloader(_linux_payload())
    monkeypatch.setattr(installer, "download_file", fake)
    assert installer.main(
        ["--root", str(root), "--platform", "linux", "--arch", "x64"]
    ) == 0
    out = capsys.readouterr().out
    assert "FunASR runtime and models are installed." in out
    assert f"FUNASR_RUNTIME_ROOT={root}" in out
    assert fake.calls == [LINUX_TAR_URL, _model_urls(0), _model_urls(1)]
    assert (root / "models" / "sensevoice-small-q8.gguf").is_file()

    # A second invocation with the same monkeypatched downloader calls nothing.
    fake.calls.clear()
    assert installer.main(
        ["--root", str(root), "--platform", "linux", "--arch", "x64"]
    ) == 0
    assert fake.calls == []


def test_invalid_timeout_or_missing_archive_is_an_installer_error(tmp_path):
    root = tmp_path / "funasr-root"
    bad_archive = FakeDownloader({LINUX_TAR_URL: b"this is not a tar archive"})
    with pytest.raises(installer.InstallerError):
        installer.install(
            root,
            platform="linux",
            arch="x64",
            do_models=False,
            download=bad_archive,
            log=lambda _m: None,
        )
    assert list(root.rglob("*.staging-*")) == []

    with pytest.raises(installer.InstallerError):
        installer.install(
            tmp_path / "missing-asset-root",
            platform="darwin",
            arch="arm64",
            do_models=False,
            download=FakeDownloader({}),  # no payload for the runtime URL
            log=lambda _m: None,
        )
