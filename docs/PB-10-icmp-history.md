# PB-10: persisted ICMP history retrieval

Baseline: `461aa3f21c638a8375e3419e447a7f7af60cf5ab`.
Branch: `codex/pb10-icmp-history`.

## Authority and scope

PB-10 is the original P0 Sprint 2 item for ICMP results/history. Sprint 2 includes
the history view, and UC-10 requires a reader to select a device and period and
receive persisted outcomes, check times and available RTT. It requires an empty
result when no data exists, and only available records when querying outside
retention. The architecture preserves one device-to-many checks, UTC timestamps,
device/time indexing, layered services and transactionally consistent persistence.
No material conflict was found with the owner's read-only retrieval increment.

The original attachments were reopened and SHA-256 verified on 2026-10-24:

- Planning/architecture/domain package, PB-10 and Sprint 2:
  `5848622a877d23ce538f333bb0be8f572d1a8fe8d264dd379369b86c190bc867`.
- Use Cases v1.1, UC-10 (lines 382–394):
  `6f88035237cf2ba7cdffac4200d65e5417fcc96f51fb840b4ee495121f215477`.
- Approved amendments, historical preservation and seven-day retention:
  `fefed1f6969aabf624596d2d813c4ed85c2bffc302210c2512586649e54418ad`.

This adds the authenticated JSON retrieval slice. It does not claim to finish
PB-13 dashboard/RTT charts, a browser history UI or PB-15's retention job. No
officially numbered T12/T13 is inferred. T11 already persists accepted ICMP
results; its scheduling, stale-result checks, state transitions and atomic
outage-alert writes remain unchanged. The existing schema/index supports this
read path without a migration.

## API contract (recorded before implementation)

`GET /devices/{device_id}/icmp-history` requires READ_BUSINESS. Both Administrator
and Viewer may read, with the existing live bound session and HTTP security
boundary. These wire choices, chronological ordering and cursor format are
implementation decisions, not quotations from the original requirements.

| Query parameter | Contract |
| --- | --- |
| `from_us`, `to_us` | Both required; inclusive UTC microseconds since Unix epoch, 0..2^63-1; from_us <= to_us |
| `limit` | Optional, default 100, range 1..100 |
| `after_checked_at`, `after_id` | Optional as a pair; timestamp within the requested period and positive check ID, each <=2^63-1 |

Device/check IDs are positive. Integer inputs use canonical ASCII decimal
without signs, leading zeros, whitespace, fractions or exponent syntax. Unknown
or repeated query parameters, incomplete cursor pairs and inverted periods
are rejected. Equal period endpoints select checks at that exact timestamp.
No outcome filter, sort override, offset, aggregate or unbounded export is added.

The 200 response has `device`, `from_us`, `to_us`, `checks` and `next_cursor`.
Device includes only `id`, current `name`, canonical current `ipv4_address`, and
`deleted_at`. Each check includes only persisted `id`, `device_id`, `checked_at`,
`outcome`, `rtt_ms`. Outcomes stay SUCCESS, NO_RESPONSE or EXECUTION_ERROR; failed
checks retain null RTT, never an invented zero or availability conclusion.
Device metadata is not a snapshot of its address/name when the check ran.
Credentials, usernames, sessions, configuration/secret references, probe details,
monitoring runtime metadata and arbitrary ORM fields are not serialized.

Results sort by `(checked_at ASC, id ASC)`, independently of insertion order.
At most limit+1 rows are fetched; at most limit are returned. If more exist,
`next_cursor` contains `after_checked_at` and `after_id` from the last returned
row; otherwise it is null. The next page excludes the cursor tuple strictly,
preserving checks with equal timestamps. Cursors are positions, not credentials;
they need not identify an extant row. Every page independently applies device,
period and authorization checks. Pages are separate snapshots, not a persistent
cross-request snapshot; inserts/backfills or later maintenance may change what
is available. Reuse the original period when continuing a traversal.

An existing device with no matching checks returns `checks: []` and
`next_cursor: null`. A nonexistent device returns generic 404, distinct from an
empty history. Stable device IDs retain access after disabling or soft deletion,
even if another device reuses the IPv4 address or current configuration is gone.
No lookup by IP or active-device-only filter redirects or hides history.

The API returns all stored records matching the requested period, including old
records still present outside seven days. It neither synthesizes missing checks
nor deletes/clamps old records. This preserves history without pretending that
the outstanding retention job has executed. All responses remain no-store.

| Condition | HTTP / existing detail envelope |
| --- | --- |
| Missing/expired/revoked session at HTTP authentication | 401 `unauthenticated` |
| Transaction-local authority/session binding loss | 403 `forbidden` |
| Unknown device | 404 `not_found` |
| Bad ID, missing/invalid range, cursor or query | 422 `invalid_request` |
| Existing malformed Host/cookie/transport policy | 400 `invalid_request` |
| Invalid server clock, native storage/commit/executor failure | 503 `service_unavailable` |
| Unsupported mutation methods on this path | 405; no history mutation handler |

Existing authentication/transport dependencies keep their denial precedence.
No client-visible native exception or SQL parameter is added.

## Read transaction and execution

Presentation invokes an application service/port; infrastructure reads explicit
columns through the existing 32-job DB executor. Under one ordinary BEGIN read
transaction, the shared authorize_session rechecks current enabled role and live
bound session using server time, before reading device and checks in the same
SQLite snapshot. No new writer admission turn, history update, cleanup or
availability evaluation occurs. Existing HTTP authentication may touch its own
session as before; read-only here concerns business data. Authorization remains
at the transaction's check, not a promise that a later concurrent revocation can
undo an already completed read. Cancellation retains native executor ownership
until completion; shutdown drains before disposing the engine.

SQLite DELETE/FULL/FK ON/5000 ms, NullPool, fair writer admission, bounded native
work, authorization policies and generic errors remain unchanged. No retries,
caches, scheduler changes or schema modifications are required.

## Verification

Completed 2026-10-24 against the same final frozen implementation snapshot:

| Platform | Runtime | Full WAL-safe regression, warnings as errors |
| --- | --- | --- |
| Windows 11, build 26200 | Python 3.14.3 / SQLite 3.50.4 | **1367 passed, 8 intentional WAL skips**, 265.96 s |
| Arch VM, Linux 7.0.12-arch1-1, glibc 2.43 | Python 3.14.5 / SQLite 3.53.2 | **1367 passed, 8 intentional WAL skips**, 316.82 s |

- Focused tests came first: HTTP/inventory **28 passed**, transaction batch
  **16 passed**, then final history/PB-09/T11/shared HTTP compatibility batch
  **234 passed in 72.72 s**. The full suite adds 43 PB-10 cases (27 HTTP, 16
  transaction/application cases); previous 1324-pass evidence remains historical.
- Both full runs used `python -W error scripts/check_t07.py`. The DELETE-only
  guard and eight pre-fixture WAL exclusions remain intact. Private pytest temp/
  cache roots follow the established Windows ACL workaround; no safety policy
  changed. Neither unsafe WAL experiments nor the historical all-mode T06 runner
  executed. The full runner was run once on each platform for this snapshot.
- `python -W error scripts/check_dev_dependencies.py` and `python -W error -m
  pip check` passed on both. Existing pinned environments and compatible project
  metadata were reused without installing anything. Imports were checked against
  the synchronized source directory.
- Disposable explicit upgrade, repeated upgrade, schema check, downgrade to 0001,
  re-upgrade and schema check passed on both. Head remains **0003**; integrity
  `ok`, zero FK violations, DELETE/FULL (2), FK ON (1), timeout 5000 ms.
- Real startup and `/health -> 200` passed on both. Additional supported-launcher
  checks used real loopback HTTP, disposable persisted fixtures and in-memory
  credentials/cookies. Both roles read the same historical data; timestamp ties
  survive one-row pages; period endpoints are inclusive; failed checks retain
  null RTT. Soft-deleted history remains distinct from a replacement using the
  same IP, even without the original current configuration. Empty periods return
  empty pages, unknown devices 404, and a missing period 422. No-store and whole
  business-data fingerprints were checked. Orderly shutdown closed DB/hash
  executors with zero active jobs; integrity remained `ok` and FKs zero.
  The two platforms produced identical safe functional results. These are
  persisted-fixture HTTP checks, not ICMP probes, browser/TLS or performance tests.

Coverage and acceptance mapping:

| Requirement | Evidence |
| --- | --- |
| UC-10 device + period and persisted values | Explicit public fields, independent-device isolation, inclusive bounds including epoch zero/equal endpoints, SUCCESS/NO_RESPONSE/EXECUTION_ERROR and nullable RTT tests |
| UC-10 missing/outside-retention data | Empty existing device/period versus unknown device, and available records older than seven days returned without cleanup or fabrication |
| Stable historical device relationship | Disabled/ICMP-off/missing-configuration reads; soft deletion, renamed device metadata and reused-IP isolation |
| Bounded deterministic retrieval | Chronological ordering independent of insertion IDs, composite ties/cursors, removed-anchor continuation and native limit+1 verification with >100 stored checks |
| Existing authorization/exposure policy | Administrator/Viewer reads, no private response fields, denied anonymous/disabled/revoked/expired/misbound sessions, fresh transaction-local checks after a gated HTTP grant, strict IDs/ranges/cursors/query, Host/forwarding enforcement, no mutation methods |
| Read-only and T11 consistency | Native query statements contain no business DML or BEGIN IMMEDIATE; whole-fixture fingerprints remain unchanged; a read snapshot during an independent T11 recovery sees the old complete history, and a later read sees the committed SUCCESS with UP/counter-zero/RESOLVED preserved |
| Failure and lifetime safety | Bad server clocks, generic query/COMMIT failures without leaked native details or writes, DB offload assertions, cancellation retaining its native slot until shutdown drainage |

All **113 runtime/test/configuration files** match between Windows and Arch,
checked before and after verification and again locally. Source selection is
nonignored tracked/untracked files under `src`, `tests`, `scripts`, `migrations`,
plus README, pyproject, requirements lock, Alembic configuration, Python version
and example environment. SHA-256 of the sorted compact JSON filename/hash
manifest: `ed3f5015aa96a6c14937c49bb09ee5498d64091c422f67e4e9102b18ee58ee7d`.
Only this report was finalized afterward. Arch used the existing project key,
`IdentitiesOnly=yes`, `StrictHostKeyChecking=yes` and the independently verified
pinned ED25519 host key. No SSH trust setting changed.

Exact changed-file inventory (11 files):

- `README.md`, `docs/PB-10-icmp-history.md`.
- `src/network_monitoring/application/icmp_history.py`.
- `src/network_monitoring/infrastructure/persistence/icmp_history.py`.
- `src/network_monitoring/infrastructure/auth/runtime.py`.
- `src/network_monitoring/presentation/icmp_history.py`.
- `src/network_monitoring/presentation/auth.py` (generic invalid-input mapping).
- `src/network_monitoring/main.py`.
- `tests/test_icmp_history.py`, `tests/test_icmp_history_transactions.py`,
  `tests/test_http_auth.py` (route inventory amendment).

`git diff --check` passed. Migrations, models/indexes, dependency declarations/
locks, scheduler/probe/state/alert implementations, SQLite configuration, writer
admission, executor capacity and existing security policies are unchanged.
Private verification helpers and raw outputs remain Git-ignored, outside the PR.

## Limits and preserved gates

No SNMP polling/secret resolution, Syslog, dashboards/charts, notification
delivery, retention cleanup, monitoring redesign or performance campaign is
included. Historical access does not imply measurements are recent or a deleted
device is still monitored. Browser history presentation and deployed acceptance
remain separate work.

All [T08 qualifications](T08-P6-MVP-qualified-status.md) remain: 36 official
performance runs completed, 35 passed, unresolved Arch p95 293.910 ms >250 ms;
both forced-lock safety checks passed; HTTPS/browser Phase B remains pending;
Gate A stays conditional/open, with P1 Windows no-swap and P4/P5 limitations.
No tools, HTTPS/browser prerequisites or CA trust changes are authorized here.
No full T08 acceptance or production readiness is claimed.
