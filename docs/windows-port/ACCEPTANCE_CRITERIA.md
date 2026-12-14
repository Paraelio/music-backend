# Definition of done

Each checkbox requires evidence for the tested SHA and, for frozen tests,
the same artifact digest on every applicable target. Link sanitized results
in [progress](PROGRESS.md). A blocked or unverified gate remains open.
Procedures: [T1–T6](TEST_PLAN.md) and [artifact inspection](CI_CD_PLAN.md).

## Source, API and Linux parity

- [ ] T1 succeeds for the approved Python/OS matrix, including clean install,
  static checks, package contents, security findings disposition and test counts.
- [ ] T2 verifies existing commands, UTF-8 NDJSON, errors, optional auth codes,
  input limits, single early response, independent long polls and reconnect.
- [ ] Instance/revision changes invalidate stale IDs. Duplicate queue entries,
  detached playback, next position, history and superseded commands are correct.
- [ ] T3 confirms Linux XDG paths, legacy guard/version, Unix permissions,
  signals, MPRIS, native playback and onefile executable without regressions.

## Windows and data integrity

- [ ] T4 and T5 pass on native Windows 10 and 11 x64 without WSL, Cygwin,
  developer tools, Python installation or undocumented global executables.
- [ ] Per-profile ownership survives races and crash recovery. No probing of
  foreign processes with kill; no unauthorized client, server or remote access.
- [ ] Second-user access denied for private data. No synthetic credential or
  authenticated URL in diagnostics, logs, crash files or artifacts.
- [ ] Account contention, rollback and concurrent replacement preserve identity;
  external files and previous profiles remain untouched.
- [ ] Unicode, spaces, case, sharing violations, cache, SQLite, offline files
  and session recovery pass, including explicit safe failures.
- [ ] Console and detached cooperative exit satisfy the agreed time bound,
  including pending clients; stress targets show no owned orphans or retained locks.

## Playback, distribution and handoff

- [ ] Real devices play authorized local audio on all three targets; pause,
  volume, seek, completion, offline playback and paused restart are observed.
- [ ] T6 validates advertised authentication, online resolution and playback
  on each target. T4 network faults preserve TLS validation and bounded errors.
- [ ] Artifact manifest, hashes, native runtime closure, catalog and source
  inspection, licensing and frontend layout approved. No publication required.
- [ ] Native CI jobs passed for the candidate and external lab evidence is
  attached. No hidden required skips. Optional extras have explicit dispositions.
- [ ] Independent operator reproduces install, endpoint discovery, Qt probe,
  stop and restart from repository docs. All mandatory decisions recorded.

Optional follow-ups outside these gates: Windows media controls, Windows
onefile optimization, installer and public distribution infrastructure.
