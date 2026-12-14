# Proposed architecture and decisions

All decisions are proposals. See [current behavior](AUDIT.md) and
[execution gates](IMPLEMENTATION_PLAN.md). Prefer standard Python, existing
project seams and existing dependencies before introducing native bindings.

## ADR-01 — One backend, narrow platform boundaries

Keep Click → `run_server` → `BackendCommands` → `Backend` → `Player`.
Select paths in `config/paths.py`, guard primitives in `instance.py`, private
file access in `file_security.py`, and lock primitives in `file_lock.py`.
Keep shared protocol processing in `ipc.py`; isolate Windows I/O in
`ipc_windows.py`. Names are proposed, not existing interfaces. Do not add
a platform class hierarchy: duplicating queue, account or dispatch logic
would require two implementations of the same race and persistence rules.
Import platform-only APIs lazily. Keep MPRIS and secretstorage Linux-only;
do not add Windows media keys as a substitute. Preserve existing settings.

## ADR-02 — Runtime and install

Test CPython 3.11 as the effective minimum and 3.14 as the observed upper
classifier; validate intermediate versions too. Prefer correcting metadata
over silently downgrading the extractor. **Approval required** before
dropping declared 3.10 support; if retained, require an evidenced compatible
dependency policy first. Keep Linux D-Bus core, the legacy empty extra and
the project's MIT notice. A new runtime dependency requires a recorded
reason, tested versions, maintenance and redistribution review.

## ADR-03 — Profile and private storage

Keep XDG and the current `muse-backend` namespace on Linux. Prefer
`%LOCALAPPDATA%\muse-backend` for new Windows profiles: existing file
basenames, `audio`, `downloads`, `logs`, `crashes` and private `runtime`
subdirectories. Resolve a trusted per-user Known Folder if environment
values are absent or unsuitable; never fall back to CWD or shared temp.
Portable binaries still use per-user data. Historical `%APPDATA%\muse-backend`
config may roam; detect legacy and dual profiles, report a conflict without
copying, merging or overwriting. **Approve** legacy selection/migration policy
before enabling writes. Keep temporaries on the destination volume.

`chmod` is not a DACL. Use Windows security APIs to create private roots
before writing, verify owner and effective access for existing objects and
sidecars, reject unsafe inheritance and unexpected reparse targets, and
fail closed when security cannot be established. Check the opened object,
not just a path before open. Do not reset ACLs on user-supplied files.
Prefer a small audited binding; compare standard `ctypes` effort with a
maintained Windows-only library before adding dependencies. Avoid changing
Linux `0600`/`0700`, exclusive creation and no-follow behavior.

## ADR-04 — Distinct ownership lifetimes

Keep Linux PID logic. For Windows, prefer a stable, private, non-inheritable
file handle locked for service lifetime, separate from short-lived auth locks.
Use a fixed byte range, identical seek offset on unlock, and never unlink a
held lock. Metadata may contain PID for diagnostics; possession is authoritative.
Do not infer ownership from PID liveness, process name or a successful connect.
Test abandoned locks and multiple profiles. A named mutex requires its own
namespace and ACL; consider it only if file locking proves insufficient.

For auth, compare `msvcrt.locking` nonblocking mode with `LockFileEx` if
error classification is ambiguous. Preserve the shared monotonic deadline,
nonblocking readers, generation checks and rollback. Never confuse access
denied with a free lock. Retain hard-link backup only where tests prove its
semantics; otherwise require equivalently private same-volume recovery and
verified identity before changing the transaction.

## ADR-05 — Transport decision gate

Retain the Unix socket and CLI on Linux. First evaluate byte-mode local
Windows named pipes. [Qt QLocalSocket](https://doc.qt.io/qt-6/qlocalsocket.html)
uses them natively. Derive a bounded endpoint name from user SID and
canonical profile identity, document the exact encoding and a test vector.
Do not expose personal paths. Create the first instance exclusively,
deny remote clients and set an explicit DACL for the current user.
Check server identity before sending credentials; a predictable name and
server-side client checks alone do not prevent impersonation. Test
pre-creation, wrong user, reconnect, multiple clients, bounded pending I/O
and cancellation. Windows default pipe ACLs are insufficient.

No public high-level asyncio Unix-server equivalent can simply be substituted.
Prototype documented cancellable Windows I/O integrated with the default
event loop, no private asyncio internals or blocking I/O on it. Compare
with `asyncio.start_server` on **127.0.0.1 only**, OS-assigned port, no
external bind or firewall exception. TCP is simpler for asyncio but requires
Qt TCP integration, private atomic discovery, fresh per-instance credentials,
mutual endpoint authentication before payloads, replay protection and stale
descriptor cleanup. Do not send a reusable token to an unverified listener.
Historical token files are not a security proof. Approve a reviewed
authentication protocol and client change before selecting TCP.

**WIN-009 must record the approved choice**, startup readiness, client
discovery, connection/timeout mapping and security tests. Reject both if
either privacy or maintainability cannot be demonstrated. Keep the existing
NDJSON contract above transport: one UTF-8 LF request/response, 64 KiB request,
5 s receive deadline, 120 s CLI default, optional args, exact response
shapes, early reply, long polls and disconnect handling. No HTTP endpoint.

## ADR-06 — Cooperative lifecycle

Keep SIGINT/SIGTERM handling on Linux. On Windows signal the existing stop
event on the owning loop from supported console notifications and an approved
private control path for no-console launches. Prefer an additive authenticated
lifecycle request with acknowledgement flushed before listener teardown if
approved; otherwise agree on a separate private control endpoint. Never
reinterpret playback `stop`. Forced termination cannot guarantee cleanup;
test crash recovery separately. Keep startup failure from replacing a bad
session. Drain clients, integrations, native callbacks, workers and databases
before releasing service ownership. Approve a bounded shutdown budget after
measuring network and native timeouts.

## ADR-07 — Player, children and packaging

Keep `python-mpv`, generation gates and callback ordering. Select a pinned,
trusted x64 libmpv build and dependency directory before binding import.
Verify actual resolution: `os.add_dll_directory` alone may not satisfy the
binding's `find_library` lookup. Reject CWD and ambiguous relative search
paths. Prefer `locale.setlocale(LC_NUMERIC, "C")` before native threads if
verified with the selected runtime; do not assume a shared C runtime.
Keep Linuxbrew fallback and import-safe diagnostics.

Use absolute trusted executables, argument arrays, bounded capture, explicit
encoding, timeouts and no shell. Preserve interactive editor behavior.
Suppress unwanted helper consoles only for noninteractive children. Trace
yt-dlp helpers before adding Windows Job Objects; if needed, scope jobs
to owned descendants, never the user's editor or unrelated applications.
Keep JS remote components opt-in. Compare packaged JS runtime with documented
optional prerequisites using the clean-machine gate.

Start Windows with native PyInstaller `onedir` for inspectable DLLs and
predictable startup; `onefile` adds extraction, locking and launcher lifetime
issues. Keep Linux `onefile`. Approve binary origin, license obligations and
frontend layout before distribution. See [CI plan](CI_CD_PLAN.md).

## Primary references

- [Python OS semantics](https://docs.python.org/3/library/os.html) and
  [asyncio limitations](https://docs.python.org/3.14/library/asyncio-platforms.html)
- [Microsoft named pipe security](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-security-and-access-rights)
- [PyInstaller platform builds](https://pyinstaller.org/en/stable/index.html)
  and [yt-dlp JS runtimes](https://github.com/yt-dlp/yt-dlp/wiki/EJS)
