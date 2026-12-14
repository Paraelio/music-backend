# CI and artifact plan

There are no tracked workflows at the [reference](BASELINE.md).
`DEVELOPMENT.md` records intentional removal of public release infrastructure.
WIN-021 proposes validation only, subject to authorization. No automatic
publication, uploads of user profiles, pushes or release credentials.

## Required jobs

| Job | Matrix / prerequisites | Checks and retained evidence |
|---|---|---|
| Resolve | `ubuntu-24.04`, `windows-2022`, x64, every approved Python minor (candidate 3.11–3.14) | Fresh venv, pip report/check/inspect, package metadata and optional extras separately |
| Static and security | Both OSes, selected common build Python | Ruff, Pyright, dependency and source scans per [T1](TEST_PLAN.md); record baseline failures before activation |
| Common | Each supported pair | Collection, unit tests, packaging, T2, coverage and machine-readable outcomes |
| Linux native | Linux x64, libmpv, D-Bus session tools, playerctl | T3, SIGTERM, permissions and native playback |
| Windows native | Windows x64, pinned libmpv and approved helpers | T4, real IPC, locking, termination and player; privileged/multi-user cases on isolated lab hosts |
| Package and smoke | Each native build OS, same approved Python version | Build from tested SHA, inspect, execute T5; record hashes, logs and dependency manifest |
| Desktop qualification | Clean Windows 10 and Windows 11 x64 plus Linux audio host | Same candidate bundle, T2 stress, device output, private-user checks, detached launch and restart |
| Controlled live | Isolated authorized hosts only | T6 sanitized attestation linked to candidate; never run on untrusted PR code |

Confirm runner image availability when implementing. Hosted Windows Server is
not a desktop certification. If physical devices or second accounts are
unavailable on hosted runners, schedule explicit lab gates with recorded
commit, OS build, artifact hash and result. Missing evidence prevents a support
claim. Do not expose privileged self-hosted runners to untrusted forks.

## Execution and failure policy

Use read-only repository permissions, audited action revisions, job timeouts,
no persisted checkout credentials, no production secrets and no pull-request
target execution of untrusted code. Cache package downloads by OS, CPU,
interpreter, dependency input digest and tool version. Cache verified native
inputs by hash separately; never reuse venvs, frozen outputs or profile data.
Build from clean workspaces; never restore an untrusted cache into privileged jobs.

Record per-job command exits, JUnit cases, skips, coverage and sanitized
diagnostics. Compare required test IDs with executed results; missing, skipped,
xfail or zero-collected required cases fail the gate. Allow only justified
platform-specific counterparts, live opt-in outside standard CI and the
binary-only check before packaging. No `continue-on-error`, silent filtering,
blanket platform exclusions or reductions in the Linux gate. A failing
matrix leg must propagate even if other jobs continue for diagnosis.

## Artifact procedure

1. Use native [PyInstaller](https://pyinstaller.org/en/stable/index.html),
   not cross-compilation. Record Python/ABI, package and hook versions,
   OS image, architecture, source SHA and all build inputs. Resolve exact
   per-platform versions and hashes. Verify clean install before freezing.
2. Source approved x64 libmpv and necessary transitive DLLs with provenance,
   checksums and build flags. Trace actual yt-dlp JS runtime/EJS and FFmpeg
   use. Include required helpers or block the clean-machine gate. Do not add
   tools merely because they exist on the build host.
3. Preserve `scripts/build_binary.py` Linux `dist/paraelio-backend`; target
   Windows `dist/paraelio-backend/paraelio-backend.exe` plus its full runtime
   directory. Keep catalogs, exclude PIL as today, inspect PyInstaller archive
   and external files for missing `base.mo`, raw backend `.py`, test data,
   credentials and machine paths. Verify legacy/canonical version outputs.
4. Inspect PE imports recursively (e.g. `dumpbin /DEPENDENTS` on a provisioned
   build host), distinguish Windows system DLLs from shipped dependencies,
   compare with runtime-loaded modules and test without ambient PATH helpers.
   Keep a manifest of file path, version, architecture, origin, hash and
   license. Hash the complete transport archive as well as the executable.
5. Review MIT notice, [python-mpv](https://pypi.org/project/python-mpv/)
   dual-license choice, libmpv/FFmpeg build-specific obligations, codecs,
   JS engine, EJS, PyInstaller exception and all transitive notices. Obtain
   approval for redistribution and required source/notice delivery; unknown
   rights block distribution. Revalidate on any upstream update.
6. Hand off the whole verified bundle and manifest privately to T5 hosts.
   Retain only authorized, access-controlled short-lived validation artifacts.
   Align extraction, invocation, exit and update layout with the frontend
   maintainer without modifying frontend code. No release step.
