# Reference baseline

Audit date: 2026-12-14. `main` at `b087c7c873d812720615f0a37ff12bd0f6dde52c`,
aligned with `origin/main`, one clean worktree before documentation.
Linux x86_64 `7.3.7-arch1-1`, CPython 3.14.10 (GCC 16.2.1), no project
`.venv`. `ctypes.util.find_library("mpv")` returned `libmpv.so.2`.
`shutil.which` found ffmpeg, deno, node and dbus-run-session. Discovery
does not prove that the binaries work with this application.

## Observed checks

| Command or in-memory probe | Result |
|---|---|
| `agt repo inspect --json`, `git rev-parse HEAD`, `git ls-files`, `git log -12 --oneline` | Reference above; no tracked CI workflows |
| `python -B -c` using `compile(f.read_bytes(), str(f), "exec")` over `*.py` recursively under `scripts`, `tests`, `src` | 131 files compiled in memory; no import or packaging guarantee |
| `PYTHONPATH=src python -B -m paraelio_backend --version` | `paraelio-backend, version 1.4.3` |
| `PYTHONPATH=src python -B -m paraelio_backend --help` | Help rendered |
| `PYTHONPATH=src python -B -c` using `socket.socketpair()`, `asyncio.open_connection` and `IPCServer._client_connected` with a stub handler | 3 cases passed: invalid JSON, fragmented Unicode request, 65,537 bytes before LF. Checked one response line, expected `ok` and empty client set. Bypassed bind, permissions and real dispatch. |
| `python -B -m pytest -q -p no:cacheprovider` | Exit 1: pytest missing; no suite collected |
| `python -B -m ruff check --no-cache src tests scripts` | Exit 1: Ruff missing |
| `python -B -m pip check --disable-pip-version-check --no-cache-dir` | Exit 1: global environment includes unrelated broken requirements (e.g. tzdata, urwid) and missing dependencies for another player |
| `git diff --check` | Exit 0 before documentation |

AGT supplied repository state. Missing pytest precluded an AGT test run;
native module probes and Python metadata were used for diagnostics. No
installation, PyInstaller build, wheel/sdist, type check, vulnerability scan,
coverage run, real server, native playback, live account or Windows test.
`importlib.util.find_spec` found no Hatchling, PyInstaller, Pyright, Bandit
or pip-audit. No source fix or dependency change was attempted.

## Dependency evidence

The audit evaluated `pyproject.toml` requirements recursively with
`importlib.metadata` and `packaging.requirements.Requirement`, including
markers and `yt-dlp[default]` for this interpreter. Partial installed graph:

| Group | Observed distributions |
|---|---|
| API and HTTP | ytmusicapi 1.12.4, requests 2.34.2, urllib3 2.8.0, certifi 2026.11.20, charset-normalizer 3.5.1, idna 3.21 |
| Extraction | yt-dlp 2026.12.06, yt-dlp-ejs 0.9.0, mutagen 1.48.1; brotli, websockets and pycryptodomex missing |
| Storage, CLI, desktop | aiosqlite 0.22.1, click 8.5.1, packaging 26.4, dbus-fast 5.2.0; secretstorage missing |
| Playback | `mpv` 1.0.8 owns the import locally; required distribution `python-mpv` not found by metadata |

This is neither a lockfile nor a resolved Windows graph. Missing distributions
and global conflicts are environment findings, not demonstrated product bugs.
Optional extras, native transitive DLLs and target-specific wheels remain open.

**Pre-existing packaging mismatch:** `pyproject.toml:11,21,112,149` targets
Python 3.10, but the minimum specified [yt-dlp 2026.12.06](https://pypi.org/pypi/yt-dlp/2026.12.06/json)
requires 3.11+, as do [EJS 0.9.0](https://pypi.org/pypi/yt-dlp-ejs/0.9.0/json)
and the observed [dbus-fast 5.2.0](https://pypi.org/pypi/dbus-fast/5.2.0/json).
This affects Linux too. WIN-002 must resolve the supported range explicitly.

PyPI metadata showed universal wheels for python-mpv 1.0.8, ytmusicapi
1.12.4 and aiosqlite 0.22.1, Windows x64 wheels for PyInstaller 6.22.3
and Windows builds of pycryptodomex. Wheel availability alone does not
establish ABI, interpreter, licensing or runtime compatibility.

Use [WIN-001](IMPLEMENTATION_PLAN.md) and the [test procedures](TEST_PLAN.md)
to replace missing evidence. Keep reference failures separate from new failures.
