# Implementation plan

Read [architecture](ARCHITECTURE.md) before editing. This is future work.
Source paths omit `src/paraelio_backend/`; test paths are repository-relative.
Each task's evidence also points to its [matrix rows](COMPATIBILITY_MATRIX.md).
P0 blocks safe startup or a foundational decision; P1 blocks core support;
P2 closes capability, CI and documentation gaps. All tasks require evidence;
optional integrations need a verified disposition, not new features.

## Execution rules

Dependencies below are authoritative; phases describe workstreams. Run in
number order for a serial execution. After WIN-001, prototype WIN-009 while
resolving WIN-002. Then parallelize desktop, storage, player and runtime work
on isolated worktrees. After WIN-005, separate auth and instance work.
Serialize overlapping edits in `cli.py`, `server.py`, `ipc.py`, `auth.py`,
`pyproject.toml` and test fixtures. Integrate prerequisites before dependents.
The longest structural chain runs through private storage, instance or auth,
native tests, artifacts, CI and documentation; duration is not measured.

Use one file per local Conventional Commit, tests and implementation in
dependency order. Review staged scope and `git diff --check`. Each task's
rollback includes reverting its own commits in reverse order after dependent
changes, preserving profiles, external inputs and unrelated work. Never use
a destructive reset or replace newer state. Record results in [progress](PROGRESS.md).

Run commands in disposable profiles per [test plan](TEST_PLAN.md).
Paths for new tests are **planned**, to be created by the named task.
Run targeted tests during development and the full applicable gates before
integration. Record known baseline collection failures until WIN-018; do not
call a blocked suite green. Never execute the old Windows PID path even in
tests. Stop on unexplained Linux regression, unsafe access, missing approval,
unsupported dependency, required schema change, unavailable target evidence
or an apparent need to weaken tests. Revisit the affected ADR, matrix and
task edges when the baseline, transport, auth, runtime or artifact layout changes.

## Phase 0 — Baseline and installation

Entry: revision checked. Exit: reference results recorded, install matrix
agreed and Linux-only dependencies isolated.

### WIN-001 — Capture reproducible reference results

**Priority:** P0 · **Complexity:** medium · **Dependencies:** none

**Problem:** No complete reference suite or target graph.
**Evidence:** [baseline](BASELINE.md), DEP-01/06.
**Objective:** distinguish platform failures from environmental ones.
**Files:** `pyproject.toml`, `DEVELOPMENT.md` (read), `docs/windows-port/PROGRESS.md`.
**Implementation:** provision disposable Linux and Windows x64 environments;
capture OS builds, Python, dependency reports, installed native tools, tool
versions, test counts, skips and first failures. On baseline Windows inspect
and collect only; reserve process execution until WIN-008 and WIN-010.
**Restrictions:** no global installation, live credentials or source fixes.
**Tests:** Linux source, packaging, integration and binary; Windows resolution and collection.
**Validation:** `python -m pip install -e ".[dev,binary]"`, `python -m pip check`,
`python -m pytest --collect-only -q`, then Linux procedures T1/T5.
**Acceptance:** reproducible reference report per OS, each blocker assigned,
Linux failures classified before changes. **Risks:** global packages mask gaps;
use fresh venvs. **Rollback:** discard only disposable validation environments.

### WIN-002 — Resolve interpreter support

**Priority:** P0 · **Complexity:** low · **Dependencies:** WIN-001

**Problem:** declared floor conflicts with extractor requirements.
**Evidence:** CMP-01. **Objective:** installable supported range.
**Files:** `pyproject.toml`, `tests/test_packaging/test_dist_contents.py`.
**Implementation:** reproduce resolver decisions from 3.10 through 3.14;
obtain ADR-02 approval, align metadata, classifiers and tool targets.
**Restrictions:** no silent floor change or extractor downgrade.
**Tests:** clean dependency resolution and wheel metadata per version; track
the independent Windows D-Bus blocker through WIN-003.
**Validation:** `python -m pip install --dry-run ".[dev,binary]"`,
`python -m pytest -q tests/test_packaging`.
**Acceptance:** approved range resolves core interpreter constraints; excluded
versions fail clearly. **Risks:** existing clients lose support; document impact.
**Rollback:** restore previous metadata and withhold the new support claim.

### WIN-003 — Restrict desktop dependencies to Linux

**Priority:** P1 · **Complexity:** low · **Dependencies:** WIN-002

**Problem:** unconditional D-Bus requirement and service creation.
**Evidence:** CMP-02/14. **Objective:** import server without D-Bus on Windows.
**Files:** `pyproject.toml`, `server.py`, `services/mpris.py`, `tests/test_backend_mpris.py`.
**Implementation:** use a Linux marker, guard creation and any required imports;
keep the bridge optional. **Restrictions:** preserve Linux default, extra and settings.
**Tests:** missing module on Windows; positive real Linux bus and disabled config.
**Validation:** `python -m pip check`, `python -c "import paraelio_backend.server"`,
`python -m pytest -q tests/test_backend_mpris.py tests/test_services/test_mpris_metadata.py tests/test_services/test_mpris_volume_seek.py`.
**Acceptance:** clean Windows installation without D-Bus; Linux controls work.
**Risks:** accidental Linux disablement; require T3. **Rollback:** restore marker
and startup together.

## Phase 1 — Profile and authentication

Entry: approved interpreter policy. Exit: private Windows profile and
transactional account writes validated under contention.

### WIN-004 — Resolve per-user paths

**Priority:** P0 · **Complexity:** medium · **Dependencies:** WIN-002

**Problem:** XDG-only layout. **Evidence:** CMP-03.
**Objective:** deterministic paths without migration.
**Files:** `config/paths.py`, `tests/test_config_paths.py`.
**Implementation:** implement ADR-03 root resolution and legacy conflict detection;
isolate resolution from lazy directory creation. **Restrictions:** preserve XDG,
namespace and existing files; defer real writes to WIN-005.
**Tests:** spaces, Unicode, absent/relative variables, long paths, dual profiles.
**Validation:** `python -m pytest -q tests/test_config_paths.py tests/test_config`.
**Acceptance:** all roots match fixtures; importing creates nothing; conflicting
profiles remain intact. **Risks:** parallel empty profile; require explicit selection.
**Rollback:** restore resolver without moving data.

### WIN-005 — Protect Windows files and directories

**Priority:** P0 · **Complexity:** high · **Dependencies:** WIN-004

**Problem:** POSIX modes do not protect Windows secrets.
**Evidence:** CMP-04/28, `services/spotify_import.py:81`.
**Objective:** private storage before first write.
**Files:** new `file_security.py`, `config/paths.py`, `utils/logging.py`,
`services/spotify_import.py`, new `tests/test_file_security.py`.
**Implementation:** apply ADR-03 to creation and validation of existing roots,
temp files and child objects. Test effective access with a second standard user.
**Restrictions:** no permissive fallback or ownership changes to external files.
**Tests:** inherited broad ACL, junction swap, denial, concurrent creation,
POSIX modes. **Validation:** `python -m pytest -q tests/test_file_security.py tests/test_config_paths.py tests/test_utils/test_logging.py`.
**Acceptance:** unauthorized read/write denied, unsafe roots rejected before
secrets are written. **Risks:** lockout; test owner access too.
**Rollback:** suspend Windows writes; do not loosen existing ACLs.

### WIN-006 — Port authentication locks

**Priority:** P0 · **Complexity:** medium · **Dependencies:** WIN-005

**Problem:** fcntl and fchmod unavailable. **Evidence:** CMP-05/06.
**Objective:** preserve writer exclusion and nonblocking reads.
**Files:** new `file_lock.py`, `services/auth.py`, `tests/test_services/test_auth_lock_process.py`.
**Implementation:** adapt open/try/release primitives per ADR-04; close handles
and release mutex on every error. Replace POSIX-only test permission setup
with equivalent native denial. **Restrictions:** one deadline, no reentrancy.
**Tests:** spawned writers, crash, timeout, access denied and immediate retry.
**Validation:** `python -m pytest -q tests/test_services/test_auth_lock_process.py`.
**Acceptance:** one writer, readers distinguish held/unavailable, no stale lock.
**Risks:** deadlocks; synchronize children with explicit readiness.
**Rollback:** disable unsupported writes rather than bypass locks.

### WIN-007 — Verify NTFS account rollback

**Priority:** P1 · **Complexity:** high · **Dependencies:** WIN-006

**Problem:** hard-link, replace and identity semantics unproven.
**Evidence:** CMP-07. **Objective:** keep account, auth and cookie state coherent.
**Files:** `services/auth.py`, `tests/test_services/test_auth_transactions.py`,
`tests/test_services/test_auth_identity.py`, `tests/test_services/test_auth_stream_cookiejar.py`.
**Implementation:** inject failures at backup, each replacement and rollback;
retain current primitives where proven, otherwise implement ADR-04 recovery.
**Restrictions:** never accept mismatched generations or overwrite external cookies.
**Tests:** sharing violations, concurrent replacement, stale owner, missing hard links.
**Validation:** `python -m pytest -q tests/test_services/test_auth_transactions.py tests/test_services/test_auth_identity.py tests/test_services/test_auth_stream_cookiejar.py`.
**Acceptance:** previous set preserved or inconsistent state rejected explicitly,
with no partial set reported valid. **Risks:** stale restoration; verify signatures.
**Rollback:** restore only verified snapshots owned by the current transaction.

## Phase 2 — Instance, transport and lifecycle

Entry: isolated prototype may start after WIN-001; production adapters require
private storage. Exit: single owner and clean native IPC shutdown.

### WIN-008 — Guard service ownership safely

**Priority:** P0 · **Complexity:** medium · **Dependencies:** WIN-005

**Problem:** process probes can terminate a Windows process.
**Evidence:** CMP-08/09. **Objective:** one server per profile.
**Files:** `ipc.py`, new `instance.py`, `cli.py`, `tests/test_cli/test_single_instance.py`.
**Implementation:** implement ADR-04 throughout claim, query and release;
restrict legacy exec marker to Linux. **Restrictions:** never probe Windows
with `os.kill`; keep legacy Linux guard. **Tests:** first assert forbidden
calls via sentinels, then T2 races, crash, independent profiles and stale PID.
**Validation:** `python -m pytest -q tests/test_cli/test_single_instance.py tests/test_services/test_ipc.py -k "pid or instance"`.
**Acceptance:** exactly one owner; queries leave unrelated processes alive;
normal and abnormal exit free ownership. **Risks:** inherited handles;
verify descendant behavior. **Rollback:** block Windows launches before reverting.

### WIN-009 — Prove a transport and isolate framing

**Priority:** P0 · **Complexity:** high · **Dependencies:** WIN-001

**Problem:** validation is coupled to Unix streams. **Evidence:** CMP-12,
`API.md:23–54,386–425`. **Objective:** approved secure transport and shared codec.
**Files:** `ipc.py`, `tests/test_services/test_ipc.py`, `tests/test_ipc_shutdown.py`,
`docs/windows-port/ARCHITECTURE.md`; disposable prototype outside production code.
**Implementation:** test ADR-05 alternatives with synthetic data, including a
standalone Qt client probe without changing frontend sources. Record decision,
security assumptions and interoperability vectors; isolate only common framing.
**Restrictions:** no private asyncio APIs, PID path or protocol drift.
**Tests:** T2 corpus, T4 access and cancellation, early-reply single delivery.
**Validation:** `python -m pytest -q tests/test_services/test_ipc.py tests/test_ipc_shutdown.py` on Linux; record native probe command and results.
**Acceptance:** approved, reproducible secure prototype plus unchanged Linux
wire fixtures. **Risks:** impersonation or excessive complexity; stop if neither
option qualifies. **Rollback:** discard prototype, restore original Unix handler.

### WIN-010 — Implement the Windows listener and CLI client

**Priority:** P0 · **Complexity:** high · **Dependencies:** WIN-005, WIN-008, WIN-009

**Problem:** Unix-only endpoints. **Evidence:** CMP-10/11.
**Objective:** equivalent authenticated local IPC.
**Files:** `ipc.py`, new `ipc_windows.py`, new `tests/test_ipc_windows.py`.
**Implementation:** implement the approved discovery, server, client and
teardown around the common handler. Bound pending work and track clients.
**Restrictions:** preserve CLI exceptions, error shapes, timeouts and Unix paths.
**Tests:** concurrent polls, fragmented reads, unauthorized clients, occupied
endpoint, disconnect and restart. **Validation:** `python -m pytest -q tests/test_ipc_windows.py` on Windows plus T2 on both.
**Acceptance:** identical application responses, no unauthorized dispatch
or retained handles. **Risks:** unbounded pending operations; test cancellation.
**Rollback:** remove Windows registration, preserve Unix endpoint ownership.

### WIN-011 — Support cooperative shutdown

**Priority:** P1 · **Complexity:** high · **Dependencies:** WIN-010, WIN-003

**Problem:** ignored unsupported signal handlers leave no equivalent control.
**Evidence:** CMP-13. **Objective:** clean console and detached shutdown.
**Files:** `server.py`, `cli.py`, approved IPC adapter, `tests/test_server_backend.py`,
`tests/test_ipc_shutdown.py`. **Implementation:** implement ADR-06; ensure reply
flush, idempotence and cleanup on partial startup. **Restrictions:** preserve
playback stop, Linux signals and unreadable sessions.
**Tests:** pending poll, transfer, late worker, repeated request, no console,
startup exception. **Validation:** `python -m pytest -q tests/test_server_backend.py tests/test_ipc_shutdown.py`; repeat T5 at WIN-020.
**Acceptance:** within agreed deadline no owned clients, workers or locks remain;
restart restores paused state. **Risks:** executor drains late; measure it.
**Rollback:** withdraw new control path and incompatible artifact together.

## Phase 3 — Native playback, external services and storage

Entry: each branch's prerequisites met. Exit: native audio, account methods,
storage, child processes and TLS proven or blocked explicitly.

### WIN-012 — Load trusted libmpv on Windows

**Priority:** P1 · **Complexity:** high · **Dependencies:** WIN-002

**Problem:** Linux lookup and C runtime assumptions. **Evidence:** CMP-15/16.
**Objective:** working native x64 player. **Files:** `services/player.py`,
`tests/test_services/test_libmpv_discovery.py`, `tests/test_integration/test_real_player.py`.
**Implementation:** implement ADR-07, validate loaded paths, locale and ABI;
parameterize real-player fixture for both systems.
**Restrictions:** keep soft imports, Linux fallback, callback ordering and generation locks.
**Tests:** missing/wrong DLL, untrusted CWD, decimal comma, WAV seek/pause/volume,
null output plus real device. **Validation:** `python -m pytest -q tests/test_services/test_libmpv_discovery.py tests/test_services/test_player.py tests/test_services/test_player_native_ordering.py tests/test_integration/test_real_player.py`.
**Acceptance:** trusted library plays and closes on both desktop targets;
bad library produces actionable error. **Risks:** native crash; probe in subprocess.
**Rollback:** withdraw DLL and revert loader without changing system PATH.

### WIN-013 — Verify supported sign-in sources

**Priority:** P1 · **Complexity:** high · **Dependencies:** WIN-007

**Problem:** Linux browser paths and permissions assumptions. **Evidence:** CMP-17/18.
**Objective:** accurate capabilities, stable account errors.
**Files:** `services/auth.py`, `admin_ipc.py`, `tests/test_services/test_auth*.py`.
**Implementation:** scope Linux patches, use supported upstream discovery,
align advertised browsers and validate file/manual methods per entry point.
**Restrictions:** no bypass of browser protection, no secrets in logs.
**Tests:** synthetic profiles, missing/locked store, manual setup, invalid cookies,
renewal and account switching. **Validation:** `python -m pytest -q tests/test_services -k auth`, `python -m pytest -q tests/test_admin_ipc.py`.
**Acceptance:** every advertised source verified or clearly unavailable;
failures preserve existing identity. **Risks:** external browser changes;
use supported fallback. **Rollback:** withdraw unverified choices.

### WIN-014 — Validate persistence with open handles

**Priority:** P1 · **Complexity:** high · **Dependencies:** WIN-005, WIN-012

**Problem:** NTFS sharing, aliases and cleanup. **Evidence:** CMP-19–21/28.
**Objective:** consistent user data across restart.
**Files:** `session.py`, `config/settings.py`, `services/{cache,history,offline_library,commons_audio,shuffle_prefs}.py`,
`utils/logging.py` and corresponding tests.
**Implementation:** reproduce failures first; fix by storage boundary, close
handles before replacement, constrain cleanup to owned paths and handle
case-distinct IDs without overwriting old cache data. **Restrictions:** stop
for approval before schema or naming migrations; no unbounded retries.
**Tests:** T4 path set, playback during removal, competing database readers,
log rollover, interrupted save. **Validation:** `python -m pytest -q tests/test_session_backend.py tests/test_config tests/test_services/test_cache.py tests/test_services/test_history.py tests/test_services/test_offline_library.py tests/test_utils/test_logging.py`.
**Acceptance:** prior or complete new state on failures, no unintended removal,
restart opens databases. **Risks:** index drift; compare files and rows.
**Rollback:** keep original formats and preserve user files.

### WIN-015 — Resolve JS and media helpers safely

**Priority:** P1 · **Complexity:** medium · **Dependencies:** WIN-002

**Problem:** scalar paths split and child ownership unclear. **Evidence:** CMP-22/23.
**Objective:** explicit runtime requirements and bounded helpers.
**Files:** `services/yt_dlp_options.py`, `services/stream.py`, `services/download.py`,
`tests/test_services/test_yt_dlp_options.py`, `tests/test_services/test_download.py`.
**Implementation:** preserve list entries and legacy scalar grammar, trace
actual JS/FFmpeg launches; implement ADR-07 as needed. Replace the import-time
`os.geteuid()` test assumption here before running the target file.
**Restrictions:** do not enable remote components or kill unrelated processes.
**Tests:** Unicode argv, absent tools, noisy stderr, timeout, cancelled worker,
descendant exit and no unexpected console. **Validation:** `python -m pytest -q tests/test_services/test_yt_dlp_options.py tests/test_services/test_stream.py tests/test_services/test_stream_resolver_internals.py tests/test_services/test_download.py`.
**Acceptance:** required helpers identified, correct arguments and no owned
orphans. **Risks:** upstream spawn changes; pin tested build inputs.
**Rollback:** remove incompatible helper and restore option parser.

### WIN-016 — Verify TLS and network failures

**Priority:** P1 · **Complexity:** medium · **Dependencies:** WIN-015

**Problem:** trust store differences. **Evidence:** CMP-24, DEP-02.
**Objective:** secure HTTPS and predictable errors.
**Files:** `cli.py`, `services/yt_dlp_options.py`, `services/commons_audio.py`,
new `tests/test_integration/test_network_policy.py`.
**Implementation:** exercise local TLS fixtures, CA overrides, proxies and
each client; change only demonstrated mismatches. **Restrictions:** preserve
verification, redirect limits and mutation uncertainty.
**Tests:** trusted/untrusted CA, wrong host, DNS, offline, delayed response,
log sentinels. **Validation:** `python -m pytest -q tests/test_integration/test_network_policy.py tests/test_services/test_yt_dlp_options.py tests/test_services/test_youtube_music.py`.
**Acceptance:** invalid chains rejected; valid configured trust works;
timeouts bounded without automatic mutation replay. **Risks:** frozen CA data
differs; repeat T5. **Rollback:** restore CA selection, never disable TLS.

## Phase 4 — Functional regression

Entry: dependencies of each suite available. Exit: common behavior proven,
platform-specific gaps accounted for.

### WIN-017 — Adapt CLI and diagnostics

**Priority:** P2 · **Complexity:** medium · **Dependencies:** WIN-003, WIN-004, WIN-012, WIN-015

**Problem:** Unix editor and desktop probes. **Evidence:** CMP-25–27.
**Objective:** correct native diagnostics and configuration access.
**Files:** `cli.py`, `utils/doctor.py`, `utils/formatting.py`, `tests/test_cli/test_config_command.py`, `tests/test_utils/test_doctor.py`.
**Implementation:** handle Windows editor argv explicitly, report actual DLL
and helper capabilities; fence unused clipboard tools. **Restrictions:** preserve
POSIX EDITOR, JSON and redaction; no clipboard feature expansion.
**Tests:** quoted paths, missing tools, redirected Unicode output, secret canaries.
**Validation:** `python -m pytest -q tests/test_cli tests/test_utils/test_doctor.py tests/test_utils/test_formatting.py`.
**Acceptance:** no false Linux dependency errors on Windows; no canary exposed.
**Risks:** quoting changes; compare captured argv. **Rollback:** revert platform dispatch.

### WIN-018 — Share regression and process tests

**Priority:** P1 · **Complexity:** high · **Dependencies:** WIN-011, WIN-013, WIN-014, WIN-016

**Problem:** process coverage coupled to Unix and D-Bus. **Evidence:** CMP-29/30/32/34.
**Objective:** common behavioral gates with native fixtures.
**Files:** `tests/conftest.py`, `tests/test_services/test_ipc.py`, `tests/test_integration/test_backend_process.py`, `tests/test_integration/test_live_backend.py`, platform fixtures.
**Implementation:** separate real process checks from MPRIS; parametrize
endpoint, readiness, profile and shutdown; audit collection and skip reasons.
**Restrictions:** no blanket skips or real credentials in default runs.
**Tests:** T1–T4, stale events, detached playback, long polls and fanout.
**Validation:** `python -m pytest --collect-only -q`, `python -m pytest -q -ra`.
**Acceptance:** required cases collected and executed on each applicable OS;
no unexplained Linux regressions. **Risks:** mock-only success; require native
process assertions. **Rollback:** revert fixtures while retaining failing evidence.

### WIN-019 — Qualify optional extras

**Priority:** P2 · **Complexity:** medium · **Dependencies:** WIN-003, WIN-016

**Problem:** extra dependency graphs unverified. **Evidence:** CMP-31, DEP-05.
**Objective:** explicit support disposition per integration.
**Files:** `services/discord_rpc.py`, `services/lastfm.py`, `services/spotify_import.py`,
`utils/transliteration.py`, matching tests.
**Implementation:** install each extra in a separate environment; trace
transitives and verify missing-package behavior. **Restrictions:** no new
mandatory dependencies or live mutations.
**Tests:** import, connection failure, reconnect, cleanup, absent extras.
**Validation:** `python -m pip install -e ".[dev,discord]"` (repeat separately
for `lastfm`, `spotify`, `transliteration`; also test base without dev extras),
`python -m pip check`, `python -m pytest -q tests/test_services/test_discord_rpc.py tests/test_services/test_lastfm.py tests/test_services/test_spotify_import.py tests/test_utils/test_transliteration.py`.
**Acceptance:** per-extra report; unavailable integrations cannot break core.
**Risks:** dev installs mask imports; verify base separately.
**Rollback:** restore optional loading and withdraw unsupported claims.

## Phase 5 — Distribution

Entry: required source tests passed. Exit: clean desktop binary evidence.

### WIN-020 — Validate native portable artifacts

**Priority:** P1 · **Complexity:** high · **Dependencies:** WIN-018, WIN-017

**Problem:** Windows runtime closure unknown. **Evidence:** CMP-33/34, DEP-04/06.
**Objective:** portable x64 distribution without developer tools.
**Files:** `scripts/build_binary.py`, `scripts/binary_entry.py`, `tests/test_integration/test_backend_process.py`, new artifact inspection tests.
**Implementation:** follow [artifact procedure](CI_CD_PLAN.md); inspect both
archive and adjacent files, test native loader and dependency manifest.
**Restrictions:** preserve Linux onefile, legacy version behavior, catalogs,
license and raw-source exclusion; no publication.
**Tests:** clean Windows 10/11, Linux binary, missing DLL and restart.
**Validation:** `python scripts/build_binary.py`, `python -m pytest -q tests/test_packaging`, T5.
**Acceptance:** identical tested Windows bundle passes both desktops without
ambient runtimes; approved provenance. **Risks:** undeclared DLLs and license
obligations; block distribution. **Rollback:** quarantine failed artifacts only.

## Phase 6 — Continuous validation

Entry: reproducible local gates. Exit: native CI results recorded.

### WIN-021 — Add Linux and Windows validation jobs

**Priority:** P2 · **Complexity:** medium · **Dependencies:** WIN-020

**Problem:** no tracked CI. **Evidence:** CMP-35.
**Objective:** detect regressions on every approved change.
**Files:** proposed `.github/workflows/ci.yml`, optional test reporting script.
**Implementation:** obtain infrastructure authorization; follow [CI plan](CI_CD_PLAN.md).
**Restrictions:** no publishing, broad secrets, skipped required jobs or ignored failures.
**Tests:** matrix, artifact inspection and controlled failing fixture in isolated validation.
**Validation:** `python -m ruff check src tests scripts`, `python -m pytest -q -ra`, `python scripts/build_binary.py`, T5 in CI.
**Acceptance:** recorded runs for the tested SHA; a failed required check blocks
success. **Risks:** Server runner differs from desktop; retain desktop gate.
**Rollback:** revert new workflow and require manual gates.

## Phase 7 — Handoff

Entry: binary and CI results, optional dispositions. Exit: acceptance signed off.

### WIN-022 — Publish verified guidance in the repository

**Priority:** P2 · **Complexity:** medium · **Dependencies:** WIN-019, WIN-021

**Problem:** current contract Linux-only. **Evidence:** CMP-36.
**Objective:** independently reproducible integration.
**Files:** `API.md`, `README.md`, `DEVELOPMENT.md`, `AGENTS.md`, `CHANGELOG.md`,
`docs/windows-port/PROGRESS.md`. **Implementation:** document approved endpoint
vectors, lifecycle, paths, dependencies, troubleshooting, limitations and evidence.
**Restrictions:** no frontend edits, unsupported claims or release operations.
**Tests:** independent clean install and API walkthrough with both clients.
**Validation:** `git diff --check`, `python -m pytest -q tests/test_packaging`, T5/T6.
**Acceptance:** [all gates](ACCEPTANCE_CRITERIA.md) evidenced, instructions work
without session context. **Risks:** docs drift; compare examples with responses.
**Rollback:** restore last verified claims and retain evidence of limitations.
