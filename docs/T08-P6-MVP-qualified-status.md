# T08 P6: qualified university MVP development status

Owner decision, 2026-10-24: stop performance redesign and submit this implementation
for university MVP review with an explicit unresolved performance exception.
This is qualified development readiness, subject to owner review. It is not full
T08 acceptance or production certification. Gate A remains conditional/open.

| Verification area | Status and evidence |
| --- | --- |
| Functional/security verification in the tested scope | Completed: Windows and Arch each 968 passed, 8 intentional WAL skips; independent lock safety and final focused checks below. Prior P1/P4/P5 qualifications remain. |
| Advanced performance acceptance | Incomplete: 35/36 official runs passed; one unresolved Arch p95 exception. |
| Deployed HTTPS/browser acceptance | Incomplete and unverified on both platforms; Phase B has not run. |
| University MVP development readiness | Submitted for owner review under the explicit performance exception; no further tuning authorized. |

## Unresolved performance exception: T08-P6-EX-ARCH-P95-01

Windows: 18/18 passed. Arch: 17/18 passed. Arch separate sessions, concurrency 20,
repetition 3 returned 1000 HTTP 200 with zero errors, but **p95 293.909902 ms
exceeds the original 250 ms requirement**. p50 was 204.320605 ms, p99 323.582326 ms,
maximum 367.917215 ms; throughput 105.086957 requests/s. Integrity, foreign keys,
identity/role, session invariants and cleanup passed. This run remains FAILED;
neither aggregation nor the independent safety checks change that decision.

All 36,000 measured requests completed with HTTP 200. Every official run retains
its own 100 successful warm-ups, 1000 requests, latency/throughput, gates and raw
rows in the [Windows ledger](T08-P6-benchmark-windows-fair-writer.json) and
[Arch ledger](T08-P6-benchmark-arch-fair-writer.json). The thresholds and workload
are unchanged. No matrix was rerun for this management decision.

## Independent held-writer safety checks

The owner explicitly authorized a sequence deviation after the performance miss.
These are separate safety experiments, not performance acceptance runs. Each
used a disposable migrated database and the production GET /auth/me route over
real loopback HTTP, one worker, DELETE/FULL, busy timeout 5000 ms, capacity 32,
100 successful warm-ups and no retries. An independent engine held a writer lock
through the failed request, longer than the configured SQLite busy timeout.

| Platform | Held-lock response | Recovery after unlock | Result |
| --- | --- | --- | --- |
| Windows | Generic 503, 5501.663400 ms | Correct identity/role, 200, 12.393300 ms | Passed |
| Arch | Generic 503, 5087.229609 ms | Correct identity/role, 200, 49.367215 ms | Passed |

The 503 body was exactly `{"detail":"service_unavailable"}`. Each platform
recorded one SQLite busy/locked error, no unauthorized grant, unchanged immutable
session fields and revocation state, `integrity_check=ok`, zero FK violations,
zero remaining DB reservations and orderly DB/hash executor shutdown. The server
process exited successfully and the disposable fixture was removed. Evidence:
[Windows](T08-P6-forced-lock-windows.json), [Arch](T08-P6-forced-lock-arch.json).
The outer wrapper deadline was 180 s; the individual request deadline remained
6 s. Cancellation/admission cleanup is also covered by the final focused tests.

## Functional verification and provenance

The frozen 109-file source snapshot passed the full safe regression before the
official campaign: Windows **968 passed, 8 intentional WAL skips in 71.56 s**;
Arch **968 passed, 8 intentional WAL skips in 65.89 s**. Warnings were errors.
Dependency validation, real /health startup, explicit upgrade/repeated upgrade,
schema checks, downgrade to 0001/re-upgrade, integrity and FK checks passed.
See [full verification](T08-P6-fair-writer-verification.json).

The final proposal removes only two standalone diagnostic scripts; their hashes
and historical measurements remain recorded. No runtime, dependency, migration,
official harness or regression-test bytes changed after those full regressions.
The remaining source snapshot is identical on Windows and Arch. README and this
security-plan continuation are documentation-only updates. The final focused
writer/time/harness run passed **51 tests on each platform** (Windows 2.17 s, Arch
1.80 s); real /health returned 200 on both, followed by shutdown. Hash comparison
and exact command outputs are recorded
in [final verification](T08-P6-MVP-verification.json), including exact commands,
outputs and changed-file inventory. A full regression or matrix repeat was not
needed. Private diagnostic wrappers and archived scripts are excluded from the PR.

## Historical findings and corrections

- The original Windows shared-session 5/1 run had 218 generic HTTP 503 responses.
  The focused diagnostic attributed failures to invalid_clock from sampling
  before writer acquisition. The approved correction samples exactly once after
  BEGIN IMMEDIATE, reusing that instant for failure-only diagnosis; current role,
  expiry, revocation, monotonic activity and post-commit grant rules remain.
  See [503 investigation](T08-P6-503-diagnostic.md) and
  [transaction-time correction](T08-P6-transaction-time-correction.md).
- The corrected Windows 20/1 run still failed p99 at 2239.318 ms. Focused timing
  found writer contention/overtaking, with the BEGIN path accounting for 99.41%
  of aggregate server time among slow requests. The approved engine-local FIFO
  writer admission now keeps its turn through native commit/rollback/close,
  admits at most 32 owner plus waiters inside existing DB jobs, and has a finite
  admission wait. Read transactions stay independent; external writers remain
  subject to SQLite's unchanged timeout. See [p99 investigation](T08-P6-p99-investigation.md)
  and [writer-admission report](T08-P6-fair-writer-admission.md).

Original failed measurements and diagnostic ledgers remain historical evidence;
later success does not erase them. No retries, cache, touch debounce, capacity
increase, SQLite policy change, threshold change or new optimization was made.

## Outstanding limitations and next gate

P1-EX-WIN-NOSWAP-01 remains unresolved: Windows no-swap/resource evidence is
incomplete. P4 does not bound total HTTP connections; cancelled session insertion
may commit without token delivery. P5 role-insert/COMMIT fault injection and real
terminal hidden-input observations remain coverage gaps. Prior P1-P5 limitations,
trusted database/file writers, one process and loopback proxy trust still apply.

[Phase B prerequisites](T08-P6-phase-b-readiness.md) remain pending: disposable
environments, separately authorized TLS/browser tooling and CA trust setup, then
real HTTPS/cookie/CSRF/proxy/browser observations on Windows and Arch. No TLS
tools were installed, no trust stores or hosts files changed, and no browser
acceptance was claimed. The PR must be reviewed with these incomplete gates and
the unresolved performance exception visible. Do not merge or start T09 here.

## Proposed change inventory

- `README.md`
- `docs/T08-P6-503-diagnostic.json`
- `docs/T08-P6-503-diagnostic.md`
- `docs/T08-P6-MVP-qualified-status.md`
- `docs/T08-P6-MVP-verification.json`
- `docs/T08-P6-benchmark-arch-fair-writer.json`
- `docs/T08-P6-benchmark-arch-transaction-time.json`
- `docs/T08-P6-benchmark-arch.json`
- `docs/T08-P6-benchmark-windows-fair-writer.json`
- `docs/T08-P6-benchmark-windows-transaction-time.json`
- `docs/T08-P6-benchmark-windows.json`
- `docs/T08-P6-fair-writer-admission.md`
- `docs/T08-P6-fair-writer-diagnostic.json`
- `docs/T08-P6-fair-writer-verification.json`
- `docs/T08-P6-forced-lock-arch.json`
- `docs/T08-P6-forced-lock-windows.json`
- `docs/T08-P6-p99-diagnostic.json`
- `docs/T08-P6-p99-investigation.md`
- `docs/T08-P6-phase-a.md`
- `docs/T08-P6-phase-b-readiness.md`
- `docs/T08-P6-transaction-time-correction.md`
- `docs/T08-P6-transaction-time-diagnostic.json`
- `docs/T08-P6-transaction-time-verification.json`
- `docs/T08-P6-verification.json`
- `docs/T08-security-design-and-plan.md`
- `scripts/check_auth_contention.py`
- `src/network_monitoring/application/auth.py`
- `src/network_monitoring/application/auth_ports.py`
- `src/network_monitoring/infrastructure/auth/adapters.py`
- `src/network_monitoring/infrastructure/persistence/database.py`
- `src/network_monitoring/infrastructure/persistence/sessions.py`
- `src/network_monitoring/infrastructure/persistence/writer_admission.py`
- `tests/test_auth_contention_harness.py`
- `tests/test_session_transaction_time.py`
- `tests/test_writer_admission.py`

35 proposed files; the two diagnostic scripts are not included. The final
commit and PR identify the published snapshot; prior inventories are historical.
