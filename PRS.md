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
