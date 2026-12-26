# Changelog

## Unreleased - 2026-12-27

- Migrate PilotDeck's FunASR runtime/model installer (`install-asr.mjs` + `funasr-runtime.mjs`, commit 10091d0) into a stdlib-only installer: pinned `runtime-llamacpp-v0.2.0` assets, ModelScope -> Hugging Face model fallback, `--dry-run` / `--print-plan`, idempotent and non-destructive install into `FUNASR_RUNTIME_ROOT`.
- Add installer tests (offline fake downloader) and document the Install flow; acceptance now records "installer present; real transcription still requires downloading the runtime/models and verifying".

## 0.1.0 - 2026-12-26

- Initial ACPs-native connector (contract `acps-r-connector/v0.2`).
- Capabilities are declared in `acps-connector.json` and returned by `CONNECTOR.capabilities()`.
- Missing provider/dependency returns a fail-closed `ConnectorUnavailableError` (`CAPABILITY_UNAVAILABLE`); nothing is stubbed.
