# PB-09: alert acknowledgement and minimal visibility

Baseline: `923b0cb402d91392c0eddc1ecd71844a39401314`.
Branch: `codex/pb09-alert-acknowledgement`.

## Authority and scope

The owner authorized the prepared PB-09 scope on 2026-10-24. This is PB-09,
with a minimal JSON visibility slice supporting UC-13/UC-14 and part of PB-14;
it is not an officially numbered T12 or a completed browser interface.
The original sources were reopened and their SHA-256 hashes verified:

- Planning/architecture/domain package:
  `5848622a877d23ce538f333bb0be8f572d1a8fe8d264dd379369b86c190bc867`.
- Use Cases v1.1, UC-13/UC-14:
  `6f88035237cf2ba7cdffac4200d65e5417fcc96f51fb840b4ee495121f215477`.
- Approved amendments, alert lifecycle and historical preservation:
  `fefed1f6969aabf624596d2d813c4ed85c2bffc302210c2512586649e54418ad`.

No material conflict was found. Both authenticated roles can view alerts by
status; a currently enabled Administrator with a live bound session can
acknowledge only OPEN, recording server time and actor ID. Acknowledgement does
not change availability or resolve the outage. Automatic recovery still resolves
OPEN or ACKNOWLEDGED and retains acknowledgement metadata. A later outage has a
new alert. Historical device/user links survive soft deletion and IPv4 reuse.
The existing alert CHECKs, unique unresolved/transition constraints and terminal
resolution guard support this increment without a migration.

## Request and response contract (recorded before implementation)

| Endpoint | Capability | Successful response |
| --- | --- | --- |
| `GET /alerts` | READ_BUSINESS: Administrator/Viewer | 200 `{alerts: [...], next_after_id: integer-or-null}` |
| `GET /alerts/{id}` | READ_BUSINESS | 200 public alert |
| `POST /alerts/{id}/acknowledge` | MANAGE_BUSINESS: Administrator | 200 updated public alert after commit |

List query parameters are optional `limit` (default 100, range 1..100),
`after_id` (default 0, range 0..2^63-1), and `status` (exactly OPEN,
ACKNOWLEDGED or RESOLVED; omitted means all). IDs use canonical ASCII decimal
syntax without signs, leading zeros or whitespace. Results are ordered by
ascending stable alert ID and use limit+1 keyset pagination. Each page is a
transactional snapshot; state changes between requests can change filtered
membership. No cross-request snapshot or count is promised.

Detail accepts no query parameters. Acknowledge requires `Content-Type:
application/json`, exactly `{}`, no query parameters, and the existing valid
session CSRF proof and Origin/Referer policy. The existing 4096-byte/chunk bounds
and five-second receive deadline apply. Actor, timestamp, status and all other
client fields are rejected; no arbitrary lifecycle mutation endpoint is added.

Public alert fields are `id`, `device_id`, `transition_id`, `created_at`,
`status`, `acknowledged_at`, `acknowledged_by_id`, `resolved_at`, and `device`.
The nested device contains only `name`, canonical `ipv4_address`, and `deleted_at`.
All timestamps are server UTC microseconds; absent lifecycle timestamps/actor
are null. Device metadata reflects the current record attached by stable ID,
not an invented snapshot of its name/address at outage time. Soft-deleted device
alerts remain listable/addressable, and an OPEN historical alert can still be
acknowledged. Actor usernames, password hashes, sessions/tokens, configuration
references and arbitrary ORM/row fields are never serialized. All responses
retain the existing no-store policy.

| Error | HTTP / generic body |
| --- | --- |
| Missing/expired/revoked session at HTTP resolution | 401 `unauthenticated` |
| Viewer mutation, CSRF/Origin denial, or fresh transaction-local authority loss | 403 `forbidden` |
| No alert with the requested stable ID | 404 `not_found` |
| Already ACKNOWLEDGED/RESOLVED, including duplicate/racing acknowledgement | 409 `conflict` |
| Invalid ID/query/JSON/unknown fields | 422 `invalid_request` |
| Existing malformed transport/cookie/Host policy | 400 `invalid_request` |
| Oversized JSON / wrong or duplicate Content-Type | 413 / 415 `invalid_request` |
| Invalid server time, storage/COMMIT/executor failure | 503 `service_unavailable` |

Bodies use the existing `{detail: code}` envelope. Authentication and transport
dependencies run before business processing; their existing denial precedence
and generic responses remain. No native exceptions or private values are exposed.

## Transaction and concurrency contract

Reuse the existing bounded DB executor and fair writer admission. After admitted
BEGIN IMMEDIATE, sample server time once through the shared live-session check,
recheck enabled Administrator, session binding/revocation/expiry and OPEN state,
then update status/time/actor in the same transaction. Time must be a valid UTC
microsecond integer and not precede creation. Return only after commit. Duplicate
acknowledgement is conflict, never a successful replay overwriting metadata.
A successful response is the committed acknowledgement snapshot; subsequent
recovery may advance the alert again before that response reaches the client.

SQLite serializes acknowledgement and T11 recovery even across independent
engines. Recovery first makes acknowledgement conflict without a write;
acknowledgement first lets recovery retain its actor/time. Business history,
device state, monitoring counters/claims and transition linkage are untouched by
acknowledgement. Failures roll back the acknowledgement atomically. Native DB
work retains its executor/admission ownership through actual completion even if
a caller disconnects; an admitted acknowledgement may commit after cancellation,
as with existing T09/T10 writes. No hidden retry or authorization cache is added.

## Verification

Completed 2026-10-24 on the same final frozen implementation snapshot:

| Platform | Runtime | Full WAL-safe regression, warnings as errors |
| --- | --- | --- |
| Windows 11, build 26200 | Python 3.14.3 / SQLite 3.50.4 | **1324 passed, 8 intentional WAL skips**, 243.82 s |
| Arch VM, Linux 7.0.12-arch1-1, glibc 2.43 | Python 3.14.5 / SQLite 3.53.2 | **1324 passed, 8 intentional WAL skips**, 286.14 s |

- Targeted verification came first: initial PB-09/inventory batch **42 passed**;
  final PB-09, T11 compatibility and shared HTTP batch **191 passed in 58.29 s**.
  The full suite includes 47 new PB-09 cases in two test files, in addition to
  all previously established tests. Historical 1277-pass T11 results were not
  relabelled as new-feature evidence.
- Both full checks used `python -W error scripts/check_t07.py`, retaining the
  DELETE-only guard and all eight intentional pre-fixture WAL exclusions.
  Fresh private pytest temp/cache roots followed the established Windows ACL
  workaround. No unsafe WAL tests or historical all-mode T06 runner executed.
- `python -W error scripts/check_dev_dependencies.py` and `python -W error -m
  pip check` passed on both. Existing pinned environments were reused without
  installing tools, dependencies or project metadata. Imports were checked
  against the exact synchronized source directory.
- Explicit disposable upgrade, repeated upgrade, schema parity check, downgrade
  to 0001, re-upgrade and schema check passed on both. Head remains **0003**;
  no migration or model change was required. Integrity was `ok`, FK violations
  zero, journal DELETE, synchronous FULL (2), FK ON (1), busy timeout 5000 ms.
- The existing real startup/health check passed on both. Additional real loopback
  HTTP checks used the supported launcher and disposable migrated fixtures with
  in-memory credentials/cookies. Health, login and filtered list returned 200;
  acknowledge returned 200; duplicate acknowledge returned generic 409; detail
  after injected T11 SUCCESS returned 200/RESOLVED with actor/time preserved.
  No-store, one alert, device UP, counter zero, zero outstanding claims,
  integrity `ok` and zero FK violations were verified. Orderly lifespan shutdown
  closed the DB/hash executors with zero jobs and released fixture ownership.
  Both platforms produced identical safe functional results. Injected ICMP
  outcomes are functional evidence, not physical-network, browser or TLS proof.

Coverage includes both read roles and all statuses; bounded pagination; strict
IDs/query/JSON/transport and forbidden server-owned inputs; anonymous, Viewer,
revoked, disabled and expired sessions; fresh actor binding and authorization
changes while waiting for writer admission; single post-admission clock sampling;
invalid timestamps; two independent acknowledgers with one winner; acknowledgement
versus T11 recovery in both forced serial orders; statement/readback/COMMIT rollback;
process death before/after COMMIT; duplicate replay protection; full executor
capacity rejection; cancellation retaining native work through shutdown; and
soft-deleted history with IPv4 reuse. A deterministic injected-scheduler/ASGI HTTP
scenario exercises UP -> two nonresponses -> OPEN -> ACKNOWLEDGED -> UP/RESOLVED.
Another test completes **100 simulated outage/recovery episodes**, alternating
acknowledgement, and retains exactly 100 resolved alerts with 50 acknowledgement
pairs and no duplicate DOWN alerts. This addresses the simulated alert reliability
criterion, not the separate deployment/network/performance acceptance gates.

All **108 runtime/test/configuration files** matched between Windows and Arch
before and after verification, and again locally. Source selection: nonignored
tracked/untracked files under `src`, `tests`, `scripts`, `migrations`, plus README,
pyproject, requirements lock, Alembic configuration, Python version and example
environment. SHA-256 of the sorted compact JSON filename/hash manifest:
`cc36e9b4cefda716116193fcf7d942ffcf8f8109dd55bcf5aec8efc8890fe809`.
Only this documentation record was finalized afterward. Arch used the existing
project key with `IdentitiesOnly=yes`, `StrictHostKeyChecking=yes` and the pinned,
independently verified ED25519 host key. No SSH trust setting changed.

Exact changed-file inventory (12 files):

- `README.md`, `docs/PB-09-alert-acknowledgement.md`.
- `src/network_monitoring/domain/alerts.py`.
- `src/network_monitoring/application/alerts.py`.
- `src/network_monitoring/infrastructure/persistence/alerts.py`.
- `src/network_monitoring/infrastructure/auth/runtime.py`.
- `src/network_monitoring/presentation/alerts.py`.
- `src/network_monitoring/presentation/auth.py`.
- `src/network_monitoring/main.py`.
- `tests/test_alert_management.py`, `tests/test_alert_transactions.py`,
  `tests/test_http_auth.py` (route inventory amendment).

`git diff --check` passed. No migrations, models, dependency declarations/locks,
ICMP scheduler/recovery implementation, SQLite configuration, writer admission,
executor capacity or existing security policy changed. Private verification
helpers and raw outputs are Git-ignored and excluded from the PR. The safe
results establish this JSON increment within the qualifications below.

## Limits and preserved gates

No manual resolution/reopening, notifications, dashboard/browser UI, ICMP history
presentation, retention, SNMP/credential resolution, Syslog, scheduler changes or
performance acceptance are included. PB-14 UI and PB-10 history presentation
remain outstanding. Existing T11 ownership/network/deployment limits remain.

All [T08 qualifications](T08-P6-MVP-qualified-status.md) remain: 36 official
performance runs completed, 35 passed; the Arch p95 exception is unresolved
(293.910 ms >250 ms); both forced-lock safety checks passed; HTTPS/browser Phase B
is pending with missing tooling/browser/isolation/trust prerequisites; Gate A is
conditional/open; P1 Windows no-swap and existing P4/P5 limitations remain.
No TLS/browser installation, CA/hosts/firewall change, performance campaign or
production-readiness claim is part of this work.
