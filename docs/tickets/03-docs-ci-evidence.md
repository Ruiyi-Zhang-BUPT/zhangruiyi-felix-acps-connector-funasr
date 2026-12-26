# 03: Packaging, CI, documentation and honest acceptance record

**What to build:** complete the repository standard and record exactly what was
verified (fixture CLI + loopback HTTP) and what was not (no real FunASR runtime
on this host).

**Blocked by:** 02 (local HTTP backend and audio path scoping)

**Status:** done (implemented, documented)

- [x] pyproject (setuptools src-layout single module, pytest), Apache-2.0 LICENSE, README, CHANGELOG.
- [x] CI for Python 3.12/3.13, CodeQL, Dependabot.
- [x] docs/research.md, docs/spec.md, docs/tickets, docs/evidence red/green logs.
- [x] docs/acceptance/README.md records: no FunASR runtime/binary/models found locally; real-call G4 gap open; commands to run on a machine that has them.
