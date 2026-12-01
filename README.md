# muse-backend

Local YouTube Music playback service controlled through a command line or a
newline-delimited JSON protocol. Linux is the primary supported platform.
See [API.md](API.md) for the complete frontend protocol reference and
[DEVELOPMENT.md](DEVELOPMENT.md) for architecture and operations. Agent
instructions are in [AGENTS.md](AGENTS.md).

Install Python 3.10 or later and the system `libmpv` library, then run:

```sh
python -m pip install .
muse-backend setup
muse-backend serve
```

The service runs in the foreground and exits on Ctrl+C or SIGTERM. Configuration
and cache data are stored in the `muse-backend` directories.
When `[playback] autoplay` is enabled (the default), reaching the end of the
queue fetches radio recommendations. Set it to `false` in `config.toml` to
stop at the end of the queue.
Listening history sync is controlled by `[playback] sync_history_to_youtube_music`
and defaults to `true`. If reusing a configuration from an earlier version,
update the former history sync setting to this name to preserve its value. If
an unrecognized history sync setting is present and the new one is absent,
sync is disabled until the new setting is configured.

In another terminal, run `muse-backend --help` to list commands. For example:

```sh
muse-backend play VIDEO_ID
muse-backend pause
muse-backend status
muse-backend request library_albums '{"limit": 25}'
```

On Unix, clients connect to `muse-backend.sock` in `XDG_RUNTIME_DIR`, or to
`muse-backend.sock` in the configuration directory when `XDG_RUNTIME_DIR` is unset.
Send one UTF-8 JSON object per connection followed by a newline, for example
`{"command":"status","args":{}}`. The response is one JSON object with an
`ok` boolean and either `data` or `error`, followed by a newline. The socket
is restricted to the current user.

Each connection carries one request and one response. Request lines are limited
to 64 KiB; an omitted `args` defaults to an empty object. Successful commands
return `{"ok":true}` and queries add `data`; failures return
`{"ok":false,"error":"..."}`. Playback and network operations can take time,
so clients should perform requests asynchronously and allow up to 120 seconds.
On Windows, connect to `127.0.0.1` using the port in `ipc_port` under the
configuration directory and include the string from `ipc_token` as the
top-level `token` field in every request.

| Command | Arguments | Result or effect |
| --- | --- | --- |
| `status`, `now`, `queue` | none | Playback state, current track, or queue |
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

To build an executable for the current operating system:

```sh
python -m pip install '.[binary]'
python scripts/build_binary.py
```

The executable is written to `dist/muse-backend` (with an `.exe` suffix on
Windows). Linux MPRIS is enabled through the existing configuration.

The live integration test is opt-in. It reads an existing auth file, uses an
isolated configuration and null audio output, and disables account history sync:

```sh
MUSE_LIVE_AUTH_FILE="$HOME/.config/muse-backend/auth.json" python -m pytest tests/test_integration/test_live_backend.py
```
