# Pull Request Specifications

Feature IDs and delivery order follow the
[QuickMusic v1.0.0 roadmap](https://github.com/Caetanoag/quickmusic/blob/main/ROADMAP.md).

## PR 03 — Account Session Lifecycle

Branch `feature-account-session-lifecycle` from `main`.

PR title — `feat: manage account session lifecycle over IPC`

### Motivation and Scope

The existing authentication IPC can inspect, validate, and replace a browser
session. Add local logout and complete the status contract needed by
QuickMusic feature 04. Reuse the authentication service, its session
validation, and its transaction and renewal safeguards.

### Acceptance Criteria

- [ ] The documented IPC lets a client distinguish an absent session, an
  expired session, and network failure. Existing authentication responses
  remain compatible.
- [ ] A failed switch preserves the prior usable session. A successful
  switch associates the active client with the selected account.
- [ ] Local logout clears the saved sign-in and resets the cached client.
  In-flight renewal or playback work from the previous session cannot
  restore credentials or sync listening history to the new account.
- [ ] Tested replies and logs keep credential material private. Add
  regressions for expiry, network failure, failed switch, logout, and
  in-flight work. Update `API.md` and run relevant backend checks.

### Out of Scope

QuickMusic UI, simultaneous active accounts, and signing out of Google
in the browser.

### Verification Results

- The focused session, playback and IPC dispatch suite passed (301 tests).
- The full suite passed 1,363 tests and skipped two. Four tests failed and
  ten stopped during setup because the sandbox denied Unix socket binding
  for IPC and D-Bus.
- Ruff and the Git whitespace check passed. The tests used isolated XDG
  paths and a timer to wake the Python event loop when the sandbox denied
  writes to its notification socket.

## PR 10 — Discovery IPC

Branch `feature-discovery-ipc` from `main`.

PR title — `feat: expose home recommendations and track radio over IPC`

### Motivation and Scope

Expose the existing home recommendations and single-track radio services
for QuickMusic feature 11. Validate request limits and the track identifier
in the backend. Keep YouTube Music access and result handling behind IPC.

### Acceptance Criteria

- [ ] The documented queries return bounded personalized recommendations
  and radio tracks for a specified seed. Invalid input is rejected.
- [ ] Tests distinguish successful results, empty results, and failed
  lookups. Test that the queries preserve the queue and the existing
  autoplay flow.
- [ ] Document the commands, response shapes, and error behavior in
  `API.md`. Run relevant backend tests and checks.

### Out of Scope

Queue mutations, a dedicated mix endpoint, playlist radio, charts, and
QuickMusic UI.

### Verification Results

<!-- Record executed checks and unresolved limitations. -->

## PR 13 — Lyrics IPC

Branch `feature-lyrics-ipc` → `main`

Title `feat: expose current track lyrics over IPC`

### Motivation and dependencies

`YouTubeMusicService.get_lyrics` (the `get_lyrics` method in
`services/youtube_music.py`) can already request timed and plain lyrics.
`services/lrclib.py` can look up timed LRC by title, artist, and duration.
`backend_ipc.py` exposes playback position through `status` and `now`.
QuickMusic currently has no public lyrics contract.

### Scope

- Add an asynchronous `lyrics` request for the current playback. Use
  backend-owned track metadata and associate replies with the backend instance,
  track identity and playback generation, including replays of the same track.
  Add optional status fields if needed for this guard. Preserve existing
  response shapes for existing commands.
- Normalize timed results to ordered integer milliseconds and line text.
  Define a deterministic rule for duplicate timestamps. Ignore malformed
  entries and support common LRC timestamp variants and offsets.
- Prefer valid timed YouTube Music lyrics, then a confident LRCLIB timed match,
  then plain text. Use artist, title, duration and album when available.
  Avoid approximate version matching. Distinguish instrumental, unavailable,
  and transient error results when the providers supply enough information.
- Use timeouts, bounded in-memory caching and in-flight deduplication; isolate
  account-dependent results and discard work from old tracks or account
  generations. Send LRCLIB only the track metadata needed for the lookup and
  identify the client. Record attribution and provider usage requirements.
  Provider failures must leave playback responsive.
- Document arguments, results, identity and time units in `API.md`.

### Acceptance criteria

- [x] Fixtures cover provider precedence, LRC normalization, metadata match,
  plain text, missing and instrumental results, timeout and retry behavior.
- [x] Switching tracks or accounts while a request is in flight cannot return
  lyrics as current for the new playback. Playback commands still respond
  during provider delays.
- [x] Existing IPC consumers continue working. Run backend tests and Ruff.
- [x] Separately validate a timed track and a plain or unavailable track
  against real providers; record any provider or catalog limitations.

### Out of scope and verification

Word-level timing, lyric editing and persistent lyric storage are out of scope.
The backend suite passed with 1,387 tests and two skips, including real
Linux IPC and libmpv coverage. Ruff and the Git diff check passed. A live
LRCLIB lookup confirmed timed lyrics and an unavailable result. The
YouTube Music path was exercised with simulated responses.

## PR 15 — Authorized Downloads and Offline Playback

Branch `feature-authorized-offline-downloads` → `main`

Title `feat: manage authorized audio downloads and offline playback`

### Motivation and dependencies

`services/download.py` already stages downloads and publishes completed
files into the audio cache. The current downloader is tied to yt-dlp and
YouTube video IDs. The approved source requirement is explicit authorization
for download and offline playback. PR 14 precedes this PR in delivery order.
Persistent downloads and source-aware playback make this the largest backend
change in this plan. A single source and original file formats keep the first
version bounded.

### Scope

- Validate Wikimedia Commons as the initial source before implementing its
  adapter. The first user flow accepts a Commons audio file-page link. Resolve
  the canonical file and license through Commons metadata. Support a narrow,
  documented set of clearly licensed recordings, starting with CC0 and CC BY
  when authorship, source and license are unambiguous. Validate the recording
  and any applicable underlying work rights in the source review. Record title,
  creator, source, license and attribution in the library. Stop the source
  integration if representative files or the service terms do not support
  this flow.
- Accept only supported file-page URLs or provider IDs over IPC. Fetch media
  only from the provider's approved HTTPS hosts and validate each redirect,
  accepted audio type, file size, timeouts and storage limits. Use backend-owned
  destinations and IDs, without accepting filesystem paths from the client.
- Reuse the existing staging pattern where appropriate. Keep completed files
  and their catalog in managed persistent user data outside the cache. Publish
  completed files atomically, reconcile incomplete jobs after restart, and
  preserve existing audio cache behavior.
- Specify additive IPC operations for previewing a source, starting a transfer,
  listing jobs and saved tracks, cancelling, retrying, removing and playing a
  saved track. Use stable job and item IDs, bounded concurrency, deduplication,
  and pullable progress snapshots. Emit lifecycle changes through existing
  event notifications with bounded progress updates. Support unknown total
  size and actionable errors for connection loss, disk full and unsupported
  files.
- Pass completed local files to libmpv through the existing playback lifecycle.
  Persist a source-aware item ID, restore a saved track paused, and avoid
  remote history, radio or stream resolution for local files. Specify deletion
  behavior for an item currently playing and report missing files explicitly.
  Document the IPC and data paths in `API.md` and the user documentation.

### Acceptance criteria

- [x] Tests with a fake provider cover authorization metadata, host and URL
  validation, duplicate starts, progress, cancellation, retry, interrupted
  writes, restart reconciliation, removal and storage limits.
- [x] Cache clearing leaves saved music intact. An interrupted job cannot
  appear as playable. A completed item is playable after restarting with
  network access disabled, including through the packaged backend.
- [x] Validate the original-file and attribution flow on a representative
  Commons recording separately from automated tests. Run backend tests and
  Ruff. Test session restore and streaming regressions.

### Out of scope and verification

YouTube and YouTube Music extraction, importing arbitrary media URLs, playlist
batch downloads, transcoding, and cross-device synchronization are out of
scope. Provider selection is subject to the source validation above.
The backend suite passed with 1,398 tests and two skips. Ruff and the Git
diff check passed. A standalone build downloaded the original of Wikimedia
Commons' CC0 recording [Track 06 01.ogg](https://commons.wikimedia.org/wiki/File:Track_06_01.ogg),
including its creator and license. Clearing the cache preserved it. The
same binary played it after restart in a network namespace without network
access, restored its paused session, resumed playback, and removed it.

## PR 17 — Google OAuth and YouTube Playlist Reads

Branch `feature-google-oauth-playlists-api` → `main`

Title `feat: connect Google OAuth for read-only YouTube playlists`

### Motivation and dependencies

`services/auth.py` and `admin_ipc.py` handle the current browser-based
YouTube Music session. The legacy OAuth path constants in `config/paths.py`
have no Google OAuth flow wired to them. This PR adds the official Google
desktop flow for a distinct read-only YouTube Data API connection. PR 16
precedes this PR in delivery order.

### Scope

- Configure a Google Cloud development project, YouTube Data API v3, a
  Desktop app OAuth client and consent test users. Keep local client
  configuration out of Git. Document app ownership, consent and privacy
  requirements, testing limitations, and any required verification or quota
  approval before public enablement.
- Implement Authorization Code with PKCE S256 and state in the system browser.
  The backend owns the callback listener, bound to an ephemeral loopback port,
  with a short expiry, single-use state and cleanup after success, denial,
  cancel, timeout or shutdown. Allow one attempt at a time and reject callbacks
  for expired or superseded attempts. Request `youtube.readonly` for YouTube.
- Keep this connection and its tokens separate from browser-authenticated
  YouTube Music and legacy files. Store tokens only on the backend using
  protected per-user storage. If a file is used on Linux, use private
  directories and atomic writes with file mode 0600. Serialize refreshes and
  guard against a refresh restoring a disconnected account. Disconnect clears
  local tokens and playlist data; report remote revocation failure accurately.
  Never expose credentials, authorization codes or tokens via IPC or logs.
- Expose additive start, status, cancel, disconnect and paginated playlist
  read commands. Return only the authorization URL and opaque attempt
  identifiers needed by the UI. Use `playlists.list` with `mine=true` and
  `playlistItems.list` for selected playlists. Bound page size and retries,
  and handle expired authorization, quota limits, no channel, empty lists
  and unavailable items. Keep official API data scoped to the connection.
- Document the IPC contracts and setup, including what data and capabilities
  come from the official API.

### Acceptance criteria

- [x] Local callback and mocked HTTP tests cover grant, denial, wrong or
  replayed state, timeout, cancellation, restart, refresh, revocation and
  simultaneous credential changes.
- [x] Tests cover pagination, revoked or missing credentials, empty responses,
  quota failures, credential redaction and current auth regressions. Run
  backend tests and Ruff.
- [ ] With an authorized Google test account, read a user-owned playlist and
  its items, verify reconnect after restart and disconnect, and record gaps
  between Data API results and the YouTube Music library.

### Out of scope and verification

Playlist mutations, YouTube Music session replacement, official playback and
downloads are out of scope. Public enablement depends on applicable Google
requirements and the combined release validation in PR 18. The backend suite, Ruff, and the Git diff check passed. Tests exercised a
real loopback listener with simulated Google responses, including denial,
expiry, reconnect, refresh and disconnect races. Live Google consent and
playlist validation remain pending by request. The connection requires a
locally supplied Desktop OAuth client.

## Planning references for PRs 13–18

- [LRCLIB API](https://lrclib.net/docs)
- [Wikimedia Commons reuse and attribution](https://commons.wikimedia.org/wiki/Commons:Reusing_content_outside_Wikimedia/en)
- [YouTube API developer policies](https://developers.google.com/youtube/terms/developer-policies)
- [Google OAuth for Desktop apps](https://developers.google.com/identity/protocols/oauth2/native-app)
- [Google OAuth policies](https://developers.google.com/identity/protocols/oauth2/policies)
- [YouTube playlists.list](https://developers.google.com/youtube/data/reference/rest/v3/playlists/list)
- [YouTube playlistItems.list](https://developers.google.com/youtube/data/reference/rest/v3/playlistItems/list)
