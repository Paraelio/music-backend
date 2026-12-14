# Native validation procedures

These are future procedures, not baseline results. Run from repository root
in a disposable checkout or worktree, never against a user's real profile.
Record commit, OS build/edition, x64 architecture, Python/tool versions,
artifact SHA-256, commands, exit codes, counts and skip reasons. Keep reports
outside tracked files and sanitize machine paths. See [baseline](BASELINE.md).

## T1 — Fresh environments and common checks

Use a fresh venv per interpreter and platform (`python -m venv .venv`;
activate with `. .venv/bin/activate` or `.\.venv\Scripts\Activate.ps1`).
On Linux export isolated absolute `XDG_CONFIG_HOME`, `XDG_CACHE_HOME`,
`XDG_DATA_HOME`, `XDG_RUNTIME_DIR` and `TMPDIR`; use a short private runtime
path for Unix socket length. On Windows use a disposable standard account
and private local profile, including `TEMP` and `TMP`. Environment variables
alone may not redirect Known Folders. Do not set `PARAELIO_LIVE_AUTH_FILE`.

```sh
python -m pip install --report install-report.json -e ".[dev,binary]"
python -m pip check
python -m pip inspect
python -m ruff check src tests scripts
python -m pyright src
python -m pytest --collect-only -q
python -m pytest -q -ra --cov=paraelio_backend --cov-report=term
python -m pytest -q tests/test_packaging
```

Use compatible pip with report/inspect support. Record failures rather than
assuming a later command proves a failed prerequisite. Review the configured
47% coverage floor and compare like-for-like Linux results; coverage does
not replace scenario gates. With approved isolated security tooling run
`python -m pip_audit` and `python -m bandit -r src scripts`; record tool
versions, advisory date, unresolved findings and scanner failures.
Baseline Windows: stop at safe install/static checks and collection; inspect
collection hooks first. Do not execute unported process probes.

## T2 — Shared behavioral and wire corpus

After native fixtures land, run on both platforms:

```sh
python -m pytest -q tests/test_services/test_ipc.py tests/test_ipc_shutdown.py tests/test_backend_ipc.py tests/test_admin_ipc.py tests/test_library_ipc.py tests/test_state_changes.py
python -m pytest -q tests/test_backend.py tests/test_session_backend.py tests/test_services/test_queue_entries.py tests/test_services/test_queue_thread_safety.py tests/test_services/test_player_native_ordering.py
python -m pytest -q -ra tests/test_integration
```

- Send exact bytes through the real endpoint and compare parsed envelopes
  against [API.md](../../API.md), allowing only dynamic instance/revision,
  time and platform capability differences. Test missing args, non-object
  args, unknown commands, invalid UTF-8/JSON, split multibyte sequences,
  empty EOF, multiple lines, 65,535/65,536/65,537 pre-LF bytes and stalled
  reads. Assert one reply including early replies, closure and 5 s deadline.
  Verify 120 s client default separately from the read deadline.
- Poll `events` on independent connections (0, 25, 30, invalid and stale
  instance); change state between snapshots, restart, discard stale entry
  IDs, verify duplicate occurrences and detached next position. Confirm that
  interrupted mutations are not automatically replayed.
- Use barriers/events, bounded waits and process readiness via a successful
  `status`, not sleeps. Race newer playback against resolution, native stop,
  late callbacks, account changes and search cancellation. Check history,
  lyrics, queue and observer state for stale updates.
- Proposed stress gate per target: 100 paired concurrent launches in one
  profile (one winner each), two independent profiles (both succeed) and
  50 start/stop cycles. Record child tree, baseline/peak/final handles or
  descriptors, threads, locks and restart readiness. Require no retained
  owned processes, stale endpoints, locks or growing resource trend. Test
  crash recovery only on the harness-owned disposable process.

## T3 — Linux-specific regression

Provision libmpv, session D-Bus, `dbus-run-session` and `playerctl`. Run
`python -m pytest -q -ra tests/test_integration/test_backend_process.py tests/test_integration/test_real_player.py tests/test_backend_mpris.py`
from source and repeat process checks with T5. Assert XDG fallbacks, socket
mode 0600, private directories 0700, lock contention, recycled PID handling,
old/new executable compatibility, SIGINT/SIGTERM, MPRIS controls and clean
restart. Missing native prerequisites block the corresponding gate.

## T4 — Windows-specific regression

Use actual Windows 10 and 11 x64 NTFS profiles and a second standard user.
Run `python -m pytest -q -ra tests/test_file_security.py tests/test_ipc_windows.py`
after WIN-005/010. Exercise each case both from source and, where observable,
against the T5 executable.

- Confirm owner access and second-user denial for credentials, locks, logs,
  database sidecars and IPC. Test broad inheritance, reparse points, occupied
  endpoint and wrong server identity. Reject remote connections. For pipes,
  prove no TCP listener; for approved TCP, inspect loopback-only binding,
  stale discovery, replay rejection and absence of firewall exceptions.
- Run from `Música 日本語\Backend Test`, case-distinct IDs, reserved names,
  long paths with host policy recorded, read-only targets, locked files,
  existing backups and missing environment variables. Verify either success
  or explicit safe refusal, no accidental overwrite or traversal.
- Trigger failures between account writes, hold SQLite readers, rotate logs,
  remove playing media and restart during partial download. Check prior data
  and cleanup. Search all output sinks for synthetic secret canaries.
- Capture exact child argv and bounded stdout/stderr under missing, delayed,
  failing and noisy helpers. Check timeout, actual descendant exit, no helper
  window flashes, Ctrl+C and approved no-console shutdown. Distinguish
  cancellation from completion of native and worker calls.
- Local trusted/untrusted HTTPS fixtures: invalid CA, hostname, proxy, DNS,
  disconnect, delayed body, offline and custom CA with spaces. Exercise each
  network stack. No disabled verification, real tokens or external mutations.

## T5 — Native binary, source parity and device

Run `python scripts/build_binary.py` on each build host. Direct the test
harness to the resolved executable, not a globally installed script:

```sh
PARAELIO_TEST_BINARY="$PWD/dist/paraelio-backend" python -m pytest -q -ra tests/test_integration/test_backend_process.py
```

```powershell
$env:PARAELIO_TEST_BINARY = (Resolve-Path '.\dist\paraelio-backend\paraelio-backend.exe').Path
python -m pytest -q -ra tests/test_integration/test_backend_process.py
Get-FileHash $env:PARAELIO_TEST_BINARY -Algorithm SHA256
```

The Windows path is the executable inside the `onedir` bundle. The common
process tests use named pipes on Windows and Unix sockets on Linux. Install a
trusted x64 libmpv on the build host so the common Windows tests execute;
without it the job only qualifies the build, manifest and executable smoke
checks. Linux-only MPRIS tests are separate.
Inspect both PyInstaller contents and sidecars per [CI plan](CI_CD_PLAN.md).
Repeat with the exact Windows bundle on clean desktop VMs without Python,
developer tools, global mpv or JS/FFmpeg installations. Launch as a standard
user from the bundle directory:

```powershell
.\paraelio-backend.exe --version
.\paraelio-backend.exe --help
.\paraelio-backend.exe doctor
.\paraelio-backend.exe serve
```

In another terminal run `.\paraelio-backend.exe status`,
`.\paraelio-backend.exe queue` and `.\paraelio-backend.exe request auth_status '{}'`.
Use an independent client for T2, including a standalone Qt interoperability
probe. Seed an authorized local offline record using a controlled fixture
matching `services/offline_library.py`; use the documented `download_play`
contract. Verify position advances, pause freezes it, seek, volume, completion,
clean shutdown with a pending poll and paused restore after restart.
Check actual device output on each desktop and Linux; the existing null-audio
test proves decoding/control only. Repeat network and helper cases in the bundle.

## T6 — Controlled live qualification

Follow [README live prerequisites](../../README.md) only with explicit opt-in
and an authorized test account in an isolated profile. The live test uses
native IPC for requests and cooperative shutdown and links the auth file
without copying its bytes. Run `python -m pytest -q -ra
tests/test_integration/test_live_backend.py` once those prerequisites are in
place and record the platform, auth method and outcome.
Record only sanitized outcomes. Verify advertised sign-in methods, account
status, search, stream resolution and real playback in the compiled client
environment. No account mutations or credential copies into logs/artifacts.
An unavailable live environment leaves this gate open, not passed.
