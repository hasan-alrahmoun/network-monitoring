# PB-14 P2 targeted diagnostics — architectural review

2026-11-14. Current local uncommitted snapshot, base ae66a16. No application,
migration, index, threshold or acceptance-result changes. No full campaign,
commit, push, PR or merge. Candidate indexes exist only in disposable databases.

## Findings and proposed decisions

1. Propose one additive Syslog index `(source_address, received_at)` for review.
   The original plan searches the time index and tests source on each row. A
   nonexistent source therefore still visits the complete time-window population.
   The candidate changes this to a source/time range seek. Measurements justify
   this proposal; a production migration has deliberately not been implemented.
2. Retain all Windows guards and current connection/authorization behavior.
   The two historical 503s were not reproduced. Current evidence cannot identify
   their underlying delay or justify a code correction. Do not label them BUSY,
   contention, VMware stalls or slow business queries without direct evidence.
3. Keep performance acceptance open. In particular the original per-repetition
   inventory failure remains 1/693 = 0.144300%, exceeding 0.1%. Passing diagnostic
   requests and pooled rates cannot replace it.

## Arch: exact query, plans, cache and instruction counts

Python system runtime on the reachable existing Arch VM, Linux 7.2.15, SQLite
3.54.1. Replayed the exact SQL, parameters, LEFT JOIN, projections and limit from
`arch-cold-reproduction.json`, including source `203.0.113.250` and its archived
24-hour window. No ANALYZE, altered guards or global cache-drop was used.

First experiment copies only the original devices/Syslog tables and their
original DDL/indexes into four independent DELETE/FULL databases. Each contains
the original 1,000,000 Syslog rows. This excludes SNMP layout/interference and
is explicitly not the original full application fixture. Query timing excludes
connection creation and measures SQL execution plus complete fetch. Progress
callbacks count instructions in blocks of 100: zero means fewer than 100, not
literally no SQLite work. Four fresh-connection samples and a same-connection
warm repeat are recorded for every query.

| Index added | Absent-source first / same-connection warm ms | Approximate instructions | Added bytes | 200 paced commits p95 / max ms |
| --- | ---: | ---: | ---: | ---: |
| None | 16.587 / 16.773 | 500,000 | 0 | 15.258 / 20.127 |
| source,time | 0.309 / 0.027 | <100 | 27,987,968 | 14.064 / 18.003 |
| source,time,id | 0.361 / 0.021 | <100 | 32,141,312 | 27.821 / 69.538 |
| source,severity,time,id | 0.332 / 0.025 | <100 | 33,763,328 | 27.680 / 747.715 |

Index build times respectively 1.311s, 0.793s and 1.330s. These are single ordered
experiments with uncontrolled OS cache and host scheduling, not statistical
proof that one index builds or writes faster than another. Added size measures
the database file immediately after build, before ingestion. The source/time
candidate costs about 26.7 MiB per million fixture events.

Second experiment replays read-only against the original full 4.8GB fixture and
the disposable variants, using fresh SQLite connections. `POSIX_FADV_DONTNEED`
is a per-file cache advisory, not proof of OS-cold disk state; no system-wide
cache setting changes. It is a sensitivity probe, not a new cold-start acceptance
campaign. Callback step is 1,000 here. The SQL probe allows completion to measure
the full scan; it does not replace or relax any application guard.

| Database | Before advice ms | After file-cache advice elapsed / thread CPU ms | Following warm ms |
| --- | ---: | ---: | ---: |
| Original full fixture, unchanged indexes | 17.284 | 830.148 / 239.071 | 16.026 |
| Syslog-only baseline | 971.304 | 1,066.021 / 261.339 | 18.845 |
| source,time | 0.245 | 2.709 / 0.670 | 0.201 |
| source,time,id | 0.364 | 1.706 / 0.523 | 0.238 |
| source,severity,time,id | 0.475 | 2.207 / 0.691 | 0.146 |

The unchanged full-layout query still performs about 500,000 instructions and
can exceed the unchanged 250ms cooperative wall budget when cache residency is
reduced. Historical cold failures aborted around 89,000 instructions with SQLite
INTERRUPT code 9. Current results demonstrate scan/cache sensitivity, not the
precise I/O, scheduler or wait decomposition of those historical aborts. An
application HTTP 503 was not replayed in this SQL-only Arch probe.

## Filters, pagination and ingestion tradeoffs

Seven real projected queries (absent source, source+severity, present source,
no source, unlinked, UNKNOWN parse status, unknown severity) produce identical
ordered result digests under every candidate. A real next-page tuple cursor
produces identical disjoint results. A separate regression covers equal-time
ties across pages and combined severity/association/parse filters.

Source/time and source/time/id both reduce the present-source query from about
54,000 to 3,800 instructions, and source+severity from 104,900 to 4,500. The
extra explicit id provides no measured work reduction for this INTEGER PRIMARY
KEY table, while adding about 4.15MB over source/time. The severity-first index
helps source+severity (3,800 instructions) but present-source without severity
uses 81,400 instructions and an ordering temporary B-tree. It is not the preferred
general source filter index. Time-only, association-only and parse/severity-only
queries retain existing plans and instruction counts. Their timing differences
in this short sequential test should not be interpreted as regressions or gains.

Each variant received 200 single-row SQL inserts with real FULL commits paced
at 20/s for roughly ten seconds. All completed with integrity=ok and no FK
violations. Source/time had no commit above the 50ms pacing interval; baseline
also had none. Explicit-id had one above 50ms; severity-first had four. This
small test supports the minimal index's write cost but does not establish
sustained ingestion acceptance. It excludes UDP parsing, writer admission,
batching and concurrent application reads; fixture row content is reused.
The Windows application replay below exercises the actual receiver on unchanged
indexes, not candidate-index receiver throughput.

## Windows: instrumentation and non-reproduction

Two bounded application replays use new copies of the original full fixture,
the unchanged source manifest and original private harness helpers. In-memory
wrappers record monotonic elapsed and per-thread CPU, SQL category timings,
engine connection setup including PRAGMAs, snapshot authorization, snapshot
line boundaries, commits, rollback and close. A second replay also measures
executor submission-to-entry and writer admission. SQL parameters/secrets are
not logged. SQL category timing covers cursor execute; native-total and snapshot
marks additionally include fetch, projection and cleanup. Trace callbacks and
JSONL logging add uncalibrated overhead, so these are diagnostic observations.

- 120s, original mixed order, two paced clients, 5 requests/s: 600 requests,
  then 20 requests to device 42 inventory and the unlinked Syslog path. All 620
  returned 200; HTTP p95 82.334ms, max 115.966ms. Native read p95 33.957ms,
  max 68.603ms. Actual UDP receiver: 2,405 sent/received/committed, zero drops
  or persistence failures after graceful shutdown.
- Additional 30s scheduling probe: 150 mixed plus 20 target requests, all 170
  returned 200; HTTP p95 99.877ms, max 135.648ms. Executor queue p95 0.219ms,
  max 0.453ms; writer admission p95 18.011ms, max 63.956ms. Neither admission
  measurement is evidence about the unobserved historical requests.

Second-probe stage timings include startup/background work where applicable:

| Stage | Wall p95 / max ms | Thread CPU p95 ms |
| --- | ---: | ---: |
| Connection setup including PRAGMAs | 15.790 / 66.092 | 15.625 |
| Revision SQL | 0.718 / 26.770 | 0 |
| Snapshot authorization | 1.083 / 2.093 | 15.625 |
| Business SQL execute (reads and writes) | 53.433 / 84.209 | 15.625 |
| Native read total | 28.388 / 36.932 | 15.625 |
| Native rollback | 0.006 / 0.016 | 0 |
| Native close | 0.320 / 1.454 | 0 |

Windows thread CPU observations are quantized in roughly 15.625ms increments;
zero is not proof of zero CPU work, and CPU p95 may exceed short wall p95.
Elapsed-minus-CPU cannot distinguish SQLite/I/O waits, admission or descheduling.
No scheduler-ready/dispatch trace was captured for the historical failures.

Transactions containing business INSERTs were paired by native thread from
BEGIN execution through native commit completion: 939 in the first probe,
wall p95/max 44.814/77.445ms, commit p95/max 15.498/65.481ms; 234 in the second,
wall p95/max 74.004/94.515ms, commit p95/max 17.379/34.949ms. These include identity
lookup and batching. Admission before BEGIN is separate. General commit maxima
(521.754ms and 340.195ms) include startup/non-Syslog transactions and must not
be attributed to Syslog. No original writer transaction timings exist.

Original request 8841 rejected at snapshot line 76 before revision SQL:
native 277.357ms, HTTP 294.480ms. Original 8875 rejected at line 84 after revision
and authorization but before business SQL: native 388.230ms, HTTP 405.246ms.
No SQLite BUSY/LOCKED error code was captured. Successful lock waits remain
possible but unproven. Connection setup, scheduling and successful waits cannot
be separated retrospectively from the original records.

## OS and VMware evidence

Read available Windows System power events and retained VMware logs. The
VMware process query exposes a PID but no command line; the known Arch VM logs
were available directly. Logs contain host suspend/resume notifications on
November 11, starting at 16:02:38.788Z, and later a long interruption. This is
new supporting evidence of interruptions elsewhere in that day's work, not
proof about the two nominal 503s or every excluded run.

The archived progress record at 16:01:47Z reports elapsed 1770.539s. Applying
the original 0.2s request spacing places 8841 near 16:01:44.7Z and 8875 near
16:01:51.5Z, with second-level clock/format uncertainty. The phase files finish
around 16:02:16–20Z. Thus the nearest recorded suspend notification is later
than both failures and phase completion. VMware log messages/stat registration
are not per-thread Windows scheduler evidence; no causal attribution follows.
Live diagnostic replays overlapped the separate Arch index work and the running
VM, unlike sequential nominal campaigns; comparisons are qualified accordingly.

## Narrow checks and next review action

`check_pb14_diagnostic_regressions.py`: three tests passed, covering tied-time
keyset semantics/filter equivalence, captured full-query equality/integrity,
and retention of the original failing per-repetition threshold calculation.
No broad regression suite was rerun because production source is unchanged.

For a reviewed source/time migration, require migration upgrade/downgrade checks,
same ordered results across page boundaries (including ties), existing device
association/deletion behavior, and one bounded actual-receiver 20/s test with
concurrent source-filter reads on the indexed full fixture. Repeat order/randomize
variants before inferring write latency differences. A full acceptance campaign
remains outside this diagnostic authorization.

For Windows, request narrow scheduler/ready-thread and I/O/wait tracing if the
rare event recurs, with a synchronized UTC/monotonic anchor and the stage probes
here. Do not introduce connection pooling, retries, timeout changes or indexes
to explain an unlocalized connection/auth delay. Do not approve performance
acceptance on the strength of these passing short probes.

## Evidence and preservation

Raw local evidence: `.venv-p2-diagnostics/arch-index-results.json`,
`arch-cold-probe.json`, `windows-summary.json`, both Windows folders' client,
server and stages JSONL, `power-events.json`, `vmware-events.json`.
Arch disposable copies remain under
`/home/hasan/pb14-campaign.feKGE8ZS/p2-index-diagnostic-20261114b`.
The initial URI-attachment failure left a separate incomplete `...20261114`
directory; it is excluded from results and retained. No original fixture edits.

The 141-file application source manifest passed before/after the Windows probes.
An additional before/after hash comparison verifies 428 existing files unchanged,
including PB-13 source/docs, PB-14 source/docs and campaign evidence, and planning
artifacts. Hashes and results are in `.venv-p2-diagnostics/preservation-*.json`.
Existing evidence files, source manifest and acceptance thresholds are preserved.
