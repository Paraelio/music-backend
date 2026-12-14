# Compatibility and traceability

Source prefix: `src/paraelio_backend/` except repository files and tests.
Each record joins its **WIN** task in the [plan](IMPLEMENTATION_PLAN.md)
for complexity, dependencies, restrictions, tests and rollback, and its
[ADR](ARCHITECTURE.md) for alternatives and rationale. Confidence refers
to the diagnosis, not successful Windows execution.

**C** = Compatible for the stated mechanism only; **A** = Adaptation required;
**R** = Replacement required on Windows; **U** = Unverified. H/M = high/medium
confidence. A pure Python wheel alone does not earn C.

| ID | Component, symbol and reference | Class/confidence | Cause → Windows impact and proposed action | Linux behavior at risk | ADR / task |
|---|---|---|---|---|---|
| CMP-01 | `pyproject.toml:11,30` requires-python / yt-dlp | A/H | 3.10 below extractor floor; resolve installation policy | Declared Python floor | 02 WIN-002 |
| CMP-02 | `pyproject.toml:43,50` dbus-fast, secretstorage | A/H | Unconditional D-Bus dependency; use Linux marker like secretstorage | Desktop install | 01 WIN-003 |
| CMP-03 | `config/paths.py:17–38` CONFIG_DIR, CACHE_DB, OFFLINE_DIR | A/H | XDG defaults miss local and historical profiles; resolve roots | Legacy XDG data | 03 WIN-004 |
| CMP-04 | `config/paths.py:62–79` secure_chmod, ensure_dirs | R/H | Mode bits do not isolate users; private DACL | POSIX modes | 03 WIN-005 |
| CMP-05 | `services/auth.py:346–358` _open_lock_file | R/H | fchmod absent, no-follow fallback insufficient; protected handle | Lock path security | 03 WIN-006 |
| CMP-06 | `services/auth.py:363–447` _try_os_lock, _SessionLock | R/H | fcntl unavailable; byte-range lock | Reader/writer deadline | 04 WIN-006 |
| CMP-07 | `services/auth.py:272–296,475–522,1740–1757` _atomic_write, file_signature, backup | U/M | Hard links, sharing and identity need NTFS failure tests | Generation rollback | 04 WIN-007 |
| CMP-08 | `ipc.py:109–286` _is_pid_alive, _cmdline_of, try_claim_pid | R/H | kill may terminate target; no procfs; use ownership lock | Stale PID races | 04 WIN-008 |
| CMP-09 | `cli.py:181–189` serve | A/H | execv marker assumes Linux PID continuity; gate it | Old launcher guard | 04 WIN-008 |
| CMP-10 | `ipc.py:329–358` IPCServer.start/stop | R/H | asyncio Unix listener unavailable; private local adapter | Socket ACL and cleanup | 05 WIN-010 |
| CMP-11 | `ipc.py:455–494` ipc_request, _ipc_exchange | R/H | AF_UNIX and half-close assumptions; native client | CLI errors and EOF | 05 WIN-010 |
| CMP-12 | `ipc.py:360–447` _client_connected | C/H | UTF-8 JSON and validation independent of socket type; share | Early reply and limits | 05 WIN-009 |
| CMP-13 | `server.py:117–163` run_server | R/H | No loop signal handlers; add cooperative stop | Flush and paused restore | 06 WIN-011 |
| CMP-14 | `server.py:106–109`, `services/mpris.py:315–341` MPRISService | A/H | Linux bus irrelevant; skip construction on Windows | Media controls | 01 WIN-003 |
| CMP-15 | `services/player.py:27–80` _find_brew_libmpv, mpv import | A/H | .so lookup cannot package DLL; verify binding discovery | Soft import and Brew | 07 WIN-012 |
| CMP-16 | `services/player.py:160` Player._init_mpv | R/H | libc.so.6 fallback invalid; validate portable locale | Decimal parsing | 07 WIN-012 |
| CMP-17 | `services/auth.py:86–239` _extract_browser_jar, _patch_yt_dlp_browsers | A/H | XDG/desktop paths; scope patches to Linux | Keyring and profiles | 01 WIN-013 |
| CMP-18 | `services/auth.py:1169–1268`, `admin_ipc.py:86–183` AuthManager, auth_setup | U/M | Browser access varies; verify supported methods and errors | Account identity | 03 WIN-013 |
| CMP-19 | `session.py:117–121`, `config/settings.py:221–244`, `services/shuffle_prefs.py:77` saves | U/M | Open handles may block replacement; test recovery | Existing file formats | 03 WIN-014 |
| CMP-20 | `services/cache.py:62,123–146`, `services/history.py:78`, `local_operations.py:32–40` SQLite | U/M | Sharing and case aliases; exercise distinct IDs and sidecars | Index and history | 03 WIN-014 |
| CMP-21 | `services/offline_library.py:44–88,172–230` load, remove, _run; `commons_audio.py:176` | A/H | Junctions, chmod and busy audio; guard paths and cleanup | Completed downloads | 03 WIN-014 |
| CMP-22 | `services/yt_dlp_options.py:65–91` normalize_js_runtimes | A/H | Scalar whitespace splits paths; support list entries | Existing token syntax | 07 WIN-015 |
| CMP-23 | `services/download.py:49–67` DownloadService._build_opts | U/M | FFmpeg postprocessor availability uncertain; trace callers | Optional conversion | 07 WIN-015 |
| CMP-24 | `cli.py:100–106` _apply_ca_bundle; `services/yt_dlp_options.py:109–125` | U/M | CA stores differ; verify each TLS client | Proxy and CA precedence | 07 WIN-016 |
| CMP-25 | `cli.py:628–656` config | A/H | xdg-open and POSIX shlex; native editor argv | EDITOR quoting | 07 WIN-017 |
| CMP-26 | `utils/doctor.py:44–127` _mpv_version, _mpris_status, procfs probe | A/H | Linux-only diagnostics misleading; report capabilities | Redaction and diagnostics | 01 WIN-017 |
| CMP-27 | `utils/formatting.py:313–326` copy_to_clipboard | A/H | X11/Wayland tools absent; guard unused helper | Existing fallback | 01 WIN-017 |
| CMP-28 | `utils/logging.py:58,129–154` RotatingFileHandler, write_crash_file | U/M | Sharing and exclusive creation; test rollover and privacy | Retention | 03 WIN-014 |
| CMP-29 | `state_changes.py:15–40` StateChanges.wait | C/H | asyncio.Event and revision arithmetic are portable; share | Poll ordering | 05 WIN-018 |
| CMP-30 | `backend.py:93,172–203,399–409`, `backend_ipc.py:81–133` Backend, BackendCommands | U/M | Native callback scheduling untested; replay races | Queue identity and history | 01 WIN-018 |
| CMP-31 | `pyproject.toml:53–69` spotify, discord, lastfm, transliteration | U/M | Unresolved extras; test each in isolation | Optional import behavior | 02 WIN-019 |
| CMP-32 | `tests/test_services/test_download.py:234`, `test_auth_lock_process.py:220` geteuid | A/H | Collection/runtime POSIX checks; select capability fixtures | Permission coverage | 01 WIN-018 |
| CMP-33 | `scripts/build_binary.py:13–36` main | A/H | onefile does not specify Windows DLL closure; native onedir | Linux artifact | 07 WIN-020 |
| CMP-34 | `tests/test_integration/test_backend_process.py:23–42,206–214` archive/process | U/H | Linux-only process gate and archive layout; run clean EXE | Catalogs, source exclusion | 07 WIN-020 |
| CMP-35 | Tracked tree, no `.github/workflows` | A/H | No continuous native proof; add gates | Linux validation depth | 07 WIN-021 |
| CMP-36 | `API.md:8–54,422`, `DEVELOPMENT.md:11–19` lifecycle and Qt | A/H | No Windows discovery or lifecycle contract; document verified choices | Existing clients | 05 WIN-022 |

## Remaining dependency inventory

All rows below are **Unverified** as a target installation. Resolve exact
versions, environment markers, licenses and hashes from clean installs, not
from the [partial graph](BASELINE.md). Test the source and frozen import path.

| ID | Components and origin | Evidence needed / task |
|---|---|---|
| DEP-01 | `pyproject.toml:28–51` click, packaging, aiosqlite, tomli and typing_extensions (pre-3.11 markers); CPython sqlite3 | Installer reports per OS and interpreter, Unicode CLI, SQLite versions; WIN-001, WIN-002, WIN-014 |
| DEP-02 | ytmusicapi → requests → urllib3, idna, charset-normalizer, certifi | Clean resolution, catalogs, HTTPS trust chain; WIN-016, WIN-020 |
| DEP-03 | yt-dlp defaults: brotli on CPython, mutagen, websockets, pycryptodomex, EJS, requests, urllib3, certifi | Wheel/extension loading, extractor and JS process trace; WIN-013, WIN-015 |
| DEP-04 | python-mpv → libmpv → actual codec, TLS, CRT and audio DLLs | PE import closure plus loaded modules and real device; WIN-012, WIN-020 |
| DEP-05 | rich, spotipy, spotifyscraper, thefuzz, pypresence, pylast, anyascii | Independent extra installs and transitive reports; WIN-019 |
| DEP-06 | Hatchling, pytest, pytest-asyncio, pytest-cov, Ruff, Pyright, PyInstaller and hooks | Clean tool versions, build and packaging gates; WIN-001, WIN-020, WIN-021 |
