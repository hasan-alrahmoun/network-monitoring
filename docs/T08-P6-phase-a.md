> 2026-10-24 continuation: the owner stopped performance redesign and authorized
> independent forced-lock safety verification after the recorded 35/36 result.
> Both platforms passed those separate safety checks. The Arch p95 exception is
> unresolved, Phase B is unverified and Gate A remains conditional/open. See the
> [qualified MVP status](T08-P6-MVP-qualified-status.md) and
> [final verification](T08-P6-MVP-verification.json). The report below, including
> its earlier not-run/stop/inventory statements, describes the historical task.

# T08 P6 Phase A continuation: bounded fair writer admission

Current status (2026-10-24): bounded fair admission passed both safe regressions
(968 passed / 8 intentional WAL skips) and the single Windows diagnostic. All
36 new official runs were measured: Windows 18 passed; Arch 17 passed and final B/20/3
failed p95 at 293.910 ms >250 ms. Both formal forced-lock experiments remain not run.
See the [fair-writer report](T08-P6-fair-writer-admission.md) for the complete
per-run records, design, source provenance and mandatory stop. Gate A remains
conditional/open; no further redesign or performance tuning was undertaken.

The earlier continuation reports below are preserved as historical evidence.
Their old inventories and source claims apply to those recorded snapshots.

---

# T08 P6 Phase A continuation: transaction-time correction

Current status (2026-10-24): the approved transaction-time correction passed
targeted tests, both safe regressions (953 passed / 8 intentional WAL skips) and
the Windows diagnostic (1000 HTTP 200, zero 503). The new official campaign
stopped at Windows A/20/1: p99 2239.318 ms exceeds the unchanged 1000 ms gate.
Six new runs passed, one failed, 29 were not run; neither formal lock experiment
started. See the [correction and verification report](T08-P6-transaction-time-correction.md).
Gate A remains conditional/open.

The report below preserves the separate pre-correction campaign and its original
218 HTTP 503 failure. Its old source/inventory statements describe that historical
snapshot, not the corrected current tree. No historical measurement was replaced.

---

# T08 P6 Phase A: stopped at Windows HTTP matrix failure

Recorded 2026-10-24 (Europe/Istanbul). **Phase A is incomplete and requires design
review.** Pending Arch preflight passed. The official matrix then stopped at
Windows shared-session concurrency 5, repetition 1, because 218 of 1000 requests
returned generic HTTP 503. No application changes, parameter retuning or benchmark
reruns followed. No P6/full T08 acceptance or production readiness is claimed.

## Source snapshot and completed prerequisites

Repository `hasan-alrahmoun/network-monitoring`, branch
`feature/t08-p6-final-security-acceptance`, HEAD/baseline
`94a1670b03cfdf745762243a9b260c989363c798`.
All 104 manifest hashes match on Windows and Arch: 102 baseline files plus the
new runner and its tests. Report files are excluded from the tested-source
manifest to avoid recursive hashing. The runner and its tests were unchanged
throughout this execution. Existing source, tests, migrations and historical
evidence are unchanged; seven P6 files remain untracked, unstaged and uncommitted.

The previous Arch regression blocker was cleared before this execution. Its
existing diagnostic summary and pytest log confirm **933 passed, 8 intentional
WAL skips in 61.78 seconds**, exit 0, with no source mismatches. The original
slowdown remains unexplained; no hanging test was reproduced. Windows already
passed **933 tests with 8 intentional WAL skips** in 76.18 seconds. The 16 new
harness tests passed on both systems. No full regression or harness-test suite
was repeated during this execution. Original timeout evidence is retained in
[structured verification](T08-P6-verification.json), with its later resolution.

## Pending Arch preflight: passed

The existing private Arch project and locked editable environment were reused:
`/home/hasan/t08-p6-verify.BzAL8q1l/project` and its sibling `venv`.
The pending-only preflight used the canonical absolute interpreter path,
`/home/hasan/t08-p6-verify.BzAL8q1l/venv/bin/python -W error`.

- Dependency import/version checks and `python -m pip check`: passed.
- `scripts/check_startup.py`: standalone production launcher, real loopback
  `GET /health`, HTTP 200 and `{"status": "ok"}`; server cleaned up.
- Existing `test_p2_cycle_preserves_t07`: passed, including T07 data preservation.
- Fresh disposable database: upgrade head, repeated upgrade head, schema check,
  downgrade 0001, re-upgrade head, schema check: passed.
- Final revision 0002; `integrity_check = ok`; zero foreign-key violations;
  DELETE / FULL / FK ON / 5000 ms: passed.
- Source identity before/after: all 104 matched. Final read-only Arch audit found
  no remaining verification process or open verification SQLite handle.

An initial relative `../venv/bin/python` invocation exited before executing the
script because Python 3.14 raised a sys.prefix RuntimeWarning under `-W error`.
Using the existing canonical absolute interpreter path resolved that invocation
issue. No dependency, source or runtime setting was changed.

## Official workload and execution

The unchanged [real-TCP runner](../scripts/check_auth_contention.py) executed the
production `GET /auth/me` route, one spawned worker, the existing 32-worker /
32-admitted-job DB executor and NullPool independent connections. Each run used a
fresh disposable migrated revision-0002 SQLite database with DELETE/FULL/FK ON and
5000 ms busy timeout. Fixture credentials stayed in memory and transient databases.
No login or password hashing occurred in measured requests.

Each of the four executed runs completed 100 successful sequential warm-up
requests, followed by exactly 1000 measured requests. Activity reset used a
forward-only P2 touch. Closed-loop HTTP/1.1 clients used one keep-alive connection
each, a start barrier, no retries or think time, six-second individual deadlines
and the unchanged 120-second measured-run deadline. No request timed out or
remained unfinished. The external campaign wrapper allowed **3600 seconds** and
exited 1 after the failed run, without timing out. It did not alter either HTTP
deadline. Its exact command and elapsed time are in structured verification.

Percentiles use nearest rank over every completed request, including failures.
Each run's full 1000-request record, successful-only latency distribution, status
counts, server snapshots, source manifest, database checks and gate decisions are
preserved in the [Windows ledger](T08-P6-benchmark-windows.json).

| Windows run (shared session A) | Completed / HTTP 200 | Overall p50 / p95 / p99 / max ms | Completed req/s | Decision |
| --- | --- | --- | --- | --- |
| concurrency 1, repetition 1 | 1000 / 1000 | 5.853 / 7.220 / 7.947 / 12.014 | 165.421 | Pass |
| concurrency 1, repetition 2 | 1000 / 1000 | 6.414 / 9.875 / 11.425 / 12.666 | 146.077 | Pass |
| concurrency 1, repetition 3 | 1000 / 1000 | 6.251 / 7.912 / 9.698 / 12.862 | 155.065 | Pass |
| concurrency 5, repetition 1 | 1000 / 782 | 7.281 / 131.314 / 330.719 / 972.496 | 155.155 | **Fail: 218 generic 503** |

The failed run's successful throughput was 121.331 requests/second. Successful-only
p95/p99 were 21.836/38.023 ms; those figures do not replace overall percentiles.
Its latency, completion, deadline, session invariants, integrity and FK gates
passed. All HTTP 200 responses had expected identity/role, and all recorded
responses were HTTP/1.1. No revocation, immutable-field change or corruption was
recorded. All four fixtures were disposed after clean server shutdown and zero
outstanding DB reservations.

**Failure classification remains unresolved.** The failed run returned 218
validated generic 503 responses (21.8%), while its SQLAlchemy handle_error listener
emitted no busy/locked or other SQLAlchemy error counter. The runner therefore
recorded `busy_503 = 0` and `unexpected_failures = 218`, failing
`zero_other_failures`. That zero is an instrumentation observation, not proof
that no native SQLite contention error occurred. Neither raw exception details
nor a confirmed cause are available. These 503s cannot be accepted as tolerated
busy errors; even if all were later attributed to busy errors, 218 exceeds the
unchanged allowance of one. No cause, vulnerability or fix is inferred here.

**Execution stopped at the first failed run as required by design section 3.1.**
Four of the planned 36 runs were measured: three pass and one fail. The remaining
14 Windows runs and all 18 Arch runs are explicitly `not_run` in their ledgers.
The separate-session alternating-role profile was not reached. No missing run is
treated as a pass. The [Arch ledger](T08-P6-benchmark-arch.json) contains its full
18-cell pending inventory; no Arch HTTP latency or throughput is claimed.

## Platform and runtime provenance

Windows: Windows 11 build 26200, Python 3.14.3, SQLite 3.50.4; Intel Core i7-13650HX,
14 cores / 20 logical processors; 16,777,953,280 bytes RAM; NVMe WD PC SN740 SSD,
512,110,190,592 bytes. The sandboxed hardware query returned empty fields; a
separate elevated read-only CIM query collected the hardware supplement after
measurement. The original runner output is retained with its SHA-256. Temporary
SQLite files used the local platform temporary directory.

Load driver httpx2 2.16.0 / httpcore2 2.16.0; Uvicorn 0.54.0; AnyIO 4.15.1;
h11 0.16.0; SQLAlchemy 2.0.55; Alembic 1.20.1; argon2-cffi 25.1.0. Driver retries,
redirects, HTTP/2 and environment proxies were disabled. Per-run snapshots record
actual DB/lifecycle thread counts, CPU time, working set, connection counts,
executor capacity and zero hash reservations. Capacity is 32 DB workers, not a
claim that the process always has 32 threads.

Arch preflight: Linux 7.2.9-arch1-1 x86_64 / glibc 2.44, Python 3.14.8,
SQLite 3.54.0. Its dependency import and pip-check outputs are preserved. Arch
benchmark hardware/runtime collection was not started because execution stopped
on Windows; Windows measurements cannot establish Arch acceptance.

## Forced-lock recovery: not run

Neither platform's formal real-HTTP held-writer experiment was started. The
normal-load matrix did not pass, so the required prerequisite was not met.
No forced-lock failure/recovery result is claimed, and no intentional failures
are mixed into the four normal-load records. Existing regression lock tests are
not substitutes for the formal HTTP experiment.

## Phase B and retained limitations

[Phase B readiness](T08-P6-phase-b-readiness.md) remains pending. mkcert/Caddy are
not available on the previously checked PATHs; Windows Edge is present, no
supported Arch browser was found on the tested PATH, browser-specific CA trust
is not established, and a disposable Windows environment is unconfirmed.
No tooling installation, CA/trust/hosts change, certificate generation or
insecure TLS bypass occurred. The pending Arch preflight reconfirmed source
binding to 127.0.0.2 and unchanged tool availability.

Gate A remains conditional/open. P1-EX-WIN-NOSWAP-01 remains unresolved. P4's DB
executor does not bound total HTTP connections, and cancelled session insertions
may commit without token delivery. P5 role-insert/COMMIT fault injections and
physical-terminal hidden-input verification remain coverage limitations. All
qualified P1-P5 limits, including trusted file writers, one worker and operational
loopback-proxy trust, remain. Phase B and independent acceptance review remain
outstanding. Phase A is blocked by the official HTTP failure.

## Exact changed-file inventory and repository status

Seven files are new, unstaged and uncommitted:

- `scripts/check_auth_contention.py` (unchanged verified runner)
- `tests/test_auth_contention_harness.py` (unchanged verified helper tests)
- `docs/T08-P6-phase-a.md`
- `docs/T08-P6-phase-b-readiness.md`
- `docs/T08-P6-benchmark-windows.json`
- `docs/T08-P6-benchmark-arch.json`
- `docs/T08-P6-verification.json`

Only the five P6 evidence/report files were updated during this execution.
HEAD and index remain at the requested baseline; tracked diff and staged diff
are empty. Setup/transfer/raw-log artifacts remain ignored. Evidence contains no
raw credentials, tokens, password hashes or cookies. No production/test/migration
change, retry, authorization cache, timeout/journal change, commit, push, merge,
T09/T10 work or ZIP review package was made. Stop for design review of Windows
A/5/1; the remaining matrix and forced-lock experiments remain pending.
