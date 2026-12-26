# Spec: pilotdeck.funasr - ACPs-native local FunASR transcription connector

Status: implemented (v0.1.0) + installer (v0.1.0, 2026-12-27, G5-K2). Contract source: G1
`external-connector-contract.md`, `connector-projects.md`, user rulings
R-04/R-05.

## Problem Statement

PilotDeck's built-in funasr capability only exists as the
`funasr-local-mcp` tool. The programme requires every MCP-only capability to be
rewritten as an ACPs-native connector in its own repository, loaded by the
shared ACPs-R v0.2 runtime and governed by consent, purpose, data class and
audit. Local audio transcription must keep working without the old protocol,
without uploading audio to a cloud, and must fail honestly when the runtime is
missing.

## Solution

A standalone Python connector `pilotdeck.funasr` exposing
`pilotdeck.funasr.transcribe_audio`. It uses the local FunASR llama.cpp runtime
CLI (the same binary the original plugin shipped) or a locally configured HTTP
transcription endpoint. Audio paths are confined to allowed local roots.
Missing runtime configuration raises `CAPABILITY_UNAVAILABLE`; nothing is
faked.

## User Stories

1. As a PilotDeck operator, I want `pilotdeck.funasr.transcribe_audio` to transcribe a local audio file with the local SenseVoice runtime, so that transcription works natively after the old tool is removed.
2. As an operator, I want the result to include the full text and timestamped segments, so that downstream UI can show both.
3. As an operator, I want `audio_path` to accept absolute or project-relative local paths, so that existing callers keep their path style.
4. As a security reviewer, I want URLs and paths outside the allowed roots to be rejected (after resolving symlinks), so that arbitrary files cannot be read or sent.
5. As an operator, I want `language` restricted to `"auto"`, matching the SenseVoice runtime's automatic detection, so that unsupported language codes fail early.
6. As an operator, I want to configure the runtime either by the bundled layout under `FUNASR_RUNTIME_ROOT` or by explicit `FUNASR_BIN`, `FUNASR_MODEL`, `FUNASR_VAD`, so that both installed and custom setups work.
7. As an operator, I want a locally operated HTTP endpoint (`FUNASR_RUNTIME_URL`) to be usable as a second backend, so that a sidecar transcription service can serve the connector.
8. As the ACPs runtime, I want missing runtime configuration, incomplete CLI config, a non-executable binary or missing model files to raise `CAPABILITY_UNAVAILABLE`, so that failures are fail-closed.
9. As an operator, I want a runtime timeout to raise `CAPABILITY_UNAVAILABLE` and a non-zero exit / no SRT / bad HTTP response to raise `ConnectorError`, so that the failure classification stays honest.
10. As the ACPs runtime, I want `capabilities()` to equal the manifest exactly and the capability id to use the `pilotdeck.funasr.` prefix, so that the strict loader accepts the connector.
11. As a policy author, I want `allowed_purposes = [tool-invocation, audio-transcription]`, `max_data_class = sensitive_personal`, `allow_raw_sensitive = false`, so that audio content is treated as personal data.
12. As an operator, I want the runtime timeout configurable (`FUNASR_TIMEOUT_SECONDS`, default 300), so that long audio files can complete.
13. As a tester, I want fake runtime CLI and loopback HTTP fixtures to exercise both backends on CI without FunASR installed.
14. As an auditor, I want an explicit statement that no real FunASR runtime is installed on the authoring host, so that fixture tests are not reported as G4 completion.
15. As an operator, I want the connector repository itself to ship the FunASR runtime/model installer that PilotDeck used to provide, so that a clean machine can install the pinned runtime and models without the removed PilotDeck script.
16. As an operator, I want `--dry-run` / `--print-plan` to show exactly which platform asset, URLs and destination paths would be used, without network access or filesystem writes.
17. As an operator, I want a re-run to skip complete entries, downloads to be atomic (`.part` then rename), existing files never overwritten, and archives rejected when they contain path traversal, so that installation is safe to retry and non-destructive.
18. As an operator, I want model downloads to fall back from ModelScope to Hugging Face and unsupported platforms to fail with `unsupported-platform`, so that failures are diagnosable.

## Implementation Decisions

- Manifest: `connector_id = pilotdeck.funasr`, `version = 0.1.0`, entrypoint `acps_connector_funasr:CONNECTOR`, shared demo-valid agent AIC as `provider_aic`.
- One capability: `pilotdeck.funasr.transcribe_audio`. Input schema requires `audio_path` (string, 1..4096 chars) and optional `language` (enum `["auto"]`, default `auto`); `additionalProperties: false`.
- Data: `allowed_purposes = [tool-invocation, audio-transcription]`, `max_data_class = sensitive_personal`, `allow_raw_sensitive = false`, `retention_days = 30`.
- Errors: `ConnectorUnavailableError` (code `CAPABILITY_UNAVAILABLE`, prefix `CAPABILITY_UNAVAILABLE:`), `ConnectorInputError` (`ValueError`), `ConnectorError` base.
- Backend precedence: `FUNASR_RUNTIME_URL` (HTTP mode) wins; otherwise CLI mode from `FUNASR_RUNTIME_ROOT` / `FUNASR_BIN` + `FUNASR_MODEL` + `FUNASR_VAD`.
- Runtime root discovery searches recursively for `llama-funasr-sensevoice` (`.exe` on Windows) and expects `models/sensevoice-small-q8.gguf` and `models/fsmn-vad.gguf`.
- CLI: `<binary> -m <model> --vad <vad> -a <absolute audio> --srt`; exit code 0 required; SRT blocks parsed with a regex for `HH:MM:SS[,.]mmm --> HH:MM:SS[,.]mmm`; no segments -> `ConnectorError`; text = segment texts joined with `\n`.
- HTTP: POST `<base>/transcribe` (unless the base already ends with `/transcribe`) with JSON `{"audio_path": <absolute>, "language": "auto"}`; response must be a JSON object with a string `text` and optional numeric `segments`; non-2xx -> `ConnectorError`; unreachable/timeouts -> `ConnectorUnavailableError`; response size capped at 8 MB.
- Allowed roots: `FUNASR_PROJECT_ROOT` first, then `FUNASR_ALLOWED_ROOTS` (`os.pathsep`); no variables -> current working directory. Each root is resolved and must exist; audio must resolve to a regular file inside a root. Relative paths join the first root.
- `FUNASR_TIMEOUT_SECONDS` must be in (0, 3600], default 300; applies to both subprocess and HTTP timeouts.
- Capability ids and payload validation happen before any environment/backend work; unknown fields, non-object payloads, unsupported language, URL paths, missing files and out-of-root files raise `ConnectorInputError`.
- Standard library only; no MCP/A2A SDK, config or endpoint.
- Installer module `acps_connector_funasr_installer` (standard library only; console script `acps-connector-funasr-install`, `python -m acps_connector_funasr_installer`, and a `scripts/install_funasr.py` checkout wrapper):
  - pinned release base `https://github.com/modelscope/FunASR/releases/download/runtime-llamacpp-v0.2.0`; assets `funasr-llamacpp-macos-arm64.tar.gz` (darwin-arm64), `funasr-llamacpp-linux-arm64.tar.gz`, `funasr-llamacpp-linux-x64.tar.gz`, `funasr-llamacpp-windows-x64.zip` (win32-x64; win32-arm64 maps to the x64 key); macOS x64 is unsupported;
  - models `FunAudioLLM/SenseVoiceSmall-GGUF/sensevoice-small-q8.gguf` and `FunAudioLLM/fsmn-vad-GGUF/fsmn-vad.gguf`; ModelScope URL `https://www.modelscope.cn/models/<repo>/resolve/master/<file>` first, Hugging Face `https://huggingface.co/<repo>/resolve/main/<file>` as fallback;
  - installs `runtime/v0.2.0/<platform-arch>/` and `models/` under `FUNASR_RUNTIME_ROOT` (archives cached in `downloads/`), which is what the connector auto-discovers; it also prints `FUNASR_BIN`, `FUNASR_MODEL`, `FUNASR_VAD` equivalents;
  - flags: `--root`, `--platform`, `--arch`, `--dry-run`, `--print-plan`, `--json`, `--skip-runtime`, `--skip-models`; exit 0 ok/plan, 1 install error, 2 usage or unsupported platform;
  - `--dry-run` / `--print-plan` are offline and side-effect free; downloads stream to a unique `.part` file then `os.replace` atomically; tar extraction uses `tarfile.extractall(filter="data")`, zip extraction rejects absolute/`..`/drive members; extraction is staged and merged without overwriting existing files; complete runtime/model entries are skipped on re-run (idempotent);
  - `HTTPS_PROXY` / `HTTP_PROXY` are honoured through `urllib`; no PilotDeck dependency.

## Testing Decisions

- Public seam: `CONNECTOR.capabilities()` / `CONNECTOR.invoke(...)`, the manifest, and the shared-loader contract test.
- CLI fake: an executable Python script as `FUNASR_BIN` printing SRT and recording argv/executable; covers success, argv equality, runtime-root discovery, non-zero exit, no-segments output, timeout, missing/incomplete config, non-executable binary.
- HTTP fake: loopback `http.server` covering POST `/transcribe` body/headers, `/transcribe` suffix handling, invalid body, HTTP 500, connection refused.
- Path scoping tests: relative/absolute success, second allowed root, missing file, directory, outside root, `..` traversal, symlink escape, URL path.
- Validation: language other than auto, unknown fields, empty/non-string audio_path, overlong path, NUL byte, non-object payload, unknown capability.
- TDD evidence: `docs/evidence/red.txt` (module missing) before implementation; `docs/evidence/green.txt` after.
- Loader contract test skips when `acps_refactored` is not on `PYTHONPATH`.
- Fixture tests are contract tests only; `docs/acceptance/README.md` records the absence of a real FunASR runtime.
- Installer tests (`tests/test_installer.py`, offline): pinned asset/model URL table; unsupported platform rejection; plan has no side effects; `--dry-run` / `--print-plan` with `download_file` monkeypatched to fail if called; tar and zip installs from in-memory archives; the installed runtime is then discovered by the connector and a fake runtime script returns SRT; second run performs no download; ModelScope -> Hugging Face fallback and both-sources-failed error; existing runtime/model files preserved; archive path-traversal rejection; CLI install and JSON plan.
- Latest green run: 53 passed (33 connector + 19 installer + 1 shared-loader).

## Out of Scope

- Automatic upgrades beyond the pinned `v0.2.0` assets, checksum verification beyond the pinned URLs (the original installer had none), or downloading assets in CI.
- Reading PilotDeck's `pilotdeck.yaml` proxy settings (use `HTTPS_PROXY` / `HTTP_PROXY`); the connector does not depend on PilotDeck.
- Cloud/remote ASR providers, streaming audio, diarization, translation.
- Python `funasr` package inference (the local runtime CLI/HTTP path is used instead).
- MCP/A2A compatibility.

## Further Notes

- The installer now ships in this repository (migrated from PilotDeck commit
  10091d0). The authoring host still has not downloaded the runtime/models, so
  real transcription remains unverified; run the installer on a target machine,
  then follow the commands in `docs/acceptance/README.md`.
- The HTTP contract is this connector's own narrow local contract; it is
  intentionally not a general OpenAI-compatible API.
