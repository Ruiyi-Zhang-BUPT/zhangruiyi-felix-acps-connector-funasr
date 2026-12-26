# Acceptance and G4 evidence status - pilotdeck.funasr

Last updated: 2026-12-27 (installer migration, G5-K2). Contract/fixture tests
are kept separate from real provider calls.

## Pin

- connector_id: `pilotdeck.funasr`, version `0.1.0` (manifest unchanged)
- manifest: `acps-connector.json`
- capability: `pilotdeck.funasr.transcribe_audio`
- manifest sha256: `17964a6fca2c788421b707491da9607c0da7197c83d3869d3428ddf2791147db`
- installer: `src/acps_connector_funasr_installer.py` + `scripts/install_funasr.py`
  (console script `acps-connector-funasr-install`), migrated from PilotDeck
  `@10091d0` `scripts/install-asr.mjs` + `funasr-runtime.mjs`
- git commit: recorded in the final report and `git log -1`.

## Verified locally - fixture / contract tests only

```sh
PYTHONPATH=src:<zhangruiyi-felix-acps-program>/acps-refactored/src \
  <acps-refactored>/.venv/bin/python -m pytest -o addopts= -q
```

Result: `53 passed` (33 connector + 19 installer + 1 shared-loader contract
test). Evidence: `docs/evidence/red.txt`, `docs/evidence/green.txt`.

Covered before the installer change: shared loader acceptance; CLI argv + SRT
parsing with a fake runtime binary; runtime-root discovery; loopback HTTP
contract; path scoping (symlink resolution included); missing configuration ->
`ConnectorUnavailableError`; runtime failure/timeout handling; input
validation.

## Installer (G5-K2): present and offline-tested

The former PilotDeck installer/runtime asset logic now lives in this repo:

- pinned runtime: GitHub release
  `https://github.com/modelscope/FunASR/releases/download/runtime-llamacpp-v0.2.0/<asset>`
  for darwin-arm64, linux-arm64, linux-x64 and win32-x64 (win32-arm64 uses the
  x64 asset); unsupported platforms are rejected;
- models: `FunAudioLLM/SenseVoiceSmall-GGUF/sensevoice-small-q8.gguf` and
  `FunAudioLLM/fsmn-vad-GGUF/fsmn-vad.gguf`, ModelScope first with Hugging Face
  fallback (`models/` under `FUNASR_RUNTIME_ROOT`);
- layout: `$FUNASR_RUNTIME_ROOT/runtime/v0.2.0/<platform-arch>/` and
  `$FUNASR_RUNTIME_ROOT/models/`, matching the connector's auto-discovery;
- CLI: `--dry-run`, `--print-plan`, `--json`, `--root`, `--platform`, `--arch`,
  `--skip-runtime`, `--skip-models`; `python scripts/install_funasr.py --help`.

Offline evidence (`tests/test_installer.py`, fake in-memory downloader and
in-memory tar/zip archives; no network):

- pinned asset table and ModelScope/Hugging Face URLs match the original plugin;
- `--dry-run` / `--print-plan` with the downloader monkeypatched to fail if
  called: plan printed, root directory not created;
- tar (linux-x64) and zip (win32-x64 / win32-arm64) installs produce the
  expected binary path; an installed fake runtime is then found through the
  connector's own `FUNASR_RUNTIME_ROOT` auto-discovery and
  `transcribe_audio` returns the fake SRT text;
- second run skips complete entries and makes zero downloader calls; file
  mtimes are unchanged;
- ModelScope failure falls back to Hugging Face; both-sources failure names
  both sources and leaves no model file;
- pre-existing runtime files and non-empty model files are preserved; empty
  model file is replaced;
- archive members with `..` are rejected; no escape file is written.

## NOT verified yet: real FunASR download and real transcription

The authoring host still has no downloaded FunASR runtime/models, so no audio
was actually transcribed in this round. G5-K2 fix status: the installer is
now in the connector repository (source-level gap closed and offline-tested);
the real download + transcription remains an open verification step.

Run on a machine with network access:

```sh
export FUNASR_RUNTIME_ROOT="$HOME/.cache/acps-connector-funasr"
python scripts/install_funasr.py --dry-run     # review platform/asset/URLs
python scripts/install_funasr.py               # real download + install
# the installer prints FUNASR_BIN/FUNASR_MODEL/FUNASR_VAD equivalents
export FUNASR_PROJECT_ROOT=/path/to/project
# load the manifest via ACPS_CONNECTOR_SPECS and invoke through the runtime:
#   pilotdeck.funasr.transcribe_audio {"audio_path": "sample.wav", "language": "auto"}
```

Record the installer output, the returned text/segments, the exact command,
and the manifest sha + connector commit of the tested revision then.

## Notes

- No cloud ASR path exists in this connector; audio stays local by design.
- `language` supports only `auto` (SenseVoice auto-detection), matching the
  original plugin.
- The installer is stdlib-only and does not need Node/PilotDeck. It uses
  `HTTPS_PROXY`/`HTTP_PROXY` via `urllib`; it does not read PilotDeck's
  `pilotdeck.yaml`.
