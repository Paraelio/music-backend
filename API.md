# Frontend IPC API

This document describes the current local protocol implemented by
`muse-backend`. It is usable from Qt or any language with Unix domain sockets
or TCP sockets and JSON. The backend has no HTTP endpoint and does not provide a
graphical interface. Linux is the primary validated platform.

## Lifecycle and connection

Authenticate once with `muse-backend setup`, then start `muse-backend serve` in
the foreground. Only one server instance can run for the same configuration.
`Ctrl+C` and `SIGTERM` request a clean shutdown. Configuration and authentication
use the `muse-backend` directory. Existing data from the former application is
copied on first use when the new directory does not exist; the originals remain.
Stop any previous backend before migration. A restored session is staged in the
paused state; it plays only after a command.

On Linux and macOS connect to the Unix domain socket:

- `$XDG_RUNTIME_DIR/muse-backend.sock` when `XDG_RUNTIME_DIR` is set.
- Otherwise `$XDG_CONFIG_HOME/muse-backend/muse-backend.sock`, or
  `~/.config/muse-backend/muse-backend.sock` when `XDG_CONFIG_HOME` is unset.

The socket is restricted to the current user. On Windows connect to
`127.0.0.1` using the decimal port in `%APPDATA%/muse-backend/ipc_port` and add
the string in `%APPDATA%/muse-backend/ipc_token` as the top-level `token` in
every request. If `APPDATA` is unset, the configuration base is
`~/AppData/Roaming`. Treat the token and authentication files as secrets. The
Windows transport exists but has not received the same real-process validation
as Linux.

Each connection carries **one request and one response**. Encode one JSON
object as UTF-8 and append a newline (`\n`). Read until the response newline;
the server closes the connection. Open a separate connection for each request,
including each long poll. `args` may be omitted and then defaults to `{}`.
Request lines are limited to 64 KiB. The server allows five seconds to receive
the request line; playback and network requests may take substantially longer,
so clients should use asynchronous I/O and allow up to 120 seconds for a reply.

```json
{"command":"status","args":{}}
```

A successful action returns `{"ok":true}`. A successful query returns
`{"ok":true,"data":...}`. Failure returns
`{"ok":false,"error":"description"}`. `error` is a human-readable string,
not a versioned error-code enum. A network timeout can return `request timed
out`; playlist and rating operations can return values such as `timeout`,
`auth_expired`, `network`, `server_error`, `rejected`, or `duplicate` as the
error string. On a mutation timeout the remote service may have applied the
change: refresh the data before retrying. An error does not imply that every
local state change was rolled back; refresh state after a failed control action.
Transport failure and malformed/incomplete responses must be handled separately.

`muse-backend request COMMAND '{"key":"value"}'` is a CLI convenience for
testing protocol commands. It is not necessary to spawn a process per command
in a frontend. Authentication setup, configuration editing, local history,
statistics, and cache management have CLI commands but no corresponding IPC
commands in the protocol described here.

## Playback state

`status` takes no arguments and returns the following `data` object:

```json
{"track":{"video_id":"example","title":"Song","artist":"Artist","duration":180},"position":12.5,"duration":180.0,"is_playing":true,"is_paused":false,"volume":80,"repeat":"off","shuffle":false,"queue_length":3,"last_error":null}
```

| Field | Meaning |
| --- | --- |
| `track` | Track object or `null` when no track is loaded or staged. |
| `position`, `duration` | Seconds as numbers; unknown duration is `0`. |
| `is_playing`, `is_paused` | Booleans; both can be false when stopped. A restored staged track is paused. |
| `volume` | Integer from 0 to 100. |
| `repeat` | `off`, `one`, or `all`. |
| `shuffle` | Boolean. |
| `queue_length` | Number of queue entries. A currently playing track can be outside the queue. |
| `last_error` | `null` or an object with `video_id`, `reason`, and `message`; asynchronous playback failures can appear here after a successful command reply. |

`now` returns the same playback fields through `is_paused`, or `data: null`
when there is no current or staged track. It does not include the extra status
fields. Track objects commonly contain `video_id`, `title`, `artist`,
`artists`, `album`, `album_id`, `duration`, `thumbnail_url`, `is_video`,
`likeStatus`, and `setVideoId`. Some fields may be absent or null, especially
for client-supplied tracks. Treat additional fields as optional and retain
unknown fields when forwarding track objects.

## Playback commands

All commands below return `{"ok":true}` on success.

| Command | Arguments | Behavior |
| --- | --- | --- |
| `play` | optional non-empty string `video_id` | Without an ID, resume or load the staged/current queue track. With an ID, resolve it, replace the queue, and play it. An empty queue without an ID is an error. |
| `pause` | none | Pause playback and cancel pending playback requests. |
| `stop` | none | Stop playback and discard the staged resume position; retain the queue. |
| `next`, `prev` | none | Navigate in visible queue order, respecting repeat. |
| `play_index` | integer `index`, or integer `entry_id` with `instance` | Select and play a queue occurrence; indices are zero-based in the order returned by `queue`. |
| `seek` | string `offset` | Absolute seconds such as `"90"` or time such as `"1:30"`; signed single-number offsets such as `"+10"` and `"-5"` are relative seconds. |
| `volume` | integer `volume` in `0..100` | Set volume. |
| `shuffle` | boolean `enabled` | Enable or disable shuffle. |
| `repeat` | string `mode`: `off`, `one`, or `all` | Set repeat mode. |
| `like`, `dislike`, `unlike` | none | Rate the current track, or the selected queue track if applicable. |

Examples:

```json
{"command":"play","args":{"video_id":"VIDEO_ID"}}
{"command":"seek","args":{"offset":"+10"}}
{"command":"volume","args":{"volume":65}}
{"command":"repeat","args":{"mode":"all"}}
```

## Queue

`queue` takes no arguments. `tracks` and `entry_ids` are parallel arrays in
visible playback order; the example shows one occurrence:

```json
{"ok":true,"data":{"tracks":[{"video_id":"example","title":"Song"}],"entry_ids":[1],"instance":"INSTANCE_ID","current_index":0,"length":1,"repeat":"off","shuffle":false}}
```

`current_index` is `-1` when no queue occurrence is current, including when the
playing occurrence was removed. Each entry ID identifies an occurrence, not a
video ID: duplicate tracks have distinct IDs. IDs are valid only for the
returned `instance` and are not persisted across server restarts.

| Command | Arguments | Behavior |
| --- | --- | --- |
| `queue_add` | non-empty string `video_id` | Resolve and append one track. |
| `queue_set` | non-empty array `tracks`; optional integer `index`, default `0` | Stop playback, replace the queue, and stage the selected input track without playing it. The index is into the input array. |
| `queue_extend` | non-empty array `tracks` | Append tracks without stopping playback. |
| `queue_clear` | none | Clear the queue. Active audio continues; a staged queue selection is cleared. |
| `queue_remove` | integer `index`, or integer `entry_id` and `instance` | Remove one occurrence. Removing active audio does not stop it. |
| `queue_move` | integer `from_index`, integer `to_index`; optionally both integer `from_entry_id`, `to_entry_id` and string `instance` | Move an occurrence. With IDs, reject a stale view rather than moving the wrong entries. |

For `queue_set` and `queue_extend`, each track must be an object with a
non-empty `videoId` or `video_id`. Raw YouTube Music track objects containing
`videoId` are normalized; objects containing only `video_id` are retained.
If supplied, `title`, `artist`, `album`, and `thumbnail_url` must be strings or
null, and `duration` must be a non-negative finite number or null. Large queues
should be split into a `queue_set` followed by `queue_extend` batches below the
request size limit. `queue_set` validates the complete batch before replacing
the queue.

For concurrent clients, obtain `entry_ids` and `instance` from the same queue
response and prefer guarded operations:

```json
{"command":"play_index","args":{"entry_id":1,"instance":"INSTANCE_ID"}}
{"command":"queue_remove","args":{"entry_id":1,"instance":"INSTANCE_ID"}}
{"command":"queue_move","args":{"from_index":0,"to_index":1,"from_entry_id":1,"to_entry_id":2,"instance":"INSTANCE_ID"}}
```

On an instance or queue mismatch, fetch `queue` again before retrying.

## Search, library, and playlists

Query results come from YouTube Music through `ytmusicapi`; their nested
structures and optional fields vary by result type and upstream response. They
are not all normalized track objects. Treat examples as illustrative, not as
fixed schemas. `limit: null` requests all available items where stated and may
be slow.

| Command | Arguments | `data` |
| --- | --- | --- |
| `search` | non-empty `query`; optional `filter` in `songs`, `videos`, `albums`, `artists`, `playlists`, or null; optional positive integer `limit`, default 20 | Array of search results. |
| `library_songs`, `library_albums`, `library_artists`, `library_playlists` | optional positive integer `limit` or null, default 25 | Array of library entries. `library_artists` uses subscriptions. |
| `album`, `artist` | non-empty string `id` | Object returned by the corresponding YouTube Music lookup. |
| `playlist` | non-empty string `id`; optional positive integer `limit` or null, default 100 | Playlist object, including its `tracks` when supplied by the service. |

`search` does not accept a null limit. Album, artist, and playlist IDs are
service identifiers from search/library results; they are not interchangeable
with video IDs.

| Command | Arguments | Success `data` |
| --- | --- | --- |
| `playlist_create` | non-empty `title`; optional string `description` default `""`; optional `privacy` default `PRIVATE` | `{"playlist_id":"..."}` |
| `playlist_edit` | non-empty `playlist_id`; at least one string field `title`, `description`, or `privacy_status` | `{"result":"success"}` |
| `playlist_delete` | non-empty `playlist_id` | `{"result":"success"}` |
| `playlist_add` | non-empty `playlist_id`; non-empty array of non-empty string `video_ids`; optional boolean `duplicates` default false | `{"result":"success"}` |
| `playlist_remove` | non-empty `playlist_id`; non-empty `videos` array whose objects each have non-empty `videoId` and `setVideoId` | `{"result":"success"}` |

Privacy values are `PRIVATE`, `PUBLIC`, and `UNLISTED`. The create parameter is
named `privacy`; the edit parameter is named `privacy_status`. Obtain each
`setVideoId` from the playlist response to remove a particular occurrence.

```json
{"command":"search","args":{"query":"artist name","filter":"artists","limit":10}}
{"command":"playlist_create","args":{"title":"Favorites","privacy":"PRIVATE"}}
{"command":"playlist_add","args":{"playlist_id":"PLAYLIST_ID","video_ids":["VIDEO_ID"]}}
{"command":"playlist_remove","args":{"playlist_id":"PLAYLIST_ID","videos":[{"videoId":"VIDEO_ID","setVideoId":"OCCURRENCE_ID"}]}}
```

## Change notifications and frontend synchronization

`events` is a long poll, not a stream of event payloads. Arguments are:

- `after`: non-negative integer revision, default `0`.
- `instance`: string from a previous response or null/omitted.
- `timeout`: number from `0` to `30` seconds, default `25`.

```json
{"command":"events","args":{"after":12,"instance":"INSTANCE_ID","timeout":25}}
```

The reply is `{"ok":true,"data":{"instance":"INSTANCE_ID","revision":13}}`.
If the instance differs or the supplied revision is not the current one, the
reply is immediate. Otherwise it waits until a change or timeout. A timeout is
a successful reply and can return the same revision. Revisions are change
signals, not individual event IDs or a replayable history. Multiple changes can
be coalesced, and player position updates can produce frequent notifications.

For initialization and reconnection:

1. Request `events` without an instance to obtain a baseline instance and
   revision. Fetch `status` and `queue` on separate connections.
2. Long-poll `events` using the baseline. If its instance or revision differs,
   refresh the relevant snapshots, keep the returned instance/revision, and
   repeat. A change during a snapshot fetch will make the next poll return
   immediately. If it times out unchanged, simply poll again.
3. On a new instance, discard cached occurrence IDs and obtain fresh snapshots.
   On disconnect or server shutdown, reconnect with backoff; do not assume
   that a command whose reply was lost did or did not take effect.

Snapshots are separate requests and are not an atomic transaction. The event
revision tells clients to refresh; it does not make several snapshots atomic.
Playback commands can be superseded by newer commands, and notifications can
arrive before the originating request completes.

In Qt, `QLocalSocket` can connect to the Unix socket path; use `QTcpSocket` on
Windows. Accumulate bytes until the newline, then parse one JSON response and
close that socket. Give each concurrent request its own socket, keep long polls
off the GUI thread, and deliver updates to UI objects on their owning thread.
Do not assume a single `readyRead` signal contains the entire response. Handle
connection errors, timeout, malformed responses, and backend restarts explicitly.
