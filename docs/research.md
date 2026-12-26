# Research: PilotDeck funasr-local to an ACPs-native FunASR connector

Date: 2026-12-26.

## Primary sources consulted

1. **G1 connector contract** (local, authoritative):
   `zhangruiyi-felix-acps-program/docs/refactor-scope/submissions/G1/external-connector-contract.md`,
   `.../G1/acps-native-architecture.md` §10, `.../connector-projects.md`.
   Fixed connector id `pilotdeck.funasr`, capability id prefix, strict manifest,
   fail-closed `CAPABILITY_UNAVAILABLE`.
2. **G1 R-04 addendum**: funasr is one of the four PilotDeck MCP-only
   capabilities to rewrite natively; no delete/disable; fixtures do not count
   as G4 evidence.
3. **Original PilotDeck plugin**:
   * `repos/PilotDeck/src/extension/plugins/builtin/funasr/plugin.json` -
     "Local audio transcription powered by the FunASR llama.cpp runtime".
   * `.../funasr-local-mcp.mjs` - single tool `transcribe_audio` with
     `audio_path` and `language` (only `"auto"` accepted). It required the
     audio file to resolve inside the project root (symlinks resolved via
     `realpath`), rejected URLs, required the runtime binary + SenseVoice model
     + VAD model, and ran
     `<binary> -m <model> --vad <vad> -a <audio> --srt`, parsing SRT into
     `{start, end, text}` segments and joining their text with newlines.
   * `.../funasr-runtime.mjs` - runtime release version `v0.2.0`
     (`runtime-llamacpp-v0.2.0`), model files `sensevoice-small-q8.gguf` and
     `fsmn-vad.gguf`, model repositories `FunAudioLLM/SenseVoiceSmall-GGUF` and
     `FunAudioLLM/fsmn-vad-GGUF`, binary name `llama-funasr-sensevoice`.
4. **Upstream FunASR**: <https://github.com/modelscope/FunASR> and the
   SenseVoice GGUF model repositories
   <https://huggingface.co/FunAudioLLM/SenseVoiceSmall-GGUF>,
   <https://huggingface.co/FunAudioLLM/fsmn-vad-GGUF>.
5. **Local environment probe** (2026-12-26): no FunASR runtime directory,
   binary, `llama-funasr-sensevoice` or `funasr` package was found under the
   PilotDeck support dirs, `~/.cache`, `~/.local/share` or the workspace; the
   `FUNASR_*` environment variables are unset. No real runtime is available on
   this host.

## Findings

* The original tool contract is small and exact: local file only, inside the
  project, `language = auto`, SRT segments. The native connector preserves
  those semantics and ids (`pilotdeck.funasr.transcribe_audio`, not the
  illustrative `asr.transcribe` from the early G1 table - the contract requires
  the connector-id prefix).
* The original integration is a local llama.cpp runtime CLI, not a cloud API.
  The native rewrite keeps that executable contract (same argv and SRT
  parsing) and discovers the bundled layout (`runtime/.../llama-funasr-sensevoice`,
  `models/*.gguf` under `FUNASR_RUNTIME_ROOT`), or uses explicit
  `FUNASR_BIN/MODEL/VAD`.
* A locally operated HTTP service is a second natural transport. The connector
  defines a narrow JSON contract `POST /transcribe` with an absolute local
  audio path and returns `{text, segments}`. `FUNASR_RUNTIME_URL` selects it.
  No cloud upload happens in the connector.
* Path safety: the original plugin confined audio reads to the project root.
  The connector uses an allow-list of roots (`FUNASR_PROJECT_ROOT`, then
  `FUNASR_ALLOWED_ROOTS`; current working directory when unset), resolves
  symlinks with `Path.resolve(strict=True)` and checks `is_relative_to`.
* Honest unavailability: missing runtime variables, incomplete CLI config,
  missing binary/model files, timeout and unreachable HTTP endpoint all raise
  `ConnectorUnavailableError` (-> runtime `CAPABILITY_UNAVAILABLE`). A fake
  transcript is never produced.

## Installer migration (G5-K2 addendum, 2026-12-27)

Primary sources for the installer:

* `repos/PilotDeck@10091d0:scripts/install-asr.mjs` - the former installer:
  pinned release constant imported from the runtime module, ModelScope-first
  model sources with Hugging Face fallback, `.part` temp download + rename,
  staging directory + archive unpack (tar on POSIX, PowerShell Expand-Archive
  on Windows), missing-executable check, chmod 0o755 on POSIX, existing
  runtime/model skip, and a final MCP smoke test.
* `repos/PilotDeck@10091d0:src/extension/plugins/builtin/funasr/funasr-runtime.mjs`
  - `FUNASR_RUNTIME_VERSION = "v0.2.0"`, release base
  `https://github.com/modelscope/FunASR/releases/download/runtime-llamacpp-v0.2.0`,
  `FUNASR_MODELS` (`FunAudioLLM/SenseVoiceSmall-GGUF/sensevoice-small-q8.gguf`,
  `FunAudioLLM/fsmn-vad-GGUF/fsmn-vad.gguf`, revision `master`), the asset table
  (`funasr-llamacpp-macos-arm64.tar.gz`, `-linux-arm64.tar.gz`, `-linux-x64.tar.gz`,
  `-windows-x64.zip`), `runtimeKey` mapping win32-arm64 -> win32-x64, layout
  `runtime/v0.2.0/<key>/` + `models/`, and recursive binary discovery.
* `repos/PilotDeck@10091d0:docs/funasr-installation.md` - platform table,
  ModelScope -> Hugging Face order, `.part` atomic rename, cache layout
  (`$PILOT_HOME/funasr`), Windows ARM64 x64 emulation, proxy notes.

Migration decisions:

* The installer is a new stdlib-only module
  `src/acps_connector_funasr_installer.py` with CLI
  `python -m acps_connector_funasr_installer`,
  `scripts/install_funasr.py`, and console script
  `acps-connector-funasr-install`; it does not depend on Node or PilotDeck.
* Cache root is `FUNASR_RUNTIME_ROOT` (or `--root`), not `$PILOT_HOME/funasr`:
  the connector's own environment is the single source of truth. The layout is
  the same `runtime/v0.2.0/<platform-arch>/` + `models/` the connector already
  auto-discovers.
* The original MCP smoke test at the end of the installer is not migrated
  (there is no tool protocol in this connector); the installed runtime is
  instead verified by the connector's CLI path and tests.
* Windows extraction uses stdlib `zipfile` with explicit member validation
  instead of PowerShell `Expand-Archive`; tar uses
  `tarfile.extractall(filter="data")`; both extract into a staging directory
  and merge without overwriting existing files.
* The original installer read `pilotdeck.yaml` proxy configuration; the
  connector installer relies on the standard `HTTPS_PROXY` / `HTTP_PROXY`
  environment variables via `urllib` (no PilotDeck dependency).
* `--dry-run` / `--print-plan` (not in the original) print the plan with no
  network access or filesystem writes; tests use fake downloaders and in-memory
  tar/zip archives only.
