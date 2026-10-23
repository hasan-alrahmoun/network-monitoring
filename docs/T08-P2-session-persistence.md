# T08 P2: session persistence and migration 0002

Date: 2026-10-23. Current status: **P2 qualified acceptance**, based on the
user-supplied independent static-review outcome recorded below. Implementation
and recorded Windows/Arch verification cover P2 persistence infrastructure only. P3–P6 remain unimplemented. Gate A remains
conditional and open. **P1-EX-WIN-NOSWAP-01 remains unchanged and unresolved**;
no new hashing benchmark or swap observation was performed.

## Baseline and changes

Fetched origin, then checked out the existing remote branch
`feature/t08-p2-sessions-migration` as a local tracking branch. Both that branch
and origin/main started at merged P1 commit
`e71b22ca9a9c3cca859ff19ee614655e337da269`; the initial working tree was clean.
Read the approved T08 design, current models/connection policy, frozen migration
0001 and T07 persistence tests. This task does not amend the approved policies.

Changed files:

- `migrations/versions/0002_auth_sessions.py`: additive frozen SQL migration.
- `src/network_monitoring/infrastructure/persistence/models.py`: session table,
  constraints, indexes and metadata trigger registration.
- `src/network_monitoring/infrastructure/persistence/database.py`: explicit
  per-connection `sqlite_begin_immediate` execution option in the existing begin
  hook; ordinary connections retain deferred BEGIN.
- `src/network_monitoring/infrastructure/persistence/sessions.py`: digest-only
  repository and transaction boundaries.
- `tests/test_session_persistence.py`: P2 tests on both schema creation paths.
- `tests/test_persistence.py`: existing head-schema trigger inventory now expects
  the additional session trigger; existing T07 assertions remain intact.
- This report and `docs/T08-P2-verification.json`: verification evidence.

Migration 0001, historical T06/T07 evidence, P1 hashing/admission/configuration,
dependency declarations, application composition and HTTP routes are unchanged.
At the earlier implementation/verification stage, no commit, push or merge had
been performed. P2 was subsequently committed as
`8b9b13189707d9d1cdf8c36457a7b72db0ae4fa6` and published in
[PR #3](https://github.com/hasan-alrahmoun/network-monitoring/pull/3).
The present follow-up changes this report only; no merge has been performed.

## Schema and update guard

Revision `0002`, parent `0001`, creates only `auth_sessions`, four indexes and its
update trigger. It does not seed data or change users, roles or existing tables.

| Column | Database invariant |
| --- | --- |
| token_digest | Non-null TEXT primary key; text storage, exactly 64 characters and 64 bytes, only lowercase hexadecimal. The byte-length check additionally excludes embedded-NUL suffixes. |
| user_id | Non-null INTEGER storage; foreign key to users.id with ON DELETE RESTRICT. |
| created_at_us | Non-null integer in 0..9,223,371,993,654,775,807. |
| last_seen_at_us | Non-null integer, at least creation and strictly below absolute expiry. |
| absolute_expires_at_us | Non-null integer, exactly creation + 43,200,000,000. Creation's upper bound prevents signed 64-bit overflow; maximum valid expiry is 9,223,372,036,854,775,807. |
| revoked_at_us | NULL or integer at least creation. |

Indexes individually cover user_id, absolute_expires_at_us, last_seen_at_us and
revoked_at_us. SQLite affinity conversion is permitted; CHECKs validate the
resulting stored type, not the original Python/input representation.

`auth_sessions_update_guard` rejects identity/user/creation/absolute-expiry
changes, backward activity, clearing or changing an existing revocation timestamp,
and activity changes on an already revoked row. Idempotent updates are allowed.
The repository's revocation operation never changes activity, including its first
revocation. CHECKs continue to validate every resulting row independently.

Metadata `create_all()` installs the same trigger with an `after_create` DDL
listener. Revision 0002 contains frozen SQL rather than importing mutable runtime
metadata. Existing exact CHECK/trigger parity and Alembic metadata comparisons
cover the new table. Downgrade drops the new trigger and table only; session data
is intentionally lost on downgrade. Existing T07 data/schema survive downgrade
to 0001 and subsequent re-upgrade.

## Repository and transactions

The repository accepts canonical digest strings, never raw session tokens.
`lookup()` returns a storage record, including expired or revoked rows; it must
never be treated as authentication. Records suppress their default repr.
Token generation/decoding, passwords, cookies, CSRF, capability mapping and
application authentication flows are outside P2.

Each method owns a connection and transaction. Results leave the method only
after successful commit. Writes use one BEGIN IMMEDIATE through the connection
hook, without nesting BEGIN. Reads use the existing deferred BEGIN. This reserves
the SQLite writer before reading state that governs a mutation, avoiding a
read-to-write upgrade race and serializing count/cleanup/insert. Connections use
NullPool, DELETE journal mode, synchronous FULL, FK ON and the existing 5000 ms
busy timeout. There are no retries, stale caches or automatic migrations.

- `insert(digest, user_id, expected_password_hash, now)` rechecks the verified
  account's enabled state and unchanged password hash within the reservation.
  A changed/missing account returns False. Multiple sessions per user are allowed.
  At 10,000 rows it performs at most one eligible cleanup batch of 100 and rechecks
  capacity before inserting. If still full, it raises SessionCapacityError and
  rolls back that transaction. Duplicate digests fail without replacing rows.
- `touch(digest, now, allowed_roles=...)` uses one conditional UPDATE requiring
  an unrevoked session, enabled user, caller-selected recognized current role,
  creation/activity <= captured time, activity > now minus 1,800,000,000 and
  absolute expiry > now. Equality at either expiry boundary fails. Unknown roles
  are rejected; no capability mapping is defined here. A successful update reads
  the current account ID/role in the same transaction and returns it after commit.
  Denied, expired, revoked or backward-clock requests return None without touching
  activity. Future P3 must distinguish application outcomes and enforce capabilities;
  these persistence results are not domain principals.
- `revoke(digest, now)` conditionally sets revocation once, then reads terminal
  state when no row changed. Outcomes are revoked, already_revoked, missing or
  clock_invalid. Expired sessions and disabled users can be revoked. Retained
  replay preserves both activity and original revocation time. No principal is
  created. P4 must validate origin/cookie/CSRF before calling it.
- `cleanup(now, batches=10)` deletes only revoked or expired rows, at most 100 per
  transaction and at most 10 transactions. It is an offline storage primitive;
  no maintenance CLI/scheduler or GET-triggered cleanup is implemented. Earlier
  batches remain committed if a later batch fails; callers must not assume the
  whole invocation is atomic. Clock rollback does not expire future activity.

SQLAlchemy storage/lock/commit failures roll back the current transaction and
surface fixed `session_storage_unavailable` diagnostics, without underlying SQL
or input in the public message. Capacity has a separate fixed diagnostic. P3/P4
must map outcomes safely; this module defines no HTTP statuses. A commit error
is never reported as success. As with any database, an actual loss of commit
acknowledgment can make physical outcome uncertain; injected pre-commit failures
verify rollback, not recovery from every OS/storage failure.

## Deterministic coverage and migration cycle

The new file contains 127 cases, including both metadata and migrated database
fixtures. Together with 227 existing persistence cases, targeted verification
collects 354 tests. Coverage includes every session CHECK and NOT NULL/FK rule,
malformed/uppercase/blob/NUL digests, integer storage, zero and maximum creation,
invalid overflow, duplicate identities, restrictive user deletion, immutable fields,
monotonic activity, terminal revocation and idempotent replay.

Repository coverage includes independent sessions, account/hash rechecks,
role/enabled state, exact idle/absolute expiry, backward time, missing records,
revoking expired/disabled records, concurrent terminal revocation, concurrent
monotonic activity, two writers racing for the final capacity slot, eligible
cleanup at capacity, 100-row/10-batch cleanup limits, preservation of active rows,
commit failure rollback for insert/touch/revoke/cleanup, and immediate test-only
lock contention with subsequent recovery. Production timeout settings are not
changed by the immediate-failure test.

The explicit migration-cycle test performs:

1. Upgrade a new disposable file to 0001 and seed representative T07 user/device data.
2. Snapshot all non-internal T07 schema objects.
3. Upgrade to head, repeat upgrade, then run Alembic check.
4. Insert a session, downgrade to 0001 and compare the original schema and data.
5. Re-upgrade, run Alembic check, confirm no retained session rows, integrity_check=ok
   and zero foreign_key_check rows.

Existing regression additionally exercises downgrade to base/re-upgrade, exact
CHECK/trigger parity, metadata comparison and the original T07 constraints.
Every P2 fixture ends with integrity/FK and DELETE/FULL/FK/5000 PRAGMA assertions.
All files are disposable; no application database is used.

## Actual platform verification

Detailed commands, outputs, versions, pins and identical source manifests are in
[T08-P2-verification.json](T08-P2-verification.json). Tests use warnings as errors.

| Check | Windows | Arch Linux |
| --- | --- | --- |
| Runtime | CPython 3.14.3 / SQLite 3.50.4 / Windows 11 | CPython 3.14.8 / SQLite 3.54.0 / kernel 7.2.9-arch1-1 |
| Environment | Existing isolated .venv-t08-p1; all 36 applicable lock pins checked | Fresh venv; unchanged lock installation and editable --no-build-isolation --no-deps installation passed; 35 applicable pins checked, Windows colorama excluded |
| Dependency imports / pip check | All 10 imports; no broken requirements | All 10 imports; no broken requirements |
| Targeted P2 + existing persistence | 354 passed in 10.13 s | 354 passed in 6.00 s |
| Explicit migration cycle | 1 passed in 0.48 s | 1 passed in 0.27 s |
| Full safe regression | 658 passed, 8 skipped in 13.54 s; 666 collected | 658 passed, 8 skipped in 7.46 s; 666 collected |
| Startup / health | Real Uvicorn startup; HTTP 200, status ok | Real Uvicorn startup; HTTP 200, status ok |
| Integrity / FK checks | All assertions passed | All assertions passed |

Full regression used `python scripts/check_t07.py`. All eight skips retain the
existing WAL safety reason: six module-level and two at SQLite feasibility line
43, including on the newer Arch runtime. No WAL or historical all-mode runner
was executed. No platform-specific schema or repository policy was needed.

The established Arch VM was initially stopped. Initial SSH timed out/refused;
started the same VM headlessly with vmrun, retained strict host-key checking and
used the established private key locally with IdentitiesOnly/BatchMode and no
password prompts. No keys were transferred. Private verification parent:
`/home/hasan/t08-p2-verify.I4NbBiaw`. Its new project/venv/logs do not overwrite P1
artifacts. The VM was left running at the end of that verification; this report
does not assert its current runtime state.

Transferred 74 selected project files, excluding ignored environments/caches,
Git metadata, secrets and these later P2 documentation artifacts. Manifest SHA-256:
`845b288fefc617d7fe33207183940abbfe77f1557972740392de3da52d889a6f`.
Arch checked every file before/after tests; Windows files were compared with the
same manifest after tests. This manifest identifies the earlier uncommitted
verification snapshot. Its implementation was subsequently included in accepted
commit `8b9b13189707d9d1cdf8c36457a7b72db0ae4fa6`; the current PR branch
contains that commit and this documentation-only correction. The original
verification JSON and its snapshot provenance remain unchanged.
Local orchestration and raw results remain under `.venv-t08-p2-verification`;
portable evidence includes the runner and bootstrap source.

Development-only test collection failures from encoding/migration formatting were
corrected before the final verified snapshot. Final diff review restored an
unintended Unicode T07 test-input encoding change. The final change to that test
file is solely the new trigger inventory entry. An initial Arch relative venv
launcher emitted sys.prefix warnings; the final run used the absolute interpreter
path and `-W error` without that warning. Tar reported a subsecond host/guest
mtime difference during transfer; source hashes matched. No final verification
failure or new acceptance exception remains.

## Acceptance boundary

### Supplied independent static-review outcome

On 2026-10-23, the user reported that the independent static review of the P2
package **identified no blocking defect in the reviewed implementation**.
P2 receives **qualified acceptance only**, within that reviewed source scope.
This is a dated record of the user-supplied outcome, not a new independent review
performed by the assistant. No reviewer identity or separate reviewer log was
supplied or invented.

The review inspected the packaged P2 source based on merged P1 commit
`e71b22ca9a9c3cca859ff19ee614655e337da269`. Review package ZIP SHA-256:
`22cc4353495ee01c9e7e3cbe754b81404be25cc4f887eb0ffb21ad7d669ac982`.
That package remains an immutable earlier snapshot; it does not include this
subsequent acceptance-documentation correction.

Static source inspection is distinct from the recorded agent-executed Windows
and Arch test evidence above and in `T08-P2-verification.json`. The supplied
review outcome does **not** establish that the independent reviewer reran all
658 tests, the migration cycle, benchmarks or platform checks. Those results
retain their recorded execution and snapshot provenance. The final pre-commit
Windows run below is also agent-executed evidence, not reviewer execution.

### Direct-SQL trust boundary

The update trigger prevents prohibited UPDATE operations on retained session
rows, including immutable-field changes and reversal of terminal revocation.
It does **not** prevent a sufficiently privileged actor from directly deleting
and reinserting session records, or changing database schema. It must not be
represented as protection against a privileged database writer. SQLite file and
write access must remain restricted to trusted application and maintenance
processes. Normal repository operations do not implement deletion/reinsertion
as a revocation bypass; duplicate digest insertion fails while the row exists.

P2's accepted implementation was committed and published as identified above.
The current user request authorizes this documentation-only follow-up commit
and normal push to PR #3. It does not authorize merge or P3-P6 work. Qualified
acceptance is not production readiness or full T08 acceptance.

The separate P4/P6 real HTTP session-touch contention gate remains outstanding:
18 measured runs/platform, each 1000 requests, required latency/error/integrity
gates, and forced-lock recovery through the real HTTP path. Repository concurrency
tests and the existing health smoke test do not complete that gate. Deployed TLS,
proxy, cookie, Origin/CSRF, browser, principal/application and CLI acceptance also
remain future work. Storage bounds are the approved experimental bounds, not a
production capacity claim. Gate A remains conditional/open and
P1-EX-WIN-NOSWAP-01 remains explicitly unproven.


### Recorded final pre-commit verification

On 2026-10-23, after recording the supplied static-review outcome, ran the local
Windows CPython 3.14.3 / SQLite 3.50.4 safe regression:

```powershell
.\.venv-t08-p1\Scripts\python.exe scripts/check_t07.py
# 666 collected; 658 passed, 8 intentional WAL safety skips in 13.92 s; -W error.
git diff --check
```

This was the agent-executed local check before the original P2 commit, not a
reviewer-run test, a new Arch verification or a test run for this documentation
correction. The earlier Arch evidence retains its original provenance. The
final scope is exactly the eight files listed above. All source, tests and
verification JSON still match the reviewed package; only this acceptance report
changed afterward. Targeted secret-pattern checks found no private keys, GitHub
tokens, AWS access keys, bearer values or credential URLs in the eight files.
The source/test/evidence contents use test-only fixtures and digest-only session
storage; no production authentication secret was identified. No unrelated files,
environments, review ZIPs, caches or generated artifacts are included. No
implementation or historical T06/T07 evidence was changed by this closure task.

Qualified acceptance remains limited to P2 with the outstanding gates above.
