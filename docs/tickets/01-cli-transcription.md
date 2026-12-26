# 01: Loadable connector that transcribes with the local FunASR runtime CLI

**What to build:** a `pilotdeck.funasr` connector the shared runtime loads from
its manifest, whose `transcribe_audio` capability runs the local FunASR
SenseVoice llama.cpp binary on a project-local audio file and returns text plus
timestamped SRT segments. Missing runtime config fails closed with
`CAPABILITY_UNAVAILABLE`.

**Blocked by:** None (can start immediately)

**Status:** done (implemented, tested with a fake runtime)

- [x] `acps-connector.json` valid `acps-r-connector/v0.2`, loads through `load_manifests`, `capabilities()` equals the manifest.
- [x] `FUNASR_BIN` + `FUNASR_MODEL` + `FUNASR_VAD` CLI mode runs `-m <model> --vad <vad> -a <abs audio> --srt` and parses SRT into text + segments.
- [x] `FUNASR_RUNTIME_ROOT` layout discovery and explicit overrides both work.
- [x] Missing config / incomplete config / non-executable binary raise `ConnectorUnavailableError`.
- [x] Timeout raises unavailable; non-zero exit or no SRT segments raise `ConnectorError`.
- [x] Language only accepts `auto`; payload shape is validated before backend work.
