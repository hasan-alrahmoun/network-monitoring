# T08 P5: first-Administrator bootstrap and session cleanup

Status (2026-10-23): **qualified independent security acceptance**, subject to the
review scope, residual coverage gaps and outstanding T08 gates recorded below.
P1-P4 retain their qualified acceptance. No production-readiness or full T08
acceptance claim is made.

Branch: `feature/t08-p5-bootstrap-cleanup-clis`. Approved merged P4 baseline:
`d53edcc4e9235a3c0dcbc6cc657c49236d184114`. Preflight fetched origin, found the
existing P5 remote branch at that exact baseline, checked it out with tracking,
and confirmed a clean index/working tree before changes. The full
[approved design](T08-security-design-and-plan.md), particularly sections 3.2,
7, 8 and 9, governs this work. Its historical P1-only authorization text is not a
current task-status claim; the later explicit P5 request authorizes these two
offline operations. No numerical policy was changed or material contract conflict
identified.

## Bootstrap behavior and transaction boundary

Run `python scripts/bootstrap_admin.py --database ABSOLUTE_PRIVATE_DATABASE_PATH`
after an explicit migration to revision `0002`, from a hidden-input interactive
terminal. The database path is required, absolute and a filesystem path, not a
URL. There is no environment fallback for the database selection or password,
password/username argument, default credential, registration route or startup
seeding. The CLI prompts for username and two hidden password entries. A
`GetPassWarning` is converted to a failure before getpass's echoed-input fallback.
EOF and cancellation are handled without printing native exceptions.

Existing P1 validators preserve username case/whitespace and passwords exactly.
Username: 1..128 Unicode code points, <=512 UTF-8 bytes, no control characters or
unencodable input. New password: 15..128 code points, <=512 UTF-8 bytes, no NUL
or unencodable input; spaces and Unicode are permitted without normalization or
composition rules. Confirmation mismatch and invalid input do not reach hashing
or database writes. No credential value is included in messages or return values.

`infrastructure/auth/maintenance.py` owns the narrow persistence orchestration.
It uses unchanged P1 `Argon2Passwords`: Argon2id v19, m=65536 KiB, t=3, p=1,
16-byte random salt and 32-byte output. Construction includes P1's dummy hash;
the actual account hash is calculated synchronously, outside any write
transaction. This offline tool does not change HTTP hashing/admission limits.
Each invocation performs its own bounded-profile work; arbitrarily many trusted
operator processes are not globally admission-controlled.

After hashing, one dedicated connection selects the **existing**
`sqlite_begin_immediate=True` execution option before `connection.begin()`.
The original engine BEGIN hook emits exactly one `BEGIN IMMEDIATE`; there is no
nested BEGIN, custom retry or ordinary-connection policy change. Within that
reservation the adapter rechecks that **users is empty**, including disabled
users. It then finds/creates Administrator and Viewer and inserts exactly one
enabled Administrator using the validated username and encoded hash. Success is
reported only after the context manager commits. Any failed write transaction
rolls back all its role/account changes. Existing role IDs are reused.

Two simultaneous invocations cannot both pass the empty-user recheck under the
SQLite writer reservation. The loser waits within the existing busy timeout and
then refuses, or returns a handled storage failure. There are no hidden retries.
Recovery, password reset, role changes, general account management and removing
users to reopen bootstrap are unsupported. A process interrupted around commit
must be treated as an ambiguous outcome: inspect account state before retrying.

## Database selection and schema checks

Both CLIs use `open_maintenance_engine()`. It requires an existing absolute file
and exact Alembic revision `0002`. Read-only validation compares the relevant
roles/users/auth_sessions column names, storage declarations and nullability,
primary/unique/check/foreign-key constraints and indexes to current P1/P2
metadata, plus the whitespace-normalized frozen P2 session-update trigger.
It accepts the existing migration/metadata equivalents, fails on missing or
changed required schema and never creates tables or runs migrations.
This is a compatibility check of the authentication schema, not an audit of all
T07 data or protection against a malicious database writer. Required SQL defaults
and unrelated T07 objects are not exhaustively compared by this opener.

The sole existing-source implementation change adds opt-in
`create_sqlite_engine(..., require_existing=True)`. It uses a percent-escaped
file URI with SQLite `mode=rw`, preventing accidental creation even if a target
disappears before a later NullPool connection. This mode hides SQL bound
parameters in SQLAlchemy diagnostics. Existing callers keep the prior default
behavior. All paths retain NullPool, real transactions, DELETE/FULL, FK ON and
5000 ms busy timeout, including the existing pre-open WAL-header refusal.
No migrations, P1-P4 authentication policies or historical evidence changed.

## Cleanup behavior and partial completion

Run `python scripts/cleanup_auth_sessions.py --database ABSOLUTE_PRIVATE_DATABASE_PATH
--batches 10` as one command. `--batches` accepts canonical decimal strings 1..10
only; default 10. Invalid count/argument handling does not echo supplied values.
There is no scheduler, daemon, startup task or HTTP cleanup endpoint.

The adapter captures `time.time_ns() // 1000` once and delegates to unchanged P2
`SessionRepository.cleanup(now, batches=...)`. Each batch uses an independent
`BEGIN IMMEDIATE` transaction and deletes <=100 digest-ordered eligible rows.
At most 10 batches / 1000 rows are removed per invocation; a short batch stops
early. Eligibility is unchanged: revoked OR `absolute_expires_at_us <= now` OR
`last_seen_at_us <= now - 1_800_000_000`. Equality expires; active rows remain
unchanged. Absolute lifetime remains 43,200,000,000 microseconds.

Earlier successful batches remain committed if a later batch fails. That batch
rolls back; output reports a generic failure and warns that earlier batches may
have committed, without claiming an unavailable total. Recovery is an explicit
operator retry after investigating locks/access/revision. Cleanup does not grant
a principal or alter terminal-revocation semantics. Deleting a revoked row removes
retained logout-replay recognition (subsequent valid-proof replay returns 401).

## Exit statuses and operational requirements

| Code | Meaning |
| --- | --- |
| 0 | Operation completed; only nonsensitive success/count summary printed. |
| 2 | Invalid arguments/input, confirmation mismatch, EOF or unavailable hidden input. |
| 3 | Bootstrap refused because any user already exists. |
| 4 | Database/configuration/operation unavailable, including handled lock failures. |
| 5 | Bootstrap password service unavailable. |
| 130 | Interrupted; inspect possible prior commit(s) before explicit retry. |

Messages omit credentials, hashes, SQL, raw native exceptions and submitted
arguments. There is no new logging setup. Trusted OS access remains essential:
restrict database/directory/backup ACLs or permissions to application/maintenance
accounts, allow DELETE-journal creation, keep UTC synchronized and use local
storage. Do not replace/delete the file or change its schema while processes use
it. Schema validation is an initial check, not a pinned inode or anti-tamper
guarantee. SQLite update triggers prevent prohibited UPDATE operations but cannot
stop a privileged writer directly deleting/reinserting rows. The CLI does not
promise memory zeroization of immutable Python password strings.

Maintenance shares SQLite's writer with live HTTP work; use a quiet maintenance
window. A full cleanup may encounter the configured 5000 ms timeout independently
in each of its at most 10 batches; the batch bound is not a hard wall-clock
deadline. Successful progress can be partial. Retrying/increasing timeouts,
switching journal modes or dropping data to force success is not automated.

## Verification provenance and evidence

[Structured evidence](T08-P5-verification.json) records actual implementation-agent
commands, outputs, dependency pins, timestamps, source hashes and platform setup.
That JSON preserves the historical pre-acceptance implementation-agent snapshot;
the subsequent independent decision and targeted verification are recorded in
the qualified-acceptance section below. All SQLite work used disposable DELETE
databases; no historical T06 all-mode runner or WAL workload was executed. Eight
existing WAL cases remain intentionally skipped.

Windows verification used the existing locked CPython 3.14.3 environment. Arch
verification uses the established SSH key/host workflow, a new private directory,
the exact transferred source manifest, a fresh Python 3.14 environment and locked
installation. The two new report/evidence files are excluded from the test-source
manifest to avoid recursive evidence hashes; all implementation/tests, README,
dependencies, migrations and prior tracked references are included. Final scope
and hashes are checked again after documentation assembly.

Windows recorded results: 42 bootstrap tests passed; 42 cleanup tests passed;
the separately repeated two-process race passed (one success, one refusal, one
enabled user, two roles). Safe regression: **917 passed, 8 intentional WAL skips**
with warnings treated as errors. Dependency imports/pins and `pip check` passed.
Startup and real loopback `/health` returned 200. Upgrade, repeated upgrade,
Alembic check, downgrade to 0001, re-upgrade and second check passed on a disposable
database. Revision 0002, integrity `ok`, zero FK violations and DELETE/FULL/FK ON/
5000 ms settings were verified. The existing P2 cycle/data-preservation test passed.
Arch completed the same checks successfully using Python 3.14.8 / SQLite 3.54.0
on Linux kernel 7.2.9-arch1-1: **42 bootstrap + 42 cleanup tests passed**, repeated
process race one success/one refusal, **917 passed / 8 intentional WAL skips**
in the full safe regression. Dependency installation/pin/import validation,
`pip check`, migration/data preservation, full migration cycle, startup/health,
integrity and FK/PRAGMA checks all passed. All **100 tested source hashes** were
identical across platforms and unchanged at completion. The intentional WAL
skip reason retains the historical Windows SQLite 3.50.4 wording on Arch; no
Arch WAL workload was run either.

| Recorded check | Windows (3.14.3 / SQLite 3.50.4) | Arch (3.14.8 / SQLite 3.54.0) |
| --- | --- | --- |
| Bootstrap tests | 42 passed, 8.48 s | 42 passed, 9.72 s |
| Cleanup tests | 42 passed, 7.90 s | 42 passed, 7.93 s |
| Repeated two-process race | 1 passed, 1.16 s | 1 passed, 1.39 s |
| P2 migration/T07 data-preservation test | 1 passed, 0.47 s | 1 passed, 0.77 s |
| Full safe regression (`-W error`) | 917 passed / 8 skipped, 73.59 s | 917 passed / 8 skipped, 84.13 s |
| Fresh locked installation | Existing locked environment; all pins revalidated | Fresh private venv; lock + editable install passed |
| Startup and real `/health` | Passed, 200 | Passed, 200 |
| Migration cycle/check + integrity/FKs | Passed; `ok`, zero violations | Passed; `ok`, zero violations |

No behavioral platform difference or new exception was observed. Test-only
bootstrap processes used prompt substitution on both OSes, so a real operator
console-echo observation is not claimed. These implementation-agent full platform
runs and focused tests are distinct from the independent targeted result below.
Development-only failed attempts
were resolved before both final source-identical runs: schema reflection required
literal compilation of the existing Boolean CHECK, a log test initially included
its own hash-reading assertion, and the verification harness's local manifest path
was corrected. No P1-P4 policy change was made to obtain a pass.

The two-process test runs genuinely separate CLI processes, separate SQLAlchemy
engines/connections and real P1 Argon2. A test-only driver replaces terminal
prompts with process-local random secrets and synchronizes **after both actual
hashes**, before either write reservation. No password/hash is passed in argv,
environment, barrier files or evidence. This tests the real transaction race,
not physical console echo behavior; hidden-prompt calls and fail-closed fallback
are tested deterministically. Some transaction tests substitute hashing only;
all persistence is real file-backed SQLite. Real hash/profile/verification is
also exercised. Neither these tests nor P5 local races are a P6 HTTP benchmark.

Failure coverage includes mismatched/invalid/Unicode/whitespace input, existing
and disabled users, preexisting roles, induced user-insert rollback, constructor/
hash failure without mutation, missing/wrong-revision/schema targets, a missing
file at connection time, forced writer locks and explicit recovery, parameter/
exception/log redaction, exact idle/absolute boundaries, active-row preservation,
100-row batches for every count 1..10, >1000 eligible rows, zero eligible rows,
invalid batch counts, second-batch abort preserving the first commit, and concurrent
cleanup/touch/revocation. Fixture teardown verifies PRAGMAs, integrity and FKs.

## Final P5 change inventory

| File | Purpose |
| --- | --- |
| `README.md` | Operator order, input, permissions, cleanup, failures and limitations. |
| `scripts/bootstrap_admin.py` | Hidden interactive first-Administrator entry point. |
| `scripts/cleanup_auth_sessions.py` | Bounded explicit cleanup entry point. |
| `src/network_monitoring/infrastructure/auth/maintenance.py` | Schema validation and narrow maintenance adapters. |
| `src/network_monitoring/infrastructure/persistence/database.py` | Opt-in no-create connection and parameter hiding. |
| `tests/test_bootstrap_admin.py` | Bootstrap, process race, rollback and failure coverage. |
| `tests/test_cleanup_auth_sessions.py` | Cleanup bounds, concurrency, partial failure/recovery. |
| `docs/T08-P5-bootstrap-cleanup.md` | This implementation/review report. |
| `docs/T08-P5-verification.json` | Structured platform evidence. |

Generated verification harnesses/archives/logs stay in ignored private verification
directories, outside the intended nine-file change inventory. Migrations 0001/0002,
P1-P4 implementation (apart from the additive shared engine option), tests and
historical evidence are unchanged. The original verification/review-package
snapshot was unstaged and uncommitted. The later acceptance request authorizes
one P5 commit after final checks; push and merge remain unauthorized.

## Qualified independent acceptance recorded 2026-10-23

The user supplied a qualified independent security acceptance decision for the
reviewed P5 snapshot. The reviewer verified ZIP integrity, package hashes and
baseline reconstruction, inspected the bootstrap and session-cleanup
implementations and shared SQLite transaction behavior, and independently ran
**84 P5 tests with warnings treated as errors: all passed**. The decision records
**no confirmed blocking security finding** within the reviewed scope.

The reviewed archive was `T08-P5-independent-security-review-20261023.zip`, SHA-256
`3752c8bc40604f85cb6688bd0cb217621aa1f23e30d0186766ee3446d1065b7f`.
Pre-commit recovery verified the approved branch/baseline, empty index, exact
nine-file scope and all 102 current source/reference file hashes against that
package before the acceptance documentation edits. Only this report and the
README acceptance-status wording changed afterward; implementation, tests,
migrations and historical verification JSON remain unchanged.

Independent targeted execution is separate from implementation-agent platform
evidence. The reviewer **did not rerun the full 917-test regression on Windows
or Arch**. The recorded implementation-agent results remain **917 passed and
8 intentional WAL skips on each platform**, with the runtime versions, commands,
timings and provenance above and in the unchanged structured evidence.

Residual coverage gaps remain explicit:

- No dedicated fault-injection test for role-insertion failure.
- No dedicated fault-injection test for COMMIT failure.
- No direct hidden-password-input verification using a real interactive terminal.

These are **coverage limitations, not confirmed security vulnerabilities**.
The insertion-failure test demonstrates rollback of earlier role inserts, and
source inspection covers the shared transaction context; this does not replace
the two absent dedicated fault injections. Hidden-input calls and fail-closed
fallback are tested, while process-race tests substitute prompts; this does not
establish a real-terminal observation. Qualified acceptance preserves these
limits and does not imply unconditional security approval.

Final pre-commit verification on 2026-10-23 used Windows Python 3.14.3 / SQLite
3.50.4 and `python -W error scripts/check_t07.py`: **917 passed, 8 intentional
WAL skips in 70.40 seconds**. This implementation-agent rerun passed without
implementation/test changes or WAL execution. The Arch full-regression result
remains the earlier recorded implementation-agent evidence; no new Arch rerun
is claimed for this documentation/commit step.

## Acceptance boundaries

P5 has qualified acceptance within the recorded review and verification scope.
Gate A remains
**conditional/open** and **P1-EX-WIN-NOSWAP-01 remains unresolved**. P1-P4 qualified
acceptance does not become unconditional approval. Formal P6 real HTTP session
contention and deployed TLS/browser acceptance remain outstanding. P4's executor
bounds 32 total outstanding database jobs, including temporarily queued work;
it does not bound total HTTP connection concurrency. Cancelled session insertions
may commit without token delivery. No P6, T09/T10, production-readiness or full
T08 acceptance claim is made.

Implementation reference details checked against primary documentation:
[SQLite read/write no-create URI mode](https://www.sqlite.org/uri.html),
[SQLite IMMEDIATE transactions](https://www.sqlite.org/lang_transaction.html),
[Python hidden-input fallback](https://docs.python.org/3.14/library/getpass.html).
