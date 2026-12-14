# Risk register

Qualitative estimates before implementation, not measured incident rates.
L/M/H = low/medium/high; C = critical. Probability is exposure under the
current design; severity also considers data loss and security consequences.
Owners are identified by [task](IMPLEMENTATION_PLAN.md).

| ID | Failure | Probability | Impact | Severity | Mitigation | Contingency |
|---|---|---|---|---|---|---|
| R01 | Windows PID probe terminates another process | H | C | C | WIN-008 lock and forbidden-call tests | Block Windows process execution |
| R02 | Credentials readable via inheritance or junction | H | C | C | WIN-005 private handles, second-user tests | Refuse unsafe root; preserve data |
| R03 | IPC impersonation or remote access | M | C | C | WIN-009/010 verify both endpoints, deny remote | Disable adapter; review transport |
| R04 | Mixed account generation after write failure | M | C | C | WIN-006/007 contention and failure injection | Reject uncertain state; recover verified generation only |
| R05 | Wrong DLL, untrusted lookup or ABI crash | H | H | H | WIN-012 pinned x64 runtime and loaded path | Withdraw build, restore trusted input |
| R06 | Shutdown hangs or destroys a session | H | H | H | WIN-011 stop event and partial-start tests | Block candidate; preserve prior session |
| R07 | Child, thread or handle leaks | M | H | H | WIN-015/018 trace ownership and stress | Isolate failing helper, evaluate bounded job ownership |
| R08 | Linux legacy client, MPRIS or socket regression | M | H | H | WIN-018/021 required Linux jobs | Revert affected boundary and repeat T3 |
| R09 | Browser update prevents login | H | H | H | WIN-013 verify supported methods | Report unavailable source; offer proven manual path |
| R10 | NTFS sharing or DB contention loses writes | H | H | H | WIN-014 close handles and inject failures | Retain prior state, surface busy error |
| R11 | Case aliases, reserved names or legacy profile conflict | M | H | H | WIN-004/014 detect collisions and old roots | Refuse overwrite; require migration decision |
| R12 | Transitive package cannot install | M | H | H | WIN-002/019 resolve clean matrices | Return to verified constraints; review optional scope |
| R13 | Proxy/CA mismatch or secret in diagnostics | M | H | H | WIN-016/017 TLS fixtures and canaries | Block affected network path and log export |
| R14 | Binary redistribution obligations unmet | M | H | H | WIN-020 manifest, build flags and legal review | Withhold bundle until authorized |
| R15 | No actual Windows desktop/device evidence | H | H | H | WIN-001/020 reserve both desktop targets | Mark unsupported pending native results |
| R16 | Antivirus quarantine or extraction failure | M | M | M | WIN-020 inspectable onedir, clean-host tests | Investigate provenance; no security exclusions |
| R17 | Duplicated logic drifts per OS | M | M | M | WIN-009/018 common handler and corpus | Remove unnecessary abstraction |
| R18 | Upstream runtime abandoned or compromised | M | H | H | WIN-019/020 version and advisory review | Freeze approved inputs, reassess replacement |
| R19 | Python floor misrepresents installability | H | M | H | WIN-002 resolver and metadata evidence | Halt support change pending approval |
| R20 | Green CI hides skipped native checks | M | H | H | WIN-021 required-case accounting | Reject attestation and rerun missing jobs |
