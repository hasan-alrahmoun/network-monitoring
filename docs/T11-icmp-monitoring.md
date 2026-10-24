# T11: operational ICMP and atomic outage records

Baseline: `0b572b0a036c2331d2f101f15ddd8f7f07ef913f`.
Branch: `feature/t11-icmp-monitoring`.

## Authority and implementation contract

The owner explicitly defines T11 as PB-07/PB-08/PB-10 plus the minimal automatic
outage lifecycle required by UC-06. Acknowledgement interfaces, notifications,
SNMP, credential resolution, Syslog and dashboards are excluded.

Recovered source provenance: Planning/Architecture attachment SHA-256
`5848622a877d23ce538f333bb0be8f572d1a8fe8d264dd379369b86c190bc867`;
approved SRS amendments `fefed1f6969aabf624596d2d813c4ed85c2bffc302210c2512586649e54418ad`;
Use Cases v1.1 `6f88035237cf2ba7cdffac4200d65e5417fcc96f51fb840b4ee495121f215477`.
The numbered original execution plan ends at T10; this task boundary is the
owner's explicit continuation, preserving UC-06 and architecture invariants.

Decisions recorded before implementation:

- SUCCESS sets UP and resets failures. NO_RESPONSE increments a saturating 0..2
  counter; the second valid nonresponse sets DOWN. EXECUTION_ERROR changes neither
  state nor counter. Disabling preserves state; re-enabling resets the counter.
- Persist every eligible result, with RTT only for SUCCESS. A genuine DOWN
  transition creates one OPEN alert. DOWN nonresponses create no duplicates.
  DOWN-to-UP resolves the existing OPEN or ACKNOWLEDGED alert without changing
  acknowledgement metadata. Initial UNKNOWN-to-UP has no recovery alert.
- One OS lock owns monitoring for each canonical database path across processes.
  One central scheduler submits only available capacity; default 20 concurrent
  jobs, configurable 1..20, with no artificial registered-device cap. No per-device
  overlap, unlimited task backlog or catch-up bursts. Use persisted T10 intervals.
- Probe receive timeout defaults to two seconds; a separate finite process
  deadline includes startup/cleanup overhead. Watchdog expiration is EXECUTION_ERROR,
  never proof of nonresponse. Reuse the existing Windows/Linux probe adapter;
  discard diagnostic exception contents at the worker boundary.
- All database work uses the existing 32-job executor. Network work occurs outside
  transactions. Claims and final writes use existing fair writer admission and
  BEGIN IMMEDIATE, DELETE/FULL/FK ON/5000 ms, with no hidden database retries.
- Minimal additive revision 0003 stores counters, generations, issued/applied
  sequences, claims, due times and UTC watermarks. Existing tables cannot retain
  these invariants across restarts. Database triggers invalidate claims on actual
  device/config changes, including change-then-restore edits, and reset counters
  on re-enable/address changes. Existing migrations and historical rows are kept.
- Final persistence rechecks claim, generation, enabled/nondeleted eligibility,
  ordering and clock validity. Stale/replayed results have no historical/state/
  alert effect. Check insertion, state/counter update, transition and alert change
  commit together. Restart clears abandoned claims without fabricating results or
  alerts. Existing inconsistent state/alert pairs fail closed for reconciliation.
- Monitoring is explicitly enabled through launcher configuration; ASGI factories
  and existing non-monitoring deployments remain network-inactive by default.
  Shutdown stops admissions, ends probe workers, drains result/claim transactions,
  then releases ownership before existing executor/engine teardown.

## Verification and operational instructions

Migrate offline with `python -m alembic -x database=ABSOLUTE_PRIVATE_DATABASE_PATH
upgrade head`, then use the supported one-worker `network_monitoring.serve`
launcher with the existing required authentication configuration. Set
`NM_ICMP_MONITORING=true` to enable polling. Optional `NM_ICMP_CONCURRENCY` is
1..20 (default 20); `NM_ICMP_TIMEOUT_SECONDS` is finite 0.001..60 (default 2).
The worker deadline is the receive timeout plus two seconds. Interval ownership
comes from the persisted device configuration, not these process settings.
Revision 0002 remains usable with monitoring off; enabling requires explicit
revision 0003. No schema upgrade runs at application startup.

Linux runtime installations now include the existing pinned `icmplib==3.0.4`;
the development lock and adapter version are unchanged. Linux needs permission
for unprivileged ICMP datagram sockets; no raw-socket/root fallback or system
permission change is performed. Windows uses the existing native ICMP API.
Worker environments exclude application secrets, credentials and agent sockets.
Results transfer only a bounded status/RTT pair, without native exception text.

The ownership sidecar `<database>.icmp-owner.lock` must stay beside the private
database on a local filesystem supporting the platform's file locks. Never unlink
or replace it while running. Use one canonical database path; hard-link aliases,
database replacement while active and multi-host/network-filesystem ownership
are outside this guarantee. An OS crash releases the lock; the next owner clears
abandoned claims and preserves committed history/state/alerts. Child workers
also exit when their parent dies. A migration downgrade discards only the new
runtime counters/claims; historical checks, transitions and alerts remain.

A storage/admission/clock consistency failure stops scheduling and makes public
`/health` return only generic 503. Inspect private operational diagnostics,
correct the cause and restart; there is no automatic database retry. A legacy
DOWN device without a matching unresolved alert (or the reverse) requires operator
reconciliation before monitoring can proceed. Startup never invents an outage.
Per-probe execution errors are persisted without stopping healthy scheduling or
changing availability/counters. Address, enable/delete and actual monitoring
configuration edits fence in-flight work; a name-only edit does not. Disabled
devices keep their prior state and open outage until a valid recovery after
re-enable. Shutdown discards unfinished probe results, clears owned claims and
drains native database work under the existing shutdown policy.

Completed verification, 2026-10-24:

| Platform | Runtime | Full WAL-safe regression, warnings as errors |
| --- | --- | --- |
| Windows 11, build 26200 | Python 3.14.3 / SQLite 3.50.4 | **1277 passed, 8 intentional WAL skips**, 240.65 s |
| Arch VM, Linux 7.0.12-arch1-1, glibc 2.43 | Python 3.14.5 / SQLite 3.53.2 | **1277 passed, 8 intentional WAL skips**, 276.96 s |

- Targeted verification preceded both full runs: 394 passed across monitoring,
  persistence and affected HTTP/user/device tests; final worker/parser and
  dependency checks also passed. The full suites include 52 additional cases:
  27 persistence/state/alert cases, 24 scheduler/worker cases and one Linux
  runtime-dependency case.
- Both full runs used `python -W error scripts/check_t07.py`, with the existing
  DELETE-only guard and eight pre-fixture WAL exclusions. Private pytest temp/
  cache roots avoid the previously documented Windows access-denied directories.
  No unsafe WAL experiment, performance campaign or TLS tooling was run.
- Dependency import/version validation and `pip check` passed on both. Existing
  pinned environments were reused, with local project metadata refreshed; an
  ignored stale Windows egg-info directory was regenerated before full testing.
- Disposable upgrade, repeated upgrade, schema check, downgrade to 0001,
  re-upgrade and schema check passed on both. Final revision **0003**;
  `integrity_check=ok`, zero FK violations, DELETE/FULL, FK ON and busy timeout
  **5000 ms**. A separate regression preserves historical checks/transitions/
  alerts across 0003 downgrade/re-upgrade.
- Real application startup and `/health -> 200` passed on both. Additional
  monitoring-enabled production-launcher checks used real loopback HTTP and
  actual ICMP to 127.0.0.1. Windows RTT was 0.0 ms; Arch RTT was 1.332283 ms
  in this single functional observation, not a performance measurement.
  Both persisted SUCCESS, UP and counter zero, then performed orderly lifespan
  shutdown with zero claims, DB/probe jobs or children, closed DB executors,
  released ownership, integrity `ok` and zero FK violations.
- Tests exercise threshold/reset/error rules, re-enable, configuration ABA edits,
  stale/duplicate/out-of-order completion, concurrent independent engines, rollback
  at each statement and COMMIT, process death before/after COMMIT, outage
  deduplication, ACKNOWLEDGED recovery metadata, cross-process owner conflicts,
  crash-release, concurrency limits, no overlap, malformed worker output,
  finite worker deadlines, caller cancellation and clean lifespan teardown.
  Targeted testing found the Windows venv redirector has a different PID from
  its interpreter; workers now launch the native interpreter with the verified
  module paths, and a PID regression checks actual kill/wait ownership.

All **102 source/test/configuration files** matched between Windows and Arch,
with hashes checked before and after verification and again locally. The source
set is tracked/untracked nonignored files under `src`, `tests`, `scripts`,
`migrations`, plus README, pyproject, dependency lock, Alembic configuration,
Python version and example environment. SHA-256 of the sorted compact JSON
filename/hash manifest is
`e362a0357905071ac4aa96f538f7c501321b62581c41cf3878fe0d4b26388c7d`.
Verification imported from the synchronized source tree. Arch transfer/execution
used strict host-key checking, the independently verified pinned ED25519 key and
the existing project key with `IdentitiesOnly=yes`. No trust settings changed.
The final documentation record was completed after the frozen-source checks.

Changed-file inventory (21 files):

- Configuration/documentation: `.env.example`, `README.md`, `pyproject.toml`,
  `docs/T11-icmp-monitoring.md`.
- Domain/application: `src/network_monitoring/domain/availability.py`,
  `src/network_monitoring/application/monitoring.py`,
  `src/network_monitoring/application/icmp_scheduler.py`.
- Infrastructure: `src/network_monitoring/infrastructure/icmp_runtime.py`,
  `src/network_monitoring/infrastructure/icmp_worker.py`,
  `src/network_monitoring/infrastructure/persistence/monitoring.py`,
  `src/network_monitoring/infrastructure/persistence/models.py`,
  `src/network_monitoring/infrastructure/auth/runtime.py`,
  `src/network_monitoring/infrastructure/auth/maintenance.py`.
- Integration/migration: `src/network_monitoring/main.py`,
  `src/network_monitoring/serve.py`, `src/network_monitoring/presentation/routes.py`,
  `migrations/versions/0003_icmp_monitoring.py`.
- Tests: `tests/test_icmp_monitoring.py`, `tests/test_icmp_runtime.py`,
  `tests/test_persistence.py`, `tests/test_development_dependencies.py`.

Only the additive migration is new; revisions 0001/0002, SQLite settings,
authorization semantics, writer admission, executor capacity and acceptance
thresholds remain unchanged. Disposable verification helpers and raw outputs
stay outside the proposed change set. `git diff --check` passed.

## Limits

All [T08 qualified-MVP exceptions](T08-P6-MVP-qualified-status.md) remain: the Arch
p95 miss, unverified HTTPS/browser acceptance, conditional/open Gate A and prior
P1/P4/P5 limitations. This does not establish production readiness. The unresolved
Arch P6 p95 is 293.910 ms against 250 ms (35/36 official runs passed); HTTPS/browser
acceptance remains pending. Full multi-device soak/capacity (including the SRS
20-device/10-minute deployment baseline), physical network/nonresponse behavior,
power-loss/filesystem durability and deployed acceptance remain distinct from
these functional checks. Process-crash tests do not simulate power failure.
Native database/filesystem shutdown limits remain those of the existing DB
executor policy. No additional feature stage is authorized here.
