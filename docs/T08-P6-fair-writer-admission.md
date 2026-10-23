> 2026-10-24 continuation: the owner stopped performance redesign and authorized
> independent forced-lock safety verification after the recorded 35/36 result.
> Both platforms passed those separate safety checks. The Arch p95 exception is
> unresolved, Phase B is unverified and Gate A remains conditional/open. See the
> [qualified MVP status](T08-P6-MVP-qualified-status.md) and
> [final verification](T08-P6-MVP-verification.json). The report below, including
> its earlier not-run/stop/inventory statements, describes the historical task.

# T08 P6 bounded fair writer admission: implemented, acceptance stopped

Recorded 2026-10-24 (Europe/Istanbul). **The approved admission change is
implemented and functionally verified. Acceptance remains blocked:** the final
official Arch run, separate sessions/concurrency 20/repetition 3, failed p95 at
**293.910 ms >250 ms**. All 36 new runs were measured: **35 passed, one failed**.
No forced-lock experiment, further diagnostic, redesign or retuning followed.

Repository `hasan-alrahmoun/network-monitoring`, branch
`feature/t08-p6-final-security-acceptance`, HEAD/baseline
`94a1670b03cfdf745762243a9b260c989363c798`. All 109 final source hashes match on
Windows and Arch. No commit, push or merge; no P6/full T08 acceptance claimed.

## Admission design and exact implementation scope

[writer_admission.py](../src/network_monitoring/infrastructure/persistence/writer_admission.py)
adds one FIFO-style ticket gate per SQLite engine. One owner plus waiters is
capped at 32. In the running application, every waiting transaction is native
work already admitted by the unchanged DatabaseExecutor, whose 32-job bound
includes cancelled callers. There is no new HTTP/executor backlog. Ordering starts
at ticket enqueue, not HTTP arrival or native-worker dispatch; later enqueued
writers cannot bypass the head.

Full admission rejects immediately. A queued ticket has a separate five-second
monotonic waiting deadline; on expiry it withdraws, wakes peers and returns the
existing safe storage failure. Normal waiting happens in native DB workers.
Contended synchronous event-loop misuse rejects instead of waiting. The short
condition-variable mutex protects bookkeeping and is never held across SQLite
calls. Reader transactions bypass the gate.

[database.py](../src/network_monitoring/infrastructure/persistence/database.py)
creates independent native connections with a small SQLite Connection subclass
and attaches the same engine gate to each. Native connection/PRAGMA initialization
still occurs first. The existing begin hook acquires a ticket before executing
`BEGIN IMMEDIATE`. All current application writes use that flag: session insert,
touch, revoke, cleanup and same-engine bootstrap. Deferred migration/fixture SQL
and current read-only transactions are outside this live writer scope; no current
application write path uses a deferred transaction to bypass admission.

The connection retains its turn through actual native COMMIT/ROLLBACK or close.
SQLAlchemy's commit event runs before native commit, so it is deliberately not
used to release admission. A failed commit retains the turn until rollback/close;
close rolls back outstanding native work before releasing. A failed BEGIN
releases only if no native transaction exists; failure after a successful BEGIN
retains the turn for cleanup. Invalidation closes the native connection. Caller
cancellation neither cancels native work nor frees its ticket/DB slot early;
runtime shutdown still joins native work before disposing the engine.

SQLite remains DELETE/FULL/FK ON with **5000 ms busy timeout**, NullPool and one
application worker. Admission's separate five-second budget is not a busy-timeout
increase or a six-second native execution guarantee. A native transaction may
outlive a cancelled six-second HTTP caller as already qualified by P4. FIFO
fairness is not claimed across separate engines/processes or independent external
writers; SQLite still governs those interactions.

The [security plan](T08-security-design-and-plan.md) records this exact amendment.
Live session time is still sampled once only after the actual BEGIN succeeds,
not when a ticket is issued. Atomic authorization, enabled/current-role checks,
expiry equality, genuine clock rollback, monotonic activity, immutable fields,
commit-before-principal and generic HTTP error behavior are unchanged. No retry,
cache, debounce, SQLite-policy change, capacity increase or threshold change.

## Stage 1: functional verification passed

[New writer tests](../tests/test_writer_admission.py) add 15 deterministic cases:
FIFO/no later bypass on real connections and both shared/separate sessions;
owner-plus-waiter capacity 32; finite timeout withdrawal; event-loop misuse
rejection; generic HTTP overload mapping; ownership through native commit;
independent readers; BEGIN/statement/COMMIT/rollback failures; connection
invalidation; a failed owner followed by a queued writer; cancellation while
waiting/executing; and shutdown drainage without ticket/native-job leaks.
Disposable databases use real migrations, DELETE/FULL/FK checks and integrity
verification. Failure injection and short gate limits occur only in isolated tests.

Two existing P6 transaction-time synchronization points now pause before ticket
enqueue, because bypass after admission is intentionally forbidden. They still
prove reverse request-entry/writer ordering, one clock sample after real BEGIN,
and expiry while waiting. Existing rollback/equality/expiry, enabled/role/revoked,
commit and login/logout/native-cancellation assertions remain intact.

The relevant targeted subset passed **353 tests in 45.11 s**, warnings as errors.
Final snapshot validation:

| Check | Windows | Arch |
| --- | --- | --- |
| Writer + transaction-time tests | 35 passed, 2.14 s | 35 passed, 1.79 s |
| Full WAL-safe regression | **968 passed, 8 intentional WAL skips**, 71.56 s | **968 passed, 8 intentional WAL skips**, 65.89 s |
| Dependencies/imports and pip check | Passed | Passed |
| Standalone real `/health` | 200, correct body | 200, correct body |
| T07 data-preserving migration test | Passed | Passed |
| Fresh upgrade/repeated upgrade/check/downgrade 0001/re-upgrade/check | Passed | Passed |
| Revision / integrity / FK | 0002 / ok / zero | 0002 / ok / zero |
| PRAGMAs | DELETE/FULL/FK ON/5000 ms | DELETE/FULL/FK ON/5000 ms |
| Frozen source manifest | 109 matched | 109 matched |

The private verification launcher initially had an encoding error and stopped
before tests or source extraction. Only its encoding was corrected; the frozen
application snapshot did not change. Both actual verification sequences then
passed. Preflight outer limits were 900 seconds; safe regression subprocess
limits were 420 seconds, independent of benchmark deadlines.

## Stage 2: single Windows diagnostic passed

One shared-session/concurrency 20 diagnostic ran after Stage 1 passed on both
platforms: 100 successful sequential warm-ups and exactly 1000 measured real TCP
production `/auth/me` requests. Twenty closed-loop keep-alive clients, one worker,
32 DB capacity, no retries, six-second individual and 120-second run deadlines,
and SQLite DELETE/FULL/5000 ms remained unchanged.

**1000 HTTP 200, zero 503 or other errors.** All identity/role, completion,
deadline, session, integrity/FK and original latency gates passed. HTTP
p50/p95/p99/max were **124.224/192.491/222.704/237.264 ms**.

| Instrumented stage, 1000 samples | Mean ms | p50 ms | p95 ms | p99 ms | Max ms |
| --- | --- | --- | --- | --- | --- |
| Writer admission waiting | 20.687 | 18.991 | 51.679 | 66.340 | 84.479 |
| Remaining native BEGIN acquisition | 0.167 | 0.129 | 0.353 | 0.964 | 2.410 |

The existing timing probe was extended only to time gate acquisition; no SQL,
clock read or HTTP header was added. This is diagnostic evidence, not official
acceptance. Its 300-second outer wrapper exited 0 after 9.274 seconds. Raw spans,
all statuses and stage summaries are in
[diagnostic evidence](T08-P6-fair-writer-diagnostic.json). No second diagnostic ran.

## Stage 3: 36 new official records, 35 pass and one fail

Both platforms used the identical 109-file snapshot. No historical passing runs
were reused. Every run independently completed 100 successful sequential warm-ups
then exactly 1000 requests, with the original A shared-session and B separate-
session/alternating-role profiles, concurrency 1/5/20 and three repetitions.
Real production HTTP, SQLite transactions, one worker, 32-job capacity, keep-alive,
closed loop, no retries/think time and six/120-second deadlines were unchanged.

All **36,000 measured responses were HTTP 200**, with correct identity/role and
protocol. Every run had zero handled busy or other errors, deadline failures,
unfinished/unstarted work, corruption, unexpected revocation or immutable-field
issues; integrity=ok, zero FK violations and expected counts. Clients/native
work/servers were drained and fixtures disposed after every run. No intentional
forced-lock failure is mixed into these results.

The original gates remain p95 <=250 ms and p99 <=1000 ms; percentiles use nearest
rank over all completed responses. The final Arch B/20/3 run failed **only p95**:
1000/1000 successful, p50 204.321 ms, p95 **293.910 ms**, p99 323.582 ms,
max 367.917 ms, duration 9.516 s, throughput 105.087 requests/second.
No cause of this new p95 failure is attributed from the uninstrumented official
record. No repeat, profiling workload, tuning or redesign followed it.

All runs below have 1000 completions and zero errors. Rates are actual completed
requests/second; each row contains two independent platform measurements.

| Profile/concurrency/repetition | Win p95 ms | Win p99 ms | Win req/s | Win | Arch p95 ms | Arch p99 ms | Arch req/s | Arch |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A/1/1 | 6.941 | 7.681 | 168.261 | Pass | 52.789 | 54.263 | 20.241 | Pass |
| A/1/2 | 7.448 | 9.131 | 163.803 | Pass | 52.246 | 54.374 | 20.770 | Pass |
| A/1/3 | 7.435 | 8.075 | 159.560 | Pass | 52.907 | 55.116 | 20.479 | Pass |
| A/5/1 | 81.506 | 107.173 | 154.781 | Pass | 63.539 | 72.853 | 98.036 | Pass |
| A/5/2 | 79.035 | 95.751 | 156.911 | Pass | 63.833 | 72.152 | 99.164 | Pass |
| A/5/3 | 77.441 | 96.498 | 157.706 | Pass | 59.016 | 69.253 | 102.018 | Pass |
| A/20/1 | 188.447 | 225.253 | 163.340 | Pass | 193.044 | 228.556 | 171.446 | Pass |
| A/20/2 | 178.690 | 204.195 | 167.412 | Pass | 241.841 | 265.576 | 136.656 | Pass |
| A/20/3 | 189.206 | 219.634 | 168.111 | Pass | 164.157 | 193.542 | 191.775 | Pass |
| B/1/1 | 7.434 | 8.434 | 162.582 | Pass | 52.416 | 55.079 | 20.482 | Pass |
| B/1/2 | 7.218 | 8.019 | 166.135 | Pass | 53.044 | 54.491 | 20.311 | Pass |
| B/1/3 | 7.151 | 7.679 | 166.961 | Pass | 52.261 | 53.382 | 20.486 | Pass |
| B/5/1 | 90.920 | 111.775 | 150.649 | Pass | 57.027 | 65.648 | 102.317 | Pass |
| B/5/2 | 77.622 | 107.807 | 158.495 | Pass | 62.227 | 68.252 | 98.073 | Pass |
| B/5/3 | 77.920 | 96.605 | 160.915 | Pass | 66.996 | 76.841 | 95.332 | Pass |
| B/20/1 | 203.086 | 224.633 | 161.252 | Pass | 249.603 | 311.629 | 143.042 | Pass |
| B/20/2 | 186.360 | 210.236 | 165.956 | Pass | 162.268 | 185.351 | 176.709 | Pass |
| B/20/3 | 198.995 | 234.712 | 159.125 | Pass | 293.910 | 323.582 | 105.087 | **Fail p95** |

The Windows 3600-second outer wrapper exited 0 after 153.205 s. Arch's same outer
budget exited 1 after 456.818 s due to the final p95 failure, not a wrapper or
120-second run timeout. Windows per-run maxima were p95 203.086 ms and p99
234.712 ms; Arch maxima were p95 293.910 ms and p99 323.582 ms. Averages are not
used to conceal the failed cell.

The [Windows ledger](T08-P6-benchmark-windows-fair-writer.json) and
[Arch ledger](T08-P6-benchmark-arch-fair-writer.json) preserve all 36,000 per-request
records, individual gate decisions, p50/p95/p99/max, successful-only latencies,
throughput, configuration, runtime/hardware snapshots, cleanup and source hashes.
Windows uses Python 3.14.3/SQLite 3.50.4; Arch uses Python 3.14.8/SQLite 3.54.0.
Full OS/driver/dependency/CPU/RAM/storage provenance is retained in those ledgers.

## Stage 4: not reached; history and limits preserved

Both formal forced-lock experiments remain **not run**. Their helpers were
prepared but never executed, and the both-platform-pass prerequisite record was
never created. The failed normal-load gate forbids proceeding. Safe-regression
lock tests are not substituted for the formal real-HTTP experiment.

Historical evidence remains separate and unchanged: the original
[218 generic 503 official failure](T08-P6-benchmark-windows.json),
[233 invalid-clock diagnostic](T08-P6-503-diagnostic.json),
[transaction-time Windows p99 2239.318 ms failure](T08-P6-benchmark-windows-transaction-time.json)
and [p99 3413.965 ms BEGIN-contention diagnostic](T08-P6-p99-diagnostic.json).
New results neither replace those records nor count old passes as acceptance.

[Structured verification](T08-P6-fair-writer-verification.json) records exact
changes, all source hashes, commands, preflight outputs, diagnostic summaries,
matrix decisions, stop state and repository inventory. The final read-only Arch
audit found no source mismatches, remaining verification processes or open
verification SQLite handles. P6 report/result files are excluded from the source
manifest to avoid recursive hashing. No migrations or dependencies changed.

Gate A remains **conditional/open**, and **P1-EX-WIN-NOSWAP-01 remains unresolved**.
P4 still does not bound total HTTP connections and cancelled insertion may commit
without token delivery. P5 role-insert/COMMIT fault injections and physical-
terminal hidden-input observations remain prior coverage limitations. All other
qualified P1-P5 limits, trusted file writers, one worker, operational loopback-proxy
trust, Phase B tooling/TLS/browser/trust/disposable-environment prerequisites and
independent review remain. No production readiness is claimed.

This was the final planned performance implementation attempt. Stop for explicit
acceptance-scope reassessment of the recorded Arch p95 miss; do not automatically
change scope, thresholds, scheduling or authentication, or rerun the campaign.

## Exact changed-file inventory

Tracked files changed during this task:

- `src/network_monitoring/infrastructure/persistence/database.py`
- `docs/T08-security-design-and-plan.md`

Previously untracked files updated during this task:

- `tests/test_session_transaction_time.py`: synchronization moved before ticket
  enqueue; security/time assertions retained.
- `scripts/diagnose_auth_latency.py`: bounded admission-wait spans added.
- `docs/T08-P6-phase-a.md`: current continuation pointer; historical body retained.

New files added during this task:

- `src/network_monitoring/infrastructure/persistence/writer_admission.py`
- `tests/test_writer_admission.py`
- `docs/T08-P6-fair-writer-admission.md`
- `docs/T08-P6-fair-writer-verification.json`
- `docs/T08-P6-fair-writer-diagnostic.json`
- `docs/T08-P6-benchmark-windows-fair-writer.json`
- `docs/T08-P6-benchmark-arch-fair-writer.json`

The four previously modified authentication/session files remain unchanged by
this task. Total repository status: six tracked modifications, twenty-six
untracked files, index clean, HEAD unchanged. Private wrapper/transfer/setup files
remain ignored. No raw credentials, tokens, cookie values or encoded password
hashes appear in evidence. No further workload, retries, cache/debounce, SQLite
retuning, TLS/browser/trust/hosts changes, T09/T10, commit, push or merge occurred.
