# T08 P6: approved transaction-time correction and verification

Recorded 2026-10-24 (Europe/Istanbul). **Correction implemented; Phase A remains
incomplete.** Targeted validation, both safe regressions and the Windows diagnostic
confirmation passed. The new official campaign stopped at Windows shared-session
concurrency 20, repetition 1: **p99 2239.318 ms > 1000 ms**. No Arch official run
or formal forced-lock experiment started after that mandatory failure.

Repository `hasan-alrahmoun/network-monitoring`, branch
`feature/t08-p6-final-security-acceptance`, HEAD/baseline
`94a1670b03cfdf745762243a9b260c989363c798`. No commit, push or merge.

## Approved correction and retained security contracts

The [security plan](T08-security-design-and-plan.md) now records the approved
2026-10-24 amendment: live session resolution samples **transaction-evaluation
time**, rather than pre-lock request-entry time. It evaluates the existing
injectable, validated clock exactly once immediately after the existing
`BEGIN IMMEDIATE` successfully acquires its writer reservation, before the
authorization/expiry predicates and last-seen update.

The small implementation change spans four production files:

- [Authentication](../src/network_monitoring/application/auth.py) passes its
  validated clock callable into live resolution. Public explicit integer `now=`
  inputs retain their validation and deterministic semantics. Login's existing
  session check also uses live transaction time; its proof and new-session
  issuance timestamps otherwise retain their existing contracts.
- [AuthStore contract](../src/network_monitoring/application/auth_ports.py)
  documents integer or injectable callable evaluation-time inputs.
- [StoreAdapter](../src/network_monitoring/infrastructure/auth/adapters.py)
  captures the transaction's evaluated integer in a per-call closure and reuses
  it for failure-only diagnosis. No second clock read or old pre-lock sample.
- [SessionRepository](../src/network_monitoring/infrastructure/persistence/sessions.py)
  evaluates the callable immediately inside the existing writer transaction.
  Integer storage/test callers remain supported.

The same atomic transaction still checks current role, enabled account,
nonrevocation, idle/absolute expiry and clock validity, updates activity, resolves
the role and commits before any principal is returned. Actual time earlier than
creation or last-seen still fails closed. Equal last-seen is valid. Idle expiry
remains 30 minutes and absolute expiry 12 hours, with equality expiring; immutable
fields and nondecreasing last-seen remain enforced. A request that expires while
waiting for its writer reservation is denied at evaluation time. Unknown or
insufficient roles do not gain access or extend activity.

Injected clocks now run in the native DB worker for live session resolution.
Failure-only diagnosis remains a subsequent denial-only read and can observe a
later concurrent change; it never grants authorization. No change to executor
admission/cancellation, SQLite configuration, logout/cleanup, CSRF, cookies or
generic API failure responses was made. No clamping, retries, authorization cache
or touch debounce was added.

## Stage 1: targeted and safe validation passed

[New deterministic tests](../tests/test_session_transaction_time.py) use real
disposable DELETE/FULL SQLite files and production DB execution. The ordering
test pauses the first request before its actual `BEGIN IMMEDIATE`, lets the
second request acquire and commit first, then releases the first. It asserts
reverse writer order, one post-reservation sample each, both principals returned
successfully and preserved session fields.

The 20 new cases cover genuine rollback behind creation/last-seen, equality,
isolated exact idle/absolute expiry, expiry while waiting on an independently held
real writer reservation, disabled users, changed current-role permissions,
revocation, reused diagnosis time, no result before commit, statement/commit
failure rollback and safe errors, explicit P3 times and invalid clocks.

| Final corrected snapshot validation | Windows | Arch |
| --- | --- | --- |
| New targeted tests, warnings as errors | 20 passed, 0.98 s | 20 passed, 1.67 s |
| Full safe regression, warnings as errors | **953 passed, 8 intentional WAL skips**, 72.36 s | **953 passed, 8 intentional WAL skips**, 103.57 s |
| Dependency imports / pip check | Passed | Passed |
| Standalone real `/health` | HTTP 200, correct body | HTTP 200, correct body |
| P2 migration/T07 data preservation | Passed | Passed |
| Disposable upgrade, repeated upgrade, check, downgrade 0001, re-upgrade, check | Passed | Passed |
| Revision / integrity / FK | 0002 / ok / zero | 0002 / ok / zero |
| SQLite PRAGMAs | DELETE/FULL/FK ON/5000 ms | DELETE/FULL/FK ON/5000 ms |
| Source identity | All 106 hashes match | All 106 hashes match |

The existing relevant P2/P3/P4/session/HTTP/executor/harness subset also passed
**318 tests in 47.13 s**. These unchanged tests retain login/logout, explicit
deterministic time, SQL failure and native DB admission/cancellation coverage.
The new cases passed independently before final snapshot verification as well.
Full regressions were authorized and necessary because production source changed.
No unsafe WAL workload was executed. Command outputs, runtimes, source hashes and
bounded wrapper details are in [structured verification](T08-P6-transaction-time-verification.json).

## Stage 2: diagnostic confirmation passed

Exactly one corrected Windows shared-session concurrency=5 diagnostic ran after
both Stage 1 validations passed. It used the same production route, real TCP,
one server worker, 32-job executor, SQLite DELETE/FULL/5000 ms, five closed-loop
keep-alive clients and no retries. It completed 100 sequential successful
warm-ups and exactly 1000 measured requests.

- **1000 HTTP 200, zero HTTP 503 or other failures.**
- Overall p50/p95/p99/max: **7.775 / 131.021 / 378.248 / 1274.735 ms**.
- All official per-run gates passed; no request/run deadline, unfinished request,
  identity/role issue, corruption or integrity/FK failure.
- Exactly 1000 clock samples and 1000 successful resolves, followed by 1000
  successful username reads. All 2000 native jobs finished; peak admitted/running
  jobs 5/32; zero remaining native activity/reservations.
- No invalid-clock, SQLite/storage error, executor rejection/submission/execution
  failure or username-read failure was recorded.
- Existing six-second request and 120-second run deadlines unchanged. Diagnostic
  outer wrapper 300 seconds, exit 0 after 10.020 seconds; no wrapper timeout.

The observer was adapted only to defer and record a callable's actual evaluation,
without an extra clock call or SQL. Its bounded child-local counters add timing
overhead, so the run remains **diagnostic**, not official acceptance. Full records
and category counts are in [diagnostic evidence](T08-P6-transaction-time-diagnostic.json).

## Stage 3: new official campaign stopped on p99

No pre-correction passing runs were reused. The new campaign used the identical
106-file snapshot verified on both platforms. Every executed run used 100
successful sequential warm-ups and exactly 1000 measured real HTTP requests, the
production `/auth/me` path, fresh disposable migrated file, one worker, original
32-job DB capacity and unchanged DELETE/FULL/FK ON/5000 ms. Closed-loop HTTP/1.1,
one connection per client, no retries/think time, six-second request and
120-second measured-run deadlines were preserved.

The unchanged thresholds remain 1000 completed, p95 <=250 ms, p99 <=1000 ms,
at most one handled busy error, zero other failures and all state/integrity gates.
Overall percentiles include every completed request and use nearest rank.

| New Windows shared-session run | Completed / HTTP 200 | p95 ms | p99 ms | Completed req/s | Decision |
| --- | --- | --- | --- | --- | --- |
| A / 1 / 1 | 1000 / 1000 | 7.001 | 9.920 | 168.087 | Pass |
| A / 1 / 2 | 1000 / 1000 | 7.138 | 7.853 | 168.004 | Pass |
| A / 1 / 3 | 1000 / 1000 | 7.172 | 7.812 | 165.496 | Pass |
| A / 5 / 1 | 1000 / 1000 | 128.120 | 329.058 | 154.167 | Pass |
| A / 5 / 2 | 1000 / 1000 | 114.220 | 285.175 | 165.429 | Pass |
| A / 5 / 3 | 1000 / 1000 | 112.028 | 276.866 | 159.323 | Pass |
| **A / 20 / 1** | **1000 / 1000** | **190.413** | **2239.318** | **159.081** | **Fail: p99** |

The failed run's p50/max were 6.963/5551.770 ms. All 1000 responses had correct
identity/role and protocol; no HTTP 503, other failure, client/run deadline,
unfinished/unstarted request, revocation, immutable-field issue, integrity or FK
violation was recorded. Actual native connections were 2000; server snapshots
show original capacity 32 and 20 created DB threads. All seven servers shut down
cleanly with zero outstanding DB reservations, then disposed their fixtures.
Those snapshots do not attribute the new tail-latency cause; it remains unproven.

The mandatory p99 gate failed independently of error counts. Execution stopped
without retry, parameter retuning, extra investigation workload or threshold
change. Seven of 36 new runs were measured: **six pass, one fail, 29 not run**.
The remaining 11 Windows runs and all 18 Arch runs, including every separate-
session alternating-role cell, are explicitly not run. The external Windows
campaign wrapper allowed 3600 seconds and exited 1 after 60.539 seconds; it did
not time out or replace the mandatory 120-second measured-run deadline.

Full per-request records, successful-only/overall p50/p95/p99/max, status counts,
throughput, thread/resource snapshots, cleanup, source manifest and every gate
are in the new [Windows ledger](T08-P6-benchmark-windows-transaction-time.json).
The [Arch ledger](T08-P6-benchmark-arch-transaction-time.json) enumerates its
18 unexecuted cells. Windows runtime remains Python 3.14.3 / SQLite 3.50.4;
Arch preflight Python 3.14.8 / SQLite 3.54.0. Full driver/dependency versions and
CPU/RAM/storage provenance are retained in the ledgers/verification. Arch
benchmark hardware was not collected because its official campaign never began.

## Stage 4 and historical provenance

Both formal forced-lock experiments remain **not run** because the required
normal-load matrices did not pass. No intentional lock failure was included in
normal results; no regression lock test is substituted for the formal experiment.

The historical [official 218-response failure](T08-P6-benchmark-windows.json) and
[233 invalid-clock diagnostic reproduction](T08-P6-503-diagnostic.json) remain
separate, unchanged evidence. The new results do not retroactively replace or
reclassify either. The former official concurrency=1 passes are not reused.
The historical diagnostic script's source and SHA-256 are retained in correction
verification because its observer needed the callable-input adaptation. Previous
source manifests remain evidence of their historical snapshots, not claims that
the corrected source still equals the baseline.

All 106 final source hashes match locally and on Arch; the manifest covers all
102 baseline files plus the official runner, its tests, diagnostic script and new
transaction tests. P6 reports/results are excluded to avoid recursive hashing.
The final read-only Arch audit found no verification processes or open
verification SQLite handles. No migration, dependency or unrelated source file
changed. Evidence contains no raw credentials, tokens, cookie values or encoded
password hashes.

## Exact change inventory and retained limits

Tracked changes (five files):

- `docs/T08-security-design-and-plan.md`
- `src/network_monitoring/application/auth.py`
- `src/network_monitoring/application/auth_ports.py`
- `src/network_monitoring/infrastructure/auth/adapters.py`
- `src/network_monitoring/infrastructure/persistence/sessions.py`

Previously untracked P6 files updated during this task (three files):

- `scripts/check_auth_contention.py`: added `--matrix-only` so forced-lock can
  wait until both platforms pass; workload and gate evaluation unchanged.
- `scripts/diagnose_auth_contention.py`: callable-clock observation adaptation.
- `docs/T08-P6-phase-a.md`: continuation link/status; original failure report kept.

New files added during this task (six files):

- `tests/test_session_transaction_time.py`
- `docs/T08-P6-transaction-time-correction.md`
- `docs/T08-P6-transaction-time-verification.json`
- `docs/T08-P6-transaction-time-diagnostic.json`
- `docs/T08-P6-benchmark-windows-transaction-time.json`
- `docs/T08-P6-benchmark-arch-transaction-time.json`

Seven other prior untracked P6 files remain unchanged. Total working-tree
inventory: five tracked modifications and sixteen untracked files; index clean,
HEAD unchanged. The complete `git status`, source hashes and audit are in
correction verification. Private setup/transfer/wrapper artifacts remain ignored.

**Gate A remains conditional/open; P1-EX-WIN-NOSWAP-01 remains unresolved.**
P4 still does not bound all HTTP connections, and cancelled session insertion can
commit without token delivery. P5 role-insert/COMMIT fault injections and real-
terminal hidden-input observations remain prior coverage limitations. Trusted
file writers, one worker, operational loopback-proxy trust and every qualified
P1-P5 limit remain. Phase B tooling/TLS/browser/disposable-environment/trust
prerequisites and independent acceptance review remain pending. No TLS tools,
CA/trust/hosts changes, T09/T10 work, commit/push/merge or production-readiness
claim occurred.

Stop for design review of the concurrency=20 p99 failure. The approved timestamp
correction is verified; complete P6 acceptance is not established.
