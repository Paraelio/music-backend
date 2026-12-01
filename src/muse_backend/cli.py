"""Command-line entry point for muse-backend."""

from __future__ import annotations

import os

# mpv segfaults if LC_NUMERIC is not C. The actual locale is set via
# ctypes in player.py; this env var provides a hint for subprocesses.
os.environ["LC_NUMERIC"] = "C"

import json
import shlex
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any, NoReturn, cast

import click
import requests.exceptions

from muse_backend import __version__
from muse_backend.config.paths import (
    CACHE_DB,
    CACHE_DIR,
    CONFIG_DIR,
    CONFIG_FILE,
    CRASH_DIR,
    HISTORY_DB,
    LOG_FILE,
    PID_FILE,
    ensure_dirs,
)
from muse_backend.config.settings import get_settings
from muse_backend.ipc import get_running_pid, ipc_request, is_backend_running, try_claim_pid
from muse_backend.services.auth import (
    DEFAULT_ACCOUNT_PROBE_SLOTS,
    MAX_ACCOUNT_PROBE_SLOTS,
    AuthManager,
)
from muse_backend.utils.logging import install_excepthooks, setup_logging

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _json_output(data: Any, *, compact: bool = False) -> None:
    """Print *data* as JSON to stdout."""
    indent = None if compact else 2
    click.echo(json.dumps(data, indent=indent, default=str))


def _error(msg: str) -> NoReturn:
    """Print an error message to stderr and exit with code 1."""
    click.echo(f"Error: {msg}", err=True)
    sys.exit(1)


def _require_backend() -> None:
    """Exit with an error if the backend is not currently running."""
    if not is_backend_running():
        _error("muse-backend is not running. Launch with `muse-backend serve` first.")


def _ipc(command: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Send an IPC command; exit with a friendly message on failure."""
    try:
        return ipc_request(command, args)
    except (ConnectionRefusedError, FileNotFoundError, OSError):
        _error("Backend is not responding. Is muse-backend running?")


def _ipc_action(command: str, success: str, args: dict[str, Any] | None = None) -> None:
    """Run an IPC command and echo *success*, or exit on error."""
    _require_backend()
    resp = _ipc(command, args)
    if resp.get("ok"):
        click.echo(success)
    else:
        _error(resp.get("error", "unknown error"))


def _query_history(query: str, limit: int, error_label: str) -> list[dict]:
    """Run a parameterised history query, returning rows as dicts.

    Returns an empty list when the database file doesn't exist yet; exits
    via ``_error`` (labelled *error_label*) on any SQLite failure.
    """
    if not HISTORY_DB.exists():
        return []
    try:
        with sqlite3.connect(str(HISTORY_DB)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(query, (limit,)).fetchall()
            return [dict(row) for row in rows]
    except sqlite3.Error as exc:
        _error(f"Failed to read {error_label} database: {exc}")


def _require_auth() -> Path:
    """Return the auth file path, or exit if not authenticated."""
    yt_dlp = get_settings().yt_dlp
    auth = AuthManager(cookies_file=yt_dlp.cookies_file, cookie_browser=yt_dlp.cookie_browser)
    if not auth.is_authenticated():
        _error("Not authenticated. Run `muse-backend setup` to configure YouTube Music credentials.")
    return auth.auth_file


def _apply_ca_bundle(settings: Any) -> None:
    from muse_backend.services.yt_dlp_options import normalize_cafile

    ca_bundle = normalize_cafile(settings.yt_dlp.ca_bundle)
    if ca_bundle:
        os.environ.setdefault("SSL_CERT_FILE", ca_bundle)
        os.environ.setdefault("REQUESTS_CA_BUNDLE", ca_bundle)


# ---------------------------------------------------------------------------
# Main group
# ---------------------------------------------------------------------------


@click.group(invoke_without_command=True)
@click.version_option(version=__version__, prog_name="muse-backend")
@click.option(
    "--json",
    "compact_json",
    is_flag=True,
    hidden=True,
    help="Compact JSON output (no indentation).",
)
@click.option(
    "--debug",
    is_flag=True,
    default=False,
    help="Enable verbose DEBUG logging to ~/.config/muse-backend/logs/muse-backend.log",
)
@click.pass_context
def main(ctx: click.Context, compact_json: bool, debug: bool) -> None:
    """muse-backend -- a YouTube Music player."""
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())
        return

    ctx.ensure_object(dict)
    ctx.obj["compact"] = compact_json
    if ctx.invoked_subcommand == "serve":
        return
    ensure_dirs()
    settings = get_settings()

    # Apply corporate CA bundle if configured (e.g. Zscaler SSL inspection).
    # SSL_CERT_FILE is read by Python's ssl module (used by yt-dlp);
    # REQUESTS_CA_BUNDLE is read by the requests library (used by ytmusicapi).
    # Use setdefault so user-supplied env vars take precedence.
    _apply_ca_bundle(settings)

    if debug and ctx.invoked_subcommand is not None:
        # Subcommands don't get file logging (multi-process safety),
        # but with --debug we still want to see something. Stderr is OK
        # here since subcommands don't take over the screen.
        import logging as _logging

        _logging.basicConfig(level=_logging.DEBUG, format="%(levelname)s: %(message)s")


@main.command()
@click.pass_context
def serve(ctx: click.Context) -> None:
    """Run the backend in the foreground."""
    import asyncio

    from muse_backend.ipc import remove_pid
    from muse_backend.server import run_server

    ensure_dirs()
    existing_pid = try_claim_pid()
    if existing_pid is not None:
        _error(f"muse-backend is already running (PID {existing_pid}; PID file: {PID_FILE})")
    try:
        settings = get_settings()
        _apply_ca_bundle(settings)
        setup_logging(
            level="DEBUG"
            if ctx.parent and ctx.parent.params.get("debug")
            else settings.logging.level,
            log_file=LOG_FILE,
            max_bytes=settings.logging.max_bytes,
            backup_count=settings.logging.backup_count,
        )
        install_excepthooks(crash_dir=CRASH_DIR, keep=settings.logging.keep_crashes)
        asyncio.run(run_server(settings))
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        _error(f"Backend failed: {exc}")
    finally:
        remove_pid()


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------


@main.command()
@click.option("--manual", is_flag=True, help="Skip browser detection, paste headers manually.")
@click.option(
    "--browser",
    type=str,
    default=None,
    help="Extract cookies from a specific browser (chrome, firefox, brave, edge, etc.).",
)
@click.option(
    "--slots",
    type=click.IntRange(min=1, max=MAX_ACCOUNT_PROBE_SLOTS),
    default=DEFAULT_ACCOUNT_PROBE_SLOTS,
    show_default=True,
    help="Number of Google account slots to probe in multi-account sessions.",
)
def setup(manual: bool, browser: str | None, slots: int = DEFAULT_ACCOUNT_PROBE_SLOTS) -> None:
    """Interactive authentication wizard for YouTube Music."""
    yt_dlp = get_settings().yt_dlp
    auth = AuthManager(cookies_file=yt_dlp.cookies_file, cookie_browser=yt_dlp.cookie_browser)

    running = get_running_pid()
    if running is not None:
        click.echo(
            f"muse-backend is running (PID {running}). Restart it after setup to use the new sign-in."
        )

    if auth.is_authenticated():
        click.echo("Existing authentication found.")
        if not click.confirm("Do you want to re-authenticate?", default=False):
            click.echo("Setup cancelled.")
            return

    success = auth.setup_interactive(manual=manual, browser=browser, slots=slots)
    if not success:
        _error("Authentication setup failed.")

    click.echo("\nValidating credentials...")
    try:
        if auth.validate():
            click.echo("Authentication is valid. You're all set!")
        else:
            click.echo(
                "Warning: Could not validate authentication. "
                "Try `muse-backend serve` anyway — cookies were saved and may still work.\n"
                "If it doesn't work, run `muse-backend setup --manual` to paste headers directly.",
                err=True,
            )
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
        click.echo(
            "Warning: Could not reach YouTube Music servers to validate.\n"
            "Your credentials were saved but could not be verified. "
            "They may still work — try `muse-backend serve`.",
            err=True,
        )


# ---------------------------------------------------------------------------
# Playback controls
# ---------------------------------------------------------------------------


@main.command()
@click.argument("video_id", required=False)
def play(video_id: str | None) -> None:
    """Resume playback, or replace the queue and play VIDEO_ID."""
    args = {"video_id": video_id} if video_id is not None else None
    _ipc_action("play", f"Playing {video_id}." if video_id else "Resumed.", args)


@main.command()
@click.argument("level", type=click.IntRange(0, 100))
def volume(level: int) -> None:
    """Set playback volume from 0 to 100."""
    _ipc_action("volume", f"Volume set to {level}.", {"volume": level})


@main.command()
@click.argument("state", type=click.Choice(["on", "off"]))
def shuffle(state: str) -> None:
    """Enable or disable shuffle."""
    _ipc_action("shuffle", f"Shuffle {state}.", {"enabled": state == "on"})


@main.command()
@click.argument("mode", type=click.Choice(["off", "one", "all"]))
def repeat(mode: str) -> None:
    """Set the repeat mode."""
    _ipc_action("repeat", f"Repeat {mode}.", {"mode": mode})


@main.command("request")
@click.argument("command")
@click.argument("arguments", default="{}")
@click.pass_context
def request_command(ctx: click.Context, command: str, arguments: str) -> None:
    """Send COMMAND and a JSON object of ARGUMENTS to the backend."""
    try:
        args = json.loads(arguments)
    except ValueError as exc:
        _error(f"Invalid JSON arguments: {exc}")
    if not isinstance(args, dict):
        _error("Arguments must be a JSON object.")
    _require_backend()
    response = _ipc(command, args)
    if not response.get("ok"):
        _error(response.get("error", "unknown error"))
    _json_output(response.get("data"), compact=ctx.obj.get("compact", False))


@main.command()
def pause() -> None:
    """Pause playback."""
    _ipc_action("pause", "Paused.")


@main.command()
def stop() -> None:
    """Stop playback without clearing the queue."""
    _ipc_action("stop", "Stopped.")


@main.command("next")
def next_track() -> None:
    """Skip to the next track."""
    _ipc_action("next", "Skipped to next.")


@main.command("prev")
def prev_track() -> None:
    """Go back to the previous track."""
    _ipc_action("prev", "Went to previous.")


@main.command()
@click.argument("offset")
def seek(offset: str) -> None:
    """Seek within the current track.

    OFFSET can be relative ("+10", "-10" for seconds) or absolute ("1:30").
    """
    _ipc_action("seek", f"Seeked to {offset}.", {"offset": offset})


# ---------------------------------------------------------------------------
# Now playing / status
# ---------------------------------------------------------------------------


@main.command()
@click.pass_context
def now(ctx: click.Context) -> None:
    """Show current track info (JSON)."""
    _require_backend()
    resp = _ipc("now")
    if resp.get("ok"):
        compact = ctx.obj.get("compact", False)
        _json_output(resp.get("data"), compact=compact)
    else:
        _error(resp.get("error", "unknown error"))


@main.command()
@click.pass_context
def status(ctx: click.Context) -> None:
    """Show player status (JSON)."""
    _require_backend()
    resp = _ipc("status")
    if resp.get("ok"):
        compact = ctx.obj.get("compact", False)
        _json_output(resp.get("data"), compact=compact)
    else:
        _error(resp.get("error", "unknown error"))


@main.command()
def like() -> None:
    """Like the current track."""
    _ipc_action("like", "Liked current track.")


@main.command()
def dislike() -> None:
    """Dislike the current track."""
    _ipc_action("dislike", "Disliked current track.")


@main.command()
def unlike() -> None:
    """Remove like/dislike from the current track."""
    _ipc_action("unlike", "Removed like/dislike from current track.")


# ---------------------------------------------------------------------------
# Search (standalone)
# ---------------------------------------------------------------------------


@main.command()
@click.argument("query", nargs=-1, required=True)
@click.option(
    "--filter",
    "-f",
    "filter_type",
    type=click.Choice(["songs", "albums", "artists", "playlists", "videos"], case_sensitive=False),
    default=None,
    help="Filter results by type.",
)
@click.option(
    "--limit", "-l", type=int, default=20, show_default=True, help="Maximum number of results."
)
@click.option("--json", "compact_json", is_flag=True, help="Compact JSON output.")
def search(query: tuple[str, ...], filter_type: str | None, limit: int, compact_json: bool) -> None:
    """Search YouTube Music and print results as JSON."""
    _require_auth()
    search_query = " ".join(query)

    settings = get_settings()
    auth = AuthManager(
        cookies_file=settings.yt_dlp.cookies_file,
        cookie_browser=settings.yt_dlp.cookie_browser,
    )
    try:
        music = auth.create_youtube_music_client(user=settings.general.brand_account_id or None)
        # click.Choice guarantees one of ytmusicapi's accepted filter literals
        results = music.search(search_query, filter=cast("Any", filter_type), limit=limit)
    except Exception as exc:
        _error(f"Search failed: {exc}")

    _json_output(results, compact=compact_json)


# ---------------------------------------------------------------------------
# Queue group
# ---------------------------------------------------------------------------


@main.group(invoke_without_command=True)
@click.pass_context
def queue(ctx: click.Context) -> None:
    """Show or manage the play queue."""
    if ctx.invoked_subcommand is None:
        _require_backend()
        resp = _ipc("queue")
        if resp.get("ok"):
            compact = ctx.obj.get("compact", False)
            _json_output(resp.get("data"), compact=compact)
        else:
            _error(resp.get("error", "unknown error"))


@queue.command("add")
@click.argument("video_id")
def queue_add(video_id: str) -> None:
    """Add a track to the queue by VIDEO_ID."""
    _ipc_action("queue_add", f"Added {video_id} to queue.", {"video_id": video_id})


@queue.command("clear")
def queue_clear() -> None:
    """Clear the play queue."""
    _ipc_action("queue_clear", "Queue cleared.")


# ---------------------------------------------------------------------------
# History group (standalone)
# ---------------------------------------------------------------------------


@main.group(invoke_without_command=True)
@click.option(
    "--limit", "-l", type=int, default=50, show_default=True, help="Number of history entries."
)
@click.option("--json", "compact_json", is_flag=True, help="Compact JSON output.")
@click.pass_context
def history(ctx: click.Context, limit: int, compact_json: bool) -> None:
    """Show recent play history (JSON)."""
    if ctx.invoked_subcommand is not None:
        return

    data = _query_history(
        "SELECT * FROM play_history ORDER BY played_at DESC LIMIT ?", limit, "history"
    )
    _json_output(data, compact=compact_json)


@history.command("search")
@click.option(
    "--limit",
    "-l",
    type=int,
    default=50,
    show_default=True,
    help="Number of search history entries.",
)
@click.option("--json", "compact_json", is_flag=True, help="Compact JSON output.")
def history_search(limit: int, compact_json: bool) -> None:
    """Show recent search history (JSON)."""
    data = _query_history(
        "SELECT * FROM search_history ORDER BY last_searched DESC LIMIT ?",
        limit,
        "search history",
    )
    _json_output(data, compact=compact_json)


# ---------------------------------------------------------------------------
# Stats (standalone)
# ---------------------------------------------------------------------------


@main.command()
@click.option("--json", "compact_json", is_flag=True, help="Compact JSON output.")
def stats(compact_json: bool) -> None:
    """Show listening statistics (JSON)."""
    if not HISTORY_DB.exists():
        _json_output(
            {"total_plays": 0, "total_seconds": 0, "unique_tracks": 0}, compact=compact_json
        )
        return

    data: dict[str, Any] = {
        "total_plays": 0,
        "total_seconds": 0,
        "unique_tracks": 0,
        "top_tracks": [],
    }
    try:
        with sqlite3.connect(str(HISTORY_DB)) as conn:
            total_plays = conn.execute("SELECT COUNT(*) FROM play_history").fetchone()[0]
            total_seconds = conn.execute(
                "SELECT COALESCE(SUM(listened_seconds), 0) FROM play_history"
            ).fetchone()[0]
            unique_tracks = conn.execute(
                "SELECT COUNT(DISTINCT video_id) FROM play_history"
            ).fetchone()[0]
            top_tracks = conn.execute(
                "SELECT video_id, title, artist, COUNT(*) as play_count "
                "FROM play_history GROUP BY video_id ORDER BY play_count DESC LIMIT 10"
            ).fetchall()

            data = {
                "total_plays": total_plays,
                "total_seconds": total_seconds,
                "unique_tracks": unique_tracks,
                "top_tracks": [
                    {"video_id": r[0], "title": r[1], "artist": r[2], "play_count": r[3]}
                    for r in top_tracks
                ],
            }
    except sqlite3.Error as exc:
        _error(f"Failed to read history database: {exc}")

    _json_output(data, compact=compact_json)


# ---------------------------------------------------------------------------
# Cache group (standalone)
# ---------------------------------------------------------------------------


@main.group(invoke_without_command=True)
@click.pass_context
def cache(ctx: click.Context) -> None:
    """Manage the audio cache."""
    if ctx.invoked_subcommand is None:
        ctx.invoke(cache_status)


@cache.command("status")
@click.option("--json", "compact_json", is_flag=True, help="Compact JSON output.")
def cache_status(compact_json: bool) -> None:
    """Show cache size and statistics."""
    from muse_backend.utils.formatting import format_size

    total_bytes = 0
    file_count = 0

    if CACHE_DIR.exists():
        for f in CACHE_DIR.iterdir():
            if f.is_file():
                total_bytes += f.stat().st_size
                file_count += 1

    db_size = 0
    if CACHE_DB.exists():
        db_size = CACHE_DB.stat().st_size

    data: dict[str, Any] = {
        "cache_dir": str(CACHE_DIR),
        "file_count": file_count,
        "total_bytes": total_bytes,
        "total_human": format_size(total_bytes),
        "db_size_bytes": db_size,
        "db_size_human": format_size(db_size),
    }

    if compact_json:
        _json_output(data, compact=True)
    else:
        click.echo(f"Cache directory: {CACHE_DIR}")
        click.echo(f"Cached files:    {file_count}")
        click.echo(f"Total size:      {format_size(total_bytes)}")
        click.echo(f"Database size:   {format_size(db_size)}")


@cache.command("clear")
@click.confirmation_option(prompt="Are you sure you want to clear the audio cache?")
def cache_clear() -> None:
    """Clear the audio cache."""
    removed = 0

    if CACHE_DIR.exists():
        for f in CACHE_DIR.iterdir():
            if f.is_file():
                f.unlink()
                removed += 1

    if CACHE_DB.exists():
        CACHE_DB.unlink()

    click.echo(f"Cleared {removed} cached file(s).")


# ---------------------------------------------------------------------------
# Diagnostics (standalone)
# ---------------------------------------------------------------------------


@main.command()
def doctor() -> None:
    """Print diagnostics suitable for pasting into a GitHub issue."""
    from muse_backend.utils.doctor import gather_diagnostics

    click.echo(gather_diagnostics())


# ---------------------------------------------------------------------------
# Config (standalone)
# ---------------------------------------------------------------------------


@main.command("import")
@click.argument("spotify_url")
def import_playlist(spotify_url: str) -> None:
    """Import a public Spotify playlist into YouTube Music.

    SPOTIFY_URL is the full URL of a public Spotify playlist
    (e.g. https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M).
    """
    auth_path = _require_auth()

    from muse_backend.services.spotify_import import run_import

    run_import(spotify_url, auth_path)


@main.command()
def config() -> None:
    """Open the config directory in your editor.

    Uses $EDITOR if set, otherwise falls back to xdg-open.
    """
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)

    # Ensure a default config exists.
    if not CONFIG_FILE.exists():
        from muse_backend.config.settings import Settings

        Settings().save(CONFIG_FILE)

    editor = os.environ.get("EDITOR")
    if editor:
        target = str(CONFIG_FILE)
    elif sys.platform == "win32":
        os.startfile(str(CONFIG_FILE))
        return
    else:
        editor = shutil.which("xdg-open")
        target = str(CONFIG_DIR)
        if editor is None:
            _error(f"No $EDITOR set and xdg-open not found. Open manually: {CONFIG_DIR}")

    try:
        # shlex.split so EDITOR values with args ("code -w", "emacs -nw")
        # don't end up as a single bogus executable name. shlex.split
        # raises ValueError on unbalanced quotes — route that through
        # _error so a typo'd EDITOR doesn't crash the CLI.
        subprocess.run([*shlex.split(editor), target], check=True)
    except (subprocess.CalledProcessError, FileNotFoundError, ValueError) as exc:
        _error(f"Failed to open editor: {exc}")


# ---------------------------------------------------------------------------
# Play music by index
# ---------------------------------------------------------------------------


@main.command("play-index")
@click.argument("index", type=int)
def play_index(index: int) -> None:
    """Play the track at zero-based INDEX in the current queue.

    INDEX follows the playback order shown by `muse-backend queue`, including shuffle.
    Requires a running backend.
    """
    _ipc_action("play_index", f"Playing track at index {index}.", {"index": index})
