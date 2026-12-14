# Implementation ledger

**1/22 fully evidenced (WIN-019); 21 implemented or partially verified with
native Windows gates open.** Planning
reference: `main` at `b087c7c873d812720615f0a37ff12bd0f6dde52c`. This ledger
records work on branch `feature-native-windows-port`, created from `dev` at
`d9515c14805654d2fd9fe36a7c93ebf93770164e`. The source/CI HEAD before this
ledger commit was `7274f92`; the preceding documentation HEAD was
`cbe085b726079bda51d5297decf3de8b906d06ce`.

Legend: `[x]` acceptance evidenced for the required targets; `[~]` implemented
and Linux-side validation recorded, but at least one required native Windows
gate is open; `[ ]` not evidenced. A partial task is not a Windows support
claim.

## Execution environment

- Owner: OpenCode implementation agent; worktree
  `/home/reinhack/Paraelio/music-backend`. These apply to every task below
  unless an entry says otherwise.
- Host: Linux `7.3.7-arch1-1`, x86_64, CPython 3.14.10. No Windows 10/11
  desktop VM, real device or second Windows user was available. Hosted CI runs
  on Windows Server 2022; see WIN-021 for observed results.
- Commands use `.venv/bin/python` unless a disposable environment is named.
  Evidence logs are local and untracked under `/tmp/opencode/`; results and
  artifact hashes are recorded here so the ledger does not depend on those
  files remaining.
- Linux validation after the Windows cache error fix: `agt test run --adapter
  pytest --timeout 3m --json` → `1546 passed, 7 skipped` (1553 collected);
  `ruff check src tests scripts` and `git diff --check` passed.
  Skips: four native Windows checks, the built executable check, the opt-in
  live account check and the optional `rich` cell-width check.
- Pyright is not activated as a CI gate. The untouched `dev` baseline reports
  29 errors; this branch reports 23 after removing the optional-import and
  Win32-typing errors introduced here. The remaining errors predate the port.
  CI therefore runs Ruff only until type cleanup is a separate work unit; this
  is an open limitation, not a passing type check.

## Phase 0

- [~] **WIN-001 — Capture reproducible reference results**
  - Commits: Linux baseline `5dfc66a` on `dev`; no Windows baseline commit.
  - Commands/results: `agt repo inspect --json`, `git rev-parse`, in-memory
    compilation of 131 Python files, `PYTHONPATH=src python -B -m
    paraelio_backend --version`/`--help`, and socket framing probes are recorded
    in [BASELINE.md](BASELINE.md). Later fresh environments used
    `pip install -e .[dev,binary]`, `pip check`, `pytest --collect-only`, the
    full suite and a Linux binary build.
  - Skips/open: no Windows x64 environment, Windows collection, dependency
    report or first-failure classification. Windows execution was intentionally
    not attempted before the ownership/transport work.

- [~] **WIN-002 — Resolve interpreter support**
  - Commits: `0c84c8f`, `3e3d7b3`.
  - Decision: approved floor `requires-python = ">=3.11"`; 3.10 classifier and
    tool targets removed. D-Bus is marked Linux-only.
  - Validation: `pytest -q tests/test_packaging tests/test_backend_mpris.py
    tests/test_services/test_mpris_metadata.py
    tests/test_services/test_mpris_volume_seek.py` → `27 passed`; a disposable
    `.[dev,binary]` environment installed and built successfully.
  - Hosted CI at `aed5564` passed install, dependency consistency, collection
    and source tests on 3.11–3.14 on Linux and Windows Server 2022. Clean
    Windows 10/11 installations remain unverified.

- [~] **WIN-003 — Restrict desktop dependencies to Linux**
  - Commits: `d166063`, `5b345a0`, `1d5e0a4`.
  - Validation: the command above passed; `pip check` passed in the base and
    binary environments; server imports without MPRIS construction on
    non-Linux.
  - Skips/open: clean Windows installation without D-Bus and positive Linux
    D-Bus/MPRIS runtime checks remain native gates. No D-Bus service is created
    outside Linux by the source paths reviewed.

## Phase 1

- [~] **WIN-004 — Resolve per-user paths**
  - Commits: `9c95015`, `858f3d8`.
  - Validation: `pytest -q tests/test_config_paths.py tests/test_config` →
    `43 passed`.
  - Evidence: resolver tests cover XDG, Windows Local/Roaming AppData, spaces,
    Unicode, relative/absent variables, Known Folder fallback paths and legacy
    conflicts. Importing the module creates no directories.
  - Skips/open: Windows Known Folder API, long-path policy and real dual-profile
    behavior were not exercised.

- [~] **WIN-005 — Protect Windows files and directories**
  - Commits: `5ea3764`, `238ab66`, `51f1471`, `164d1bb`, `1f93e68`, `7fa5863`.
    Follow-ups: `bb2b08c`, `8a5683e`, `f7a6270`, `6578557`.
  - Validation: `pytest -q tests/test_file_security.py
    tests/test_config_paths.py tests/test_utils/test_logging.py` → `50 passed`.
  - Evidence: `file_security.py` applies/validates protected owner-only DACLs,
    rejects reparse targets, checks opened handles and preserves POSIX modes.
    Windows files created through `secure_open` receive a protected DACL in
    `CreateFileW`. Existing files are checked on the opened handle before
    truncation. Sign-in temporaries use that open path before storing data.
    Windows Server tests passed creation and validation of private files,
    including hardening files created under the elevated token's default owner.
  - Skips/open: effective denial for a real second standard user, inherited
    broad ACLs, junctions and native concurrent creation are open.

- [~] **WIN-006 — Port authentication locks**
  - Commits: `af8967c`, `0c20988`, `09741c8`, `6067f0d`.
  - Validation: `pytest -q tests/test_services/test_auth_lock_process.py` →
    `4 passed` (spawned writers and denial paths).
  - Skips/open: native `msvcrt`/NTFS access-denied classification, crash
    recovery and immediate retry on Windows are open.

- [~] **WIN-007 — Verify NTFS account rollback**
  - Commits: `f7a6270`, `886e7b8`. The Windows regression keeps `account.json`
    open across an explicit account change and checks rollback and retry.
  - Validation: `pytest -q tests/test_services/test_auth_transactions.py
    tests/test_services/test_auth_identity.py
    tests/test_services/test_auth_stream_cookiejar.py` → `141 passed` on Linux.
  - Windows Server 2022 at `ad0658e` passed the account sharing-violation
    regression: the previous account/headers/cookie files survived, and retry
    succeeded after the open handle was closed. The mocked failure-injection
    and cross-process auth lock tests also ran on the hosted matrix.
  - Skips/open: qualification on supported Windows 10/11 desktops, including
    failure during restoration and replacement races with external readers.

## Phase 2

- [~] **WIN-008 — Guard service ownership safely**
  - Commits: `d76050f`, `bf32f8a`, `840cf7c`, `a15c22b`, `043f8ce`, `7274f92`.
  - Validation: `pytest -q tests/test_cli/test_single_instance.py
    tests/test_services/test_ipc.py` → `65 passed`.
  - Evidence: Windows ownership uses a held lifetime lock and diagnostic
    `instance.json`; a sentinel test asserts the Windows path never calls
    `os.kill`. Linux keeps the legacy PID/exec marker.
  - Skips/open: T2 race, crash recovery, stale metadata and concurrent-profile
    behavior on native Windows; inherited-handle behavior.

- [~] **WIN-009 — Prove a transport and isolate framing**
  - Commits: `63afeb1`, `7f5c360`, `fab363f`.
  - Decision: ADR-05 accepted authenticated byte-mode named pipes; TCP rejected.
  - Validation: `pytest -q tests/test_services/test_ipc.py
    tests/test_ipc_shutdown.py tests/test_ipc_windows.py` → `91 passed`.
  - Evidence: shared framing/validation/dispatch is transport-independent;
    Linux wire fixtures remain unchanged; Windows fake-API tests cover bounded
    requests, early replies and invalid input.
  - Skips/open: native named-pipe prototype/interoperability probe and Qt
    client probe on Windows.

- [~] **WIN-010 — Implement the Windows listener and CLI client**
  - Commits: `b43d651`, `6951d35`, `fe35145`, `cbf0fcc`, `b032019`.
    Follow-ups: `96fce8e`, `c7381a4`.
  - Validation: the 91-test command above passed; endpoint tests cover the
    derived name, SID/profile hashing, bounded length, occupied/first-instance
    behavior, wrong identity, framing, disconnect and shutdown.
  - Evidence: pipe name is
    `\\.\pipe\paraelio-backend-<session>-<sid16>-<profile8>`; the profile hash
    isolates concurrent profiles. The first instance is exclusive, remote
    clients are rejected, the DACL is owner-only and both sides verify
    SID/session.
  - The Windows Server 2022 source run at `7c40601` passed the real pipe
    round trip and lifecycle acknowledgement independently of libmpv.
    Wrong-user/remote access, cancellation, client bounds and handle
    retention remain open.

- [~] **WIN-011 — Support cooperative shutdown**
  - Commits: `b54bf99`, `1d69f22`, `499a69e`, `c881840`, `1c429d1`,
    `7d8e89e`, `fba004c`, `1def1cf`.
  - Decision: additive authenticated `shutdown` command, acknowledgement
    flushed before listener teardown; Windows console handler signals the same
    loop stop event; playback `stop` is untouched.
  - Validation: `pytest -q tests/test_server_backend.py
    tests/test_ipc_shutdown.py` → `9 passed`; CLI shutdown command covered.
  - Skips/open: no-console Windows launch, pending long poll, repeated request,
    partial startup and measured global shutdown deadline on native Windows.
    The Windows IPC join grace is 5 s, not a measured end-to-end budget.

## Phase 3

- [~] **WIN-012 — Load trusted libmpv on Windows**
  - Commits: `6054a2d`, `9bfbc30`.
  - Validation: `pytest -q tests/test_services/test_libmpv_discovery.py
    tests/test_services/test_player.py
    tests/test_services/test_player_native_ordering.py
    tests/test_integration/test_real_player.py` → `80 passed`.
  - Evidence: trusted absolute search directories, x64 PE machine check,
    symlink/CWD rejection, `os.add_dll_directory`, numeric C locale and
    actionable doctor/player errors.
  - Skips/open: real Windows DLL load, native device output, decimal-comma
    locale runtime and clean-bundle playback. Linux real-player coverage passed.

- [~] **WIN-013 — Verify supported sign-in sources**
  - Commits: `a55e87e`, `dae9fce`, `50102e2`.
  - Decision: Windows advertises only upstream yt-dlp browser identifiers;
    Linux-only keyring/Zen/LibreWolf discovery and patches do not run there.
  - Validation: auth/admin command below → `187 passed`; the base runtime
    environment imported without optional extras.
  - Skips/open: native Windows browser cookie extraction, locked stores,
    renewal, account switching and every advertised Windows source.

- [~] **WIN-014 — Validate persistence with open handles**
  - Commits: `8c310c5`, `524e1a9`, `b8a6a4a`, `1461cda`, `71dfda7`, `f46043b`,
    `3f0d9dd`, `6b40836`, `648bb4e`, `1398b7b`, `01a82e7`, `8a36672`,
    `0fc720b`.
  - Validation: `pytest -q tests/test_session_backend.py tests/test_config
    tests/test_services/test_cache.py tests/test_services/test_history.py
    tests/test_services/test_offline_library.py tests/test_utils/test_logging.py`
    → `127 passed`.
  - Evidence: bounded replacement retries, handles closed before replacement,
    unique temp names, owned-path cleanup and case-distinct cache preservation.
  - Skips/open: NTFS sharing violations, SQLite readers holding files, removal
    of playing media, log rollover and restart during partial download.

- [~] **WIN-015 — Resolve JS and media helpers safely**
  - Commits: `e7ec0c2`, `7d8782f`, `8847395`, `f2d0512`.
  - Validation: `pytest -q tests/test_services/test_yt_dlp_options.py
    tests/test_services/test_stream.py
    tests/test_services/test_stream_resolver_internals.py
    tests/test_services/test_download.py` → `122 passed`.
  - Evidence: JS runtime paths with spaces survive parsing; FFmpeg must be an
    absolute trusted executable before conversion; POSIX permission checks are
    portable.
  - Skips/open: actual Windows child argv/console suppression, helper timeout
    and descendant cleanup; Windows Job Objects were not added because no
    native trace was possible.

- [~] **WIN-016 — Verify TLS and network failures**
  - Commits: `a577341`, `fbc2986`, `63df1b0`.
  - Validation: `pytest -q tests/test_integration/test_network_policy.py
    tests/test_services/test_yt_dlp_options.py
    tests/test_services/test_youtube_music.py` → `97 passed`.
  - Evidence: relative CA bundles are rejected, configured trust is passed
    explicitly, local TLS/hostname/DNS/offline/timeout cases preserve
    verification and bounded failures.
  - Skips/open: native Windows trust store, proxy and frozen-CA behavior.

## Phase 4

- [~] **WIN-017 — Adapt CLI and diagnostics**
  - Commits: `5d78647`, `ad0dd77`, `9a68311`, `e5f73b7`, `08660c8`, `3c4ecf0`.
  - Validation: `pytest -q tests/test_cli tests/test_utils/test_doctor.py
    tests/test_utils/test_formatting.py` → `257 passed`.
  - Evidence: Windows editor argv parsing, native config open, platform-aware
    doctor capabilities, clipboard probes fenced on Windows and secret canaries
    preserved.
  - Skips/open: native redirected Unicode output, real editor launch and
    Windows helper diagnostics.

- [~] **WIN-018 — Share regression and process tests**
  - Commits: `21785d1`, `2a180c7`, `d994da7`, `3297804`, `44f3997`.
  - Validation: final collection `1543`; full suite `1540 passed, 3 skipped`;
    `pytest -q tests/test_packaging
    tests/test_integration/test_backend_process.py` → `18 passed, 1 skipped`
    without an executable. With a locally built Linux binary,
    `PARAELIO_TEST_BINARY=dist/paraelio-backend pytest -q
    tests/test_integration/test_backend_process.py` → `7 passed`.
  - Evidence: platform-neutral harness discovers the native endpoint and uses a
    successful `status` for readiness; Linux MPRIS checks are separated; opt-in
    live checks use native IPC without copying credentials; Unix-only fixtures
    are precisely skipped on Windows.
  - Skips/open: no native Windows process run, T4 stress, detached playback or
    Windows live-account test.

- [x] **WIN-019 — Qualify optional extras**
  - Commits: `8d6868c`, `bdfbf87`, `4a5f27a`, `ad1cc7a`, `f12cfb8`, `96003a1`,
    `8098d2a`.
  - Decision: `thefuzz` is required for Spotify matching; `rich` is
    presentational only. Discord, Last.fm and Spotify imports fail gracefully
    when their optional package is absent. No new mandatory dependency.
  - Validation: five disposable environments installed `.[dev]`,
    `.[dev,discord]`, `.[dev,lastfm]`, `.[dev,spotify]` and
    `.[dev,transliteration]`; each `pip check` passed. Test counts: base
    `127 passed, 1 skipped`; Discord `8 passed`; Last.fm `13 passed`; Spotify
    `89 passed`; transliteration `20 passed`. A separate runtime-only install
    (`pip install .`, no extras) passed `pip check`, imported the CLI and
    services, and printed `base-runtime-ok` while all optional packages were
    blocked.
  - Evidence: `/tmp/opencode/qualify-extras.log` (local, untracked) and the
    per-file regression tests. No native Windows extra environment was run.

## Phase 5

- [~] **WIN-020 — Validate native portable artifacts**
  - Commits: `5df6806`, `439a0e6`, `948acb0`, `000d6d4`.
  - Validation: PyInstaller 6.22.3 on CPython 3.14.10/x86_64 Linux built
    `dist/paraelio-backend` plus a one-file manifest; `--version` printed
    `paraelio-backend, version 1.4.3`; `--help` succeeded; `pytest -q
    tests/test_packaging` → `12 passed`; built-process checks → `7 passed`.
    SHA-256: executable
    `9b0640e0c8c420930e46d7d068be08f44fae1373fc4e7022df0c9085bc932931`,
    manifest
    `fd1b8e2a94822ab9f642fa60786a1dc23d5b4afdd73b6d49cdce77b883c68e91`.
    Build artifacts were removed after validation.
  - Evidence: Windows selects `onedir` and
    `dist/paraelio-backend/paraelio-backend.exe`; Linux keeps `onefile`.
    Catalogs, raw-source exclusion, license and manifest tests are covered.
    PyInstaller emitted non-fatal hook warnings (urllib3 emscripten, pycparser
    tables, ldd permission warnings); they did not fail the build or tests.
  - The first hosted Windows job built the executable but failed to find the
    manifest because it was written inside the bundle. The follow-up hashes
    the whole bundle and writes the manifest beside it. Linux packaging tests
    passed (`14 passed`). The hosted Windows job at `7c40601` built and
    inventoried the bundle, ran `--version` and `--help`, and passed its
    packaging and executable checks (`15 passed, 4 skipped`). The shared
    `serve` tests were skipped without libmpv or Linux MPRIS.
  - Hosted Windows build at `aed5564` repeated those checks with the same
    test result. Executable SHA-256:
    `115eb81d8c2cd2bd91981b0be6b22efa093888ab9c957eaa26f14a0978c5dfc9`.
  - Skips/open: Windows artifact inspection, PE dependency closure,
    native DLL provenance, clean Windows 10/11 launch, missing-DLL behavior,
    license approval and restart checks.

## Phase 6

- [~] **WIN-021 — Add Linux and Windows validation jobs**
  - Commits: `e4fe887`, `27910ea`, `043aab8`, `d23647d`.
  - Validation: `.github/workflows/ci.yml` parses as YAML; `pytest -q
    tests/test_packaging` → `12 passed` including the workflow policy test.
  - Evidence: read-only permissions, Linux/Windows platform matrix for
    3.11–3.14, static checks, native Linux process checks, Linux and Windows
    package jobs, no publishing and no `continue-on-error`.
  - [First hosted run](https://github.com/Paraelio/music-backend/actions/runs/49376379683)
    at `dd37e38`: static, four Linux source jobs, Linux process and Linux
    package jobs passed. Four Windows jobs installed dependencies, passed
    `pip check`, and collected the suite; the test steps stalled and were
    cancelled when superseded. The Windows package job failed at the manifest
    path check (WIN-020).
  - [Second hosted run](https://github.com/Paraelio/music-backend/actions/runs/49379724543)
    at `7c40601`: the Windows package job passed. The Windows source suites
    failed on the history initialization test timeout. The Python 3.11 job
    passed the native private-file, named-pipe and account rollback tests
    before reaching that timeout; the rest of the suite was not exercised.
  - [Third hosted run](https://github.com/Paraelio/music-backend/actions/runs/49380911628)
    at `ad0658e`: all Linux jobs and Windows packaging passed. All four
    Windows source jobs completed (`1474 passed, 71 skipped, 2 failed` per
    version). Both failures leaked a raw SQLite error from the Windows cache
    case-collision check. `put` and `put_file` now handle that failure within
    their cache error boundary; the regression runs locally in both modes.
  - [Candidate run](https://github.com/Paraelio/music-backend/actions/runs/49382039471)
    at `aed5564`: the Windows source matrix passed on Python 3.11–3.14
    (`1480 passed, 71 skipped` per version). The Windows binary and manifest
    job, Ruff, all four Linux source jobs, Linux native process checks and
    Linux packaging passed.
  - Skips/open: Pyright is omitted because the baseline is not type-clean.
    Hosted Windows Server results do not certify clean Windows 10/11
    desktops. Native Windows `serve` and playback with libmpv remain open.

## Phase 7

- [~] **WIN-022 — Publish verified guidance in the repository**
  - Commits: `dfeb534`, `21c9f34`, `19349e0`, `627f274`, `02928c2`, `d3eacbc`,
    `c9ced1b`, `580aa42`, `cbe085b`, plus this ledger.
  - Validation: `git diff --check` clean; `pytest -q tests/test_packaging` →
    `12 passed`; `pytest -q tests/test_packaging
    tests/test_integration/test_backend_process.py` → `18 passed, 1 skipped`
    without a binary. The Linux binary process run is recorded under WIN-020.
  - Evidence: [API.md](../../API.md), [README.md](../../README.md),
    [DEVELOPMENT.md](../../DEVELOPMENT.md), [AGENTS.md](../../AGENTS.md) and
    [CHANGELOG.md](../../CHANGELOG.md) now distinguish Linux-verified behavior
    from unverified native Windows behavior and avoid unsupported claims.
  - Skips/open: T5/T6 on clean Windows desktops, independent operator
    walkthrough with both clients, native Qt pipe probe and all acceptance
    gates. Documentation work does not close those gates.

## Pending decisions

| Topic | Required before | Status |
|---|---|---|
| Python floor and dependency constraints | WIN-002 metadata change | Accepted: `>=3.11`; Linux-only D-Bus marker; ADR-02 |
| Legacy profile selection and secure storage API | WIN-004/005 writes | Accepted: `%LOCALAPPDATA%` profile, detect legacy without copying; protected DACL via ctypes; ADR-03 |
| Transport, authentication and frontend discovery | WIN-010 implementation | Accepted: authenticated byte-mode named pipe, SID+session+profile hash; TCP rejected; ADR-05 |
| Cooperative lifecycle contract and shutdown deadline | WIN-011 implementation | Accepted: `shutdown` plus console handler, reply flushed before teardown; global deadline not measured; ADR-06 |
| Native inputs, licenses and bundle layout | WIN-020 distribution qualification | Layout/manifest implemented (`onedir` on Windows, `onefile` on Linux); DLL provenance, licensing and Windows artifact approval open; ADR-07 |
| CI authorization and desktop validation hosts | WIN-021 activation | Validation-only workflow running; no desktop lab host scheduled |
| Optional extras dispositions | WIN-019 completion | Complete: per-extra environments, absent-package behavior and base runtime import verified |

## Open native gates

The following require a Windows 10/11 x64 host and must not be inferred from
Linux fake-API tests, source inspection or the CI workflow definition:

1. Clean install and collection on Windows 10/11; runtime and packaging
   checks with the approved native dependencies. Hosted CPython 3.11–3.14
   source checks have passed. Pyright remains outside CI for both platforms.
2. Real named-pipe creation, wrong-user/wrong-session rejection, occupied
   endpoint, cancellation, client limits, handle retention and Qt probe.
3. Protected DACL and second-user denial for credentials, locks, logs,
   databases and sidecars; reparse/junction and inherited-ACL cases.
4. Lifetime-lock races, crash recovery, stale metadata, concurrent profiles and
   the T2 stress targets.
5. Real x64 libmpv loading and device playback; missing, wrong-architecture and
   untrusted DLL behavior; decimal-comma locale.
6. NTFS account rollback and sharing violations; SQLite/log/cache/offline
   replacement with open handles.
7. Native browser sign-in, JavaScript runtime, FFmpeg child tree, console
   suppression, TLS trust store and live-account qualification.
8. Cooperative exit with pending clients, repeated requests, detached launch
   and a measured shutdown budget; paused restart.
9. Windows PE dependency closure, clean-desktop runs and license review.
   The hosted build and executable hash are recorded under WIN-020.
10. Independent operator walkthrough of install, endpoint discovery, start,
    status, shutdown and restart from the repository docs.
