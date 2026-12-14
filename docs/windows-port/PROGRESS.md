# Implementation ledger

**0/22 completed.** Planning only. [Start instructions](README.md) ·
[Task definitions](IMPLEMENTATION_PLAN.md) · [Acceptance](ACCEPTANCE_CRITERIA.md)

For each task record owner, worktree, starting and resulting SHA, OS build,
commands, results and skips, sanitized evidence location, approved decisions
and remaining blockers. Mark complete only after its acceptance conditions
and applicable regression checks pass. Reopen dependent gates on input changes.

## Phase 0

- [ ] WIN-001 — Capture reproducible reference results
- [ ] WIN-002 — Resolve interpreter support
- [ ] WIN-003 — Restrict desktop dependencies to Linux

## Phase 1

- [ ] WIN-004 — Resolve per-user paths
- [ ] WIN-005 — Protect Windows files and directories
- [ ] WIN-006 — Port authentication locks
- [ ] WIN-007 — Verify NTFS account rollback

## Phase 2

- [ ] WIN-008 — Guard service ownership safely
- [ ] WIN-009 — Prove a transport and isolate framing
- [ ] WIN-010 — Implement the Windows listener and CLI client
- [ ] WIN-011 — Support cooperative shutdown

## Phase 3

- [ ] WIN-012 — Load trusted libmpv on Windows
- [ ] WIN-013 — Verify supported sign-in sources
- [ ] WIN-014 — Validate persistence with open handles
- [ ] WIN-015 — Resolve JS and media helpers safely
- [ ] WIN-016 — Verify TLS and network failures

## Phase 4

- [ ] WIN-017 — Adapt CLI and diagnostics
- [ ] WIN-018 — Share regression and process tests
- [ ] WIN-019 — Qualify optional extras

## Phase 5

- [ ] WIN-020 — Validate native portable artifacts

## Phase 6

- [ ] WIN-021 — Add Linux and Windows validation jobs

## Phase 7

- [ ] WIN-022 — Publish verified guidance in the repository

## Pending decisions

| Topic | Required before | Status |
|---|---|---|
| Python floor and dependency constraints | WIN-002 metadata change | Open |
| Legacy profile selection and secure storage API | WIN-004/005 writes | Open |
| Transport, authentication and frontend discovery | WIN-010 implementation | Open |
| Cooperative lifecycle contract and shutdown deadline | WIN-011 implementation | Open |
| Native inputs, licenses and bundle layout | WIN-020 distribution qualification | Open |
| CI authorization and desktop validation hosts | WIN-021 activation | Open |
