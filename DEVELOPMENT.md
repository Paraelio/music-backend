# Development and operations

## Project purpose

`paraelio-backend` is a foreground, local YouTube Music playback service. It owns
playback, account access, queue state, and optional integrations independently
of any graphical toolkit. A separate frontend, including a Qt application,
communicates through the local JSON IPC protocol in [API.md](API.md). The
project does not provide an HTTP server or a graphical frontend.

Native x86_64 Linux and Windows 10/11 are the supported targets. Python 3.11
or newer is required. Linux uses the system `libmpv` shared library; Windows
uses a trusted x86_64 `libmpv-2.dll` next to the executable or, in a source
checkout, under `libmpv/`. Linux-side behavior is verified in this checkout,
but the native Windows gates in
[docs/windows-port/PROGRESS.md](docs/windows-port/PROGRESS.md) remain open.
The `ytmusicapi` and `yt-dlp` names refer to external dependencies and their
APIs, not to the name of this application.

The repository retains the original MIT license and its copyright notice. The
previous terminal interface, its dependencies, and the old distribution and
release infrastructure were intentionally removed. Do not recreate them as
part of ordinary backend or frontend work.

## Documentation map

- [README.md](README.md): installation, startup, basic controls, and build.
- [API.md](API.md): frontend transport, all IPC commands, response fields,
  concurrency, errors, and Qt connection guidance.
- [AGENTS.md](AGENTS.md): instructions and invariants for agents working here.
- This file: internal architecture, configuration, persistence, testing, and
  troubleshooting. Source code and tests are authoritative when behavior changes.

## Process and data flow

`paraelio-backend serve` claims per-profile ownership, loads settings,
initializes logging and exception hooks, and starts `run_server`. Linux keeps
the historical PID-file guard; Windows holds a private lifetime file lock and
never probes a PID with `os.kill`. The server allows authentication through IPC
after startup, initializes the player and optional cache, restores the session
without starting audio, connects history and configured integrations, starts
the native IPC listener and optional Linux MPRIS, and waits for shutdown.
Cleanup closes clients and integrations, saves a successfully restored session,
and releases resources. Startup failure must not overwrite an unreadable or
unsupported session.

```text
frontend / CLI -- JSON IPC --> BackendCommands --> Backend --> Player / libmpv
                                   |                 |           |
                                   |              Queue + Session  +--> player events
                                   |                 |                    |
                                   +--> library API  +--> cache / stream   +--> observers
                                                               MPRIS, history, integrations
```

`src/paraelio_backend/ipc.py` implements shared NDJSON framing, request
validation and dispatch, the Linux Unix-socket listener and client, and the
Windows transport selection. `ipc_windows.py` implements the authenticated
byte-mode named-pipe listener and CLI client. `instance.py` owns per-profile
single-instance claims; `file_lock.py` and `file_security.py` provide
cross-platform locking and private storage. `backend_ipc.py` validates commands
and exposes playback and queue state; `library_ipc.py` handles library and
playlist requests. `state_changes.py` provides revision-based long polling.
`backend.py` coordinates stream resolution, playback requests, queue
navigation, and player events. `services/player.py` owns libmpv and bridges its
native callbacks to the asyncio event loop. `session.py` persists state;
`services/queue.py` owns visible order and occurrence identity. `admin_ipc.py`
handles headless administrative commands and `local_operations.py` shares
persistence logic with the CLI. `backend_mpris.py` bridges the same backend to
Linux MPRIS; it is not imported or constructed on other platforms.

The account-facing service uses `ytmusicapi`; stream resolution uses `yt-dlp`.
Local history is backed by SQLite, and audio caching is optional. Last.fm and
Discord Rich Presence are optional integrations. The `search` CLI command can
query the account directly without a running server, whereas IPC playback
controls require `serve` to be running.

## Concurrency and session invariants

- The queue's indices are positions in the visible playback order, including
  shuffle. Entry IDs identify occurrences rather than video IDs and are valid
  only for one server instance. A track can keep playing after its occurrence
  has been removed from the queue.
- Playback requests can be superseded while resolving a stream or loading
  libmpv. Generation checks, player attempt IDs, and native command ownership
  prevent stale work and callbacks from replacing newer playback. Pause and
  stop coordinate with in-flight loading. Tests cover these races; preserve
  them when changing the control flow.
- `events` exposes a revision and instance identifier, not a durable event
  history. A client must fetch snapshots after a change; snapshots taken in
  separate requests are not atomic. See [API.md](API.md) for the recommended
  initial synchronization and reconnection sequence.
- Session schema version 1 stores volume, repeat, shuffle, visible queue order,
  current position, collection context, and resume information. A removed
  playing track may be saved separately with its next queue position. Session
  writes use a temporary file and bounded atomic replacement; unsupported or
  unreadable session files are not overwritten after failed restoration.
- Windows file replacement and cleanup tolerate transient sharing violations
  with a bounded retry. Temporary handles are closed before replacement, and
  cache cleanup must not remove a case-distinct entry that is still indexed.
- Remote mutations can time out after the service has accepted them. Treat a
  timeout or lost response as an unknown outcome and refresh before retrying.

## Authentication and persistent files

Run `paraelio-backend setup` with a signed-in browser session. `--browser` selects a
browser; `--manual` uses pasted request headers; `--slots` changes the number of
account slots probed. Setup can replace existing authentication after confirmation.
If the server is running during setup, restart it to use the new session.

The runtime uses browser-session authentication. An OAuth-format auth file
without the corresponding OAuth client credentials may be rejected by the
underlying library; use the supported setup flow rather than sharing or editing
credentials in an issue. Authentication may expire. Automatic renewal is tied
to the recorded account identity and can fail, in which case setup is needed.

On Linux, the configuration root is `$XDG_CONFIG_HOME/muse-backend`, or
`~/.config/muse-backend` by default. The cache root is
`$XDG_CACHE_HOME/muse-backend`, or `~/.cache/muse-backend`, and downloads are
under `$XDG_DATA_HOME/muse-backend/downloads`. On Windows, configuration,
cache, downloads, logs and crash reports live under
`%LOCALAPPDATA%\muse-backend`; the runtime state is in its `runtime`
subdirectory. Notable files:

| File or directory | Purpose |
| --- | --- |
| `config.toml` | Application settings. |
| `auth.json`, `account.json`, `stream_cookies.txt` | Authentication and account identity; sensitive. |
| `session.json` | Queue and paused resume state. |
| `history.db` | Local listening history. |
| `logs/muse-backend.log`, `crashes/` | Rotated logs and crash reports; may contain sensitive context. |
| `muse-backend.pid` | Linux single-instance claim; not a configuration file. |
| `runtime/instance.lock`, `runtime/instance.json` | Windows lifetime lock and diagnostic owner PID. |
| Cache `audio/`, `cache.db` | Cached audio and cache metadata. |
| `downloads/` | Licensed offline recordings and attribution metadata. |

On Linux, Paraelio Backend reads and writes the same `muse-backend` XDG profile
as its predecessor. Upgrades, retries and rollbacks require no file moves,
copies or symlinks. The socket, PID file and MPRIS bus name
(`org.mpris.MediaPlayer2.muse_backend`) stay stable, and the new process keeps
its PID recognizable to the old guard. On Windows, a legacy roaming
`%APPDATA%\muse-backend` directory is detected and reported by `doctor`, but
the backend never copies, merges or overwrites it. Windows private roots,
files and runtime objects receive a protected owner-only DACL; unsafe existing
objects fail closed before credentials are written. Never print, commit, or
send authentication files, cookies, tokens, signed stream URLs, or private
history as part of troubleshooting.

## Configuration

`config.toml` is created with defaults when needed. The settings dataclasses
and loader in `src/paraelio_backend/config/settings.py` define the available fields
and their defaults; a declared field is not necessarily consumed by the current
server, so check its call sites before relying on it. For example:

```toml
[playback]
audio_quality = "high"
autoplay = false
default_volume = 80
sync_history_to_youtube_music = false

[cache]
enabled = true

[mpris]
enabled = true
```

The `[mpris]` section only affects Linux; other platforms do not construct
MPRIS or require D-Bus.
Autoplay defaults to true. History synchronization to the YouTube Music account
also defaults to true; set `sync_history_to_youtube_music` explicitly to false
to disable it. If an unrecognized history-sync setting is present without the
current setting, the loader disables sync and logs a warning. `yt_dlp` settings
include browser selection, cookie-file selection, CA bundle, and optional
runtime components. Last.fm and Discord are disabled by default. Do not place
credentials or personal configuration in version control.

## Development, validation, and packaging

Create a virtual environment and install `.[dev]` for tests and lint; install
`.[binary]` to build a standalone executable. When work must remain within the
checkout, direct temporary files and XDG directories to an ignored local test
directory. For example, from the repository root:

```sh
mkdir -p .test-tmp/config .test-tmp/cache .test-tmp/runtime
TMPDIR="$PWD/.test-tmp" XDG_CONFIG_HOME="$PWD/.test-tmp/config" \
  XDG_CACHE_HOME="$PWD/.test-tmp/cache" XDG_RUNTIME_DIR="$PWD/.test-tmp/runtime" \
  python -m pytest -q
ruff check src tests scripts
```

The suite contains unit tests, simulated service tests, and native integration
tests for real local IPC and libmpv. Linux additionally exercises D-Bus/MPRIS;
some tests require `dbus-run-session` and `playerctl`. Unavailable dependencies
or absent opt-in credentials cause explicit skips. Tests that require POSIX
sockets, signals or permissions are skipped on Windows, while shared framing,
dispatch, queue, persistence and process tests use the native endpoint.
Sandboxes that disallow local sockets, named pipes or thread wakeups cannot
validate those paths without appropriate execution permissions.
`PARAELIO_LIVE_AUTH_FILE` enables an opt-in real-account lookup and public
playback test; it isolates configuration, uses null audio output, and disables
account history sync. Do not run it without access to an authorized test
account and network connectivity.

`python scripts/build_binary.py` uses PyInstaller to build natively for the
current operating system. Linux keeps the `onefile` artifact
`dist/paraelio-backend`. Windows produces the inspectable `onedir` bundle
`dist/paraelio-backend/paraelio-backend.exe` so the executable and its runtime
directory can be inspected; place the trusted x64 `libmpv-2.dll` next to the
executable. Both builds collect the `ytmusicapi` data files, including the
translation catalogs required during client initialization, exclude the unused
Pillow package, and write `dist/paraelio-backend-manifest.json` with SHA-256
hashes for every external file. Native DLLs, licenses and JS runtimes are not
downloaded or approved by the script.

To test a built executable against local IPC (and MPRIS on Linux):

```sh
PARAELIO_TEST_BINARY="$PWD/dist/paraelio-backend" \
  python -m pytest -q tests/test_packaging tests/test_integration/test_backend_process.py
```

```powershell
$env:PARAELIO_TEST_BINARY = (Resolve-Path '.\dist\paraelio-backend\paraelio-backend.exe').Path
python -m pytest -q tests/test_packaging tests/test_integration/test_backend_process.py
```

The packaging tests check that the executable contains the installed
translation catalogs without bundling raw backend source files. Report the
actual test results and skipped tests; a successful source test does not by
itself validate a rebuilt executable or another platform. Clean Windows 10/11
desktop, real-device playback, second-user denial, native libmpv and artifact
licensing remain separate gates.

Paraelio Music v1.6.10 expects `muse-backend, version …` during update
verification. The new standalone binary emits that compatibility string only
when run under the old filename. The canonical executable is `paraelio-backend`.
The backend is built from a pinned source revision for Paraelio Music;
there is no public package update endpoint.

## Troubleshooting

- **Missing `base` translation in a bundled executable:** rebuild with the
  current build script, which collects the `ytmusicapi` data files. Run the
  binary integration test above; replacing Python source alone does not update
  an existing executable.
- **Authentication rejected or an OAuth credential error:** the current setup
  flow uses browser-session authentication. Re-run `paraelio-backend setup`; use
  `--manual` if browser extraction fails, and restart a running server. Do not
  paste credentials into logs, chat, or issue reports.
- **Server unavailable or already running:** verify which profile the client
  and server use, and inspect `paraelio-backend doctor`. Linux uses the XDG
  Unix socket; Windows uses the derived named pipe and has no TCP fallback.
  The endpoint encoding and one-request-per-connection protocol are documented
  in [API.md](API.md).
- **Windows `libmpv` not loadable:** place a trusted x86_64 `libmpv-2.dll`
  (or `mpv-2.dll`) next to `paraelio-backend.exe`, or in `libmpv/` when running
  from a source checkout. `doctor` reports the selected file; it rejects
  non-x64 DLLs, symlinks and relative search paths.
- **Windows legacy profile warning:** `%APPDATA%\muse-backend` is detected but
  never migrated automatically. Sign in again to create the local profile, or
  remove the old directory only after confirming it is no longer needed.
- **Playback fails after a successful request:** inspect `status.last_error`;
  stream resolution and player failures may occur asynchronously. Check
  `libmpv`, the network, authentication, and the application log without
  disclosing sensitive URLs or cookies.
