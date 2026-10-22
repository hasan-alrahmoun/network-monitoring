# T06: SQLite concurrency feasibility

> Historical T06 report. The [conditional Gate A decision](Gate-A-conditional-decision.md)
> records the subsequent Windows DELETE + FULL recommendation, candidate 5000 ms
> timeout and remaining conditions. The assistant's review following verification
> of `8a51bd6` conditionally accepted the Windows SQLite approach for storage-layer
> design. This is not explicit user approval of Gate A or T07 implementation
> authorization; full Gate A closure and production readiness have not been granted;
> T07 is not started. SQLite 3.50.4 is unsafe for WAL: do not run the all-mode
> benchmark or unfiltered SQLite tests on it. Commands and WAL results below are
> historical evidence, not permission to repeat unsafe execution.

## Authority, acceptance and unavailable documents

The SRS v1.3, Architecture & Technical Design v1.1, Planning Package v1.0 and
Sprint 1 Execution Plan v1.0 are **not available as repository files**. They were
not reviewed and no provisions from them are invented here. Repository history,
README, Python baseline and existing T02–T05 feasibility reports were inspected.
The linked earlier chat exposed reference placeholders, not the missing documents.

For T06, the user's implementation prompt plus subsequent authority clarification
are the operative specification. The clarified Sprint 1 criteria are:

1. Test interleaved SQLite reads and writes.
2. Evaluate WAL and busy timeout.
3. Verify atomic device-state and alert updates within one transaction.
4. Demonstrate no partial updates or unhandled lock errors under a clearly
   defined experimental workload.
5. Document measurements, failures and limitations before production persistence.

The prompt additionally requires independent connections for ICMP/SNMP/Syslog
write analogues, state/alert updates and dashboard reads; rollback/recovery and
integrity checks; latency/throughput/failure measurements; deterministic tests;
Windows evidence and explicit Arch limits. No conflict with available documents
was identified; unavailable-document consistency cannot be established.

Every workload size, concurrency, duration and rate choice below is an
**experimental assumption**, not an approved production requirement. The
20-device reference is a fixture and future validation reference, never a hard
limit or evidence of capacity. No Gate A decision was made by the original T06 run.

## Environment and dependency decision

Actual environment: **Windows-11-10.0.26200-SP0, x86-64**, standard **CPython
3.14.3**, bundled **SQLite 3.50.4**, **SQLAlchemy 2.0.55**, **greenlet 3.5.6**,
existing **typing-extensions 4.16.0**, pytest 9.1.1. SQLAlchemy/greenlet Windows
CPython 3.14 wheels installed successfully. Versions are in the feasibility
extra and lock; no runtime FastAPI dependency or production database is added.

SQLAlchemy Core is checked only against a disposable table with explicit
commit/rollback, an explicit BEGIN event, `isolation_level=None` and `NullPool`.
The experiment deliberately avoids the driver's legacy implicit transaction
behavior. Each engine checkout gets an independent connection; engine disposal
is in finally. No ORM models, sessions, Alembic migrations, dependency injection,
or application repository implementation were introduced. Core compatibility is
evidence that an infrastructure adapter is practical, not approval of a final
session/pool/transaction design. See [SQLAlchemy SQLite documentation](https://docs.sqlalchemy.org/en/20/dialects/sqlite.html).

### Material WAL-version limitation

SQLite's official [WAL documentation, section 11](https://sqlite.org/wal.html)
identifies the WAL-reset corruption bug in versions through 3.51.2, fixed in
3.51.3+ and backports including 3.50.7. **This machine's 3.50.4 is affected.**
Multiple connections writing/checkpointing are relevant to the reported race.
Successful small tests and `integrity_check` cannot exclude that rare defect.
No bundled/system SQLite upgrade was performed. Require a patched SQLite runtime
and repeat validation before considering production WAL. Journal and timeout
measurements below remain local feasibility observations, not a safety guarantee.

## Isolation and configuration

All database files live inside a parent-owned `TemporaryDirectory`, removed after
the child exits. File-backed databases are used, never `:memory:`. An external
120-second subprocess deadline terminates a stalled experiment and waits for
process exit before directory cleanup. Threads also have a 10-second start
barrier timeout; lock waits are finite. OS creation/termination/filesystem delays
mean this is not hard real-time execution. No benchmark threads are forcibly
killed individually; the parent owns whole-child termination.

Journal candidates: **WAL** and rollback journal **DELETE**, read back and checked
on initialization. All connections use **synchronous=FULL**. Busy-timeout
candidates: **0, 50 and 5000 ms**, set and read back in correctness tests.
5000 ms is a candidate only, **not an approved final configuration**.
Default WAL auto-checkpoint policy is retained; checkpoint policy is not tuned.

Each of six worker threads opens/owns/closes its own sqlite3 connection; default
thread-affinity checking is retained. No shared connection or cursor is used.
Connections use `isolation_level=None`; SQL explicitly controls transactions:

- Writes use BEGIN IMMEDIATE, all related mutations, then COMMIT.
- Failure after BEGIN triggers ROLLBACK before reuse. Lock failures acquiring
  BEGIN do not cause a spurious rollback of a nonexistent transaction.
- Readers use BEGIN, aggregate queries within one consistent snapshot, COMMIT.
- Every connection closes in finally; abandoning an active transaction by
  connection close is separately tested to roll it back.

SQLITE_BUSY and SQLITE_LOCKED (including extended-code families) are classified
as LOCK_CONTENTION, constraint errors as INTEGRITY_ERROR, and other errors as
EXECUTION_ERROR. No arbitrary retry loop or discarded failing operation exists.
Transient means retry *may* succeed after the blocker clears; it does not promise
automatic recovery or prescribe production retry semantics. Busy timeout applies
to lock acquisition, not the complete transaction: BEGIN and COMMIT can incur
separate waits, so operation latency can exceed the configured busy interval.

## Experimental workload assumptions

Each of six scenarios runs **320 attempted operations**: 4 writers × 40 write
transactions and 2 readers × 80 read transactions. All start behind a barrier.
After each operation, each worker sleeps **1 ms** (assumed think time); there is
no fixed target arrival rate. Work is a finite closed-loop load, not a realistic
production arrival model.

| Worker analogue | Transaction work (experimental schema only) |
| --- | --- |
| ICMP measurement | Unique ledger ID plus one 128-character sample record |
| SNMP measurement | Same-sized synthetic record; no actual OID data is stored |
| Syslog event | Same-sized synthetic record; no receiver integration |
| State/alert | Unique ledger ID and revision increment in paired state/alert rows, atomically |
| Two dashboard readers | Count ledger rows and join paired revisions to detect inconsistent updates |

Writers and readers each hold their transaction **2 ms**, explicitly injected
to represent short processing while holding a transaction. This is an assumption,
not a measured application transaction duration. State operations select from
**20 synthetic keys** by modulo purely for the fixture; these are not production
device or alert models. No transitions, alert generation or lifecycle is modeled.
Schema names are prefixed `experiment_`; nothing is imported by FastAPI.

Each write's unique key appears in an expected-success set only after COMMIT.
Final validation compares exact committed IDs and sample IDs, checks paired
state/alert revisions and total revision count against successful state commits,
and runs PRAGMA integrity_check. PRIMARY KEY enforces unique IDs; a duplicate
commit attempt is tested to fail without removing the original record.
Each scenario then injects a failure between state and alert mutations, verifies
both tables unchanged and no failed ledger record, and commits a separate recovery
sample to prove usability after the workload. These audit operations are excluded
from workload operation counts and latency/throughput measurements.

## Actual Windows measurements

Machine-readable final observations: [T06-sqlite-results.json](T06-sqlite-results.json).
This is a single small run per configuration, not a controlled statistical
comparison. Thread scheduling and disk/cache state affect results. Scenarios run
in WAL then DELETE order, without cache flushing or randomized ordering.

| Journal | Busy ms | Write success / 160 | Write locks | Read success / 160 | Read locks | Elapsed s | Write p95 ms | Read p95 ms | Commits/s | Successful ops/s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| WAL | 0 | 26 | 134 | 160 | 0 | 0.3262 | 3.337 | 2.839 | 79.70 | 570.14 |
| WAL | 50 | 149 | 11 | 160 | 0 | 0.6859 | 35.252 | 2.671 | 217.24 | 450.52 |
| WAL | 5000 | 160 | 0 | 160 | 0 | 0.8426 | 33.638 | 2.828 | 189.89 | 379.78 |
| DELETE | 0 | 32 | 128 | 155 | 5 | 0.4959 | 15.816 | 13.192 | 64.53 | 377.08 |
| DELETE | 50 | 146 | 14 | 160 | 0 | 1.9739 | 39.243 | 61.623 | 73.96 | 155.02 |
| DELETE | 5000 | 160 | 0 | 160 | 0 | 2.2561 | 25.943 | 60.148 | 70.92 | 141.84 |

All failed workload operations in this run were classified lock contention;
**zero permanent workload failures**. Total failures by scenario were respectively
134, 11, 0, 133, 14, 0. Failures are visible, not counted as commits. No unhandled
lock exception escaped. The zero-timeout/short-timeout candidates plainly do not
meet a no-failed-operation objective for this workload.

Table p95 values use **successful operations** and nearest-rank percentiles.
The JSON also records attempted/successful/failed/lock/permanent counts by worker,
and min/p50/p95/max latency for **all attempts** and successful attempts separately.
Latencies span BEGIN through COMMIT/ROLLBACK, including contention and the injected
hold; they exclude connection creation and think time. Elapsed includes worker
connection setup, synchronization, operations and close, but excludes database
initialization and the final integrity audit. Throughput is successful commits or
successful read+write operations divided by that elapsed interval. It is not a
capacity rating; a fail-fast configuration can appear fast by dropping operations.

### Integrity and journal comparison

Exact expected/actual committed record counts were **26, 149, 160, 32, 146, 160**.
Every scenario had **zero missing or unexpected committed IDs, no duplicate IDs,
zero partial state/alert pairs**, and integrity_check=`ok`. State revision sums
were **10, 37, 40, 2, 37, 40**, exactly matching each run's state commits.
All six injected rollbacks and post-contention recovery commits passed.

WAL allowed readers to complete throughout this short writer load and had lower
read latency than DELETE. WAL still serialized writers and produced busy errors
at short timeouts. Deterministic long-snapshot tests demonstrate WAL readers
continue seeing their original snapshot after a concurrent commit, whereas a
DELETE reader can block another connection's commit; that writer rolls back
cleanly and the database remains usable. Both modes hide uncommitted state/alert
half-updates from independent reader connections.

## Exact commands and verification

```powershell
.\.venv-t02\Scripts\python.exe -m pip install SQLAlchemy==2.0.55
.\.venv-t02\Scripts\python.exe -m pip install --no-build-isolation --no-deps -e ".[dev,feasibility]"
.\.venv-t02\Scripts\python.exe -m pytest -W error
.\.venv-t02\Scripts\python.exe scripts/check_sqlite_concurrency.py > docs/T06-sqlite-results.json
.\.venv-t02\Scripts\python.exe -m pip check
.\.venv-t02\Scripts\python.exe scripts/check_startup.py
git diff --check
```

The concurrency command was repeated after adding aggregate distributions and
per-scenario rollback audits; the checked-in JSON and table above are from that
final invocation. Earlier exploratory results were not used as final evidence.
Full regression repeat: **203 passed in 2.20s**, warnings treated as errors
(first run: 203 passed in 2.51s). Dependency check: **No broken requirements
found.** Application startup: **PASS: Uvicorn startup; GET /health -> 200
{"status": "ok"}**. Final `git diff --check` exited **0**; Git's LF/CRLF
conversion notices are informational, not whitespace errors.

The 17 SQLite correctness tests cover both journal modes: commit/rollback,
paired updates, duplicate rejection, held locks with 0/20 ms busy policies,
recovery, independent concurrent reader/writer visibility coordinated by Events,
long snapshots, connection close, non-lock error classification and SQLAlchemy
Core commit/rollback. No benchmark throughput threshold is asserted by pytest;
synchronization waits are bounded and correctness tests avoid latency targets.

To reproduce in a fresh environment use T02 setup, install the lock, then the
feasibility extra with the no-build-isolation/no-deps command above. The experiment
CLI prints JSON and removes all temporary database files; redirect output to a new
file when comparing another machine rather than overwriting these observations.

## Arch Linux status and instructions — not executed

```bash
source .venv/bin/activate
python --version
python -m pip install -r requirements-dev.lock
python -m pip install --no-build-isolation --no-deps -e '.[dev,feasibility]'
python -m pytest -W error
python -m pip check
python scripts/check_startup.py
python scripts/check_sqlite_concurrency.py > T06-arch-results.json
git diff --check
```

Record the linked SQLite runtime, not just Python version, local filesystem,
SQLAlchemy/greenlet versions and full measured results. Use a disposable local
file-backed filesystem; WAL shared-memory assumptions do not fit network
filesystems. Arch installation, package wheels, locking and actual performance
remain **unverified**. No cross-platform success claim is made.

## Provisional recommendation and unresolved decisions

**Superseding Windows recommendation: SQLite DELETE + FULL, with 5000 ms as a
candidate busy timeout per connection; no production safety/capacity guarantee.**
WAL is unsafe on SQLite 3.50.4. Require a patched runtime and separate validation
before reconsidering WAL. See the linked conditional Gate A decision
for the later DELETE-only evidence and planning consequences.
Candidate 5000 ms busy timeout and short, explicit transactions completed this
small load without operation failures. This does not select the final timeout,
writer strategy, pool, transaction hold budget or database backend.

Open decisions/risks: patched runtime selection; Arch results; actual operation
rates and per-device payload volume; mixed bursts and 20-device reference workload;
retention/index/query design; sustained contention and writer fairness; checkpoint
starvation and WAL growth; pooling/session ownership; transaction retry/admission
policy; and latency acceptance thresholds. No thresholds were invented.
Only one process with multiple independent thread-owned connections was measured;
multi-process workloads, crash/power-loss recovery, disk-full/I/O failures, backup,
network filesystems, long-duration retention and load tests were not evaluated.
`synchronous=FULL` and integrity checks do not replace those tests.

## Files and acceptance checklist

- `infrastructure/sqlite_feasibility.py`: isolated disposable schema, transactions,
  concurrency metrics/audit and SQLAlchemy Core compatibility check.
- `scripts/check_sqlite_concurrency.py`: parent deadline and temporary-file cleanup.
- `tests/test_sqlite_feasibility.py`: correctness regressions.
- `pyproject.toml` / `requirements-dev.lock`: pinned feasibility-only SQLAlchemy.
- `README.md`: experiment entry point and separate T07/Gate A boundary.
- This report and `docs/T06-sqlite-results.json`: assumptions and actual evidence.

- [x] Authority clarification and unavailable-document limits recorded.
- [x] WAL/DELETE, busy timeout, independent readers/writers and explicit transactions.
- [x] Five workload analogues with all sizing/rate choices labeled assumptions.
- [x] Atomic state/alert updates, rollback, duplicate/missing detection and recovery.
- [x] Lock failures visible; no arbitrary automatic retries or unhandled lock errors.
- [x] Candidate 5000 ms workload completed without partial writes or operation failures.
- [x] Counts, latency distributions/p95, throughput and integrity evidence recorded.
- [x] Deterministic/full regressions, dependency and startup/health checks run.
- [ ] Patched SQLite runtime and Arch verification remain unresolved.
- [x] No production persistence/models/migrations, protocol changes or alert lifecycle.
- [x] Stop after T06. **T07 not started.** The original run did not decide Gate A;
  the assistant's later Windows-only conditional technical acceptance is documented
  in the linked record. Explicit user authorization for T07 has not been given;
  full Gate A closure and production readiness have not been granted. Its T07
  execution proposal remains review-only and is not implementation authorization.
