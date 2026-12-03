# Project Roadmap

## Development Workflow

Follow [AGENTS.md](AGENTS.md) and [PRS.md](PRS.md). The
[QuickMusic roadmap](https://github.com/Caetanoag/quickmusic/blob/main/ROADMAP.md)
owns the shared v1.0.0 feature order. Start each backend feature from updated
`main` after the preceding feature in that order is merged. Use one branch
and one PR per feature. Obtain explicit authorization for commits, pushes,
PR creation, and merges.

## Planned Features

### 03 — Account Session Lifecycle

| Field | Value |
| --- | --- |
| Branch | `feature-account-session-lifecycle` |
| Dependencies | Existing authentication IPC |
| Implementation | Implemented (socket verification pending) |
| Merge | Pending |

- [x] Expose local logout and distinguish absent sessions, expired sessions,
  and network failures.
- [x] Preserve the active session on a failed switch. Invalidate work
  associated with the previous session after logout or a successful switch.
- [ ] Unblock QuickMusic feature 04, Authentication and Onboarding.

### 10 — Discovery IPC

| Field | Value |
| --- | --- |
| Branch | `feature-discovery-ipc` |
| Dependencies | Existing home and radio services |
| Implementation | Planned |
| Merge | Pending |

- [ ] Expose bounded queries for personalized home recommendations and
  radio from one track.
- [ ] Handle successful, empty, and failed queries while preserving queue
  state and existing autoplay.
- [ ] Unblock QuickMusic feature 11, Discovery UI.

## Completion Criteria

Keep [API.md](API.md) aligned with implemented commands and responses. Record
backend tests and checks, implementation, and confirmed merge separately.
The QuickMusic roadmap tracks validation of the combined release artifact.

## Post-v1.0.0 Features

The delivery order across repositories is 13–18. Start each feature from
updated `main` after the preceding feature merges. The QuickMusic UI PRs
use the backend contracts delivered by the immediately preceding PR.
Features 15 and 17 follow the approved delivery order and have no runtime
dependency on the preceding UI feature. Each feature has one PR in its
owning repository. Record implementation, validation, and merge separately.
See the owning repository's `PRS.md` for PR details.

### 13 — Lyrics IPC

| Item | Value |
| --- | --- |
| Owner | Muse Backend |
| Branch | `feature-lyrics-ipc` |
| Dependencies | Existing playback status and backend lyrics providers |
| Implementation | Implemented and verified |
| Merge | [Confirmed](https://github.com/Caetanoag/muse-backend/pull/5) |

- [x] Expose normalized timed and plain lyrics for the current playback, with explicit results and bounded provider requests.
- [x] Record automated checks and any required live or desktop validation.

### 15 — Authorized Downloads and Offline Playback

| Item | Value |
| --- | --- |
| Owner | Muse Backend |
| Branch | `feature-authorized-offline-downloads` |
| Dependencies | 14 for delivery order |
| Implementation | Implemented and verified |
| Merge | [Confirmed](https://github.com/Caetanoag/muse-backend/pull/6) |

- [x] Save supported audio from a verified source, manage persistent downloads, and play completed files without network access.
- [x] Record automated checks and any required live or desktop validation.

### 17 — Google OAuth and YouTube Playlist Reads

| Item | Value |
| --- | --- |
| Owner | Muse Backend |
| Branch | `feature-google-oauth-playlists-api` |
| Dependencies | 16 for delivery order; 03 for existing account lifecycle context |
| Implementation | Implemented and verified with simulated Google responses |
| Merge | Pending |

- [x] Connect a Google account via desktop OAuth and expose paginated, read-only YouTube playlist data.
- [x] Record automated checks with simulated Google responses.
- [ ] Verify live Google consent and playlist access with an authorized test account.
