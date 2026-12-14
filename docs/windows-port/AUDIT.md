# Current implementation and portability audit

Paths below are relative to `src/paraelio_backend/` unless rooted at
`tests/`, `scripts/` or a repository document. Line numbers refer to the
[baseline](BASELINE.md). See the [matrix](COMPATIBILITY_MATRIX.md) for disposition.

## Process and contracts

`pyproject.toml:1–12,83–109` uses Hatchling, an explicit sdist allowlist,
and a package wheel. The console script, `__main__.py` and
`scripts/binary_entry.py` converge on Click `cli.run`. `cli.serve:174–212`
re-executes the canonical entry with a legacy marker for older `/proc` probes,
ensures directories, claims a PID, loads settings and CA overrides, configures
logging and exception hooks, then calls `asyncio.run`. Cleanup releases the PID.
`ipc.py:109–286` checks process identity and races around stale-file removal
and uses a hard-link claim with an exclusive-create fallback.
**Do not run this PID probe on Windows:** `os.kill(pid, 0)` can terminate
the target there. This affects CLI status checks as well as startup.

`server.run_server:34–163` creates auth, API and player, initializes optional
cache, offline library, session and history, then integrations and IPC.
History initialization can degrade on `RuntimeError`. Unsupported signal
registration is caught, but the server still awaits a stop event.
Nested cleanup closes clients, lyrics, downloads, MPRIS, integrations,
playback history, backend/player, history and cache. A session is saved only
after successful start and restore. Test failures before and after each boundary.

`ipc.IPCServer:313–447` binds a Unix socket under a restrictive umask,
tracks clients, validates one object and command allowlist, and maps malformed
input to errors. A context-local reply hook permits an early response without
a second reply. `ipc_request:455–494` sends JSON, half-closes the socket and
reads until EOF. A pipe adapter must not require a socket half-close.
`backend_ipc.BackendCommands.handle:96–133` maps command failures;
`admin_ipc`, `library_ipc` and `local_operations` divide account/config,
library and local data operations. No HTTP listener is specified.

`state_changes.StateChanges:15–40` coalesces revisions by instance;
`events` is a long poll (0–30 s, default 25), not event replay. Snapshots
are separate. `backend_ipc.py:81–95,182–195` and `services/queue.py` guard
occurrence identity in visible order. Preserve detached playback, the next
queue position and paused restore. See [API](../../API.md) for envelopes,
optional auth codes, mutation uncertainty and Qt connection semantics.

## Playback, concurrency and services

`backend.py:93,172–203,399–409` coordinates superseded requests, resolution
and close. `services/player.py:107–185,319,454` owns a singleton libmpv in
process, not an mpv CLI subprocess. It uses threading locks, command generation,
entry identity and event-loop dispatch. The binding import has a Linuxbrew
fallback and an OSError stub, but initialization explicitly loads libc for
numeric locale. `ytdl=False` delegates resolution to `services/stream.py`.
Stale callbacks must not publish a newer track's history or completion.

`services/stream.py:209–252,523–583` configures yt-dlp and offloads resolution.
`services/youtube_music.py:272–303,377–389` applies generations and timeouts;
cancelling an awaiter does not stop an already running worker. Worker lifetime
also matters when `asyncio.run` drains its executor. `services/lyrics.py:110–154`
tracks requests and bounds YouTube and LRCLIB attempts. `playback_history.py`
and `playback_integrations.py` fan out to history, Discord and Last.fm.
`services/discord_rpc.py:37–104` serializes reconnects and close. Linux
`backend_mpris.py` bridges controls to D-Bus; `services/mpris.py:20–35,282–329`
already handles some missing or broken imports. That does not make its
unconditional packaging requirement portable.

## Storage and trust boundaries

`config/paths.py:17–80` derives configuration, cache, offline data and runtime
from XDG or home defaults. The namespace remains `muse-backend`. Creation is
lazy; `chmod` applies POSIX modes. `config/settings.py:161,221–244`,
`session.py:117–121`, `services/shuffle_prefs.py:77` and
`services/offline_library.py:76–88` use different temporary/backup patterns.
File sharing, same-volume replacement and collision behavior require native tests.
`services/cache.py:62–74,123–146,189–196,256` indexes paths in SQLite,
constructs filenames from IDs and removes files. Case-distinct IDs may alias.
`services/history.py:78–81` uses aiosqlite; `local_operations.py:32–40` also
opens SQLite synchronously. Verify concurrent access, sidecars and handle release.

`services/auth.py:272–296,339–447` combines exclusive temporary creation,
symlink checks, a per-path thread mutex and process lock with one deadline.
Reads compare file signatures (inode, mtime, size, lines 475–522). Account
generation, backup hard links and rollback protect related files (1709–1830).
`O_NOFOLLOW` defaults to zero where missing. Symlink checks alone are not
proof against Windows reparse points. `services/spotify_import.py:81–83`
also opens a credential file. `services/auth.py:86–239,1233–1242` includes
XDG browser paths, keyring logic, yt-dlp patches and a POSIX permission warning.
`admin_ipc.py:86–183` reports browsers and validates setup methods.

`utils/logging.py:58,129–154,184–206` rotates logs and creates exclusive crash
files with tracebacks. `utils/doctor.py:30–38,292–327` redacts recognized
patterns in diagnostics, not arbitrary secrets in all sinks. The native log
callback at `services/player.py:169–182` forwards text. Treat leakage as a
test obligation, not an established leak.

## Network and child processes

`cli._apply_ca_bundle:100–106` uses `setdefault` for `SSL_CERT_FILE` and
`REQUESTS_CA_BUNDLE`; `services/yt_dlp_options.py:109–128` controls certifi,
optional remote components and JS runtimes. Verify requests, yt-dlp and
libmpv independently; their trust stores need not coincide. Scalar runtime
specifications split on whitespace before `partition(":")`; lists preserve
spaces. `services/commons_audio.py:63,93,137–178` restricts HTTPS hosts,
redirects, timeout and cancellation. `OfflineLibrary._run:199–230` uses
that transfer path, not the `FFmpegExtractAudio` postprocessor in
`services/download.py:49–109`. No core `DownloadService` caller was found.

Direct process calls include the editor (`cli.config:628–656`, POSIX shlex
and xdg-open), clipboard utilities (`utils/formatting.py:313–326`), version
probe (`utils/doctor.py:44–59`) and build (`scripts/build_binary.py:13–36`).
The build uses an argument list, `check=True`, onefile, collected backend
submodules and ytmusicapi data, excluding PIL. Indirect JS and media tools
must be traced under actual runtime settings before assuming ownership.

## History and tests

`git show --stat 5613a58` records intentional Linux-only removal. Inspect
`git show 5613a58^:src/muse_backend/ipc.py` and the same prefix for
`config/paths.py`, `services/auth.py` and `services/player.py`. Prior TCP
port/token files, roaming config, local cache and `msvcrt` are references,
not a safe patch set. Preserve PID recycling protection (`8f74f13`),
transactions (`03be3eb`), rename compatibility (`d934ed1`) and executable
source exclusions (`aa67082`, `ba80e73`). See [changelog](../../CHANGELOG.md),
[PR records](../../PRS.md) and [development notes](../../DEVELOPMENT.md).
Historical checks are not results for this snapshot.

Tests cover service simulations, queue races, native ordering, auth process
locks, Linux process/IPC/MPRIS, packaging and opt-in live access. Collection
itself can fail on Windows (`tests/test_services/test_download.py:234`).
The real-player test forces null audio; the process test couples IPC to
Linux tools. `pyproject.toml:126–139` configures a 47% coverage threshold,
not a measured result. No tracked CI workflows were present.
