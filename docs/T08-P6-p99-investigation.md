# T08 P6 focused p99 investigation

Recorded 2026-10-24 (Europe/Istanbul). **The diagnostic tail is dominated by native
`BEGIN IMMEDIATE` acquisition attempts.** For the 19 diagnostic requests exceeding
one second, those calls account for **99.41% of aggregate server handling time**.
Later writer attempts repeatedly complete while older attempts remain pending.
Executor queueing, the individual request's COMMIT, username read and HTTP driver
overhead do not explain the seconds-long tails observed in this reproduction.

This localizes the delay to SQLite writer acquisition under contention. It does
not isolate native busy-handler sleeps from OS scheduling/GIL reacquisition, prove
a SQLite defect, or identify defective storage. The historical official run lacks
stage timings, so its individual delays cannot be retroactively decomposed.
No application or scheduling correction was implemented.

Repository `hasan-alrahmoun/network-monitoring`, branch
`feature/t08-p6-final-security-acceptance`, HEAD
`94a1670b03cfdf745762243a9b260c989363c798`. All 106 corrected source hashes and every
pre-existing source/evidence file remain unchanged. The official p99 failure is
preserved. The full [diagnostic evidence](T08-P6-p99-diagnostic.json) includes raw
bounded spans, request joins, distributions, counts, provenance and limitations.

## Existing official evidence

The failed Windows shared-session A/20/1 record contains 1000 HTTP 200 responses,
all correct identities/roles and HTTP/1.1, no errors, unfinished work or deadline
failure, 100 successful warm-ups, intact sessions/integrity/FKs and clean shutdown.
Each of the 20 clients completed sequences 0-49 using one connection.

| Client latency | Official failed run | Diagnostic repetition 1 |
| --- | --- | --- |
| p50 | 6.963 ms | 8.313 ms |
| p90 | 99.547 ms | 113.662 ms |
| p95 | 190.413 ms | 192.213 ms |
| p99 | **2239.318 ms** | **3413.965 ms** |
| Maximum | 5551.770 ms | 5957.812 ms |
| Strictly >250 ms | 38 requests, 19 clients | 39 requests, 20 clients |
| Strictly >1000 ms | 20 requests, 15 clients | 19 requests, 17 clients |
| Strictly >2000 ms | 12 requests, 11 clients | 13 requests, 13 clients |

The official >1000 ms requests occur at completion ranks 168 through 881. Their
counts in the four 250-completion quarters are 3/8/5/4. Eight are a client's first
measured request; twelve occur later in that client's sequence. These are
completion-order and sequence observations, not wall-time clusters. The official
record has no request start/end or SQL transaction timestamps. It cannot establish
simultaneous transaction activity, per-stage correlation or precise timing
clusters. No missing timing detail was invented.

Startup, hashing and sequential warm-up precede measured clients; shutdown follows
measurement. Server-before DB reservations were zero and prior runs recorded
drained work and exited children. The measurement loop uses closed-loop clients
with full body consumption before the next request. There is no source/evidence
indication that startup, shutdown or overlapping warm-up contaminated this run.
The diagnostic explicitly resets its timing records after warm-up to check the
same boundary; first measured requests still contend with the other 19 clients.

## One diagnostic reproduction; no second run

The probe invoked the unchanged runner's `experiment('A', 20, 1)`, production
`GET /auth/me`, real loopback HTTP, one worker, 32 admitted/native DB-worker
capacity, NullPool and real SQLite DELETE/FULL/FK ON/5000 ms. It completed 100
successful sequential warm-ups and exactly 1000 measured requests, 50 per client,
one keep-alive connection and maximum one outstanding request per client, no
retries or think time. Request/run deadlines remained six/120 seconds.

Result: **999 HTTP 200 and one handled SQLite busy/locked generic HTTP 503**,
zero other failures, zero deadline or unfinished/unstarted requests. All successful
identities/roles and protocol checks passed. Overall latency includes the 503.
Measured duration 8.146 s; 122.763 completed requests/second, 122.640 successful
requests/second. Session invariants, immutable fields, integrity=ok and zero FK
violations passed. Every admitted native job finished; all handles/clients/server
were closed before fixture disposal.

The 503's native BEGIN attempt lasted **5936.274 ms** and returned without reaching
the UPDATE or COMMIT. The existing SQLAlchemy listener recorded exactly one
busy/locked event; the client verified the unchanged exact generic body
`{"detail":"service_unavailable"}`. The 5000 ms PRAGMA was unchanged. The measured
native-call wall time is not proof that this configuration changed: it includes
waiting/descheduling and does not separately measure SQLite's internal timeout
budget. The response completed before the six-second client deadline.

Two repetitions were permitted and initially requested. The diagnostic wrapper's
conservative error stop ended execution after this first handled 503. This run
already supplied enough per-request evidence for attribution, so no second was
started. Wrapper exit 1 is that explicit stop, not a setup failure or timeout.
Its outer limit was 600 seconds and it finished after 11.136 seconds; the
120-second measured-run deadline remained independent. This is **diagnostic
evidence**, not official acceptance or a replacement for the preserved failure.

## Stage measurements

All spans use monotonic nanoseconds. The table gives independent distributions;
percentiles from different stages must not be added. Resolve BEGIN/queue and HTTP
spans have 1000 samples; successful UPDATE/COMMIT and username stages have 999,
because the busy request stopped during its BEGIN attempt.

| Stage | Mean ms | p95 ms | p99 ms | Max ms |
| --- | --- | --- | --- | --- |
| Client complete HTTP request | 103.817 | 192.213 | 3413.965 | 5957.812 |
| Server handling through final ASGI body send | 102.759 | 191.274 | 3404.695 | 5951.040 |
| Client minus server duration | 1.058 | 1.324 | 7.793 | 12.719 |
| Resolve admission/submit to native start | 0.062 | 0.139 | 0.490 | 0.914 |
| Resolve connect/configure before BEGIN | 4.041 | 28.343 | 43.493 | 75.896 |
| **Native BEGIN IMMEDIATE acquisition attempt** | **89.376** | **155.193** | **3392.652** | **5940.947** |
| Authorization/clock/UPDATE/result before COMMIT | 1.434 | 2.054 | 2.390 | 3.390 |
| UPDATE SQL alone, included in preceding row | 0.671 | 1.015 | 1.391 | 2.670 |
| Resolve COMMIT | 3.224 | 16.222 | 17.851 | 18.891 |
| Resolve native completion delivery to loop | 0.162 | 0.251 | 0.497 | 2.811 |
| Username admission/submit to native start | 0.053 | 0.104 | 0.189 | 0.827 |
| Username transaction, BEGIN through COMMIT | 1.595 | 1.216 | 30.674 | 55.505 |
| Username native operation including connection | 3.714 | 17.443 | 43.389 | 63.124 |
| Username native completion delivery to loop | 0.130 | 0.209 | 0.531 | 0.920 |
| Response serialization after final DB result | 0.049 | 0.073 | 0.095 | 0.174 |
| Response start through final ASGI send return | 0.148 | 0.280 | 0.514 | 0.840 |

Admission timing starts in the original atomic reservation's submit call, after
the slot is reserved and before native submission. It therefore includes native
pool scheduling/queue residence without replacing admission behavior. Server
response completion means the final ASGI body-send await returned, not a kernel
flush/ACK; client timing independently covers complete body consumption and
existing validation. Connection/setup, transaction-body and cleanup spans contain
Python/SQLAlchemy overhead as well as their named work; raw spans expose their
boundaries. No SQL parameters or statements are retained.

For >250 ms, >1000 ms and >2000 ms clients, BEGIN acquisition is respectively
98.61%, 99.41% and 99.57% of their aggregate server time. For the >1000 ms group,
server handling accounts for 99.87% of aggregate client duration. This is
request-matched attribution, not an addition or subtraction of aggregate p99s.

## Concurrent writers and timing distribution

The probe matches anonymous connection-port/sequence pairs across client and
server; it never adds request headers. All 1000 pairs are unique and reconcile
with the original runner's records. Maximum concurrent native BEGIN attempts was
20. This means simultaneous acquisition attempts, not simultaneous ownership of
20 write transactions.

During each of the 19 >1000 ms requests' acquisition spans, **152-754 other writer
transactions committed**. Of those, **149-748 began their attempts later than
the delayed request and still committed before its BEGIN attempt returned**.
This directly demonstrates overtaking and lack of observed FIFO acquisition.
It is inconsistent with a globally stalled executor or a client waiting while
the server had already finished.

Ten of the diagnostic >1000 ms requests are first measured requests and nine are
later requests. Their final response completions occur across seconds 1-7 after
the after-warm-up server reset: counts 2/3/3/1/7/1/2. The first measured burst
therefore exposes contention, but the tail is not confined to that burst or a
single client. Client start/end records also verify one outstanding request per
client throughout. Per-client distributions for all thresholds and slow-request
spans/overtaking counts are retained in the JSON.

## Resources and evidence limits

The existing host metadata identifies Intel i7-13650HX, 20 logical processors,
16,777,953,280 bytes RAM and an NVMe WD PC SN740 SSD. Native Windows endpoint
samples around the entire disposable experiment recorded approximately 9.24%
average host CPU busy and available physical memory 3,191,451,648 to
3,183,521,792 bytes (80-81% memory load). These include fixture setup, warm-up and
shutdown, not high-frequency measured-only resource traces.

During measurement the server consumed 5.3125 CPU seconds over 8.146 wall seconds;
working set rose from 99,987,456 to 110,039,040 bytes. Peak working set remained
164,331,520 bytes, including startup hashing. Peak admitted/running native jobs
were 20/20, below 32, with 1999 submissions and completions. The failed resolution
did not submit a username read. Final reservations/native activity were zero.

No disk-queue, FlushFileBuffers/fsync syscall, context-switch, page-fault or
per-thread scheduler trace was collected. Endpoint CPU does not exclude transient
descheduling, and Windows thread-CPU spans may quantize to zero; they are not a
proof that a waiting call never ran. Memory snapshots do not prove no-swap.
COMMIT/durability service time contributes to serialized writer occupancy, but
no request's own COMMIT took seconds: the maximum was 18.891 ms. The evidence
does not establish faulty storage, host-wide CPU saturation or a memory defect.

The probes add timestamp calls, bounded records and short bookkeeping locks,
with no external sampling/polling thread. Records are transferred/written after
measurement. They can perturb scheduling and acquisition fairness, so exact
latency differences from the official run are not attributed to environment or
instrumentation alone. Seconds-long tails already existed before instrumentation;
this reproduction locates their dominant stage. No claim of an exact native
busy-handler-versus-OS split or zero observer effect is made.

## Assessment and next action

- **Supported:** repeated writer acquisition overtaking and seconds spent inside
  native BEGIN under the real DELETE/FULL workload dominate this diagnostic tail.
- **Not supported as the primary source here:** executor backlog/capacity,
  seconds-long authorization/UPDATE or COMMIT, username reads, response delivery,
  client/network delay or a benchmark percentile/closed-loop error.
- **Not proven:** a SQLite implementation bug, defective fsync/storage, exact OS
  scheduling/busy-handler contributions, or the stage breakdown of the historical
  official run. The approved transaction-time correction remains intact; no
  authorization failure or integrity defect was demonstrated.

The smallest targeted candidate for explicit design review is **bounded fair
admission of writer jobs**, so later touches cannot repeatedly bypass an admitted
waiting writer. It must remain within the existing 32 outstanding-job bound and
preserve nonblocking overload rejection, cancellation/native-lifetime ownership,
transaction-time sampling after actual BEGIN acquisition, atomic authorization,
expiry/rollback/commit guarantees and independent external-writer busy recovery.
It must not introduce an unbounded queue, retries or a policy/cache/durability
change. This is a proposed P4 scheduling correction requiring review, not an
implemented or proven p99 fix. Validate a deterministic ordering/cancellation
model before authorizing another focused measurement or full campaign.

## Exact scope and stop state

Only three files were added in this investigation:

- `scripts/diagnose_auth_latency.py`: standalone child-local ASGI/native stage
  probes, parent timing joins and two endpoint resource samples.
- `docs/T08-P6-p99-diagnostic.json`: original analysis, one diagnostic's complete
  records, derived timings, correlations, resources, hashes and final audit.
- `docs/T08-P6-p99-investigation.md`: this report.

No pre-existing file changed, including production, official/previous diagnostic
runners, tests, migrations, security plan and all historical evidence. The
delivered probe includes a persistence-only redaction of disposable fixture user
IDs inherited from the shared harness's integrity snapshots. That redaction was
added after execution; stored new artifacts were sanitized, timing data was
unchanged and no further HTTP run occurred. Executed/delivered probe hashes and
the exact edit scope are recorded separately. Identity invariants were checked
in memory; no identities, tokens, cookie values, credentials, password hashes,
SQL parameters or sensitive exception contents are delivered in the timing data.

Five tracked modifications and sixteen earlier untracked files remain from
prior tasks; this task adds three untracked files, for nineteen untracked total.
The index and HEAD remain unchanged. Validation recomputed percentiles/counts,
joined all 1000 requests, checked monotonic spans, closed-loop/cleanup/integrity,
preserved all prior file hashes and checked links/redaction/whitespace. No full
regression, official matrix, formal forced-lock experiment, Arch workload, TLS
installation/trust change, commit/push/merge or T09/T10 work occurred.

Gate A remains conditional/open and P6 acceptance blocked. P1-EX-WIN-NOSWAP-01,
P4's unbounded total HTTP connections and possible cancelled-insertion commit
without token delivery, P5 fault-injection/terminal-observation gaps, all qualified
P1-P5 limitations, Phase B prerequisites and independent review remain outstanding.
Stop after this focused investigation; no scheduling change is authorized here.
