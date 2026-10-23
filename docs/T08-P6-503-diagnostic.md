# T08 P6 focused HTTP 503 investigation

Recorded 2026-10-24 (Europe/Istanbul). **A shared-session timestamp-ordering race
is confirmed in one Windows diagnostic reproduction.** No production correction
was implemented. Gate A remains conditional/open; P6 acceptance remains blocked.

Repository `hasan-alrahmoun/network-monitoring`, branch
`feature/t08-p6-final-security-acceptance`, baseline/HEAD
`94a1670b03cfdf745762243a9b260c989363c798`.

## Confirmed failure path

1. [Authentication.resolve](../src/network_monitoring/application/auth.py) captures
   wall time once, before submitting session resolution to the DB executor
   (lines 80-83).
2. Concurrent shared-session requests may acquire the SQLite writer reservation
   in a different order from their captured times. A newer request can commit its
   activity timestamp before an older request executes its conditional update.
3. [SessionRepository.touch](../src/network_monitoring/infrastructure/persistence/sessions.py)
   requires `last_seen_at_us <= now` (line 126). The older request updates zero
   rows and returns no principal, without a storage exception.
4. The existing failure-only read in
   [StoreAdapter.resolve](../src/network_monitoring/infrastructure/auth/adapters.py)
   finds captured time behind stored last-seen and returns `invalid_clock`
   (lines 65-66). Authentication raises that fixed safe failure.
5. [HTTP failure mapping](../src/network_monitoring/presentation/auth.py) maps it
   to generic HTTP 503 (line 189). The subsequent username read is never reached
   for that request.

All 233 diagnostic 503s matched this chain. Clock captures did not decrease; none
was behind session creation. Stored last-seen was ahead of captured time by
147 to 1,527,329 microseconds. These are relative differences from the existing
failure-only lookup, not extra database reads or artificial time changes.

This is an application/design interaction between request-time capture and
concurrent transaction ordering. SQLite serialized the real writer transactions
successfully; no SQLite error or executor overload caused the reproduced 503s.
The sequential concurrency=1 profile has no later request that can overtake an
earlier request on the same session, explaining its passing results under the
observed nondecreasing clock. No harness scheduling defect was found.

The original official run did not record internal failure codes. Its 218
generic 503s have the same external signature and are consistent with the
reproduced mechanism, but individual historical responses cannot be conclusively relabelled
afterward. Their original classification and failed decision remain unchanged.

## Original evidence preserved

The [official Windows ledger](T08-P6-benchmark-windows.json) is byte-for-byte
unchanged, as are the other six prior P6 files. Their before/after SHA-256 values
are recorded in [diagnostic evidence](T08-P6-503-diagnostic.json). All 104 tested
source hashes still match. No official run was repeated or replaced.

The failed original A/5/1 run completed 1000 requests: 782 HTTP 200 and 218 HTTP
503. Every 503 passed the harness's exact byte comparison against
`{"detail":"service_unavailable"}`. No unsafe body, unexpected status, identity,
protocol, transport or deadline failure was recorded. Overall p95/p99 remain
131.314/330.719 ms, with integrity/session assertions passing.

| Client | Original requests | HTTP 200 | HTTP 503 | Connections |
| --- | --- | --- | --- | --- |
| 0 | 200 | 150 | 50 | 1 |
| 1 | 200 | 152 | 48 | 1 |
| 2 | 200 | 158 | 42 | 1 |
| 3 | 200 | 163 | 37 | 1 |
| 4 | 200 | 159 | 41 | 1 |

Each client has exactly sequences 0-199 and HTTP/1.1 throughout. Failure appeared
at the fourth completion and continued throughout measurement. The original
records retain latency and completion order, but lack absolute start/end times;
exact historical request overlaps cannot be reconstructed. Per-client latency
summaries are retained in the new diagnostic JSON.

Source inspection confirms five worker coroutines, one fully awaited request per
client, complete body consumption before the next request, one keep-alive
connection per client, no retries and no think time. The 100 warm-ups finish
sequentially before measurement. The two DB operations in `/auth/me` are sequential
awaits, not parallel work. IPC lifecycle threads do not submit authentication DB
jobs. The activity reset finishes before measured clients are released.

Every original run recorded zero DB reservations before and after measurement,
closed DB/hash executors on shutdown, and disposed fixtures. The harness asserts
child exit code zero after join. There is no evidence of surviving native work
or a previous server contributing to the failed run. Its six created DB threads
are not six simultaneously active jobs. Its 2000 connections also cannot
attribute failures: success uses touch plus username; this failure uses touch
plus the existing diagnostic lookup.

## One minimal diagnostic reproduction

Executed exactly one A/5 Windows run using the unchanged runner's `experiment`,
`load`, `request`, clients, production route, fixture and cleanup. This is
**diagnostic only**, not an official replacement or acceptance result.

The existing verified `.venv-t08-p1` interpreter/environment was reused:
Windows 11 build 26200, Python 3.14.3, SQLite 3.50.4, httpx2 2.16.0.
Source, package/runtime reference and exact command are in the diagnostic JSON.

- Shared session, concurrency 5; 100 successful sequential warm-ups, then exactly
  1000 measured requests, 200 per client.
- One production worker, NullPool, real TCP, 32-worker/32-admitted-job executor;
  SQLite DELETE/FULL/FK ON/5000 ms unchanged.
- No retries, caching, debounce or extra SQL. Six-second request and 120-second
  measured-run deadlines unchanged. Outer wrapper: 300 seconds, exit 0 after
  13.467 seconds, no wrapper timeout. Exit 0 means diagnostic collection succeeded;
  the measured HTTP failure gate still failed.
- **767 HTTP 200, 233 generic HTTP 503**; all 1000 completed, zero timeout,
  unfinished or unstarted requests. All successful identities/roles correct.
- Measured duration 8.643 seconds; completed throughput 115.703 requests/second,
  successful throughput 88.744 requests/second. Overall p50/p95/p99/max:
  10.623/136.253/297.930/1535.562 ms. Instrumentation overhead makes these figures
  diagnostic only. Failed responses remain included in overall percentiles.
- Each client used one connection, max one outstanding request. Recorded
  start/end offsets independently confirm nonoverlap for each client's requests,
  sequential warm-up and separation between warm-up and measured work.
- Session invariants, no unexpected revocations, immutable fields, integrity=ok
  and zero foreign-key violations passed. Clean shutdown, zero native active
  jobs/reservations, executors closed, fixture disposed.

| Diagnostic HTTP 503 source or failure category | Count |
| --- | --- |
| Session resolution `invalid_clock` after no-match touch | **233** |
| SQLite busy/locked errors | 0 |
| Other SQLite/SQLAlchemy storage errors | 0 |
| Executor capacity or closed rejection | 0 |
| Executor submission failure | 0 |
| Native execution exception | 0 |
| Session-touch storage/transaction exception | 0 |
| Subsequent username-read failure | 0 |
| Other HTTP failure | 0 |

There were 1000 resolve jobs and 767 username jobs: **1767 submitted, started and
finished**. Admitted jobs and running native callables each peaked at **5**, below
32. All 767 username reads succeeded. Each of the 233 no-match touches completed
its transaction, then used the existing failure-only lookup; the 503 came from
logical clock policy, not transaction failure. All 1000 clock samples were valid
and nondecreasing. Both original and diagnostic SQLAlchemy listeners recorded no
errors. Missing counter keys in raw snapshots mean zero; the summary explicitly
includes zero categories.

## Diagnostic instrumentation scope

`diagnose_auth_contention.py` (archived privately after diagnosis; historical results retained here) installs
observational wrappers only in the disposable child server. It observes
Authentication clock returns, store-resolution outcomes, touch/lookup outcomes,
username outcomes, executor submission/native lifetime and HTTP failure codes.
It adds a passive SQLAlchemy error listener and appends safe snapshots to the
existing private IPC messages. The parent wraps the existing request function
only to record client indices, start/end offsets and statuses.

Original functions, arguments, returned values, exceptions, copied contexts,
admission rules, SQL calls, clock values, routes, response bodies and deadlines
are preserved. No production file or official runner was edited. Observational
locks/counters add timing overhead, so this run is not a performance replacement.
Snapshots are reset after warm-up. Relative clock samples are bounded at 20;
request timelines are bounded by the fixed 1100 calls. No SQL statements or
parameters, cookies, tokens, usernames, passwords, hashes or exception text are
recorded. Two independent code reviews found no behavior-changing diagnostic
hook. Script syntax and saved-record/count/timing/percentile/hash checks passed.

## Minimal next action: review capture-point semantics

The [approved design](T08-security-design-and-plan.md) requires one captured
request time (line 126), nondecreasing activity, and fail-closed behavior when
time is behind creation/last-seen (line 132). Existing concurrent P2 coverage
asserts the newer touch succeeds but permits the older touch to fail; P3 tests
also enforce real backwards-clock rejection. The current behavior follows those
predicates yet fails the approved shared-session contention gate.

Request explicit review of a narrowly scoped candidate: capture time once
**after acquiring BEGIN IMMEDIATE inside the session-touch transaction**, then
perform the existing atomic session/account/role/expiry checks and touch. Sampling
only at DB worker entry would still allow writer-lock overtaking. This would
change the approved capture point and requires an explicit design clarification,
not a benchmark-only adjustment.

The candidate must preserve genuine backwards-clock rejection, immutable absolute
expiry, exact idle/absolute expiry boundaries, atomic authorization/touch, no
revival after revocation/disable and current generic HTTP failure handling.
Evaluating time after lock acquisition can reject a request that expires while
waiting; that consequence and existing explicit-time call sites require review.
No retry, capacity increase, timestamp clamping, authorization cache or touch
debounce is proposed. No application or approved-design change was implemented.

After approval, targeted tests should force out-of-order writer acquisition and
check real clock rollback, expiry while waiting, exact boundaries and concurrent
revocation/disable/role changes. No harness scheduling correction or threshold
change is justified by this investigation.

## Exact change inventory and stop state

Only three new files were added by this investigation:

- `scripts/diagnose_auth_contention.py`
- `docs/T08-P6-503-diagnostic.json`
- `docs/T08-P6-503-diagnostic.md`

The seven prior untracked P6 files remain byte-for-byte unchanged. Total untracked
files: ten. Tracked and staged diffs remain empty; HEAD stays at baseline. Private
wrapper/raw-output artifacts remain ignored. No production source, existing
tests, migrations, dependency/configuration or approved design file changed.

No full regression, official matrix continuation, formal forced-lock experiment,
P6-B tooling/trust operation, commit, push, merge or T09/T10 work occurred.
The 32 remaining official runs and both lock experiments remain pending. Gate A
stays conditional/open; P1-EX-WIN-NOSWAP-01 and every prior qualified P1-P5,
Phase B, independent-review and production-readiness limitation remain unchanged.
Stop after this focused investigation for explicit capture-point review.
