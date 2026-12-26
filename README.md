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
PYTHONPATH=src python -m pytest                 # 33 connector tests
PYTHONPATH=src:<acps-refactored>/src python -m pytest   # + shared loader contract test
```

Fixtures: a fake runtime CLI printing SRT (`tests/conftest.py`) and a loopback
`http.server` implementing `POST /transcribe`. They are contract tests, not
real FunASR calls. See `docs/evidence/` and `docs/acceptance/README.md`.

## Documentation

* `docs/research.md` - primary sources and findings
* `docs/spec.md` - specification (to-spec template)
* `docs/tickets/` - vertical-slice tickets
* `docs/acceptance/README.md` - G4 evidence status and commands

## License

Apache-2.0. See `LICENSE`.
