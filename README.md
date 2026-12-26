# zhangruiyi-felix-acps-connector-funasr

ACPs-native connector for PilotDeck's built-in local FunASR transcription
(`connector_id: pilotdeck.funasr`). It replaces the former
`funasr-local-mcp` tool path with a direct in-process ACPs connector
(`acps-r-connector/v0.2`) that calls the **local FunASR SenseVoice runtime**
(the llama.cpp binary) or a locally configured HTTP transcription endpoint.
No MCP/A2A server, SDK, endpoint or message is used.

## Capability

`pilotdeck.funasr.transcribe_audio`

| input | result |
|---|---|
| `{"audio_path": "audio.wav", "language"?: "auto"}` | `{"text", "segments": [{"start", "end", "text"}], "language": "auto", "source": "runtime-cli" | "http"}` |

* `audio_path` is an absolute or relative path to a local regular audio file
  inside the allowed roots; URLs are rejected. Relative paths resolve against
  the first allowed root.
* `language` only supports `"auto"` (SenseVoice local auto-detection), same as
  the original plugin.
* `allowed_purposes: ["tool-invocation", "audio-transcription"]`,
  `max_data_class: sensitive_personal`, `allow_raw_sensitive: false`,
  `retention_days: 30`.

## Install and register

```sh
python -m pip install -e ".[test]"
export ACPS_CONNECTOR_SPECS=/abs/path/to/zhangruiyi-felix-acps-connector-funasr/acps-connector.json
```

Entrypoint: `acps_connector_funasr:CONNECTOR`. The shared runtime imports it and
checks `capabilities()` against the manifest.

## Install the local runtime and models (installer)

The connector repo ships a stdlib-only installer migrated from PilotDeck's
former `scripts/install-asr.mjs` + `funasr-runtime.mjs` (PilotDeck commit
10091d0). It downloads the pinned FunASR llama.cpp runtime and both model files
into `FUNASR_RUNTIME_ROOT`, in the layout the connector auto-discovers.

```sh
export FUNASR_RUNTIME_ROOT="$HOME/.cache/acps-connector-funasr"
python scripts/install_funasr.py --dry-run      # plan only; no network, no writes
python scripts/install_funasr.py                # download + install (idempotent)
# after `pip install -e .`: acps-connector-funasr-install   (same flags)
# or: PYTHONPATH=src python -m acps_connector_funasr_installer --dry-run
```

Pinned sources (unchanged from the original plugin):

| platform / arch | runtime asset (GitHub release `runtime-llamacpp-v0.2.0`) |
|---|---|
| darwin-arm64 | `funasr-llamacpp-macos-arm64.tar.gz` |
| linux-arm64 | `funasr-llamacpp-linux-arm64.tar.gz` |
| linux-x64 | `funasr-llamacpp-linux-x64.tar.gz` |
| win32-x64, win32-arm64 | `funasr-llamacpp-windows-x64.zip` (ARM64 uses the x64 runtime, as before) |

* Runtime URL base: `https://github.com/modelscope/FunASR/releases/download/runtime-llamacpp-v0.2.0/<asset>`.
* Runtime installs under `$FUNASR_RUNTIME_ROOT/runtime/v0.2.0/<platform-arch>/`; macOS x64 is unsupported by the pinned release.
* Models install to `$FUNASR_RUNTIME_ROOT/models/`:
  * `sensevoice-small-q8.gguf` from `FunAudioLLM/SenseVoiceSmall-GGUF` (`master`)
  * `fsmn-vad.gguf` from `FunAudioLLM/fsmn-vad-GGUF` (`master`)
  * For each model the installer tries **ModelScope first**
    (`https://www.modelscope.cn/models/<repo>/resolve/master/<file>`) and then
    **Hugging Face** (`https://huggingface.co/<repo>/resolve/main/<file>`).
* After install the connector finds the binary and models via `FUNASR_RUNTIME_ROOT`
  automatically; the installer also prints the equivalent `FUNASR_BIN`,
  `FUNASR_MODEL` and `FUNASR_VAD` paths.

Behaviour and flags:

* `--dry-run` / `--print-plan` only print the plan: no network access, no files
  or directories created (verified by tests). `--json` makes the plan/result
  machine-readable.
* Re-running is idempotent: an installed runtime (binary found) and non-empty
  model files are skipped without any download. Existing files are never
  overwritten: archives are extracted into a staging directory with path
  traversal checks and missing files are merged into the destination.
* Downloads stream to a unique `.part` file and are atomically renamed into
  place; the archive is kept under `$FUNASR_RUNTIME_ROOT/downloads/`.
* `--root PATH` overrides `FUNASR_RUNTIME_ROOT`; `--platform` / `--arch`
  override the host (useful for planning another target); `--skip-runtime` /
  `--skip-models` select one half.
* Downloads use the Python standard library `urllib` and honour the standard
  `HTTPS_PROXY` / `HTTP_PROXY` environment variables.
* Exit codes: `0` ok (or plan printed), `1` download/install error, `2` usage
  or unsupported platform.

## Backends and environment

Read on each invocation (never accepted as payload fields). If
`FUNASR_RUNTIME_URL` is set, HTTP mode takes precedence; otherwise the CLI mode
needs a complete, executable runtime configuration.

| variable | meaning |
|---|---|
| `FUNASR_RUNTIME_URL` | base URL of a local HTTP transcription service. The connector POSTs `{"audio_path": "<abs path>", "language": "auto"}` to `<base>/transcribe` (a URL already ending in `/transcribe` is used as is) and expects `{"text": str, "segments": [{"start": number, "end": number, "text": str}]}`; `segments` may be omitted. |
| `FUNASR_RUNTIME_ROOT` | FunASR runtime root (the bundled PilotDeck layout). The connector searches recursively for `llama-funasr-sensevoice` (`.exe` on Windows) and reads `models/sensevoice-small-q8.gguf` and `models/fsmn-vad.gguf`. |
| `FUNASR_BIN` | explicit runtime binary path (overrides discovery; must exist and be executable) |
| `FUNASR_MODEL` | explicit SenseVoice model file path |
| `FUNASR_VAD` | explicit VAD model file path |
| `FUNASR_PROJECT_ROOT` | primary allowed directory; relative `audio_path` resolves here |
| `FUNASR_ALLOWED_ROOTS` | additional allowed directories separated by `os.pathsep` (`:` on POSIX) |
| `FUNASR_TIMEOUT_SECONDS` | per-invocation timeout, default 300 |

With neither allowed-roots variable set, the current working directory is the
only allowed root. A missing configured root, an incomplete CLI configuration,
a non-executable binary, or missing model files raise
`ConnectorUnavailableError` (`CAPABILITY_UNAVAILABLE`).

### CLI invocation

```
<llama-funasr-sensevoice> -m <model> --vad <vad> -a <absolute audio path> --srt
```

SRT stdout is parsed into `segments`; `text` joins segment texts with `\n`.
This is the same command contract the original local runtime used.

## Error semantics

* `ConnectorUnavailableError` (message prefixed `CAPABILITY_UNAVAILABLE:`):
  no runtime configured, invalid runtime config, runtime timeout, HTTP endpoint
  unreachable. The runtime records an error audit and returns
  `CAPABILITY_UNAVAILABLE` - never a fake transcript.
* `ConnectorInputError`: bad payload, unknown fields, unsupported language,
  URL as `audio_path`, missing/directory/out-of-root audio file (symlinks are
  resolved first).
* `ConnectorError`: runtime non-zero exit, no SRT segments, HTTP non-2xx,
  invalid HTTP JSON body/response.

## Tests

```sh
PYTHONPATH=src python -m pytest                 # 52 connector + installer tests
PYTHONPATH=src:<acps-refactored>/src python -m pytest   # + shared loader contract test
```

Fixtures: a fake runtime CLI printing SRT (`tests/conftest.py`), a loopback
`http.server` implementing `POST /transcribe`, and an in-memory fake downloader
for the installer (`tests/test_installer.py`, tar/zip/model bytes only, no
network). They are contract tests, not real FunASR calls. See `docs/evidence/`
and `docs/acceptance/README.md`.

## Documentation

* `docs/research.md` - primary sources and findings
* `docs/spec.md` - specification (to-spec template)
* `docs/tickets/` - vertical-slice tickets
* `docs/acceptance/README.md` - G4 evidence status and commands

## License

Apache-2.0. See `LICENSE`.
