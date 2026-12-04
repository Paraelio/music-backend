# Frontend IPC API

This document describes the current local protocol implemented by
`muse-backend`. It is usable from Qt or any language with Unix domain sockets
and JSON. The backend has no HTTP endpoint and does not provide a
graphical interface. The supported platform is Linux.

## Lifecycle and connection

Start `muse-backend serve` in the foreground. You can authenticate from a
client using `auth_setup` or from the terminal using `muse-backend setup`. Only one server instance can run for the same configuration.
`Ctrl+C` and `SIGTERM` request a clean shutdown. Configuration and authentication
use the `muse-backend` directory. A restored session is staged in the paused
state; it plays only after a command.

On Linux connect to the Unix domain socket:

- `$XDG_RUNTIME_DIR/muse-backend.sock` when `XDG_RUNTIME_DIR` is set.
- Otherwise `$XDG_CONFIG_HOME/muse-backend/muse-backend.sock`, or
  `~/.config/muse-backend/muse-backend.sock` when `XDG_CONFIG_HOME` is unset.

The socket is restricted to the current user.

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
not a versioned error-code enum. Authentication commands may also include an
optional, stable `code` field described under
[Authentication](#authentication-configuration-and-local-data); clients must
treat it as absent on older backends. A network timeout can return `request timed
out`; playlist and rating operations can return values such as `timeout`,
`auth_expired`, `network`, `server_error`, `rejected`, or `duplicate` as the
error string. On a mutation timeout the remote service may have applied the
change: refresh the data before retrying. An error does not imply that every
local state change was rolled back; refresh state after a failed control action.
Transport failure and malformed/incomplete responses must be handled separately.

`muse-backend request COMMAND '{"key":"value"}'` is a CLI convenience for
testing protocol commands. It is not necessary to spawn a process per command
in a frontend. Starting the process and stopping it with a signal are lifecycle
operations. The remaining CLI capabilities have IPC equivalents below.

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
| `lyrics_playback` | Optional playback identity for lyrics, or `null` when unsupported for the current track. |
| `volume` | Integer from 0 to 100. |
| `repeat` | `off`, `one`, or `all`. |
| `shuffle` | Boolean. |
| `queue_length` | Number of queue entries. A currently playing track can be outside the queue. |
| `last_error` | `null` or an object with `video_id`, `reason`, and `message`; asynchronous playback failures can appear here after a successful command reply. |

`now` returns the playback fields through `lyrics_playback`, or `data: null`
when there is no current or staged track. It does not include the extra status
fields. Track objects commonly contain `video_id`, `title`, `artist`,
`artists`, `album`, `album_id`, `duration`, `thumbnail_url`, `is_video`,
`likeStatus`, and `setVideoId`. Some fields may be absent or null, especially
for client-supplied tracks. Treat additional fields as optional and retain
unknown fields when forwarding track objects.

## Lyrics

`lyrics` takes a `playback` object copied from the latest `status` or `now`
response's `lyrics_playback` field. Older servers may omit this field. The
object contains the server `instance`, `video_id`, playback `generation`
and `account_generation`. Treat it as opaque and compare it with the latest
playback identity before rendering the result.

```json
{"command":"lyrics","args":{"playback":{"instance":"server-id","video_id":"example","generation":3,"account_generation":0}}}
```

Successful responses include the playback identity and one of these `data.kind`
values:

| Kind | Additional fields |
| --- | --- |
| `timed` | `source`, `lines` of `{start_ms, text}` in ascending order. Integer milliseconds are relative to the start of the track. An empty line clears the highlight. The first nonempty line wins at a duplicate timestamp. |
| `plain` | `source`, multiline `text`. |
| `instrumental` | `source` when a provider identifies the track as instrumental. |
| `unavailable` | No acceptable lyrics were found for the recording. |
| `error` | A retryable provider or capacity failure and a short `message`. |
| `stale` | Playback or account changed before the result was available. `playback` contains the latest identity or `null`. Refresh status before retrying. |

Timed YouTube Music lyrics have priority, followed by timed LRCLIB lyrics and
plain text. LRCLIB receives the track title, artist, duration, and album when
known. The backend checks the recording metadata before accepting a match and
caches results in memory for up to five minutes per account generation.
Clients should display the provided attribution.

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

## Discovery

These commands read recommendations for the active account and leave the
playback queue and autoplay unchanged.

| Command | Arguments | Success `data` |
| --- | --- | --- |
| `home` | optional integer `limit` from 1 to 10, default 3 | Array of shelves with a `title` string and a `contents` array of up to 20 YouTube Music items per shelf. |
| `radio` | non-empty YouTube `video_id`, optional integer `limit` from 1 to 100, default 25 | Array of normalized playback track objects. |

Home items vary by type. Use `videoId` for tracks, `playlistId` for
playlists, and `browseId` for albums and artists. Some returned items may
have no supported playback or browsing action. A successful empty result
is `{"ok":true,"data":[]}`. A service failure returns `ok:false` with an
error message.

```json
{"command":"home","args":{"limit":3}}
{"command":"radio","args":{"video_id":"VIDEO_ID","limit":25}}
```

## Offline downloads

Downloads save original audio from eligible Wikimedia Commons file pages.
The service accepts explicitly licensed, attributed CC0 and CC BY recordings
identified as the uploader's own work. The preview shows the creator, source
page and license. Saving is an explicit action and retains the original file
and its attribution. Transferred bytes are checked against the Commons
checksum.

| Command | Arguments | Result |
| --- | --- | --- |
| `download_preview` | `url` (HTTPS Commons file page) | A preview with opaque `id`, `title`, `artist`, `source_url`, `license`, `license_url`, and byte `size`. |
| `download_start` | Preview `id` | The recording's job or completed item. The preview is valid for five minutes. Starting the same recording again returns its existing state. |
| `download_list` | None | `jobs`, completed `tracks`, and `storage_limit` in bytes. |
| `download_cancel` | Job `id` | Latest state. An active transfer stops after its current network read. |
| `download_retry` | Job `id` | Restart a failed or cancelled download from the beginning. |
| `download_remove` | Item `id` | Remove a saved recording or finished job. Stop playback or cancel an active transfer first. |
| `download_play` | Item `id` | Play a completed local file. The current queue is retained, with the recording added if needed. |

Job records add `state` (`queued`, `downloading`, `cancelled`, `failed`,
or `complete`), byte counts `received` and `total` (which can be
`null`), and a human-readable `error` or `null`. Use normal `events`
notifications to refresh the list. Local recordings use opaque `local:`
track IDs and have no YouTube Music rating or lyrics lookup.

Managed audio and metadata are stored under
`$XDG_DATA_HOME/muse-backend/downloads` (default
`~/.local/share/muse-backend/downloads`). Streaming cache clearing leaves
these files intact. The library limits audio to 100 MiB per file and 2 GiB
in total. Interrupted transfers are recoverable on restart. The last
successfully loaded offline track can resume through the same paused
session restore as a streaming track.

## Authentication, configuration, and local data

These commands are available as soon as the socket is live. Commands that
access the YouTube Music account require valid credentials.

| Command | Arguments | Success `data` |
| --- | --- | --- |
| `auth_status` | optional boolean `verify`, default false | `configured` indicates a browser cookie is present in the auth file. `valid` is true or false when verification reaches a conclusion, or null otherwise. With `verify: true`, the response also includes `status`. Always includes `browsers`, the browser identifiers accepted by this backend. |
| `auth_accounts` | `method`: `browser` or `cookies_file`, optional `browser`, optional `slots` (1–30, default 10), optional boolean `diagnostics` | Without `diagnostics`, a list of available accounts with `slot`, `name`, `handle`, and nullable `channel_id`. With `diagnostics: true`, `{"accounts": [...], "outcome": ...}`. Existing credentials are unchanged. |
| `auth_setup` | string `method`, plus the fields below | `{"configured":true,"valid":true}` |
| `auth_logout` | `confirm: true` | `{"configured":false,"valid":null}`. Repeating logout returns the same result. |
| `config_get` | none | `path` and `settings`, an object keyed by TOML section. Authentication files are separate. Last.fm keys, session key and password hash are omitted. |
| `config_update` | non-empty `settings` object keyed by TOML section | `{"restart_required":true}`. Fields specified in the request are updated and validated before saving. Unknown sections/fields and incorrect value types are rejected. |
| `history` | optional positive integer `limit`, default 50 | Array of local play history rows, newest first. |
| `history_search` | optional positive integer `limit`, default 50 | Array of local search history rows, newest first. Successful IPC searches are recorded when the history service is available. |
| `stats` | none | `total_plays`, `total_seconds`, `unique_tracks`, and `top_tracks`. Top tracks contain `video_id`, `title`, `artist`, and `play_count`. |
| `cache_status` | none | `cache_dir`, `file_count`, `total_bytes`, `total_human`, `db_size_bytes`, and `db_size_human`. |
| `cache_clear` | `confirm: true` | `{"removed_files":0}` with the actual number of indexed files removed from the cache directory. The database remains open and usable. |
| `doctor` | none | `report`, the diagnostics text for the running server. Review it before sharing. |

With `verify: true`, `auth_status` returns one of the following results.
The default request still performs no network request.

| `status` | `configured` | `valid` | Meaning |
| --- | --- | --- | --- |
| `absent` | false | null | No saved sign-in. |
| `valid` | true | true | YouTube Music confirmed the saved credentials. |
| `expired` | true | false | YouTube Music rejected the saved credentials or returned a signed-out account. |
| `network_error` | true | null | The connection failed or verification timed out. Retry verification when connectivity returns. |
| `verification_error` | true | null | YouTube Music returned an error or an unexpected response. |

`browsers` lists the identifiers accepted by this backend so a frontend can
keep its menu aligned. Compare it with the list below and fall back to your own
static list when the field is absent.

`auth_accounts` with `diagnostics: true` reports one of these outcomes:

| `outcome` | Meaning |
| --- | --- |
| `ok` | Accounts were found. |
| `no_accounts` | Cookies were readable but no YouTube Music account was found. |
| `no_session` | The browser profile exists but has no signed-in YouTube session. |
| `extraction_failed` | The browser profile or cookie store could not be read. |
| `configuration_error` | The selected cookie file is not configured or is unusable. |

`auth_setup` failures may include one of these `code` values, with a generic
`error` string that never contains cookies, tokens or account details:
`unsupported_browser`, `extraction_failed`, `configuration_error`,
`no_session`, `no_accounts`, `channel_mismatch`, `verification_failed`,
`save_failed`, and `setup_failed`. Older backends omit `code`; handle that as
an unspecified failure.

`auth_setup` accepts:

- `method: "browser"` with `browser` (or the configured browser) and optional
  zero-based account `slot` from 0 to 29. The default slot is 0. Browsers are
  `helium`, `chrome`, `chromium`, `brave`, `firefox`, `librewolf`, `zen`, `edge`,
  `vivaldi`, and `opera`.
- `method: "cookies_file"` with optional `slot`. It uses the Netscape cookie
  file selected in `[yt_dlp] cookies_file` in the running configuration.
- `method: "headers"` with a `headers` string containing the browser request
  headers. Keep this input out of frontend logs and telemetry.

To present an account picker, call `auth_accounts` first and pass the selected
`slot` and, when available, `channel_id` to `auth_setup`. Setup checks that
the slot still refers to that channel before saving.

Setup requires `replace: true` if credentials are already configured. It
verifies the account before saving and reloads the backend's YouTube Music
client on success. A failed verification or write keeps the previous
session. Browser extraction and verification can take time.

`auth_logout` removes the backend's saved sign-in, account record and
generated stream cookie file. Browser sign-in, configured external cookie
files, and local settings, queue and listening history are preserved.
After logout or successful setup, pending work tied to the previous session
is discarded. An HTTP request already sent to the previous account may
still complete there. Both commands notify clients polling `events`.

Configuration edits are persisted to disk for the next process start. A config
update rewrites the recognized settings, so TOML comments and unknown keys
are not preserved.

With `playback.autoplay` enabled (the default) and repeat off, the backend
starts looking up YouTube Music recommendations when the last track in the
current playback order starts. This includes shuffled queues. New tracks are
appended as soon as they arrive, while the current track keeps playing.
Clients waiting on `events` can then refresh the queue. At the end of the
track, queued tracks take priority. If the queue still has no successor, the
backend uses the ongoing lookup or tries once more if the early lookup already
finished without adding recommendations.

```json
{"command":"auth_setup","args":{"method":"browser","browser":"firefox","slot":0}}
{"command":"config_update","args":{"settings":{"playback":{"autoplay":false}}}}
{"command":"cache_clear","args":{"confirm":true}}
```

## Google connection and YouTube playlists

Google OAuth is an optional connection to the official YouTube Data API v3
using read-only permission. It is independent of the YouTube Music playback
session. Enable the YouTube Data API in a development Google Cloud project,
configure user consent, and create a **Desktop app** OAuth client. Save its
downloaded Desktop JSON as
`$XDG_CONFIG_HOME/muse-backend/google_oauth_client.json` (default
`~/.config/muse-backend/google_oauth_client.json`) with permissions `0600`.
For an external app in Testing, add authorized test users. Testing refresh
tokens for this scope expire after seven days. Public distribution can
require scope verification and published privacy information. Keep separate
development and production configurations and follow
[Google's OAuth policies](https://developers.google.com/identity/protocols/oauth2/policies).

| Command | Arguments | Result |
| --- | --- | --- |
| `google_status` | None | Connection state and any active attempt ID. |
| `google_start` | None | Connection status plus the `authorization_url` for the system browser. Only one consent attempt can run at a time. |
| `google_cancel` | `attempt_id` from start | Ends the identified attempt and returns current status. |
| `google_disconnect` | None | Removes local Google tokens and returns status with `revoked`: `true`, `false` if the remote request failed, or `null` if no token was present. |
| `google_playlists` | Optional `page_size` (1–50, default 25), `page_token` | Playlists owned by the connected YouTube account. |
| `google_playlist_items` | `playlist_id`, optional `page_size` and `page_token` | The selected YouTube playlist's items. |

Status includes a `state`, human-readable `message`, `attempt_id` or
`null`, and a connection `generation` scoped to the backend instance.
States are `unconfigured`, `disconnected`, `awaiting_browser`,
`exchanging`, `connected`, `denied`, `timed_out`, `cancelled`, `expired`,
and `error`. Poll status following `events` or on a bounded timer. Open
only the Google consent URL in the system browser. The callback uses an
ephemeral loopback port, a single-use state, and PKCE S256.

Playlist responses include `items` and an optional `next_page_token`.
Playlists have `id` and `title`. Individual playlist items additionally
have `video_id` (which may be `null`) and `unavailable`. These endpoints
offer read-only browsing of official YouTube data. Personalized YouTube
Music views and playlists unsupported by the official API remain separate.

Access and refresh tokens are stored in the backend's private configuration
directory with mode `0600` and never returned through IPC. Disconnect the
account to remove the local grant. A rejected refresh token requires a
new connection.

## Spotify import

1. Call `spotify_preview` with a public Spotify playlist or album `url`.
   It requires the `spotify` extra and returns `data.title` and `data.tracks`
   in source order. Each track includes `source`, `match` (`exact`,
   `multiple`, or `none`), `candidates` from YouTube Music, and
   `selected_video_id` (string or null). This operation creates no playlist.
2. Let the user review candidates, skip unmatched tracks, and choose a title.
   Send `spotify_import` with the non-empty `title`, a non-empty `video_ids`
   array in the desired order, and optional `description`. The server
   creates a private YouTube Music playlist and returns `data.playlist_id`.
   Refresh the library before retrying if the result of the mutation is unknown.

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

In Qt, use `QLocalSocket` to connect to the Unix socket path. Accumulate bytes until the newline, then parse one JSON response and
close that socket. Give each concurrent request its own socket, keep long polls
off the GUI thread, and deliver updates to UI objects on their owning thread.
Do not assume a single `readyRead` signal contains the entire response. Handle
connection errors, timeout, malformed responses, and backend restarts explicitly.
