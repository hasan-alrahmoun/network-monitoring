# PB-14 P2: performance acceptance review

Local review only. Base ae66a16f578089fda6a460e67b8f7b3a1c5affd5, branch codex/pb14-backend-implementation; no commit/push/PR.

Acceptance remains a reviewer decision. Report every per-repetition exception even where pooling three repetitions lowers the rate below the target.

Targets unchanged: native-read p95 <=200ms, full-body loopback HTTP p95 <=500ms, HTTP 503 <=0.1% per route and overall. No query, limit, index, migration or application change was made to reach a target.

Each platform uses 3 x 30 minutes PER ingestion mode (six phases), 5-minute warmup each, 5 HTTP requests/s, two paced clients, 9000 nominal requests/phase. Nearest-rank p95 pools individual samples, including HTTP failures. Last completion precedes the nominal 1800s boundary by about one pacing interval; actual durations are recorded.

Fixture: 100 devices, 4000 interfaces (10 devices x256, 90 x16), 40,320,000 metric samples at 60s over seven days, 1,018,000 collections (including 10,000 synthetic timeout-tail rows), 1,000,000 initial Syslog rows. 100 sources, 20% unlinked, 10% UNKNOWN and 10% FAILED parsing; fixed historical windows and a separate live 24-hour window. The timeout tail is an adversarial query fixture, not a claim about real collector frequency. Both fixtures are independently created with schema 0006, foreign keys and CHECKs on; DELETE/FULL mode only.

Read time covers the native repository callable (connection, waits within it, snapshot authorization, SELECTs, projection and cleanup). It excludes initial HTTP authentication/session touch and time waiting for the executor. HTTP covers the entire request through full response-body receipt. SQLite 250ms /1M VM-op guards remain cooperative: lock waits and scheduling can exceed 250ms; HTTP has no 250ms deadline. Missing native samples are explicitly absent, never zero.

Measurement uses private in-memory observational wrappers, including the original progress callback result and exception sites; these add overhead. The original guards and returned application values are unchanged. Windows/Arch nominal runs are sequential on a Windows host and a 2-vCPU/7644MB VMware Arch guest; this is not dedicated bare-metal Arch.

Cold is fresh process/SQLite-connection cold only; OS file cache is uncontrolled and fixture copying may warm it. Cold requests precede Syslog startup. Warmup, cold, external locks, admission saturation and deliberate cancellations are excluded from nominal totals.

## windows

| Mode / route | Requests | Read samples | Read p95 ms | HTTP p95 ms | 503 % | 503 causes |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| no-ingestion / ALL | 27000 | 27000 | 25.815 | 62.146 | 0.0000 | {} |
| no-ingestion / route:snmp-collections | 2076 | 2076 | 7.969 | 54.915 | 0.0000 | {} |
| no-ingestion / route:snmp-history | 4155 | 4155 | 20.138 | 62.921 | 0.0000 | {} |
| no-ingestion / route:snmp-interface | 2079 | 2079 | 7.343 | 53.484 | 0.0000 | {} |
| no-ingestion / route:snmp-inventory | 2079 | 2079 | 10.094 | 57.508 | 0.0000 | {} |
| no-ingestion / route:snmp-summary | 2079 | 2079 | 8.194 | 53.213 | 0.0000 | {} |
| no-ingestion / route:syslog-detail | 2076 | 2076 | 6.663 | 54.797 | 0.0000 | {} |
| no-ingestion / route:syslog-list | 12456 | 12456 | 28.210 | 65.578 | 0.0000 | {} |
| syslog20 / ALL | 27000 | 27000 | 28.300 | 82.527 | 0.0074 | {"wall_time_budget_boundary": 2} |
| syslog20 / route:snmp-collections | 2076 | 2076 | 24.731 | 81.427 | 0.0000 | {} |
| syslog20 / route:snmp-history | 4155 | 4155 | 25.726 | 82.162 | 0.0000 | {} |
| syslog20 / route:snmp-interface | 2079 | 2079 | 24.397 | 80.458 | 0.0000 | {} |
| syslog20 / route:snmp-inventory | 2079 | 2079 | 25.405 | 81.649 | 0.0481 | {"wall_time_budget_boundary": 1} |
| syslog20 / route:snmp-summary | 2079 | 2079 | 25.286 | 81.248 | 0.0000 | {} |
| syslog20 / route:syslog-detail | 2076 | 2076 | 24.695 | 81.197 | 0.0000 | {} |
| syslog20 / route:syslog-list | 12456 | 12456 | 32.431 | 85.601 | 0.0080 | {"wall_time_budget_boundary": 1} |

Per-run totals:

| Run | Mode | Seconds | Requests | Read p95 ms | HTTP p95 ms | 503 % |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | no-ingestion | 1799.855 | 9000 | 26.528 | 84.751 | 0.0000 |
| 1 | syslog20 | 1799.833 | 9000 | 31.805 | 88.610 | 0.0222 |
| 2 | no-ingestion | 1799.836 | 9000 | 25.511 | 43.841 | 0.0000 |
| 2 | syslog20 | 1799.835 | 9000 | 26.724 | 75.771 | 0.0000 |
| 3 | no-ingestion | 1799.825 | 9000 | 25.740 | 44.307 | 0.0000 |
| 3 | syslog20 | 1799.845 | 9000 | 27.577 | 71.762 | 0.0000 |

Source-not-found scenario (203.0.113.250):

| Mode | Requests | Read p95 ms | HTTP p95 ms | 503 % | Causes |
| --- | ---: | ---: | ---: | ---: | --- |
| no-ingestion | 2076 | 45.010 | 85.909 | 0.0000 | {} |
| syslog20 | 2076 | 48.924 | 103.791 | 0.0000 | {} |

Separate cold/warmup/diagnostic observations:

| Observation | Requests | Read p95 ms | HTTP p95 ms | 503 % | Causes |
| --- | ---: | ---: | ---: | ---: | --- |
| process/connection cold | 78 | 27.351 | 44.777 | 0.0000 | {} |
| warmup | 9000 | 31.210 | 84.703 | 0.1000 | {"wall_time_budget_progress": 6, "wall_time_budget_boundary": 3} |
| scenario:exclusive-lock | 7 | 232.462 | 5974.518 | 0.0000 | {} |
| scenario:lock-recovery | 7 | 7.586 | 48.363 | 0.0000 | {} |
| scenario:read-admission | 20 | N/A | 65.124 | 100.0000 | {"pb14_read_admission": 20} |
| scenario:held-native | 80 | 125.373 | 142.617 | 0.0000 | {} |
| scenario:executor-admission | 20 | N/A | 1.956 | 100.0000 | {"shared_executor_admission": 20} |
| scenario:pool-recovery | 1 | 4.726 | 19.585 | 0.0000 | {} |

Cancellation checks: 20; four read slots remain occupied immediately after cancelling one of four clients; all drain after the original native work ends. Healthy reads recover after locks and pool release. Raw transport-error counters include 20 deliberately cancelled clients; these are intentional diagnostic cancellations, not unplanned nominal failures.

Final campaign: complete; integrity=ok, FK violations=0.

Per-repetition threshold exceptions:

- windows-r1-syslog20, route:snmp-inventory: {'200': 692, '503': 1}, 503=0.144300%, read p95=27.077ms, HTTP p95=83.613ms.

Syslog producer and final receiver accounting:

| Phase | Nominal sent | Total sent | Sender rate/s | Received | Committed | Drops/rejections/failures |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| windows-r1-syslog20 | 35999 | 41999 | 19.999909 | 41999 | 41999 | 0 |
| windows-r2-syslog20 | 35999 | 41999 | 19.999980 | 41999 | 41999 | 0 |
| windows-r3-syslog20 | 35999 | 41998 | 19.999895 | 41998 | 41998 | 0 |

## Evidence and open decisions

Windows nominal has two 503s in run 1 with ingestion: inventory request windows-r1-syslog20-8841 and unlinked-Syslog request windows-r1-syslog20-8875. Original exception sites identify wall-budget boundary rejection at persistence/telemetry_reads.py:76 and :84 respectively; native times are 277.357ms and 388.230ms. No SQLite BUSY/LOCKED error code is present. The rejection mechanism is known; the underlying delay cause remains unknown. These sites precede business SELECTs, so a particular business plan cannot be blamed from this evidence.

Review the per-run inventory exception (1/693 =0.144300%, above 0.1%) before acceptance. Do not silently substitute its three-run pooled 1/2079 =0.048100%. If further diagnosis is required, repeat that scenario with unchanged limits/indexes, recording scheduler and SQLite wait evidence; captured query plans are available in each phase plans.json.

An interrupted Windows attempt produced only 315/9000 requests over 5061.951s; it and an incomplete following warmup are preserved under *-excluded-* and excluded from acceptance. A complete replacement repetition is included. The interruption cause is unknown; targeted Windows power-event queries supplied no proof of sleep. Private orchestration was made resumable and moved to a hidden detached process; only main orchestration changed, measurement functions compare equal by AST. Temporary system-required execution requests prevent further idle sleep without changing the persistent power plan.

All 141 frozen source files, all preexisting PB-14 files, PB-13 files/HEAD/diffs, and four planning artifacts/HEAD are verified unchanged. New evidence files and ignored disposable campaign artifacts are the only additions. Each phase records source and schema checks; final integrity/FK checks are included. No WAL test/benchmark was enabled; the eight WAL skips are deliberate under the existing guard even on updated Arch.

Detailed raw evidence is retained in .venv-pb14-campaign/artifacts/: aggregate.json, review-evidence.json, preservation-after.json, per-phase client.json, server.jsonl, result.json and plans.json; Arch under arch-results. JSONL records classification evidence without raw application secrets. Environment and preflight logs are retained separately. Earlier P2 documents describe their historical suspended/pending state; this report supersedes that performance status without changing them.

Decisions: review per-repetition failures and unknown stall causes; accept the disclosed process-cold/VM/instrumentation limitations or commission stricter OS-cold/dedicated-host measurements. Existing T08 qualification is not automatically closed by PB-14 measurements. No relaxation of limits or addition of indexes is proposed here.

## Follow-up evidence review (2026-11-14)

Rechecked the original nominal client records against server JSONL for Windows
repetition 1 with ingestion. Inventory has 693 requests and one 503:
100/693 = 0.144300%, so this repetition fails the unchanged 0.1% route target.
Later passing repetitions do not erase this exception. Performance acceptance
remains open; no source, limits, indexes or historical measurements changed.

Request 8841 takes 277.357ms in the native read and 294.480ms over HTTP. Its
boundary rejection occurs at snapshot line 76, before the revision SELECT.
Request 8875 takes 388.230ms native and 405.246ms HTTP; rejection at line 84
follows revision/session authorization and precedes business SELECTs.
Neither exception includes a SQLite BUSY/LOCKED code. Absence of an error code
does not rule out a successful lock wait. These records do not identify SQL
execution, connection checkout, scheduling or lock-wait durations separately.

The following requests 8842 and 8876 succeed but take 256.050ms and 261.868ms
HTTP, versus 58.849ms and 45.264ms native. This is evidence of adjacent latency
outside the measured native callable too, not proof of a particular root cause.
Client scheduling lateness for the failed requests is only 1.288ms and 14.584ms;
it cannot explain their native duration or exclude server-thread descheduling.

A diagnostic repeat must retain the existing load, fixture, limits and query
plans and keep original acceptance results. Capture monotonic stage timings
(connection checkout, revision SELECT, authorization, business query, cleanup),
per-thread CPU time versus elapsed time, and concurrent writer transaction
start/commit timings. CPU/elapsed differences alone cannot distinguish lock or
I/O waits from descheduling; OS scheduler/wait evidence is needed for attribution.
Report diagnostic instrumentation overhead separately. A passing repeat alone
would establish non-reproduction, not a fix or retrospective acceptance.

## Arch campaign completion after kernel update

The user approved retaining the completed first no-ingestion repetition on Linux 7.2.14-arch1-1 and finishing the remaining five phases on Linux 7.2.15-arch1-1. Python remains 3.14.10 and SQLite remains 3.54.1. All 141 source hashes match the P2 manifest. This kernel change limits comparisons between repetitions.

The same immutable Arch seed was retained across the November 11 interruption and November 14 resumption. Historical scenarios retain the fixed seed-relative windows. The live 24-hour Syslog scenario follows current time, so its resumed baseline excludes the older seeded events and includes newly ingested events when enabled. Interpret that scenario with its changed population when comparing repetitions.

All route groups in the Windows and Arch tables use GET with the following paths.

| Table group | API path |
| --- | --- |
| snmp-summary | `/devices/{device_id}/snmp` |
| snmp-inventory | `/devices/{device_id}/snmp/interfaces` |
| snmp-interface | `/devices/{device_id}/snmp/interfaces/{interface_id}` |
| snmp-history | `/devices/{device_id}/snmp/interfaces/{interface_id}/history` |
| snmp-collections | `/devices/{device_id}/snmp/collections` |
| syslog-list | `/syslog-events` |
| syslog-detail | `/syslog-events/{event_id}` |

Before resumption, focused PB-14 tests and the complete regression ran again under the current kernel with the existing WAL guard. The exact commands, durations and outcomes appear in arch-results/arch-kernel-resume-preflight/result.json and its focused.log/regression.log. The original preflight results remain in arch-preflight.

Updated-kernel preflight has status passed. Focused exit code is 0 and regression exit code is 0.

The interrupted first Syslog phase had reached 4800 requests at its last progress checkpoint. Its raw directory is retained under arch-r1-syslog20-excluded-*. It contributes no nominal samples. The full 9000-request replacement and the other remaining phases follow the original agreed load.

## arch

| Mode / route | Requests | Read samples | Read p95 ms | HTTP p95 ms | 503 % | 503 causes |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| no-ingestion / ALL | 27000 | 27000 | 30.624 | 44.359 | 0.0000 | {} |
| no-ingestion / route:snmp-collections | 2076 | 2076 | 6.350 | 27.814 | 0.0000 | {} |
| no-ingestion / route:snmp-history | 4155 | 4155 | 9.122 | 29.933 | 0.0000 | {} |
| no-ingestion / route:snmp-interface | 2079 | 2079 | 6.147 | 27.423 | 0.0000 | {} |
| no-ingestion / route:snmp-inventory | 2079 | 2079 | 9.362 | 30.057 | 0.0000 | {} |
| no-ingestion / route:snmp-summary | 2079 | 2079 | 6.958 | 27.843 | 0.0000 | {} |
| no-ingestion / route:syslog-detail | 2076 | 2076 | 5.793 | 26.980 | 0.0000 | {} |
| no-ingestion / route:syslog-list | 12456 | 12456 | 34.794 | 53.153 | 0.0000 | {} |
| syslog20 / ALL | 27000 | 27000 | 32.160 | 46.551 | 0.0000 | {} |
| syslog20 / route:snmp-collections | 2076 | 2076 | 6.425 | 27.897 | 0.0000 | {} |
| syslog20 / route:snmp-history | 4155 | 4155 | 9.802 | 30.802 | 0.0000 | {} |
| syslog20 / route:snmp-interface | 2079 | 2079 | 6.321 | 27.908 | 0.0000 | {} |
| syslog20 / route:snmp-inventory | 2079 | 2079 | 9.740 | 30.794 | 0.0000 | {} |
| syslog20 / route:snmp-summary | 2079 | 2079 | 7.278 | 28.584 | 0.0000 | {} |
| syslog20 / route:syslog-detail | 2076 | 2076 | 5.909 | 27.082 | 0.0000 | {} |
| syslog20 / route:syslog-list | 12456 | 12456 | 36.648 | 55.169 | 0.0000 | {} |

Per-run totals:

| Run | Mode | Seconds | Requests | Read p95 ms | HTTP p95 ms | 503 % |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | no-ingestion | 1799.833 | 9000 | 30.007 | 42.253 | 0.0000 |
| 1 | syslog20 | 1799.818 | 9000 | 31.127 | 43.459 | 0.0000 |
| 2 | no-ingestion | 1799.827 | 9000 | 30.039 | 43.167 | 0.0000 |
| 2 | syslog20 | 1799.830 | 9000 | 32.200 | 47.446 | 0.0000 |
| 3 | no-ingestion | 1799.828 | 9000 | 32.086 | 47.524 | 0.0000 |
| 3 | syslog20 | 1799.826 | 9000 | 33.669 | 49.454 | 0.0000 |

Source-not-found scenario for 203.0.113.250

| Mode | Requests | Read p95 ms | HTTP p95 ms | 503 % | Causes |
| --- | ---: | ---: | ---: | ---: | --- |
| no-ingestion | 2076 | 40.127 | 58.927 | 0.0000 | {} |
| syslog20 | 2076 | 43.326 | 62.808 | 0.0000 | {} |

Process-cold, warmup, locks and saturation observations

| Observation | Requests | Read p95 ms | HTTP p95 ms | 503 % | Causes |
| --- | ---: | ---: | ---: | ---: | --- |
| process/connection cold | 78 | 252.831 | 311.318 | 10.2564 | {"wall_time_budget_progress": 8} |
| warmup | 9000 | 41.618 | 58.462 | 0.2222 | {"wall_time_budget_progress": 20} |
| scenario:exclusive-lock | 7 | N/A | 5077.476 | 100.0000 | {"sqlite_busy": 7} |
| scenario:lock-recovery | 7 | 117.754 | 141.665 | 0.0000 | {} |
| scenario:read-admission | 20 | N/A | 15.337 | 100.0000 | {"pb14_read_admission": 20} |
| scenario:held-native | 80 | 64.914 | 124.722 | 0.0000 | {} |
| scenario:executor-admission | 20 | N/A | 46.871 | 100.0000 | {"shared_executor_admission": 20} |
| scenario:pool-recovery | 1 | 6.392 | 70.645 | 0.0000 | {} |

All 20 cancellation checks retained four occupied read slots after cancellation until the original native work completed, then drained to zero. The 20 recorded cancelled clients were deliberate. Recovery requests succeeded after releasing native slots and the shared executor.

Per-repetition threshold exceptions

Every nominal route and overall group meets the numerical targets in each completed Arch repetition.

Syslog sender and receiver accounting

| Phase | Nominal sent | Total sent | Sender rate/s | Received | Committed | Drops/rejections/failures |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| arch-r1-syslog20 | 35998 | 41997 | 19.999996 | 41997 | 41997 | 0 |
| arch-r2-syslog20 | 35998 | 41997 | 19.999993 | 41997 | 41997 | 0 |
| arch-r3-syslog20 | 35998 | 41997 | 19.999993 | 41997 | 41997 | 0 |

Final Arch integrity_check is ok and foreign_key_check has 0 violations. Each completed phase reports matching source and schema. The final preservation check covers 141 source files, 34 preexisting PB-14 files, 49 PB-13 files and four planning artifacts, including their Git references and diffs.

Windows performance acceptance remains open for its per-repetition 0.144300% exception and unresolved delay attribution. These Arch measurements complete the agreed campaign. The proposed detailed diagnostic repeat remains pending review.

## Arch cold source-filter reproduction

The process-cold source-not-found scenario returns 503 in all six repetitions (6/6). Two of six sparse-source-plus-severity cold probes also return 503. These eight failures are retained separately from the 54,000 successful Arch nominal requests. The source-not-found nominal scenario succeeds in all 2076 requests per ingestion mode.

Reproduce on the same Arch fixture with a fresh server process and SQLite connections, before warmup and before starting the UDP producer. The historical 24-hour window contains 100,000 seeded events. The requested source is absent. OS file cache remains uncontrolled.

```http
GET /syslog-events?from_us=1794342227860708&to_us=1794428627860708&source_address=203.0.113.250&limit=100
```

All six absent-source cold failures reach the business SELECT and abort through the original wall-time progress callback. Native durations range from 252.331ms to 254.692ms. Recorded callback elapsed time exceeds 250ms with approximately 41,000 to 99,000 VM instructions, below the 1,000,000-op ceiling. The exception chain contains SQLITE_INTERRUPT (9). The delay attribution remains unknown.

The captured plan for both absent-source and sparse-source queries uses the received-at index and a device primary-key lookup. Source and severity remain residual predicates. The application requests 101 SQL rows for a legal 100-item page and uses bounded projections. The full SQL and parameters are preserved in arch-results/arch-r1-syslog20/plans.json.

```text
SEARCH syslog_messages USING INDEX ix_syslog_messages_received_at (received_at>? AND received_at<?)
SEARCH devices USING INTEGER PRIMARY KEY (rowid=?) LEFT-JOIN
```

The sparse probe adds source_address=192.0.2.2 and severity=1 to the same window. Its cold failures occur in arch-r1-syslog20-cold-8 and arch-r2-no-ingestion-cold-8. Complete client records, progress-abort counters and exception sites for all eight failures appear in arch-cold-reproduction.json.

Review these process-cold outcomes alongside the Windows nominal exception before accepting performance. The proposed stage/CPU/scheduler/writer-timing diagnostics remain pending. The collected plans and counters do not identify the underlying delay source.
