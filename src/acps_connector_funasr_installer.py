"""FunASR local runtime/model installer for the ACPs-native funasr connector.

Migrated from the five-patch PilotDeck installation assets: the former
``scripts/install-asr.mjs`` and ``src/extension/plugins/builtin/funasr/
funasr-runtime.mjs`` at PilotDeck commit 10091d0.  Only the Python standard
library is used (urllib, tarfile, zipfile); no Node, Docker, pip dependency or
cloud ASR is involved.

Install::

    export FUNASR_RUNTIME_ROOT="$HOME/.cache/acps-connector-funasr"
    python -m acps_connector_funasr_installer --dry-run   # plan only
    python -m acps_connector_funasr_installer             # download + install

The installed layout is the one the connector discovers::

    $FUNASR_RUNTIME_ROOT/runtime/v0.2.0/<platform-arch>/.../llama-funasr-sensevoice[.exe]
    $FUNASR_RUNTIME_ROOT/models/sensevoice-small-q8.gguf
    $FUNASR_RUNTIME_ROOT/models/fsmn-vad.gguf

Pinned sources (same as the original plugin):

* runtime: GitHub release ``runtime-llamacpp-v0.2.0`` of modelscope/FunASR,
  with ``funasr-llamacpp-macos-arm64.tar.gz`` (darwin-arm64),
  ``funasr-llamacpp-linux-arm64.tar.gz`` (linux-arm64),
  ``funasr-llamacpp-linux-x64.tar.gz`` (linux-x64) and
  ``funasr-llamacpp-windows-x64.zip`` (win32-x64; Windows ARM64 uses the x64
  runtime through emulation, same as the original plugin);
* models: ``FunAudioLLM/SenseVoiceSmall-GGUF`` (sensevoice-small-q8.gguf) and
  ``FunAudioLLM/fsmn-vad-GGUF`` (fsmn-vad.gguf), tried from ModelScope first
  and Hugging Face second.

Behaviour: downloads go to a unique ``.part`` file and are atomically renamed
into place; archives are extracted into a staging directory with path
traversal checks, then merged into the destination without overwriting
existing files; complete entries are skipped on re-run (idempotent).  A
``--dry-run`` / ``--print-plan`` run only prints the plan: it performs no
network access and creates no files or directories.
"""

from __future__ import annotations

import argparse
import json
import os
import platform as _platform
import shutil
import stat
import sys
import tarfile
import urllib.error
import urllib.request
import uuid
import zipfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

FUNASR_RUNTIME_VERSION = "v0.2.0"
FUNASR_RELEASE_BASE = (
    "https://github.com/modelscope/FunASR/releases/download/"
    f"runtime-llamacpp-{FUNASR_RUNTIME_VERSION}"
)
SENSEVOICE_MODEL = "sensevoice-small-q8.gguf"
FSMN_VAD_MODEL = "fsmn-vad.gguf"
RUNTIME_BINARY_NAMES = ("llama-funasr-sensevoice", "llama-funasr-sensevoice.exe")
DOWNLOAD_TIMEOUT_SECONDS = 600
USER_AGENT = "zhangruiyi-felix-acps-connector-funasr-installer/0.1.0"

RUNTIME_ASSETS: dict[str, dict[str, str]] = {
    "darwin-arm64": {"file": "funasr-llamacpp-macos-arm64.tar.gz", "format": "tar.gz"},
    "linux-arm64": {"file": "funasr-llamacpp-linux-arm64.tar.gz", "format": "tar.gz"},
    "linux-x64": {"file": "funasr-llamacpp-linux-x64.tar.gz", "format": "tar.gz"},
    "win32-x64": {"file": "funasr-llamacpp-windows-x64.zip", "format": "zip"},
}

FUNASR_MODELS: tuple[dict[str, str], ...] = (
    {
        "repo": "FunAudioLLM/SenseVoiceSmall-GGUF",
        "file": SENSEVOICE_MODEL,
        "revision": "master",
    },
    {
        "repo": "FunAudioLLM/fsmn-vad-GGUF",
        "file": FSMN_VAD_MODEL,
        "revision": "master",
    },
)

_PLATFORM_ALIASES = {
    "darwin": "darwin",
    "macos": "darwin",
    "osx": "darwin",
    "linux": "linux",
    "linux2": "linux",
    "win32": "win32",
    "windows": "win32",
}
_ARCH_ALIASES = {
    "arm64": "arm64",
    "aarch64": "arm64",
    "x64": "x64",
    "x86_64": "x64",
    "amd64": "x64",
}


class InstallerError(RuntimeError):
    """A runtime/model download or installation step failed."""


class UnsupportedPlatformError(InstallerError):
    """The pinned FunASR runtime has no asset for this platform/architecture."""


# ---------------------------------------------------------------------------
# Platform and asset resolution (mirrors funasr-runtime.mjs)
# ---------------------------------------------------------------------------


def _host_pair() -> tuple[str, str]:
    raw_platform = sys.platform.lower()
    if raw_platform.startswith("linux"):
        raw_platform = "linux"
    raw_arch = _platform.machine().strip().lower() or "unknown"
    return raw_platform, raw_arch


def normalize_platform(
    platform: str | None = None, arch: str | None = None
) -> tuple[str, str]:
    """Return canonical (platform, arch) names, defaulting to the host."""
    host_platform, host_arch = _host_pair()
    raw_platform = (platform or host_platform).strip().lower()
    raw_arch = (arch or host_arch).strip().lower()
    return (
        _PLATFORM_ALIASES.get(raw_platform, raw_platform),
        _ARCH_ALIASES.get(raw_arch, raw_arch),
    )


def platform_key(platform: str | None = None, arch: str | None = None) -> str:
    """The cache key used by the original runtime (win32-arm64 -> win32-x64)."""
    p, a = normalize_platform(platform, arch)
    if p == "win32" and a == "arm64":
        return "win32-x64"
    return f"{p}-{a}"


def resolve_runtime_asset(
    platform: str | None = None, arch: str | None = None
) -> dict[str, str]:
    p, a = normalize_platform(platform, arch)
    key = platform_key(p, a)
    asset = RUNTIME_ASSETS.get(key)
    if asset is None:
        raise UnsupportedPlatformError(
            "unsupported-platform: FunASR local runtime supports macOS ARM64, "
            "Linux ARM64/x64, and Windows x64/ARM64 (x64 runtime); "
            f"received {p}/{a}"
        )
    return {
        "key": key,
        "platform": p,
        "arch": a,
        "file": asset["file"],
        "format": asset["format"],
        "url": f"{FUNASR_RELEASE_BASE}/{asset['file']}",
    }


def model_sources(model: dict[str, str]) -> list[dict[str, str]]:
    """ModelScope first, Hugging Face second (same URLs as the original plugin)."""
    repo = model["repo"]
    file = model["file"]
    revision = model["revision"]
    hf_revision = "main" if revision == "master" else revision
    return [
        {
            "name": "ModelScope",
            "url": f"https://www.modelscope.cn/models/{repo}/resolve/{revision}/{file}",
        },
        {
            "name": "Hugging Face",
            "url": f"https://huggingface.co/{repo}/resolve/{hf_revision}/{file}",
        },
    ]


# ---------------------------------------------------------------------------
# Filesystem helpers
# ---------------------------------------------------------------------------


def _is_installed_file(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _binary_name(platform: str) -> str:
    return "llama-funasr-sensevoice.exe" if platform == "win32" else "llama-funasr-sensevoice"


def _find_named_file(root: Path, name: str) -> Path | None:
    if not root.is_dir():
        return None
    direct = root / name
    if direct.is_file():
        return direct
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            entries = sorted(current.iterdir())
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_file() and entry.name == name:
                    return entry
                if entry.is_dir() and not entry.is_symlink():
                    stack.append(entry)
            except OSError:
                continue
    return None


def _find_runtime_binary(runtime_dir: Path, platform: str) -> Path | None:
    return _find_named_file(runtime_dir, _binary_name(platform))


# ---------------------------------------------------------------------------
# Plan / dry run
# ---------------------------------------------------------------------------


def build_plan(
    root: Path | str,
    *,
    platform: str | None = None,
    arch: str | None = None,
    include_runtime: bool = True,
    include_models: bool = True,
) -> dict[str, Any]:
    """Describe what an install would do; never touches disk or network."""
    root_path = Path(root).expanduser()
    p, a = normalize_platform(platform, arch)
    asset = resolve_runtime_asset(p, a)
    runtime_dir = root_path / "runtime" / FUNASR_RUNTIME_VERSION / asset["key"]
    existing_binary = _find_runtime_binary(runtime_dir, p)
    runtime_entry: dict[str, Any] = {
        "kind": "runtime",
        "enabled": include_runtime,
        "key": asset["key"],
        "version": FUNASR_RUNTIME_VERSION,
        "file": asset["file"],
        "format": asset["format"],
        "url": asset["url"],
        "destination": str(runtime_dir),
        "installed": existing_binary is not None,
        "binary": str(existing_binary) if existing_binary is not None else None,
        "action": "skip" if existing_binary is not None else "download",
    }
    model_entries: list[dict[str, Any]] = []
    for model in FUNASR_MODELS:
        destination = root_path / "models" / model["file"]
        installed = _is_installed_file(destination)
        model_entries.append(
            {
                "kind": "model",
                "enabled": include_models,
                "file": model["file"],
                "repo": model["repo"],
                "revision": model["revision"],
                "destination": str(destination),
                "installed": installed,
                "action": "skip" if installed else "download",
                "sources": model_sources(model),
            }
        )
    complete = (not include_runtime or runtime_entry["installed"]) and (
        not include_models or all(entry["installed"] for entry in model_entries)
    )
    env: dict[str, str] = {"FUNASR_RUNTIME_ROOT": str(root_path)}
    if runtime_entry["binary"]:
        env["FUNASR_BIN"] = runtime_entry["binary"]
    if all(entry["installed"] for entry in model_entries):
        env["FUNASR_MODEL"] = model_entries[0]["destination"]
        env["FUNASR_VAD"] = model_entries[1]["destination"]
    return {
        "root": str(root_path),
        "platform": p,
        "arch": a,
        "platform_key": asset["key"],
        "runtime": runtime_entry,
        "models": model_entries,
        "complete": complete,
        "env": env,
    }


def print_plan(plan: dict[str, Any], log: Callable[[str], None] = print) -> None:
    log(f"FunASR runtime root: {plan['root']}")
    log(f"Platform: {plan['platform_key']} ({plan['platform']}/{plan['arch']})")
    runtime = plan["runtime"]
    if runtime.get("enabled", True):
        log(f"Runtime {runtime['version']}: [{runtime['action']}] {runtime['file']}")
        log(f"  url: {runtime['url']}")
        log(f"  destination: {runtime['destination']}")
    else:
        log("Runtime: [disabled]")
    if plan["models"]:
        log("Models:")
        for model in plan["models"]:
            if not model.get("enabled", True):
                log(f"  [disabled] {model['file']}")
                continue
            log(f"  [{model['action']}] {model['file']} -> {model['destination']}")
            for source in model["sources"]:
                log(f"    {source['name']}: {source['url']}")
    log(f"Complete: {'yes' if plan['complete'] else 'no'}")


# ---------------------------------------------------------------------------
# Downloads and safe extraction
# ---------------------------------------------------------------------------


def download_file(url: str, destination: Path | str) -> int:
    """Stream ``url`` to a temporary ``.part`` file, then rename into place."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    part = destination.with_name(f"{destination.name}.{uuid.uuid4().hex}.part")
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"}
    )
    total = 0
    try:
        try:
            with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
                with open(part, "wb") as handle:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        handle.write(chunk)
                        total += len(chunk)
        except urllib.error.HTTPError as exc:
            raise InstallerError(
                f"download failed for {url}: HTTP {exc.code} {exc.reason}"
            ) from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise InstallerError(
                f"download failed for {url}: {type(exc).__name__}: {exc}"
            ) from exc
        if total == 0:
            raise InstallerError(f"download returned no data: {url}")
        os.replace(part, destination)
        return total
    finally:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass


def _extract_tar(archive: Path, destination: Path) -> None:
    try:
        with tarfile.open(archive, "r:*") as bundle:
            bundle.extractall(path=destination, filter="data")
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise InstallerError(
            f"runtime archive could not be unpacked ({archive.name}): {exc}"
        ) from exc


def _extract_zip(archive: Path, destination: Path) -> None:
    base = destination.resolve()
    try:
        with zipfile.ZipFile(archive) as bundle:
            for info in bundle.infolist():
                name = info.filename.replace("\\", "/")
                if not name or name.endswith("/"):
                    continue
                relative = Path(name)
                if relative.is_absolute() or ".." in relative.parts or ":" in name:
                    raise InstallerError(
                        f"archive member escapes the destination: {info.filename!r}"
                    )
                target = (base / relative).resolve()
                if not target.is_relative_to(base):
                    raise InstallerError(
                        f"archive member escapes the destination: {info.filename!r}"
                    )
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(info) as source, open(target, "wb") as sink:
                    shutil.copyfileobj(source, sink)
    except InstallerError:
        raise
    except (zipfile.BadZipFile, OSError, EOFError) as exc:
        raise InstallerError(
            f"runtime archive could not be unpacked ({archive.name}): {exc}"
        ) from exc


def _merge_tree(source: Path, destination: Path) -> None:
    """Move ``source`` into ``destination`` without overwriting existing files."""
    if not destination.exists():
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, destination)
        return
    for item in sorted(source.iterdir()):
        target = destination / item.name
        if item.is_dir():
            if target.exists() and not target.is_dir():
                continue
            if target.exists():
                _merge_tree(item, target)
            else:
                os.replace(item, target)
        elif item.is_file():
            if not target.exists():
                os.replace(item, target)


# ---------------------------------------------------------------------------
# Installation
# ---------------------------------------------------------------------------


def install_runtime(
    root: Path,
    runtime_entry: dict[str, Any],
    *,
    download: Callable[[str, Path], int] | None = None,
    log: Callable[[str], None] = print,
) -> Path | None:
    """Install the pinned runtime asset; returns the binary path or None if disabled."""
    if not runtime_entry.get("enabled", True):
        return None
    platform_name = runtime_entry["key"].split("-", 1)[0]
    destination = Path(runtime_entry["destination"])
    binary = _find_runtime_binary(destination, platform_name)
    if binary is not None:
        log(
            f"Runtime {runtime_entry['version']} ({runtime_entry['key']}) is already "
            f"installed: {binary}"
        )
        return binary
    download_fn = download if download is not None else download_file
    archive = root / "downloads" / runtime_entry["file"]
    log(f"Downloading {runtime_entry['file']} from the pinned FunASR release...")
    try:
        received = download_fn(runtime_entry["url"], archive)
    except InstallerError:
        raise
    except Exception as exc:  # noqa: BLE001 - surface any downloader failure
        raise InstallerError(
            f"runtime download failed ({runtime_entry['url']}): {type(exc).__name__}: {exc}"
        ) from exc
    log(f"Downloaded {runtime_entry['file']} ({received} bytes).")

    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.with_name(f"{destination.name}.staging-{uuid.uuid4().hex}")
    staging.mkdir(parents=True, exist_ok=False)
    try:
        if runtime_entry["format"] == "zip":
            _extract_zip(archive, staging)
        else:
            _extract_tar(archive, staging)
        found = _find_runtime_binary(staging, platform_name)
        if found is None:
            raise InstallerError(
                f"unpack completed but {_binary_name(platform_name)} was not found"
            )
        if platform_name != "win32":
            try:
                found.chmod(found.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            except OSError as exc:
                raise InstallerError(f"could not make the runtime executable: {exc}") from exc
        _merge_tree(staging, destination)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    binary = _find_runtime_binary(destination, platform_name)
    if binary is None:
        raise InstallerError("runtime install finished but the executable was not found")
    log(f"Runtime installed at {destination} (binary: {binary}).")
    return binary


def install_model(
    model_entry: dict[str, Any],
    *,
    download: Callable[[str, Path], int] | None = None,
    log: Callable[[str], None] = print,
) -> Path | None:
    """Install one model, trying ModelScope then Hugging Face."""
    if not model_entry.get("enabled", True):
        return None
    destination = Path(model_entry["destination"])
    if _is_installed_file(destination):
        log(f"Model {model_entry['file']} is already installed: {destination}")
        return destination
    download_fn = download if download is not None else download_file
    errors: list[str] = []
    for source in model_entry["sources"]:
        try:
            log(f"Downloading {model_entry['file']} from {source['name']}...")
            size = download_fn(source["url"], destination)
            if size <= 0:
                raise InstallerError("downloaded 0 bytes")
            log(f"Downloaded {model_entry['file']} from {source['name']} ({size} bytes).")
            return destination
        except Exception as exc:  # noqa: BLE001 - try every source, then report
            errors.append(f"{source['name']}: {exc}")
            try:
                if destination.exists() and not _is_installed_file(destination):
                    destination.unlink()
            except OSError:
                pass
    raise InstallerError(
        f"Model download failed for {model_entry['file']}. " + "; ".join(errors)
    )


def install(
    root: Path | str,
    *,
    platform: str | None = None,
    arch: str | None = None,
    do_runtime: bool = True,
    do_models: bool = True,
    dry_run: bool = False,
    log: Callable[[str], None] | None = None,
    download: Callable[[str, Path], int] | None = None,
) -> dict[str, Any]:
    """Plan (dry run) or perform the idempotent runtime + model install."""
    emit = log if log is not None else print
    root_path = Path(root).expanduser()
    plan = build_plan(
        root_path,
        platform=platform,
        arch=arch,
        include_runtime=do_runtime,
        include_models=do_models,
    )
    print_plan(plan, log=emit)
    if dry_run:
        emit("Dry run: no files were downloaded or written.")
        plan["dry_run"] = True
        return plan

    root_path.mkdir(parents=True, exist_ok=True)
    if do_runtime:
        install_runtime(root_path, plan["runtime"], download=download, log=emit)
    if do_models:
        for entry in plan["models"]:
            install_model(entry, download=download, log=emit)

    final = build_plan(
        root_path,
        platform=plan["platform"],
        arch=plan["arch"],
        include_runtime=do_runtime,
        include_models=do_models,
    )
    emit(f"FUNASR_RUNTIME_ROOT={final['root']}")
    for key, value in final["env"].items():
        if key != "FUNASR_RUNTIME_ROOT":
            emit(f"{key}={value}")
    if final["complete"]:
        emit("FunASR runtime and models are installed.")
    else:
        emit("Installation finished but some entries are still missing; re-run to retry.")
    return final


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="acps-connector-funasr-install",
        description=(
            "Install the pinned FunASR SenseVoice llama.cpp runtime and models "
            "under FUNASR_RUNTIME_ROOT (stdlib only; ModelScope then Hugging Face)."
        ),
    )
    parser.add_argument(
        "--root",
        default=None,
        help="runtime root to install into (default: $FUNASR_RUNTIME_ROOT)",
    )
    parser.add_argument("--platform", default=None, help="override sys.platform (darwin/linux/win32)")
    parser.add_argument("--arch", default=None, help="override architecture (arm64/x64)")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the plan and exit; no downloads and no filesystem writes",
    )
    parser.add_argument(
        "--print-plan", action="store_true", help="alias for --dry-run"
    )
    parser.add_argument("--json", action="store_true", help="print the plan/result as JSON")
    parser.add_argument("--skip-runtime", action="store_true", help="do not install the runtime asset")
    parser.add_argument("--skip-models", action="store_true", help="do not install the model files")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    root_raw = (args.root or os.environ.get("FUNASR_RUNTIME_ROOT", "")).strip()
    if not root_raw:
        print(
            "error: no runtime root: set FUNASR_RUNTIME_ROOT or pass --root PATH",
            file=sys.stderr,
        )
        return 2
    do_runtime = not args.skip_runtime
    do_models = not args.skip_models
    if not do_runtime and not do_models:
        print("error: --skip-runtime and --skip-models together leave nothing to do", file=sys.stderr)
        return 2
    try:
        if args.print_plan and not args.dry_run:
            plan = build_plan(
                root_raw,
                platform=args.platform,
                arch=args.arch,
                include_runtime=do_runtime,
                include_models=do_models,
            )
            if args.json:
                print(json.dumps(plan, ensure_ascii=False, indent=2, sort_keys=True))
            else:
                print_plan(plan)
            return 0
        # --dry-run (and, with --dry-run, --print-plan): plan only, no writes.
        result = install(
            root_raw,
            platform=args.platform,
            arch=args.arch,
            do_runtime=do_runtime,
            do_models=do_models,
            dry_run=args.dry_run,
            log=(lambda _message: None) if args.json else print,
        )
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    except UnsupportedPlatformError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except InstallerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("error: interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
