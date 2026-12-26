# Acceptance and G4 evidence status - pilotdeck.funasr

Date: 2026-12-26. Contract/fixture tests are kept separate from real provider
calls.

## Pin

- connector_id: `pilotdeck.funasr`, version `0.1.0`
- manifest: `acps-connector.json`
- capability: `pilotdeck.funasr.transcribe_audio`
- manifest sha256: `17964a6fca2c788421b707491da9607c0da7197c83d3869d3428ddf2791147db`
  (computed with `shasum -a 256 acps-connector.json`; re-check after edits)
- git commit: recorded in the hand-off message and `git log -1`.

## Verified locally (fixture / contract tests only)

```sh
PYTHONPATH=src:<zhangruiyi-felix-acps-program>/acps-refactored/src \
  <acps-refactored>/.venv/bin/python -m pytest -o addopts= -q
```

Result: `34 passed` (33 connector tests + 1 shared-loader contract test).
Evidence: `docs/evidence/red.txt`, `docs/evidence/green.txt`.

Covered: shared loader acceptance; CLI argv + SRT parsing with a fake runtime
binary; runtime-root discovery; loopback HTTP contract; path scoping (symlink
resolution included); missing configuration -> `ConnectorUnavailableError`;
runtime failure/timeout handling; input validation.

## NOT verified: real FunASR transcription

Local probe on 2026-12-26 found no FunASR runtime on this host:

- no `llama-funasr-sensevoice` binary and no `funasr` model directory under the
  PilotDeck application-support dirs, `~/.cache`, `~/.local/share` or the
  workspace;
- `FUNASR_RUNTIME_URL`, `FUNASR_RUNTIME_ROOT`, `FUNASR_BIN` are unset.

The tests use a fake CLI printing SRT and a loopback HTTP server; **no audio was
actually transcribed**. G4 status: **unverified gap (no FunASR runtime)**.

To close the gap on a machine with the runtime:

```sh
export FUNASR_RUNTIME_ROOT=/path/to/funasr-runtime-root   # bundled layout
# or: export FUNASR_BIN=... FUNASR_MODEL=... FUNASR_VAD=...
export FUNASR_PROJECT_ROOT=/path/to/project
# or a local HTTP service: export FUNASR_RUNTIME_URL=http://127.0.0.1:PORT
# load the manifest via ACPS_CONNECTOR_SPECS and invoke through the runtime:
#   pilotdeck.funasr.transcribe_audio {"audio_path": "sample.wav", "language": "auto"}
```

Record the returned text/segments, the exact command, and the manifest sha of
the tested commit then.

## Notes

- No cloud ASR path exists in this connector; audio stays local by design.
- `language` supports only `auto` (SenseVoice auto-detection), matching the
  original plugin.
