# Architecture and decisions

The platform boundaries below are implemented for the Linux-verifiable scope.
Status is recorded per ADR; acceptance of an ADR is not evidence that its
native Windows regression, device or clean-desktop gate passed. Those gates
remain in [implementation progress](PROGRESS.md). See [current behavior](AUDIT.md)
and [execution gates](IMPLEMENTATION_PLAN.md). Prefer standard Python, existing
project seams and existing dependencies before introducing native bindings.

## ADR-01 — One backend, narrow platform boundaries

**Status: accepted and implemented.**

Keep Click → `run_server` → `BackendCommands` → `Backend` → `Player`.
Paths are selected in `config/paths.py`, ownership in `instance.py`, private
file access in `file_security.py`, and lock primitives in `file_lock.py`.
Shared protocol processing lives in `ipc.py`; Windows I/O is isolated in
`ipc_windows.py`. Do not add a platform class hierarchy: duplicating queue,
account or dispatch logic would require two implementations of the same race
and persistence rules. Import platform-only APIs lazily. MPRIS and
secretstorage remain Linux-only; Windows media keys are not a substitute.
Preserve existing settings and Linux profiles.

## ADR-02 — Runtime and install

**Status: accepted.** The approved floor is CPython 3.11. Metadata, classifier
and tool targets now require 3.11 or newer; 3.10 support was explicitly
withdrawn by the project owner. The observed test interpreter is 3.14.10 and
the validation workflow declares 3.11–3.14, but that full matrix has not been
executed on a Windows host. Prefer correcting metadata over silently
downgrading the extractor. Keep the Linux D-Bus marker, the legacy empty
`mpris` extra and the project's MIT notice. A new runtime dependency requires
a recorded reason, tested versions, maintenance and redistribution review.

## ADR-03 — Profile and private storage

**Status: accepted and implemented; second-user validation open.**

Keep XDG and the current `muse-backend` namespace on Linux. Windows uses
`%LOCALAPPDATA%\muse-backend` for new profiles, with existing file basenames
and `audio`, `downloads`, `logs`, `crashes` and private `runtime`
subdirectories. Resolution uses an absolute environment value when suitable
and otherwise the Local AppData Known Folder; it never falls back to CWD or
shared temp. Portable binaries still use per-user data. A historical
`%APPDATA%\muse-backend` profile is detected and reported but is not copied,
merged or overwritten; the approved policy is to use the local profile and
require a fresh `setup` when sign-in data exists only in the legacy profile.
Temporaries stay on the destination volume.

`chmod` is not a DACL. `file_security.py` creates private roots through the
Windows security APIs before writing, verifies owner and effective access for
existing objects and sidecars, rejects unsafe inheritance and unexpected
reparse targets, and fails closed when security cannot be established. It
checks the opened object, not just a path before open, and does not reset ACLs
on user-supplied files. The implementation uses standard `ctypes`; no new
Windows-only dependency was added. Linux `0600`/`0700`, exclusive creation and
no-follow behavior are preserved. The native second-user denial and reparse
tests remain open.

## ADR-04 — Distinct ownership lifetimes

**Status: accepted and implemented; native NTFS crash/contention gates open.**

Keep Linux PID logic, including legacy executable recognition. Windows uses a
stable, private, non-inheritable file handle locked for the service lifetime,
separate from short-lived auth locks. The fixed byte-range lock and matching
unlock offset live in `file_lock.py`; the held lock is authoritative and
`runtime/instance.json` is diagnostic only. Ownership is never inferred from
PID liveness, process name or a successful connect, and no Windows PID is
probed with `os.kill`. A named mutex was not needed.

Auth uses the same nonblocking lock primitives with the shared monotonic
deadline, generation checks and rollback. Access denied is never treated as a
free lock. Hard-link backup remains where existing tests prove its semantics;
native NTFS sharing-violation, abandoned-lock and concurrent-profile tests
remain open.

## ADR-05 — Transport

**Status: accepted and implemented: authenticated byte-mode named pipes.**
TCP was rejected because it would require a separate authentication protocol,
private discovery, replay protection and frontend changes, while adding no
privacy over a local pipe.

Retain the Unix socket and CLI client on Linux. Windows uses a byte-mode local
named pipe. [Qt QLocalSocket](https://doc.qt.io/qt-6/qlocalsocket.html) uses
named pipes natively. The bounded endpoint name is:

```text
\\.\pipe\paraelio-backend-<session>-<sid16>-<profile8>
```

`<session>` is the decimal session ID; `<sid16>` is the first 16 lowercase hex
characters of SHA-256 over the UTF-8 SID string; `<profile8>` is the first 8
lowercase hex characters of SHA-256 over
`os.path.normcase(os.path.abspath(CONFIG_DIR))`. Hashing keeps the account
identifier and personal path out of the namespace while isolating concurrent
profiles. Test vector: SID
`S-1-5-21-3623811015-3361044348-30300820-1013`, session `1`, profile
`C:\Users\Test\AppData\Local\muse-backend` produces
`\\.\pipe\paraelio-backend-1-72c8a69c4fadaa23-0568d466`.

The first instance is created exclusively (`FILE_FLAG_FIRST_PIPE_INSTANCE`),
remote clients are rejected, and an explicit protected DACL grants only the
current user. The server rejects a client from another account or session;
the client verifies the server process SID and session before writing the
request. A predictable name alone is not treated as authentication. Startup
readiness is reported only after the first instance exists; discovery is the
deterministic name above, with no descriptor file. Pending clients are bounded
to 32, reads stop at 64 KiB and five seconds, the blocking server runs on
worker threads, and dispatch runs on the owning asyncio loop. Teardown cancels
pending dispatch, disconnects clients, joins workers within a five-second
grace and closes the listener.

Keep the existing NDJSON contract above transport: one UTF-8 LF
request/response, 64 KiB request, 5 s receive deadline, 120 s CLI default,
optional args, exact response shapes, early reply, long polls and disconnect
handling. No HTTP endpoint. Windows fake-API transport and security tests pass
on Linux; the native Windows pipe, wrong-user, second-session and cancellation
gates remain open.

## ADR-06 — Cooperative lifecycle

**Status: accepted and implemented; native shutdown stress gate open.**

Keep SIGINT/SIGTERM handling on Linux. On Windows, the console control handler
signals the existing stop event on the owning loop, covering console and
Ctrl+Close events. Headless and detached launches use the additive,
authenticated `shutdown` lifecycle command over the same private pipe. The
transport flushes `{"ok":true}` before invoking `on_shutdown`; the command is
never forwarded to playback code and never reinterpreted as playback `stop`.
Repeated or unavailable shutdown returns an explicit error instead of
pretending success. Forced termination cannot guarantee cleanup and is tested
separately as crash recovery.

Startup failure must not replace a bad session. Cleanup drains clients,
integrations, native callbacks, workers and databases before releasing
ownership. The Windows IPC join uses a five-second grace, but a measured global
shutdown budget across network and native timeouts has not been established;
the pending-client, repeated-request and restart stress gates remain open.
Linux acknowledgement-order and cleanup tests pass.

## ADR-07 — Player, children and packaging

**Status: accepted and implemented for discovery/packaging; native device and
license gates open.**

Keep `python-mpv`, generation gates and callback ordering. Windows searches
only absolute trusted directories: the frozen executable's directory, or
`libmpv/` and `<sys.prefix>\Library\bin` in a source checkout. Candidates must
be regular x64 PE files named `libmpv-2.dll` or `mpv-2.dll`; symlinks,
relative paths and the current working directory are rejected. The selected
directory is registered with `os.add_dll_directory` before importing the
binding. `doctor` reports the selected file or an actionable error. Linux
keeps the Linuxbrew fallback and import-safe diagnostics.

Set `LC_NUMERIC=C` before native threads on both platforms; Windows uses the
Python C runtime call, while POSIX also sets libc because libmpv may use a
different runtime. The real Windows DLL and device playback have not been
tested.

Use absolute trusted executables, argument arrays, bounded capture, explicit
encoding, timeouts and no shell. Preserve interactive editor behavior and
Windows command-line quoting. Suppress unwanted helper consoles only for
noninteractive children. Trace yt-dlp helpers before adding Windows Job
Objects; if needed, scope jobs to owned descendants, never the user's editor or
unrelated applications. Keep JS remote components opt-in. Preserve JS runtime
paths containing spaces, require an absolute trusted FFmpeg for conversion and
validate configured CA bundles as absolute paths. Process-tree cleanup on
Windows and the clean-machine helper gate remain open.

Windows uses native PyInstaller `onedir` for inspectable DLLs and predictable
startup; `onefile` adds extraction, locking and launcher lifetime issues. Linux
keeps `onefile`. `scripts/build_binary.py` selects the platform layout,
preserves catalogs/license/raw-source exclusions and writes a SHA-256 manifest;
the Linux build and manifest were exercised locally, while the Windows artifact
has not been built on a Windows host. Binary origin, dependency licenses,
native runtime closure and frontend layout must be approved before
distribution. See [CI plan](CI_CD_PLAN.md).

## Primary references

- [Python OS semantics](https://docs.python.org/3/library/os.html) and
  [asyncio limitations](https://docs.python.org/3.14/library/asyncio-platforms.html)
- [Microsoft named pipe security](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-security-and-access-rights)
- [PyInstaller platform builds](https://pyinstaller.org/en/stable/index.html)
  and [yt-dlp JS runtimes](https://github.com/yt-dlp/yt-dlp/wiki/EJS)
