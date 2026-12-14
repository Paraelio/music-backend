# Paraelio Backend

Local YouTube Music playback service controlled through a command line or a
newline-delimited JSON protocol. Native x86_64 Linux and Windows 10/11 are the
supported targets. Linux behavior is verified here; the Windows implementation
has not yet been exercised on a Windows host, so the native gates documented in
[docs/windows-port/PROGRESS.md](docs/windows-port/PROGRESS.md) remain open.
See [API.md](API.md) for the complete frontend protocol reference and
[DEVELOPMENT.md](DEVELOPMENT.md) for architecture and operations. User-visible
changes are in [CHANGELOG.md](CHANGELOG.md) and agent instructions are in
[AGENTS.md](AGENTS.md).

## Install and run

Install Python 3.11 or later. Linux also needs the system `libmpv` library.
Windows needs a trusted x86_64 `libmpv-2.dll` (or `mpv-2.dll`): in a source
checkout place it in `libmpv/`, and in a bundled build place it next to
`paraelio-backend.exe`. The loader rejects non-x64 files, symlinks and relative
search paths. From a
[Paraelio/music-backend](https://github.com/Paraelio/music-backend) checkout,
create a virtual environment and install the package.

Linux:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install .
```

Sign in to YouTube Music in a supported browser, then run the setup wizard
and start the service. Run `paraelio-backend setup --help` for browser selection
and manual sign-in options.

```sh
paraelio-backend setup
paraelio-backend serve
```

The service runs in the foreground. It exits cleanly on Ctrl+C, on SIGTERM on
Linux, on supported Windows console control events, or when a client sends
`paraelio-backend shutdown`. The shutdown command is an authenticated lifecycle
request; it is distinct from playback `stop`. The service restores a saved
playback position in the paused state. Restart a running service after using
`setup` to change its sign-in.

In another terminal, open the checkout and activate the virtual environment
to control the running service. Replace `VIDEO_ID` with a YouTube video ID.

```sh
. .venv/bin/activate
paraelio-backend status
paraelio-backend play VIDEO_ID
paraelio-backend pause
paraelio-backend request library_albums '{"limit": 25}'
```

Run `paraelio-backend --help` for the complete CLI command list.

### Upgrade from Muse Backend

Stop the old service and install from the new checkout. Update service
launchers and scripts to use `paraelio-backend` (or `python -m paraelio_backend`).
On Linux, your existing sign-in, preferences, playback session, history, and
cached or downloaded audio are reused from the same XDG directories. Keep those
directories in place. Existing Linux IPC clients can keep using the same socket.
Windows uses `%LOCALAPPDATA%\muse-backend`; a legacy roaming
`%APPDATA%\muse-backend` directory is reported by `doctor` but never copied,
merged or overwritten.

## Account session

With the service running, check the saved session against YouTube Music.

```sh
paraelio-backend request auth_status '{"verify": true}'
```

The response distinguishes a missing session, an expired session, and a
verification or network error. An expired session can be renewed by running
`paraelio-backend setup` again and restarting the service.

To sign out of the running backend, send the confirmed logout request. This
removes the saved backend sign-in and leaves the browser session, local
settings, queue, and history in place.

```sh
paraelio-backend request auth_logout '{"confirm": true}'
```

## Configuration

On Linux, edit `config.toml` under `$XDG_CONFIG_HOME/muse-backend/` (default
`~/.config/muse-backend/`). Cache files live under `$XDG_CACHE_HOME/muse-backend/`
(default `~/.cache/muse-backend/`). On Windows both live under
`%LOCALAPPDATA%\muse-backend\`.

Configuration changes take effect the next time the backend starts. While
the service is running, inspect the saved settings with
`paraelio-backend request config_get`.

- With `[playback] autoplay` enabled and repeat off, the backend fetches radio
  recommendations when the last queued track starts. Autoplay defaults to
  `true`. Set it to `false` to stop when the queue ends.
- `[playback] sync_history_to_youtube_music` defaults to `true`. Set it to
  `false` to disable YouTube Music sync and keep recording local history.
  If an older history-sync key is present, use the current name with your
  preferred value. The loader disables synchronization when it sees only the
  old key.
- Linux desktop media controls use MPRIS. Set `[mpris] enabled` to `false`
  to disable the integration. MPRIS and its D-Bus dependency are not present on
  Windows.

## Local IPC

On Linux, clients connect to `$XDG_RUNTIME_DIR/muse-backend.sock`, or to
`muse-backend.sock` in the configuration directory when `XDG_RUNTIME_DIR` is
unset. The socket is restricted to the current user. On Windows, clients
connect to the per-user, per-session, per-profile named pipe
`\\.\pipe\paraelio-backend-<session>-<sid16>-<profile8>`; the exact encoding,
test vector and identity checks are in [API.md](API.md). There is no TCP
listener.

Send one UTF-8 JSON object per connection followed by a newline, for example
`{"command":"status","args":{}}`. The response is one JSON object with an
`ok` boolean and either `data` or `error`, followed by a newline.

Each connection carries one request and one response. Request lines are limited
to 64 KiB; an omitted `args` defaults to an empty object. Successful commands
return `{"ok":true}` and queries add `data`; failures return
`{"ok":false,"error":"..."}`. Playback and network operations can take time,
so clients should perform requests asynchronously and allow up to 120 seconds.

| Command | Arguments | Result or effect |
| --- | --- | --- |
| `status`, `now`, `queue` | none | Playback state, current track, or queue |
| `shutdown` | none | Cleanly stop the service after acknowledging the request; saves the current session |
| `play` | optional `video_id` | Resume, or replace the queue with the requested track |
| `pause`, `stop`, `next`, `prev` | none | Control playback; stop retains the queue |
| `play_index` | integer `index` | Play a zero-based position in the order returned by `queue` |
| `seek` | string `offset` | Absolute seconds or `mm:ss`; prefix seconds with `+` or `-` for a relative seek |
| `volume` | integer `volume` from 0 to 100 | Set volume |
| `shuffle` | boolean `enabled` | Enable or disable shuffle |
| `repeat` | `mode`: `off`, `one`, or `all` | Set repeat mode |
| `queue_add`, `queue_clear` | `video_id` for add | Append a track or clear the queue |
| `queue_set` | non-empty `tracks` array; optional zero-based `index` | Stop playback and replace the queue, staging the selected track without playing it |
| `queue_extend` | non-empty `tracks` array | Append a batch without interrupting playback |
| `queue_remove`, `queue_move` | `index` for remove; `from_index`, `to_index` for move | Remove or move a zero-based position in the displayed queue |
| `like`, `dislike`, `unlike` | none | Rate the current track |
| `library_songs`, `library_albums`, `library_artists`, `library_playlists` | optional positive `limit` or `null` | Return library entries; default limit is 25 |
| `album`, `artist` | string `id` | Return the selected item and its details |
| `playlist` | string `id`; optional positive `limit` or `null` | Return playlist details; default limit is 100, `null` requests all tracks |
| `search` | string `query`; optional `filter` and positive `limit` | Return search results; filter is `songs`, `videos`, `albums`, `artists`, or `playlists` |
| `playlist_create` | `title`; optional `description`, `privacy` | Return the new `playlist_id` |
| `playlist_edit` | `playlist_id`; one or more of `title`, `description`, `privacy_status` | Change playlist metadata |
| `playlist_delete` | `playlist_id` | Delete a playlist |
| `playlist_add` | `playlist_id`, array `video_ids`; optional boolean `duplicates` | Add tracks |
| `playlist_remove` | `playlist_id`, array `videos` | Remove occurrences; each video must have `videoId` and `setVideoId` |
| `home` | optional integer `limit` from 1 to 10 | Return personalized recommendation shelves without changing playback |
| `radio` | `video_id`; optional integer `limit` from 1 to 100 | Return recommended tracks for a seed without changing playback |

Playlist privacy values are `PRIVATE`, `PUBLIC`, and `UNLISTED`. Library and
detail responses use the structures returned by YouTube Music; playlist track
occurrence identifiers should be taken from the playlist response. `status`
includes `last_error` when a playback attempt fails asynchronously.
`queue_set` accepts track objects returned by album or playlist queries, or
objects already returned by `queue`. Each needs `videoId` or `video_id`.
Use `play` without arguments to start the selected track.
For large collections, send a first batch with `queue_set` and further batches
with `queue_extend`, keeping each request below the 64 KiB limit.

For concurrent clients, `queue` returns `entry_ids` parallel to `tracks` and an
`instance` identifier. An entry ID identifies one occurrence, even when a
track appears more than once. To avoid acting on an outdated row, `play_index`
and `queue_remove` accept `entry_id` and `instance` instead of `index`.
`queue_move` can additionally include `from_entry_id`, `to_entry_id`, and
`instance`; the move is rejected if either index now refers to another entry.
IDs are valid only for the returned server instance and are not persisted.

Graphical clients can request `events` with `after`, `instance`, and an
optional `timeout` (up to 30 seconds). The response contains the current
`instance` identifier and `revision`. When either differs from the client's
last response, fetch `status` and `queue` again. Send the returned values in
the next `events` request to wait for another change. An omitted instance
returns immediately, and a new instance identifier indicates a server restart.

The IPC API also covers authentication, configuration, history, statistics,
cache management, diagnostics, and Spotify import. See [API.md](API.md) for the
arguments and response fields.

## Build a standalone executable

From the checkout with the virtual environment active, install the
`binary` extra and run the build script.

```sh
python -m pip install '.[binary]'
python scripts/build_binary.py
```

Linux produces the standalone `dist/paraelio-backend` file and requires the
system `libmpv` library. Windows produces the inspectable `onedir` bundle
`dist\paraelio-backend\paraelio-backend.exe`; place the trusted x64
`libmpv-2.dll` in that directory. Both builds write a SHA-256 file manifest to
`dist/paraelio-backend-manifest.json` and do not publish artifacts or bundle
native dependencies automatically.

```sh
./dist/paraelio-backend --version
```

```powershell
.\dist\paraelio-backend\paraelio-backend.exe --version
```

Binary builds are native to their build host; no cross-compilation is
supported. Distribution still requires the dependency, license and clean-host
review described in `docs/windows-port/CI_CD_PLAN.md`.

## Live integration test

The live integration test is opt-in. It reads an existing auth file, uses an
isolated configuration and null audio output, and disables account history
sync. Use an authorized test account and point the variable at your existing
auth file (`$HOME/.config/muse-backend/auth.json` on Linux,
`%LOCALAPPDATA%\muse-backend\auth.json` on Windows). The test uses the native
IPC transport and does not copy real credentials into the repository.

```sh
python -m pip install -e '.[dev]'
PARAELIO_LIVE_AUTH_FILE="$HOME/.config/muse-backend/auth.json" python -m pytest tests/test_integration/test_live_backend.py
```

## License

Paraelio Backend is licensed under the [MIT License](LICENSE).
