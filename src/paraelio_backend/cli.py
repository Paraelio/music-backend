"""Command-line entry point for paraelio-backend."""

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

from paraelio_backend import __version__, instance
from paraelio_backend.config.paths import (
    CONFIG_DIR,
    CONFIG_FILE,
    CRASH_DIR,
    LOG_FILE,
    PID_FILE,
    ensure_dirs,
)
from paraelio_backend.config.settings import get_settings
from paraelio_backend.ipc import get_running_pid, ipc_request, is_backend_running
from paraelio_backend.local_operations import cache_status as read_cache_status
from paraelio_backend.local_operations import clear_cache, read_history, read_stats
from paraelio_backend.services.auth import (
    DEFAULT_ACCOUNT_PROBE_SLOTS,
    MAX_ACCOUNT_PROBE_SLOTS,
    AuthManager,
)
from paraelio_backend.utils.logging import install_excepthooks, setup_logging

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
        _error("paraelio-backend is not running. Launch with `paraelio-backend serve` first.")


def _ipc(command: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Send an IPC command; exit with a friendly message on failure."""
    try:
        return ipc_request(command, args)
    except (ConnectionRefusedError, FileNotFoundError, OSError):
        _error("Backend is not responding. Is paraelio-backend running?")


def _ipc_action(command: str, success: str, args: dict[str, Any] | None = None) -> None:
    """Run an IPC command and echo *success*, or exit on error."""
    _require_backend()
    resp = _ipc(command, args)
    if resp.get("ok"):
        click.echo(success)
    else:
        _error(resp.get("error", "unknown error"))


def _query_history(command: str, limit: int) -> list[dict]:
    try:
        return read_history(command, limit)
    except (sqlite3.Error, ValueError) as exc:
        _error(f"Failed to read history: {exc}")


def _require_auth() -> Path:
    """Return the auth file path, or exit if not authenticated."""
    yt_dlp = get_settings().yt_dlp
    auth = AuthManager(cookies_file=yt_dlp.cookies_file, cookie_browser=yt_dlp.cookie_browser)
    if not auth.is_authenticated():
        _error("Not authenticated. Run `paraelio-backend setup` to configure YouTube Music credentials.")
    return auth.auth_file


def _apply_ca_bundle(settings: Any) -> None:
    from paraelio_backend.services.yt_dlp_options import normalize_cafile

    ca_bundle = normalize_cafile(settings.yt_dlp.ca_bundle)
    if ca_bundle:
        os.environ.setdefault("SSL_CERT_FILE", ca_bundle)
        os.environ.setdefault("REQUESTS_CA_BUNDLE", ca_bundle)


# ---------------------------------------------------------------------------
# Main group
# ---------------------------------------------------------------------------

_LEGACY_PID_MARKER = "--compat-muse_backend"
_LEGACY_EXECUTABLE = "muse-backend"


@click.group(invoke_without_command=True)
@click.version_option(
    version=__version__,
    prog_name=_LEGACY_EXECUTABLE if Path(sys.argv[0]).name == _LEGACY_EXECUTABLE else "paraelio-backend",
)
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
    help="Enable verbose DEBUG logging to the backend log file.",
)
@click.pass_context
def main(ctx: click.Context, compact_json: bool, debug: bool) -> None:
    """paraelio-backend -- a YouTube Music player."""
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


def run() -> None:
    """Enter the CLI from a real executable or Python module."""
    args = sys.argv[1:]
    if args and args[-1] == _LEGACY_PID_MARKER:
        args.pop()
    main(args, obj={"process_entry": True})


@main.command()
@click.pass_context
def serve(ctx: click.Context) -> None:
    """Run the backend in the foreground."""
    import asyncio

    from paraelio_backend.server import run_server

    if (
        sys.platform == "linux"
        and ctx.obj.get("process_entry")
        and sys.argv[-1] != _LEGACY_PID_MARKER
        and Path(sys.argv[0]).name != _LEGACY_EXECUTABLE
    ):
        # The old PID guard checks /proc for its name. Preserve the same
        # process and PID so an older executable cannot evict our claim. The
        # marker is meaningless on Windows, where ownership is a held lock.
        argv = sys.argv if getattr(sys, "frozen", False) else sys.orig_argv
        os.execv(sys.executable, [*argv, _LEGACY_PID_MARKER])

    ensure_dirs()
    existing_pid = instance.acquire()
    if existing_pid is not None:
        if existing_pid:
            _error(
                f"paraelio-backend is already running (PID {existing_pid}; PID file: {PID_FILE})"
            )
        _error("paraelio-backend is already running for this profile")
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
        instance.release()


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
        identity = f"PID {running}" if running else "unknown PID"
        click.echo(
            f"paraelio-backend is running ({identity}). "
            "Restart it after setup to use the new sign-in."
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
                "Try `paraelio-backend serve` anyway — cookies were saved and may still work.\n"
                "If it doesn't work, run `paraelio-backend setup --manual` to paste headers directly.",
                err=True,
            )
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
        click.echo(
            "Warning: Could not reach YouTube Music servers to validate.\n"
            "Your credentials were saved but could not be verified. "
            "They may still work — try `paraelio-backend serve`.",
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


@main.command()
def shutdown() -> None:
    """Shut down the backend service cleanly."""
    _ipc_action("shutdown", "Backend stopped.")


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

    data = _query_history("history", limit)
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
    data = _query_history("history_search", limit)
    _json_output(data, compact=compact_json)


# ---------------------------------------------------------------------------
# Stats (standalone)
# ---------------------------------------------------------------------------


@main.command()
@click.option("--json", "compact_json", is_flag=True, help="Compact JSON output.")
def stats(compact_json: bool) -> None:
    """Show listening statistics (JSON)."""
    try:
        data = read_stats()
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
    if is_backend_running():
        response = _ipc("cache_status")
        if not response.get("ok"):
            _error(response.get("error", "Cache status failed."))
        data = response["data"]
    else:
        try:
            data = read_cache_status(get_settings().cache_dir)
        except OSError as exc:
            _error(f"Failed to read cache status: {exc}")

    if compact_json:
        _json_output(data, compact=True)
    else:
        click.echo(f"Cache directory: {data['cache_dir']}")
        click.echo(f"Cached files:    {data['file_count']}")
        click.echo(f"Total size:      {data['total_human']}")
        click.echo(f"Database size:   {data['db_size_human']}")


@cache.command("clear")
@click.confirmation_option(prompt="Are you sure you want to clear the audio cache?")
def cache_clear() -> None:
    """Clear the audio cache."""
    if is_backend_running():
        response = _ipc("cache_clear", {"confirm": True})
        if not response.get("ok"):
            _error(response.get("error", "Cache clear failed."))
        removed = response["data"]["removed_files"]
    else:
        import asyncio

        try:
            removed = asyncio.run(clear_cache(get_settings().cache_dir))
        except (OSError, sqlite3.Error) as exc:
            _error(f"Failed to clear cache: {exc}")

    click.echo(f"Cleared {removed} cached file(s).")


# ---------------------------------------------------------------------------
# Diagnostics (standalone)
# ---------------------------------------------------------------------------


@main.command()
def doctor() -> None:
    """Print diagnostics suitable for pasting into a GitHub issue."""
    from paraelio_backend.utils.doctor import gather_diagnostics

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

    from paraelio_backend.services.spotify_import import run_import

    run_import(spotify_url, auth_path)


def _split_editor_command(editor: str) -> list[str]:
    """Split an EDITOR value into executable and arguments for this OS.

    POSIX uses shell-like shlex rules. Windows uses the native
    ``CommandLineToArgvW`` parser so quoted absolute paths survive; if the API
    is unavailable, a non-POSIX shlex fallback strips surrounding quotes.
    """
    if sys.platform != "win32":
        return shlex.split(editor)
    try:
        import ctypes
        from ctypes import wintypes

        command_line_to_argv = ctypes.windll.shell32.CommandLineToArgvW  # type: ignore[attr-defined]
        command_line_to_argv.argtypes = [
            wintypes.LPCWSTR,
            ctypes.POINTER(ctypes.c_int),
        ]
        command_line_to_argv.restype = ctypes.POINTER(wintypes.LPWSTR)
        argc = ctypes.c_int()
        argv = command_line_to_argv(editor, ctypes.byref(argc))
        if not argv:
            raise OSError("CommandLineToArgvW failed")
        try:
            return [argv[index] for index in range(argc.value)]
        finally:
            ctypes.windll.kernel32.LocalFree(argv)  # type: ignore[attr-defined]
    except (AttributeError, OSError, ValueError):
        return [token.strip('"') for token in shlex.split(editor, posix=False)]


@main.command()
def config() -> None:
    """Open the config file in $EDITOR, or the config directory.

    Linux falls back to xdg-open; Windows uses the shell's default action
    (Explorer) when no editor is configured.
    """
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)

    # Ensure a default config exists.
    if not CONFIG_FILE.exists():
        from paraelio_backend.config.settings import Settings

        Settings().save(CONFIG_FILE)

    editor = os.environ.get("EDITOR")
    try:
        if editor:
            command = [*_split_editor_command(editor), str(CONFIG_FILE)]
        elif sys.platform == "win32":
            startfile = getattr(os, "startfile", None)
            if startfile is None:
                _error(f"No $EDITOR set. Open manually: {CONFIG_DIR}")
            startfile(str(CONFIG_DIR))
            return
        else:
            opener = shutil.which("xdg-open")
            if opener is None:
                _error(
                    f"No $EDITOR set and xdg-open not found. Open manually: {CONFIG_DIR}"
                )
            command = [opener, str(CONFIG_DIR)]
        subprocess.run(command, check=True)
    except (subprocess.CalledProcessError, FileNotFoundError, OSError, ValueError) as exc:
        _error(f"Failed to open editor: {exc}")


# ---------------------------------------------------------------------------
# Play music by index
# ---------------------------------------------------------------------------


@main.command("play-index")
@click.argument("index", type=int)
def play_index(index: int) -> None:
    """Play the track at zero-based INDEX in the current queue.

    INDEX follows the playback order shown by `paraelio-backend queue`, including shuffle.
    Requires a running backend.
    """
    _ipc_action("play_index", f"Playing track at index {index}.", {"index": index})
