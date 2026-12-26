# 04: Runtime and model installer migrated from PilotDeck

**What to build:** a stdlib-only installer in the connector repo (migrated from
PilotDeck's `install-asr.mjs` + `funasr-runtime.mjs`) that downloads the pinned
FunASR `runtime-llamacpp-v0.2.0` asset and the two SenseVoice/VAD models into
`FUNASR_RUNTIME_ROOT`, with a dry-run plan, platform validation, ModelScope ->
Hugging Face fallback, atomic downloads, safe extraction, idempotent re-runs
and no overwrite of existing files.

**Blocked by:** 01 (loadable connector that transcribes with the local FunASR runtime CLI), 03 (docs/CI baseline)

**Status:** done (implemented, offline-tested; real download not run on this host)

- [x] Pinned asset table + release base + model source URLs match the original plugin (`FUNASR_RUNTIME_VERSION`, release URL, ModelScope/HF URLs).
- [x] Platform validation: darwin-arm64, linux-arm64, linux-x64, win32-x64; win32-arm64 maps to win32-x64; unsupported -> `unsupported-platform` / exit 2.
- [x] `--dry-run` and `--print-plan` (and `--json`) print the plan without network or filesystem writes.
- [x] Install to `$FUNASR_RUNTIME_ROOT/runtime/v0.2.0/<platform-arch>/` and `models/`; connector auto-discovery works after a fake-archive install.
- [x] Model downloads try ModelScope first, then Hugging Face; both-failed errors name both sources.
- [x] Re-run skips complete entries with no download; existing files are never overwritten; archive path traversal is rejected; downloads use `.part` + atomic rename.
- [x] README/docs Install section; acceptance updated (installer exists; real transcription still needs a real runtime download + verification); manifest unchanged.
