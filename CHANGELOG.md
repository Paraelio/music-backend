# Changelog

## [Unreleased]

### Added

- Native x86_64 Windows port targeting Windows 10/11 alongside Linux. Windows uses a
  `%LOCALAPPDATA%\muse-backend` profile with private DACLs, a per-profile
  lifetime lock instead of PID probing, authenticated named-pipe IPC, trusted
  x64 libmpv discovery, and clean shutdown from console control events or the
  new authenticated `shutdown` command. Windows Server CI has exercised
  packaging, private-file handling, named-pipe IPC and sign-in rollback.
  Windows 10/11 desktop qualification remains open; see
  [the validation ledger](docs/windows-port/PROGRESS.md).
- Build an inspectable Windows `onedir` bundle at
  `dist\paraelio-backend\paraelio-backend.exe`, in addition to the existing
  Linux `onefile` executable. Both builds write a SHA-256 file manifest and do
  not publish artifacts or approve native licenses automatically.

- Download original audio from Wikimedia Commons when the recording carries
  explicit CC0 or CC BY licensing and creator attribution. Preview the license
  before saving, track and retry transfers, and play completed items without
  network access. Saved recordings are independent of the streaming cache.

- Expose lyrics for the current recording over IPC. Clients can display timed
  lines or plain text with source attribution. Playback and account identities
  let clients discard responses that arrive after a track or account change.

- Run `paraelio-backend serve` as a foreground YouTube Music service. The
  [local IPC API](API.md) covers playback, queue editing, search, library and
  playlist management, and notifications for playback and queue changes.
- Play a zero-based queue position with `paraelio-backend play-index`. IPC
  clients can replace the queue, append tracks in batches, and use entry IDs
  to distinguish duplicate tracks and reject stale queue operations.
- Control the foreground service with Linux MPRIS media controls. The
  service records local listening history and supports optional Last.fm
  scrobbling and Discord Rich Presence.
- IPC clients can check sign-in, select and verify a browser account, update
  configuration, and access history, statistics, cache controls, and
  diagnostics. They can also preview matches for a public Spotify playlist
  or album before importing the selected tracks into a private YouTube Music
  playlist.
- Provide read-only `home` and `radio` IPC commands for personalized
  recommendations and track radio, with bounded result limits and explicit
  empty and error responses.
- Setup can use a configured browser for cookie extraction and renewal.
  It checks ten account slots by default and supports up to 30 with
  `paraelio-backend setup --slots`.
- Build a standalone Linux executable with `python scripts/build_binary.py`
  after installing the `binary` extra. The executable is written to
  `dist/paraelio-backend` and requires the system `libmpv` library.

### Changed

- Require Python 3.11 or newer and make the D-Bus dependency Linux-only.
  MPRIS remains a Linux integration and is not constructed on Windows.
- Resolve profiles per platform: XDG paths and the Unix socket remain stable
  on Linux, while Windows uses `%LOCALAPPDATA%\muse-backend` and a derived
  named pipe. A legacy roaming profile is detected, never migrated implicitly.
- Rename the service and executable to `paraelio-backend` and the Python
  module to `paraelio_backend`. Existing accounts, settings, sessions, history,
  cached and downloaded audio use the original XDG profile in place.
  IPC clients and media controls continue to use the existing endpoints.
  Ancient `ytm-player` directories still require a manual transfer.
- Rename the former history sync setting to
  `[playback] sync_history_to_youtube_music` when reusing an older
  configuration. A configuration with only the old key leaves sync disabled.
- Sessions restore paused with the saved position and shuffle order. A track
  removed from the queue can keep playing, and the backend can save its
  position for the next session.
- With autoplay enabled and repeat off, recommendations are fetched
  when the last track starts, including in shuffle mode. Suggestions are
  added as they arrive, and queued tracks take priority at track end.

### Fixed

- Keep Spotify matching usable without the optional `rich` progress package,
  and fail optional Discord, Last.fm and Spotify integrations cleanly when
  their packages are absent instead of breaking core imports.
- Tolerate transient Windows sharing violations during sign-in, session,
  settings, shuffle, offline, cache and log replacement with bounded retries.
  Avoid overwriting case-distinct cache entries.
- Preserve JavaScript runtime paths containing spaces, require an absolute
  trusted FFmpeg before conversion, and reject relative CA bundle paths.
- Use the album cover for album tracks whose own `thumbnails` field is
  missing or empty, so clients show artwork in album listings and in the
  playback queue. Tracks with their own thumbnail keep it, and no extra API
  request is made per track.
- Cancel pending radio lookups on pause, stop, or queue clear so late results
  cannot repopulate the queue or start playback after those actions.
- Report asynchronous load failures in playback status, preserve the current
  track when a replacement fails to resolve, and report `Stopped` over MPRIS
  when playback ends.
- Honor requested search and library limits, and allow clients to request all
  playlist tracks with `limit: null`.
- Wait until a stream is available before passing its URL to mpv when
  yt-dlp reports a future availability time.
- Include the translation catalogs in the standalone binary so the YouTube
  Music client can initialize from a packaged installation.
- Improve browser sign-in on Linux through Chromium keyring retries and
  Zen profile discovery. Prepare saved browser headers consistently for
  account requests and Spotify imports, and reject incomplete manual sign-in
  headers before replacing an existing session.
- Read LibreWolf profiles from the nested `librewolf/librewolf` XDG directory
  used by current packages, including Flatpak installations, so signed-in
  accounts are found.

### Removed

- The optional Google Desktop OAuth connection and its read-only YouTube
  Data API playlist commands. Playlists remain available through the
  authenticated YouTube Music session.
- The previous terminal interface and its interface-only settings. Use the
  CLI or a separate frontend.
- Legacy AUR and Nix packaging. WSL, Cygwin, installers and public release
  infrastructure remain out of scope.

## Previous releases

The original `ytm-player` notes for v2.1.0 and earlier are preserved in Git.
To read them, run `git show v2.1.0:CHANGELOG.md`.
