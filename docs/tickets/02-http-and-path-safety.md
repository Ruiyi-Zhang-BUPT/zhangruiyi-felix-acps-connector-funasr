# 02: Local HTTP backend and audio path scoping

**What to build:** an alternative local HTTP backend selected by
`FUNASR_RUNTIME_URL`, plus the original plugin's path-safety semantics:
only local regular files inside allowed roots can be transcribed.

**Blocked by:** 01 (loadable connector that transcribes with the local FunASR runtime CLI)

**Status:** done (implemented, tested)

- [x] HTTP mode POSTs `{"audio_path", "language": "auto"}` to `<base>/transcribe` and normalises `{text, segments}`.
- [x] 500 / invalid JSON / missing text raise `ConnectorError`; connection refused raises `ConnectorUnavailableError`.
- [x] `FUNASR_PROJECT_ROOT` / `FUNASR_ALLOWED_ROOTS` define allowed roots; relative paths resolve against the first root.
- [x] URLs, missing files, directories, `..` traversal and symlink escapes raise `ConnectorInputError`.
- [x] A missing allowed-root directory raises `ConnectorUnavailableError`.
