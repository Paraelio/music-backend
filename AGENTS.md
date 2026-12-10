# Agent guidelines

## Purpose and scope

- This repository is a local, interface-independent YouTube Music backend. Keep
  playback and account logic independent of any particular frontend or toolkit.
- The public process and executable are named `paraelio-backend`; the Python package
  is `paraelio_backend`. Preserve existing configuration and cache data when changing
  their paths, and never overwrite user data.
- Linux is the supported platform.
- Keep the original license. Do not restore the removed TUI, its dependencies,
  public distribution infrastructure, or obsolete documentation by default.

## Working practices

- Read the relevant implementation and tests before editing. Prefer small,
  explicit changes, standard-library facilities, and existing project patterns.
- Preserve unrelated work and data. Do not write credentials, tokens, personal
  paths, or machine-specific settings into the repository.
- Do not modify files outside this project directory unless the user explicitly
  changes that constraint.
- Keep code, identifiers, comments, and technical documentation in English.
  Respond to the user in Brazilian Portuguese unless asked otherwise.
- Follow the user's instructions and higher-priority repository or environment
  instructions. Obtain explicit authorization before destructive operations,
  pushes, or rewriting Git history.
- Always commit your own changes locally before completing the task. Follow
  the global Git guidelines. Use short, descriptive English Conventional
  Commit messages and keep each commit small, atomic, and focused.

## Architecture

- `src/paraelio_backend/cli.py`: CLI and process entry points; `server.py`: service
  lifecycle and cleanup.
- `backend.py`, `session.py`, and `services/queue.py`: playback coordination,
  persisted state, and queue behavior. `services/player.py` owns libmpv.
- `ipc.py`, `backend_ipc.py`, `library_ipc.py`, and `state_changes.py`: transport,
  command dispatch, library operations, and frontend change notifications.
- `backend_mpris.py` and `services/mpris.py`: Linux MPRIS integration.
- `playback_history.py`, `playback_integrations.py`, and `services/`: account,
  cache, history, stream resolution, and optional integrations.
- `scripts/build_binary.py`: PyInstaller executable build. `API.md` describes
  the frontend protocol and must stay aligned with implementation and tests.
  `DEVELOPMENT.md` documents architecture, operations, and testing context.

## Behavioral invariants

- Preserve the newline-delimited JSON protocol, existing command names and
  response shapes unless a compatibility change is explicitly approved.
- Validate untrusted IPC input, return explicit errors, and never expose
  credentials. Keep network work and long polls off the frontend UI thread.
- Queue indices refer to the current visible playback order. Entry IDs identify
  individual occurrences only within the returned server instance; use them to
  guard operations against concurrent queue edits.
- A restored session is paused. A track can continue playing outside the queue;
  preserve its state and the next queue position when saving and restoring.
- Playback resolution, libmpv callbacks, cancellation, and newer requests can
  race. Do not allow stale work to override newer commands or report stale
  playback events. Notify observers when externally visible state changes.
- Preserve clean shutdown and the single-instance guard. Do not log tokens,
  browser cookies, or authenticated URLs.

## Validation

Install development dependencies with `python -m pip install -e '.[dev]'`.
Run relevant tests and lint for each change; for a broad change use:

```sh
python -m pytest -q
ruff check src tests scripts
```

Linux integration tests exercise the real process, local IPC, libmpv, and D-Bus
when their dependencies are available. The live test is opt-in and requires an
existing auth file; consult `README.md` before running it. Never overwrite or
print real credentials. To build the executable, install `.[binary]` and run
`python scripts/build_binary.py`; validate the resulting executable as well as
the Python source when changing packaging or runtime behavior.

Report checks actually run, skipped tests, and unresolved limitations. Do not
claim platform or live-service coverage that was not exercised.
