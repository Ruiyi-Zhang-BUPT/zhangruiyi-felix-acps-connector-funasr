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
