# Native Windows port: engineering handoff

**Status: Linux regression checks passed; Windows desktop qualification
remains open.** Planning reference: `main` at
`b087c7c873d812720615f0a37ff12bd0f6dde52c` (backend 1.4.3).
Target native x86_64 Windows 10 and 11 alongside x86_64 Linux. No WSL,
Cygwin, frontend changes, public releases or additional desktop features.
The shared backend was reused with narrow platform adapters. Windows Server
CI has built the portable artifact and exercised private files, named pipes
and sign-in rollback. See [progress](PROGRESS.md) for tested revisions,
outstanding CI failures and the Windows 10/11 desktop gates.

## Reading order

1. [Baseline](BASELINE.md) — evidence, commands and environmental limits.
2. [Audit](AUDIT.md) and [compatibility matrix](COMPATIBILITY_MATRIX.md) —
   current behavior, source locations and affected components.
3. [Architecture](ARCHITECTURE.md) and [risks](RISKS.md) — proposed choices,
   alternatives, decision gates and contingencies.
4. [Implementation plan](IMPLEMENTATION_PLAN.md) — 22 tasks (8 P0, 10 P1,
   4 P2), ordering, stop conditions and rollback.
5. [Test plan](TEST_PLAN.md), [CI and artifacts](CI_CD_PLAN.md) and
   [acceptance criteria](ACCEPTANCE_CRITERIA.md) — evidence required for support.
6. [Progress](PROGRESS.md) — execution ledger with commits, commands, results,
   skips and open native gates.

## Start here

Read [agent instructions](../../AGENTS.md), [development conventions](../../DEVELOPMENT.md)
and the [current frontend contract](../../API.md). Run `agt repo inspect --json`
and `git rev-parse HEAD`. If HEAD differs, run:

```sh
git diff --stat b087c7c873d812720615f0a37ff12bd0f6dde52c HEAD
```

Expect these planning files after the reference. Review other changes against
the affected rows before **WIN-001**. Keep the reference immutable; record the
actual tested revision separately in [progress](PROGRESS.md). Implementation
was authorized on the isolated feature branch. This plan does not amend the
existing [roadmap](../../ROADMAP.md) or authorize publication or releases.
