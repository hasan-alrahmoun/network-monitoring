# PB-14 Syslog source/time index — local implementation review

Branch `codex/pb14-backend-implementation`, base `ae66a16`. This is an incremental
change on the existing uncommitted PB-14 snapshot. No commit, push, PR or merge.
Historical diagnostic evidence and source manifests remain unchanged; a separate
verification manifest records this new snapshot.

## Implementation

Alembic head was `0006`. Additive revision `0007`, descending from `0006`, adds
the nonunique index `ix_syslog_messages_source_time` on
`syslog_messages(source_address, received_at)`. Downgrade drops only that index.
Existing migrations and indexes remain intact; no historical row is rewritten.
SQLAlchemy metadata declares the same index.

The actual PB-14 query remains unchanged: inclusive receipt-time bounds,
optional source/severity/parse/association filters, original device LEFT JOIN,
bounded projections and `LIMIT limit+1`. Ordering remains
`received_at DESC, id DESC`; subsequent pages retain the strict tuple predicate
`(received_at,id)<(cursor_time,cursor_id)`. Since id is INTEGER PRIMARY KEY, the
index's implicit rowid breaks equal receipt-time ties. An explicit id column
adds no justified benefit and is not included.

Revision allowlists accept `0007` in runtime startup, monitoring schema checks,
offline auth maintenance, Syslog persistence and both telemetry read repositories.
Older supported revisions remain supported. These are compatibility changes,
not new SNMP functionality. No thread scheduling, writer admission, session
authorization, API contract or cooperative guard changes were made.

## Exact incremental source-file inventory

Modified existing files (compared with the start of this task, not just HEAD):

- `README.md` (read-revision compatibility line only)
- `src/network_monitoring/infrastructure/auth/maintenance.py`
- `src/network_monitoring/infrastructure/auth/runtime.py`
- `src/network_monitoring/infrastructure/persistence/models.py`
- `src/network_monitoring/infrastructure/persistence/snmp_reads.py`
- `src/network_monitoring/infrastructure/persistence/syslog.py`
- `src/network_monitoring/infrastructure/persistence/syslog_reads.py`
- `tests/test_operational_syslog.py`
- `tests/test_snmp_administrative_status.py`
- `tests/test_snmp_monitoring.py`
- `tests/test_telemetry_reads.py`
- `tests/test_telemetry_read_timestamps.py`

New files:

- `migrations/versions/0007_syslog_source_time.py`
- `tests/test_syslog_source_index.py`
- `scripts/check_pb14_source_index.py`
- `docs/PB-14-source-index-implementation.md`
- `docs/PB-14-source-index-verification.json`

Disposable SQLite copies and raw execution logs are under the ignored
`.venv-index-optimization/` control directory, not application artifacts.
Existing uncommitted changes predating this task are preserved; the README
edit here only updates the supported read revisions. Before-state hashes
distinguish this incremental patch from the prior work.

## Verification method and retained limits

Windows and Arch use separate copies of their original full-volume fixtures:
100 devices, 1,000,000 initial Syslog rows and the original large SNMP tables.
Baseline is revision `0006`; indexed is `0007`, reached through the real Alembic
migration. For the indexed copy, measure upgrade, downgrade and re-upgrade, check
the complete ordered Syslog row digest at each step, and measure file size.

Exact archived projected business statements are executed three times per
variant with query plans and SQLite instruction counts (1,000-instruction
resolution; zero means fewer than 1,000). Query result digests must match.
Arch additionally receives a per-file DONTNEED cache-advice probe. This does
not establish a controlled OS-cold state, and SQL probes allow completion to
measure work; they do not relax the application's unchanged 250ms/1M guard.

Each platform/variant runs the actual UDP receiver, parser, writer admission
and persistence at 20 events/s alongside the original mixed PB-14 HTTP workload:
two paced clients, 5 requests/s for 60 seconds. All receiver accounting is checked
after graceful shutdown. Full SQLite integrity and FK checks follow. These four
short phases are not the six-round acceptance campaign. Runs are sequential
within each platform; Windows and Arch verification can overlap on their shared
host, so relative timing differences are not statistical causality claims.

Focused tests use the existing DELETE-only/WAL-denying pytest plugin with
warnings as errors. New regression coverage includes transactional migration
failure rollback, populated upgrade/downgrade/re-upgrade, metadata parity,
equal-time cursor ties including severity, projected index plans, and integrity.
Existing HTTP/RBAC/CSRF, timestamp, Syslog, SNMP schema compatibility and offline
maintenance checks remain in the focused suite.

## Developer results

Windows final focused suite: **591 passed in 120.47s**. The strengthened
severity/cursor checks subsequently passed separately (**2 passed in 1.43s**).
Arch focused suite: **591 passed in 151.21s**; final strengthened checks are
recorded separately in the verification JSON.

Initial Windows attempt: 589 passed, one new fixture-import error (corrected)
and an existing non-sliding flush-deadline test failed while volume work was
running. That timing test passed on the isolated rerun and in the final focused
suite without changing its assertion or application behavior. Arch's first
attempt had a missing temporary-parent setup error; retained separately and
corrected before its passing suite. No failed runs are counted as passing.

Windows migration on 1,000,000 Syslog rows: upgrade **1.042s**, downgrade
**0.043s**, re-upgrade **0.872s**. Added storage **27,987,968 bytes (26.69 MiB)**.
Downgrade leaves the file size unchanged and frees 6,833 pages for SQLite reuse;
no VACUUM or automatic compaction is introduced. Row digests match throughout.

Windows nonexistent-source query: **23.985–31.540ms / 500,000 instructions**
before, **0.120–0.138ms / <1,000 instructions** after. Source+severity:
**5.427–5.687ms / about 104,000 instructions** before,
**1.005–1.163ms / about 4,000 instructions** after. Plans change from the time
index range scan to the new source/time range seek, without a sorting B-tree.

Unfiltered time-window, event-id and unlinked queries retain their original
plans and instruction counts. Windows time-only max of three samples:
0.535ms baseline versus 0.355ms indexed; unlinked 0.480ms versus 0.399ms.
The existing deep time cursor retains about 504,000 instructions, with observed
max 4.034ms versus 6.589ms. It is not optimized in this patch and remains bounded
by the unchanged guard; these three-sample timing differences are not robust
regression estimates. All captured ordered result digests match.

Windows receiver/read workload:

| Variant | Requests / errors | Native read p95 ms | HTTP p95 / max ms | UDP sent/received/committed |
| --- | ---: | ---: | ---: | ---: |
| Baseline | 300 / 0 | 26.624 | 35.312 / 50.671 | 1199 / 1199 / 1199 |
| Indexed | 300 / 0 | 17.475 | 49.123 / 115.925 | 1199 / 1199 / 1199 |

Both have zero receiver drops, rejected sizes, persistence failures or shutdown
drops, integrity=ok and no FK violations. HTTP p95 increased in this short ordered
comparison while native p95 fell; the measurements do not justify claiming
uniform latency improvement. Both remain below the unchanged 200ms native /
500ms HTTP targets with zero 503s in the bounded runs.

Arch migration: upgrade **2.415s**, downgrade **0.478s**, re-upgrade **0.704s**.
Added storage and freed downgrade pages match Windows exactly; complete ordered
Syslog digests match before/after every migration step. Full integrity=ok and
no FK violations on both Arch copies. Final strengthened index checks passed
**2 tests in 4.07s** on Arch.

Arch receiver/read workload:

| Variant | Requests / errors | Native read p95 ms | HTTP p95 / max ms | UDP sent/received/committed |
| --- | ---: | ---: | ---: | ---: |
| Baseline | 300 / 0 | 45.457 | 68.987 / 357.237 | 1199 / 1199 / 1199 |
| Indexed | 300 / 0 | 37.384 | 57.260 / 107.719 | 1199 / 1199 / 1199 |

Both have zero receiver drops/rejections/persistence or shutdown failures. Across
all four short phases: **1,200 reads returned 200; 4,796 UDP events were received
and committed**. This shows reproducible benefit without unacceptable write
impact at the requested bounded 20/s workload; it is not sustained acceptance.

Arch original-order SQL probes: nonexistent-source first baseline sample
1,184.130ms, subsequent fresh connections 28.943–29.849ms; indexed
0.209–0.264ms. File-cache advice comparison: **669.178ms versus 5.439ms**.
Instructions fall from about 500,000 to fewer than 1,000. The source+severity
first indexed sample is **50.764ms**, versus baseline 8.916–11.562ms, followed
by indexed 4.283–4.783ms. The deep cursor first indexed maximum is 59.658ms
versus 5.637ms baseline, with the same 504,000 instructions and unchanged plan.
These outliers are retained, not omitted.

Original probe ordering advises cache eviction only before the absent-source
query. The baseline scan then warms many pages which the indexed seek does not
touch. A separate read-only microprobe therefore applies identical per-file
cache advice independently before **each** Syslog statement, with explicit
connection close and two same-connection warm repeats. Results:

| Query | Baseline / indexed advised-cache ms | Baseline / indexed second warm ms |
| --- | ---: | ---: |
| Time window, no extra filter | 11.639 / 8.795 | 0.255 / 0.280 |
| Event id | 5.036 / 4.003 | 0.021 / 0.022 |
| Nonexistent source | 1103.644 / 5.129 | 27.650 / 0.010 |
| Source plus severity | 151.622 / 58.008 | 5.107 / 0.284 |
| Unlinked | 11.383 / 9.012 | 0.303 / 0.288 |
| Existing deep time cursor | 61.799 / 65.116 | 2.925 / 2.933 |

All ordered digests match and unaffected-query instruction counts/plans remain
unchanged. This supports a cache-order contribution to the earlier outliers,
without proving every latency difference is caused by cache residency. These
are small diagnostic samples, not statistical bounds; DONTNEED remains advisory.

## Independent review and final preservation

An independent reviewer found **no blocking production correctness/data-safety
findings** and independently ran the new tests: **2 passed in 1.80s**, warnings
as errors and DELETE-only safety active. They confirmed migration/metadata/gate
agreement, rowid/keyset semantics, preservation and receiver evidence.

Their nonblocking P3 finding identified nondeterministic raw SQLite connection
cleanup in the diagnostic helper. It was corrected using `contextlib.closing`
for all seven contexts, without changing product code or query logic. A narrow
follow-up verified **all 84 probe connections close explicitly** and all query
digests remain identical on both completed Windows copies. Full receiver runs
were not repeated for this resource-cleanup-only change. The measured helper
manifest is retained separately from the final reviewed source manifest.
The same narrow check on Arch verified **86 explicit closes**, identical digests
and all **146 final source hashes matching** (two additional connections are
the Arch cache-advice probes). The reviewer confirmed the P3 resolved and the
patch **ready for architectural review with no blocking findings**. This is not
performance acceptance or deployment approval.

The before-state hashes exactly match the frozen source archive for every
modified existing file. Existing migrations, performance evidence and historical
source manifests are unchanged. PB-13 HEAD, branch, staged/unstaged diffs and
files, plus all four planning artifacts and the clean planning worktree, match
the preserved reference. Only the inventoried local patch and ignored diagnostic
artifacts were added. Verification JSON includes the exact inventory, raw results
and separate measured/final source manifests.

## Risks and acceptance status

Index creation scans/sorts populated history and needs write access, temporary
space and an operational maintenance window. The measured one-million-row
duration is not an upper bound for larger databases or slower hosts. The index
adds storage and write amplification; downgrade does not shrink the file.
The 60-second paced receiver runs check this workload, not sustained capacity,
bursts or every possible source/filter distribution. General filtering without
source equality and other existing deep-page work are not optimized.

The original Windows requests 8841/8875 and per-repetition 0.144300% inventory
exception remain unresolved and preserved. The earlier 790 successful probes
and the new short probes do not resolve them. No acceptance threshold changed,
and no full acceptance campaign was run. Historical T08/HTTPS/real-device
qualifications remain open. This local patch is for review, not acceptance or
deployment approval.
