# T10: device management and monitoring configuration

Baseline: `main` at `c97fccfb3fa4bc309803b18542e1cb7404579ce4`.
Branch: `feature/t10-device-management`. Scope: REST persistence for the university
MVP on revision **0002**. No migration or dependency change is needed.

## HTTP contract

| Method and path | Capability | Input and result |
| --- | --- | --- |
| `GET /devices` | `READ_BUSINESS` | `limit` 1..100 (default 100), `after_id` >=0 (default 0); 200 paginated active devices |
| `GET /devices/{id}` | `READ_BUSINESS` | 200 active device with current monitoring configuration |
| `POST /devices` | `MANAGE_BUSINESS` | Required creation fields below; 201 committed device/configuration |
| `PATCH /devices/{id}` | `MANAGE_BUSINESS` | Any subset of `name`, `ipv4_address`, `monitoring_enabled`; 200 current device |
| `PATCH /devices/{id}/monitoring` | `MANAGE_BUSINESS` | Any subset of the five configuration fields below; 200 current device |
| `DELETE /devices/{id}` | `MANAGE_BUSINESS` | JSON `{}`; 200 `{"id":ID,"deleted":true}`, including repeated deletion |

Administrator and Viewer may read; only Administrator may mutate. All routes
require a live session. Mutations require existing bound CSRF and Origin/Referer
checks; Host/proxy handling and `Cache-Control: no-store` remain unchanged. Listing
uses ascending-ID keyset pagination: `{"devices":[...],"next_after_id":ID_OR_NULL}`.
IDs/query integers use canonical ASCII decimal notation. Duplicate/extra query
parameters are rejected; only the listing accepts query parameters.

Creation requires all seven fields: `name`, `ipv4_address`, `monitoring_enabled`,
`icmp_enabled`, `snmp_enabled`, `icmp_interval_seconds`, `snmp_interval_seconds`.
`snmp_community_reference` is optional and defaults to null. The configuration
patch permits the last five names (including the reference). Boolean values must
be actual JSON Booleans. Empty patches are authorized no-ops. Creation always
sets availability to `UNKNOWN`; clients cannot write status, IDs, deletion times,
history, transitions or alerts.

Device responses explicitly contain `id`, `name`, canonical `ipv4_address`,
`availability_status`, `monitoring_enabled` and a `monitoring` object containing
the five configuration fields. ORM rows, deletion timestamps, authentication
material and plaintext communities are never serialized.

All mutation bodies require exactly one `Content-Type: application/json`, valid
UTF-8 JSON objects, exact allowed fields, no duplicate keys/non-finite constants,
at most 4096 bytes/chunks and a five-second receive deadline. This reuses T09's
bounded parsing with optional fields added for patches; T09's exact-field behavior
is retained. Safe errors are 400 malformed transport/cookies, 401 unauthenticated,
403 forbidden/CSRF/origin/stale authority, 404 missing or soft-deleted devices,
409 active IPv4 conflict, 413 oversized body, 415 content type, 422 invalid input,
408 receive timeout and generic 503 storage/clock failure. Native SQL, parameters
and exception contents are not exposed. Repeated deletion still requires valid
Administrator authorization; a never-existing ID returns 404.

## Input and configuration decisions

- Names: 1..128 Unicode characters, <=512 UTF-8 bytes, no Unicode Other (`C*`)
  characters or leading/trailing whitespace. No trimming, normalization or name
  uniqueness rule is added; internal spaces and non-English names are supported.
- IPv4: Python `IPv4Address`, string input only, exact canonical dotted-decimal
  representation; stored as the existing unsigned 32-bit integer. IPv6, integers,
  leading zeros and whitespace ambiguities are rejected. Valid IPv4 categories,
  including loopback, unspecified, multicast and broadcast, remain accepted.
  T10 performs no network probes or suitability filtering.
- Intervals: explicit integers **1..86400 seconds**, excluding Booleans and floats.
  One day is an MVP input bound, not an approved scheduling/default interval policy.
- Community references: null or `snmp-ref:` followed by a canonical lowercase,
  hyphenated UUID (45 characters total). This is an opaque reference identifier,
  not a community string or environment-variable expression. References are
  visible configuration metadata. No vault, lookup/resolver, credential testing
  or SNMP polling is implemented. Enabling SNMP, even with a reference, records
  intent only; a missing reference is permitted while resolution remains absent.

## Transactions and deletion

All blocking database work uses the existing 32-job executor. Each mutation
acquires the existing fair writer admission and `BEGIN IMMEDIATE`, samples the
UTC microsecond clock after acquisition and revalidates the enabled Administrator
and bound session in that transaction. The common T09 authorization predicates
were extracted without relaxing T09: current role, enabled state, revocation,
absolute/idle expiry and monotonic session time remain checked. Reads also recheck
authority in their snapshot, allowing only the roles granted `READ_BUSINESS`.

Device and configuration insertion commit together. Active-IP checks run under
the same writer reservation and retain T07's partial unique-active-IP index as
the storage constraint. Concurrent independent SQLite writers cannot commit
duplicate active addresses. Statement/COMMIT failures roll back all
device/configuration work; responses are issued only after commit. No probe runs
in a transaction and no new workers, queues, retry loops or connections outside
the existing executor are introduced.

Deletion atomically writes a validated nonnegative signed-64-bit UTC microsecond
`deleted_at` and `monitoring_enabled=False`. It keeps the stable ID, configuration
and every ICMP/SNMP/interface/metric/Syslog/transition/alert relationship. Repeating
deletion preserves the original timestamp and returns the same JSON result.
Ordinary reads exclude deleted rows; later edits/configuration changes return
404. The old IPv4 can be reused by a new active device with a different stable ID.
No restore or physical-delete API exists. Configuration/enable changes create no
checks, metrics, status transitions or alerts and do not alter availability.

SQLite DELETE/FULL/FK ON, busy_timeout=5000, executor limits and existing
cancellation/shutdown behavior are unchanged. As in T09, cancellation does not
cancel admitted native work; a mutation can commit after a client disappears.
Shutdown drains that work before engine disposal.

## Verification

Completed verification, 2026-10-24:

| Platform | Runtime | Full approved WAL-safe regression |
| --- | --- | --- |
| Windows 11, build 26200 | Python 3.14.3 / SQLite 3.50.4 | **1225 passed, 8 intentional WAL skips**, 240.95 s |
| Arch VM, Linux 7.0.12-arch1-1 | Python 3.14.5 / SQLite 3.53.2 | **1225 passed, 8 intentional WAL skips**, 263.68 s |

- Targeted T10/T09 plus route-inventory batch: **253 passed** in 101.90 s.
- Both full runs used `python -W error scripts/check_t07.py`, including 149 T10
  tests and all prior T08/T09 regressions. Windows results were preserved without
  an unnecessary repeat while the pending Arch verification was completed.
- Dependencies and `pip check`, real application startup, `/health -> 200` and
  process shutdown passed on both platforms. Full tests include native
  cancellation/lifespan safety.
- Explicit upgrade, repeated upgrade, schema check, downgrade to 0001, re-upgrade
  and schema check passed on both. Final revision 0002; integrity `ok`, zero FK
  violations; DELETE/FULL, FK ON and busy timeout 5000 ms confirmed.

Tests use disposable migrated SQLite databases and explicit events/queues for
writer races, without sleeps as proof of concurrency. They cover permissions,
all endpoints, strict input/reference/interval bounds, integer IPv4 storage,
independent-engine duplicate-IP creation/update races, requester role/enable/
revocation/expiry/clock changes during writer waits, atomic configuration insertion,
statement/COMMIT rollback, no-op updates, history-preserving deletion and IP reuse.
An SQL thread assertion checks that API work stays in the bounded DB executor.

Fresh private pytest temp/cache directories were used after existing Windows
directories returned access-denied errors. `PYTEST_DEBUG_TEMPROOT` selected a
fresh root and `PYTEST_ADDOPTS` set only `cache_dir`; warnings remained errors and
the WAL safety guard remained enabled. No production or test-selection policy was
changed to resolve that environment issue.

The frozen **92 runtime/test/configuration files** matched between Windows and
Arch before and after verification and remained unchanged locally. SHA-256 of
the sorted compact JSON filename/hash manifest:
`65a559b6a108b00f03cbc540cd29fca79f851c2c9e4d0f1e51ead39a1d5e09bc`.
`git diff --check` passed. No request-level ledgers or review packages were created;
T08-P6 performance and HTTPS/browser campaigns were not repeated.

The restored Arch guest used a disposable virtualenv installed from the unchanged
lockfile, plus project metadata, because its previous verification runtime was
absent. Imports were checked against the exact synchronized source tree. SSH used
the console-verified pinned ED25519 host key, strict host-key checking and the
existing project key with `IdentitiesOnly=yes`. No runtime code changed during
this final verification; only the report was finalized afterward. All required
T10 checks passed, and T10 is ready for focused review.

## Limitations

This is configuration persistence, not operational polling, discovery, scheduling,
credential resolution, restoration or a dashboard. Externally created active
devices without a configuration return generic 503 rather than invent intervals.
Unsafe legacy/out-of-band reference values fail closed rather than appearing in
responses; such data needs operator reconciliation. Trusted database/file writers
remain an operational assumption.

The [T08 qualified-MVP exceptions](T08-P6-MVP-qualified-status.md) remain unchanged:
the Arch p95 miss is unresolved, HTTPS/browser acceptance is pending, Gate A stays
conditional/open and P1 Windows no-swap/P4/P5 limitations remain. No full T08
acceptance or production certification is claimed. T11 is outside this task.
