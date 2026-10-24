# T09: Administrator user management

Baseline: `main` at `6f1b7ff1d49d8a59f9ef329621bd3d2b9070640b`.
Branch: `feature/t09-user-management`. Scope: university MVP user administration;
no registration, account re-enable, email recovery, dashboard or T10 features.

## HTTP contract

All routes require a live Administrator session and `MANAGE_USERS` capability.
Viewer and anonymous requests are denied. Mutations also require the existing
bound `X-CSRF-Token` and valid Origin/Referer. Existing Host/proxy rules and
`Cache-Control: no-store` apply. No credentials, hashes or session material are
returned by these endpoints.

| Method and path | Input | Success |
| --- | --- | --- |
| `GET /users` | Optional `limit` (1..100, default 100), `after_id` (default 0) | 200, `{"users":[...],"next_after_id":null}` |
| `POST /users` | `username`, `password`, `role` | 201, created account |
| `PATCH /users/{id}/role` | `role` | 200, current account |
| `PATCH /users/{id}/disable` | Empty JSON object `{}` | 200, disabled account |
| `POST /users/{id}/reset-password` | `password` | 200, current account |

Account objects contain only `id`, `username`, `role`, `enabled`. Listing uses
ascending ID keyset pagination; a non-null `next_after_id` is the cursor for the
next page. IDs and query numbers use canonical ASCII decimal notation. Extra or
duplicate query parameters are rejected; mutations accept no query parameters.

Mutation bodies require exactly one `Content-Type: application/json`, a UTF-8
object with exactly the stated fields, at most 4096 bytes/chunks and a five-second
total receive deadline. Malformed JSON, duplicate keys, non-finite constants,
unsupported fields/types and invalid IDs are rejected. Username rules remain
1..128 characters, at most 512 UTF-8 bytes, no control characters, with no trimming,
case-folding or normalization. New passwords retain P1's 15..128 characters,
512-byte UTF-8 limit and NUL prohibition. Only `Administrator` and `Viewer` roles
are supported. Usernames retain case-sensitive uniqueness.

Errors use fixed safe JSON details: 400 for malformed transport, 401 for missing/
invalid authentication, 403 for forbidden/CSRF/origin or stale requester authority,
404 for a missing account, 409 for duplicate username or last-Administrator conflict,
413 for an oversized body, 415 for unsupported content type, 422 for invalid input,
408 for receive timeout and generic 503 for storage, hashing or clock failure.
No native exception text or SQL parameters are exposed. Existing malformed-cookie
status and cookie-clearing behavior are unchanged.

## Transaction and security decisions

Hashing uses the existing two-job Argon2id executor and completes before writer
admission. DB work uses the existing 32-outstanding-job executor. Mutations acquire
the existing engine-local writer turn and `BEGIN IMMEDIATE`, then sample the clock
and recheck the requester's enabled Administrator role and bound session, including
revocation, expiry and monotonic-time predicates. A prior HTTP capability check is
insufficient on its own. Listing rechecks the same authority in its read snapshot.

Demotion/disable checks the count of enabled Administrators inside that same writer
transaction. Concurrent attempts cannot remove both remaining Administrators.
Disabled Administrators do not count. Self-demotion/disable is allowed only when
another enabled Administrator remains. Self-reset is allowed and revokes the
requester's sessions; it does not remove the last Administrator.

Actual role changes, password resets and disable operations atomically revoke all
unrevoked target sessions, including expired ones. Rows and immutable fields are
retained; already revoked rows are untouched. If an unrevoked target session has
a creation/activity timestamp beyond the sampled instant, the entire mutation
fails closed and rolls back. No timestamps are clamped. Same-role requests do not
revoke sessions. Repeated disable is successful and leaves prior revocations
unchanged. Resetting/changing a disabled account never re-enables it.

Success is returned only after commit. Commit/statement/revocation failures roll
back the whole account/session transaction. Hash failures do not enter that write
transaction. As with existing native DB jobs, client cancellation does not cancel
an admitted transaction; the outcome may commit after the client disappears.
Capacity remains held until completion and lifespan shutdown drains native work.
After self-disable, self-reset or an actual self-role change, the old cookie
authenticates no further requests; the next authenticated request returns 401
and clears it using the existing rule.

Revision **0002** is sufficient. No migration, constraint, dependency, SQLite
DELETE/FULL/FK ON/5000 ms policy, executor capacity, retry, cache or touch-debounce
change is included. Creation requires the existing bootstrap-established role rows;
it never provisions a default Administrator or runs bootstrap automatically.

## Verification

Final verification, 2026-10-24:

| Platform | Runtime | Approved full safe regression |
| --- | --- | --- |
| Windows 11, build 26200 | Python 3.14.3 / SQLite 3.50.4 | **1076 passed, 8 intentional WAL skips**, 107.02 s |
| Arch VM, Linux 7.2.9-arch1-1 | Python 3.14.8 / SQLite 3.54.0 | **1076 passed, 8 intentional WAL skips**, 102.50 s |

Both ran `python -W error scripts/check_t07.py`; no WAL workloads or unfiltered
pytest were run. The final focused Windows batch passed 104 tests in 39.09 s
(`tests/test_user_management.py` plus the updated production-route inventory).
The full suite includes all 103 new T09 tests, the extended Administrator-only
capability policy checks and existing T08 login/logout/CSRF/admission regressions.

T09 tests cover all five endpoints, Viewer/anonymous rejection, strict streamed
input and CSRF/Origin/Host boundaries, case-sensitive creation and new-user login,
all target-session invalidations, terminal/immutable session history, self/no-op
operations, last enabled Administrator protection and clock-boundary rollback.
Event/queue synchronization proves concurrent last-Administrator attempts cannot
both succeed and that requester demotion, disable or session revocation before
writer entry prevents each mutation. Another test holds real Argon2 work while
the requester is demoted. Hash-capacity/hash, statement, COMMIT and post-account-
update session-revocation failures leave fixture state consistent. All databases
are disposable and migrated; no arbitrary sleeps prove those concurrency cases.

Both platforms also passed `scripts/check_dev_dependencies.py`, `python -m pip
check` and `python -W error scripts/check_startup.py` (real Uvicorn startup,
`GET /health -> 200 {"status":"ok"}` and process shutdown). Full regressions
include executor/lifespan drainage and cancellation safety tests. Explicit upgrade,
repeated upgrade, schema check, downgrade to 0001, re-upgrade and schema check
passed; final revision was 0002, integrity `ok`, zero FK violations, DELETE/FULL,
FK ON and busy timeout 5000 ms. Existing migrations and dependencies are unchanged.

All **87 runtime/test/configuration file hashes** matched between Windows and
the isolated Arch checkout before and after verification. The SHA-256 of the
sorted compact JSON filename-to-SHA-256 manifest is
`1f9a23722104e5328bbf5725f3748ab2e431d7f3cb45ff830dad12636c87c4f5`.
Only README/report text was finalized afterward. `git diff --check` passed.
No request-level benchmark ledgers or review packages were generated, and the
T08-P6 matrix, forced-lock experiments and TLS/browser acceptance were not rerun.
T09 is ready for focused review; no unresolved T09 test failure was found.

## Remaining limits

This is not full T08 acceptance or production certification. The unresolved
[T08-P6 Arch p95 exception, pending HTTPS/browser gate and P1/P4/P5 limitations](T08-P6-MVP-qualified-status.md)
remain unchanged; Gate A stays conditional/open. The deployed-mode ASGI tests do
not establish real TLS/browser acceptance. Trusted DB/file writers, one application
worker and the existing loopback-proxy trust boundary remain operational assumptions.
