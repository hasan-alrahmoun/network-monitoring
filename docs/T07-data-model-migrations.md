# T07: Data Model & Migrations

Current acceptance status, 2026-10-23: T07 Windows/Arch verification is complete
within the documented limits. The user supplied final Arch VM results against
`aba64f03fc9c7f8968f6fdd9866de5806cc9d226`: fresh corrected dev installation,
424 passed / 8 intentional WAL safety-skips / 432 collected in 4.43 s, successful
imports, pip check and HTTP 200 health. See the final acceptance record appended
below for provenance and the earlier disposable migration/database evidence.
This agent did not independently execute the Arch VM checks. Earlier incomplete
acceptance statements below describe their historical stages and are superseded
by this record. Gate A remains conditional, not fully closed; no production
readiness, merge authorization or T08–T10 authorization follows from these results.

2026-10-22. Implementation committed and pushed for independent GitHub review on
`feature/t07-data-model-migrations`, reviewed implementation commit
`13b83a48d74e547c460a4fc1cbf9a57bbf8a5910`. Initial independent GitHub code review
has completed, as reported by the user; this documentation update prepares formal
pull-request review against `main` and does not imply acceptance or merge.
**Actual Arch Linux acceptance remains incomplete.** Gate A remains conditionally
accepted, not fully closed; production readiness has not been granted. T08–T10
are not authorized.

Windows verification passed: **423 tests passed, 8 WAL cases safety-skipped**
(431 collected, 14.22 s, warnings treated as errors). These are the recorded
implementation results below, not tests rerun for this documentation correction.
Existing **disposable revision-0001 databases must be recreated** to receive the
revised constraints. Existing **real databases require a separately designed
migration**: do not destroy or downgrade real data. WAL remains prohibited on
SQLite 3.50.4. Historical implementation/test evidence below is preserved as the
record of work before the implementation was committed and pushed.

## Authorization and sources

The current user request explicitly authorizes T07 only and delegates reasonable
technical decisions. Local HEAD and live `origin/main` were both verified as
`4dd12b41a88482ab61971ea9cfc9ae67c8ddb703`; the starting tree was clean.

Read [the Gate A proposal](Gate-A-conditional-decision.md), repository code/tests,
and the recoverable `Yapıştırılan metin.txt` attachment from chat
`6ada2a5f-0c30-83eb-9277-720c20d2b153`. Attachment SHA256:
`5848622a877d23ce538f333bb0be8f572d1a8fe8d264dd379369b86c190bc867`.
Its actual headings are Domain Model **v1.0**, Design Class Diagram v1.0,
Architecture & Technical Design v1.1, Planning Package v1.0 and Sprint 1
Execution Plan v1.0. No standalone complete SRS v1.3 was recovered; references
to it in the attachment do not supply its missing contents. The cached attachment
is outside the repository and may expire; the mapping below preserves the
implementation's relevant source rules without pretending to version the source.

T07 (attachment lines 1684–1690, PB-03) requires initial tables, relationships,
constraints, basic indexes, migration on a new database, Windows **and Arch**,
active-only IPv4 uniqueness, soft deletion and historical integrity. Architecture
v1.1's earlier WAL recommendation is superseded for this implementation by the
explicit DELETE-only safety restriction; no WAL experiment was run.

## Source-to-schema/test mapping

All 11 concepts have infrastructure ORM records plus SQLAlchemy metadata. Domain,
application, routes and startup are unchanged. Mappings use SQLAlchemy's imperative
registry; these classes are persistence records, not domain entities.

| Source concept/rule | Implementation | Evidence in `tests/test_persistence.py` |
| --- | --- | --- |
| User / Role | Required username/hash/role; unique username; enabled flag; Administrator/Viewer role rows | User uniqueness, role/check/FK cases; ORM configuration test |
| Device; DR-01 | Stable integer ID; integer IPv4; UNKNOWN/UP/DOWN; monitoring flag; nullable deleted_at; unique IPv4 WHERE deleted_at IS NULL | Duplicate rejection, delete/reuse and undelete collision |
| MonitoringConfiguration 1:1 | device_id PK/FK; protocol flags; positive whole-second intervals; optional protected-secret reference | Configuration uniqueness, FK, numeric/boolean checks; ORM relationship |
| ICMPCheck; DR-02/03 | Required device/time/outcome; finite nonnegative RTT required only for SUCCESS | Missing device, invalid outcome/RTT pairing, raw numeric constraints |
| SNMPCollection | Device/time/outcome; optional uptime ticks with Counter32 bounds | Migration, seed/rollback, invalid fractional uptime |
| NetworkInterface; DR-04/05 | Stable ID, device, positive ifIndex; retired_at; unique (device, ifIndex) only for current interfaces | Duplicate current index rejected; retire/reuse retains prior metric identity |
| InterfaceMetric | Collection + interface FKs; composite device FKs prevent mixing devices; unique collection/interface; nullable unsupported values | Cross-device rejection, duplicate rejection, Counter64 max exact read-back, invalid counter rejection |
| SyslogMessage; DR-06 | Nullable device FK; source/raw/time required; optional parsed fields | Unknown source retained without creating a device; severity check |
| StatusTransition | Required device/time; valid different previous/new status | Downgrade/re-upgrade, FK and Alert transition tests |
| Alert; DR-07/08/10 | DOWN transition FK for same device; one alert per transition; one unresolved alert per device; status/time/ack pair CHECKs; trigger prevents changing acknowledgment after resolution | Duplicate unresolved rejected; UP transition and wrong device rejected; lifecycle and resolved-ack guard |
| DR-09/11 | Schema stores availability independently; no alert or SNMP operation updates it automatically | Acknowledgment leaves status unchanged; behavioral evaluation is deferred |
| DR-12; stable interface identity | RESTRICT foreign keys, no delete cascades, soft deletion/retirement leaves IDs and historical links intact | Hard deletion with history rejected; IPv4 and ifIndex reuse preserve original IDs |
| Architecture consistency | Explicit BEGIN, commit/rollback, no hidden retry; DDL included in transactions | Injected ORM failure, invalid FK transaction, DDL rollback; visible lock failure and explicit later recovery |
| T07 migration | Frozen Alembic revision 0001; dependency-ordered upgrade/reverse downgrade | Empty upgrade, second upgrade preserves data, metadata comparison, populated downgrade, re-upgrade; integrity_check=ok and empty foreign_key_check |

Basic indexes cover device/time for histories and alerts, interface/time for
metrics, receipt time for unknown-source Syslog, and the conditional uniqueness
rules. No performance/capacity claim follows from these indexes.

## Implemented choices for review

These are technical choices under the user's delegation, not newly discovered
requirements from the unavailable SRS:

- IPv4 is stored as an unsigned 32-bit **integer**, with SQLite integer-type/range
  validation. Callers must convert canonical IPv4 literals with `ipaddress` in a
  later task. This prevents alternate textual representations bypassing uniqueness;
  address suitability policy is deferred. IDs, never IP addresses, join history.
- Timestamps use signed integer UTC microseconds since Unix epoch; callers supply
  them explicitly. SQLite CHECKs require INTEGER storage (or NULL for nullable
  columns), in addition to NOT NULL for required columns. No local-time defaults
  or automatic update timestamps.
- Soft deletion uses nullable `deleted_at`; interface retirement uses nullable
  `retired_at`. Device and interface IDs use SQLite AUTOINCREMENT to avoid reuse.
  Interface reconciliation is deferred; reused ifIndex alone never merges history.
- Counter64 uses canonical unsigned decimal TEXT (0 through 18446744073709551615)
  to preserve values exceeding SQLite's signed integer range. SQL sums/rates will
  require explicit conversion/design later. NULL means unavailable, never zero.
  Explicit typeof(TEXT), ASCII decimal, no-leading-zero, length/range and embedded
  NUL checks reject BLOBs and noncanonical values.
- ICMP/SNMP outcome labels follow existing feasibility contracts; no integration
  calls those adapters. RTT is finite nonnegative REAL. SNMP uptime is optional
  Counter32; interfaces support nullable description/status/counters.
- Monitoring configuration has a shared PK, enforcing **at most one** per device.
  Requiring every device to have configuration at transaction completion is a
  later aggregate creation invariant; no CRUD/service or circular FK was added.
  Intervals are required, with no implicit 30/60-second scheduling policy. Protocol
  flag defaults are provisional (ICMP enabled, SNMP disabled).
- Role names are constrained to the two source roles, but migration seeds no
  users, credentials or role rows. Username comparison is SQLite's default
  case-sensitive comparison; normalization and hash algorithm belong to T08/T09.
  `snmp_community_reference` stores only a reference; no secret store is implemented.
- Alert's constant `transition_status='DOWN'` participates in a composite FK so
  an alert cannot reference an UP/UNKNOWN transition or another device's transition.
  A SQLite trigger makes RESOLVED terminal and preserves its resolution and
  acknowledgment metadata (which depends on the previous row state).
  No alert generation, recovery evaluation, authorization or lifecycle service.
- Historical links use RESTRICT. This supports soft deletion but deliberately
  requires an explicit later design for retention deletion order. No retention
  job, purge policy, recovery-transition link or general Event table was invented.

Schema constraints do not replace future services: DR-09/11 state evaluation,
last-admin protection, stale-result rejection, scheduler cancellation, and atomic
construction of complete domain aggregates remain outside T07.

## Connection and migration policy

`create_sqlite_engine(path)` uses short-lived NullPool connections. Each new DBAPI
connection explicitly sets and verifies `journal_mode=DELETE`, `synchronous=FULL`
(2), candidate `busy_timeout=5000` and `foreign_keys=ON`. No automatic retry is
installed. Explicit BEGIN avoids Python SQLite legacy DDL/autocommit surprises;
SQLAlchemy transaction contexts own commit/rollback. No network wait is placed
inside a persistence transaction.

Before SQLite opens an existing file, the connector inspects its journal-format
header and refuses WAL format. Its test uses a fabricated header and a mocked
connector, **not an actual WAL database**. Do not use another process to change
journal modes concurrently: the preflight is not a cross-process security boundary.
The safe runner skips all eight existing WAL parameter cases before fixture setup.
The original implementation used a fixed test-file list; the integrity corrections
below replace it with full discovery and a runtime test guard. The historical
all-mode T06 runner was not invoked.

Alembic requires an explicit path; there is no default app database, startup
migration or offline SQL mode. Revision 0001 contains frozen DDL, independent of
live metadata. `downgrade base` intentionally removes the schema **and its data**;
it was tested only on disposable files. These operations do not upgrade an
existing application dataset or constitute a production rollback/backup strategy.

## Windows verification

Windows 11 build 26200; CPython 3.14.3; SQLite **3.50.4**; SQLAlchemy 2.0.55;
Alembic 1.20.1. Added/pinned Alembic's dependencies Mako 1.4.3 / MarkupSafe 3.0.4.
SQLAlchemy is now a runtime dependency rather than feasibility-only. Linux package
resolution and execution remain unverified.

Commands from the repository root, using `.venv-t02/Scripts/python.exe`:

```powershell
.venv-t02/Scripts/python.exe scripts/check_t07.py
.venv-t02/Scripts/python.exe -m pip check
.venv-t02/Scripts/python.exe scripts/check_startup.py
```

Also verified editable installation with
`.venv-t02/Scripts/python.exe -m pip install --no-build-isolation --no-deps -e '.[dev,feasibility]'`
and reran the dependency check successfully. On an automatically removed temporary
file under `.pytest_cache`, executed these CLI operations in order (same explicit
database path for all five):

```powershell
python -m alembic -x database=DISPOSABLE_PATH.sqlite upgrade head
python -m alembic -x database=DISPOSABLE_PATH.sqlite upgrade head
python -m alembic -x database=DISPOSABLE_PATH.sqlite check
python -m alembic -x database=DISPOSABLE_PATH.sqlite downgrade base
python -m alembic -x database=DISPOSABLE_PATH.sqlite upgrade head
```

All succeeded; `check` reported no new upgrade operations. Whitespace validation
covered all 14 changed/new files; Markdown relative links resolved. Historical
T06 Markdown/JSON have no diff.

Results: **225 passed, 8 safety-skipped, 233 collected**, 3.04 s, warnings as
errors. Includes **30 T07 cases** and 195 prior safe regression cases. Skips are
exactly the eight historical WAL fixture cases (six ordinary plus two busy-timeout
parameters). This is not an unqualified full-suite pass. Dependency check: no
broken requirements. Real Uvicorn startup and GET `/health`: 200, `{"status":"ok"}`.
Tests verified PRAGMAs on two simultaneously open physical connections and a
fresh reopened connection, migration metadata parity, foreign_key_check and
integrity_check. Lock testing overrides busy_timeout to 0 only on its disposable
contender connection, to check visible failure without a five-second wait.

No actual Arch host was supplied. `wsl --list --quiet` reported WSL is not
installed; no distribution was installed or simulated. **Arch creation, migration,
constraints and integrity checks remain required acceptance evidence.** Run the
same safe runner and explicit migrations on actual Arch before accepting T07.
Windows results do not close this item or the existing T03–T05/Gate A gaps.

## Exact changed files

- `README.md` — current T07 status, explicit migration and safe check instructions.
- `docs/Gate-A-conditional-decision.md` — dated T07 authorization update; original record retained.
- `docs/T07-data-model-migrations.md` — this report and review decisions.
- `pyproject.toml` — runtime SQLAlchemy/Alembic pins.
- `requirements-dev.lock` — Alembic/Mako/MarkupSafe pins.
- `alembic.ini` — explicit migration configuration.
- `migrations/env.py` — verified DELETE-only engine and transactional migration context.
- `migrations/script.py.mako` — future revision template.
- `migrations/versions/0001_initial_t07_persistence_schema.py` — frozen upgrade/downgrade.
- `src/network_monitoring/infrastructure/persistence/__init__.py` — package boundary.
- `src/network_monitoring/infrastructure/persistence/database.py` — connection policy.
- `src/network_monitoring/infrastructure/persistence/models.py` — all 11 persistence records/metadata.
- `scripts/check_t07.py` — explicit regression selection and pre-fixture WAL skips.
- `tests/test_persistence.py` — focused migration/integrity/rollback tests.

Historical T06 Markdown/JSON and all existing tests are unchanged. T08–T10,
monitoring integration, auth, CRUD, routes, production rollout, commit and push
are excluded. Review the representations/defaults and incomplete Arch acceptance
above before treating this implementation as accepted.

## T07 independent-review integrity corrections

These corrections continue the existing uncommitted T07 implementation; they do
not restart its design. The four confirmed defects are corrected in metadata and
the frozen initial revision 0001, with regression tests against **both** migration
upgrade and direct metadata creation. No T08–T10 behavior or dependency changes
were introduced for this correction. Historical T06 Markdown/JSON are unchanged.

### Storage validation

- All ten timestamp columns have explicit integer-storage checks: devices.deleted_at,
  network_interfaces.retired_at, icmp_checks.checked_at, snmp_collections.collected_at,
  interface_metrics.collected_at, syslog_messages.received_at,
  status_transitions.occurred_at, and alerts.created_at/acknowledged_at/resolved_at.
  Required timestamps remain NOT NULL; the four nullable fields permit NULL or
  INTEGER only. Signed 64-bit SQLite integers support pre-epoch values without
  an invented positive-only or calendar-range requirement.
- Both Counter64 columns require `typeof(value)='text'`, plus the existing
  unsigned decimal/range rules. Embedded NUL is explicitly rejected because
  SQLite text functions can otherwise treat it as the end of a string. Tests cover
  digit-only BLOBs, Unicode digits, leading zeros, fractions, overflow and NULs,
  and exact read-back of zero, maximum Counter64 and unavailable NULL.
- Operational status, Syslog severity/facility, and all four Boolean flags require
  INTEGER storage as well as existing range/choice constraints. Nullable status
  fields retain their NULL option. Fractional values such as 1.5 are rejected even
  when they fall inside the old BETWEEN range.

These are **storage-class** rules, applied after SQLite affinity. Losslessly
coercible numeric input may be stored as INTEGER or canonical TEXT and accepted;
the schema does not promise rejection based on the caller's original Python type.
UTC interpretation and microsecond units remain a caller responsibility; integer
storage alone cannot prove the timestamp was generated in UTC.

### Resolved alert terminality

`alerts_resolved_terminal` replaces the narrower acknowledgment-only guard.
Before UPDATE, if OLD.status is RESOLVED, it rejects changes to status, resolved_at,
acknowledged_at or acknowledged_by_id using NULL-safe comparisons. It prevents
reopening and clearing/changing resolution metadata, including the multi-step
RESOLVED → OPEN → ACKNOWLEDGED bypass. Idempotent writes of identical protected
values remain valid. No alert-generation, recovery or lifecycle service was added.
Dropping alerts during disposable downgrade also removes the trigger.

Revision 0001 is still an unaccepted initial migration, so the correction updates
its frozen DDL directly rather than adding a production data migration. An already
created local 0001 database will not gain these checks from a repeated upgrade;
recreate **disposable test databases** for this review. Existing real datasets
would require a separately designed migration/backup strategy; never use downgrade
as a way to preserve real data.

### Metadata/migration and regression coverage

Alembic's normal autogenerate comparison is retained, but it does not provide a
complete SQLite CHECK/trigger comparison. A new test creates a second database
from metadata and compares every named reflected CHECK expression and normalized
trigger SQL against the migrated schema. Lifecycle, timestamp, Counter64 and
numeric-enum rejection tests run through both schema paths.

The migration test verifies populated repeated upgrade without data loss,
downgrade with no remaining application tables/triggers, re-upgrade with restored
trigger, no Alembic drift, empty foreign_key_check and integrity_check=`ok`.
Existing foreign-key, active-IP/interface uniqueness, transaction/DDL/ORM rollback,
history preservation and lock-recovery tests remain included.

### WAL test safety

The runner now discovers the whole `tests/` directory, so newly added test files
cannot disappear behind an old allowlist. `tests/conftest.py` installs the same
DELETE-only policy for ordinary pytest. Tests marked `wal`, or parametrized with
a string value WAL, are safety-skipped before fixture setup. This run skips exactly
the eight existing T06 WAL cases, not the safe fabricated-header refusal test.

For unexpected in-process SQLite calls, the test policy wraps both sqlite3 and
sqlite3.dbapi2 connection creation before test collection and installs an SQLite
authorizer. A request to set journal_mode=WAL is denied **before** mode change.
Any such request also forces a failing test-session exit, even if test code catches
the denial. Original connect functions are restored at session end. The guard is
test-only, not application code or a security sandbox. Tests launching separate
processes must explicitly carry the safety policy; intentional removal of the
authorizer or alternate native bindings is outside this guard's guarantees.

A deterministic subprocess regression creates a new, unmarked test file and
proves that catching a denied request cannot make verification exit successfully.
The child reports a safety violation and exit 1; the outer regression expects it
and passes, checking that the database was never WAL-format and no WAL file exists.
No WAL database was opened or enabled. The child runs with plugin autoload disabled
and a temporary working directory for deterministic pytest isolation.

### Exact correction verification

Windows 11, CPython 3.14.3, SQLite 3.50.4, SQLAlchemy 2.0.55, Alembic 1.20.1:

```powershell
.\.venv-t02\Scripts\python.exe scripts/check_t07.py
.\.venv-t02\Scripts\python.exe -m pip check
.\.venv-t02\Scripts\python.exe scripts/check_startup.py
git diff --check
```

Final safe suite: **423 passed, 8 safety-skipped, 431 collected in 14.22 s**,
warnings treated as errors. The eight skips are the six ordinary and two
busy-timeout WAL fixture cases in test_sqlite_feasibility.py. This supersedes
the earlier 225-pass observation above and is **not an unqualified full-suite
pass**. Dependency check: **No broken requirements found.** Real Uvicorn startup
and GET `/health`: **200, {"status":"ok"}**.

An intermediate harness-isolation test timed out at 15 seconds (422 passed,
1 failed, 8 skipped); after isolating its temporary working directory, disabling
plugin autoload and explicitly closing its connection, the focused regression
passed (**1 passed in 0.66 s**). Final safe-suite results above include that fix.

Also executed, with the same automatically removed temporary file-backed database
for the following six commands, each bounded by a 30-second subprocess timeout:

```powershell
python -m alembic -x database=DISPOSABLE_PATH.sqlite upgrade head
python -m alembic -x database=DISPOSABLE_PATH.sqlite upgrade head
python -m alembic -x database=DISPOSABLE_PATH.sqlite check
python -m alembic -x database=DISPOSABLE_PATH.sqlite downgrade base
python -m alembic -x database=DISPOSABLE_PATH.sqlite upgrade head
python -m alembic -x database=DISPOSABLE_PATH.sqlite check
```

All six exited **0**; both checks reported **No new upgrade operations detected.**
The test runner additionally verifies CHECK/trigger parity beyond that CLI output.

Correction-only changed files (the other pre-existing uncommitted T07 work is
preserved):

- `src/network_monitoring/infrastructure/persistence/models.py`
- `migrations/versions/0001_initial_t07_persistence_schema.py`
- `tests/test_persistence.py`
- `scripts/check_t07.py`
- `tests/conftest.py` (new)
- `tests/test_sqlite_test_safety.py` (new)
- `docs/T07-data-model-migrations.md`

No known unresolved instance of the four reviewed defects remains in these tested
schema paths. Ready for independent Windows technical review, **not final T07
acceptance**: actual Arch migration/constraints/integrity verification remains
unavailable, along with the existing Gate A and production-readiness limitations.
No dependency change, T06 evidence change, commit, push or T08–T10 implementation.

## Arch VM evidence and dependency reproducibility correction — 2026-10-23

This section updates verification status without rewriting the historical results
above. The user supplied Arch VM observations for reviewed commit
`fb4225b0d0c5f4221095d1d988a9b89ad3e097c9`. They were not executed or independently
observed by this Windows agent, and the final corrected Arch suite output has not
been supplied. The later dependency-correction commit also needs Arch revalidation.

| Arch evidence supplied by the user | Recorded observation and limit |
| --- | --- |
| Runtime | Python 3.14.8; SQLite 3.54.0 |
| Initial development installation | `pip install -e ".[dev]"` lacked pysnmp and icmplib; pytest collection failed before manual pysnmp installation |
| Intermediate suite after manual pysnmp install | **419 passed, 12 skipped**; four additional ICMP inspection tests skipped because icmplib was absent |
| Subsequent ICMP dependency correction | User reports the issue was resolved and tests succeeded; **final count/output not yet captured or independently verified** |
| Disposable migration cycle | Upgrade, repeated upgrade, schema check, downgrade, re-upgrade and final schema check succeeded |
| Database checks | DELETE journal mode; integrity_check=ok; zero foreign-key violations |
| Startup / dependency consistency | GET /health HTTP 200; pip check reported no broken requirements |

The intermediate 419/12 result is not full T07 acceptance, and the later success
report does not authorize substituting an inferred 423/8 count into the record.
The eight WAL safety skips are intentional; the four missing-library skips were
an installation gap. Capture the final suite output with versions and exact
commit, then repeat the corrected clean installation on actual Arch. No full
Gate A closure or production-readiness claim follows from these observations.

### Root cause and dependency correction

The `dev` extra previously contained pytest and HTTPX2 only. Both pysnmp and
Linux-only icmplib were declared solely in `feasibility`. Selecting `.[dev]` does
not select another extra. `requirements-dev.lock` was a separate pinned install
list, not automatically read by pip during an editable dev install. Earlier
Windows verification also had icmplib installed manually for source inspection,
masking that the Linux-only lock marker did not reproduce those Windows tests.

`dev` now explicitly includes **pysnmp 7.1.30** and **icmplib 3.0.4** on both
platforms. The feasibility-only Linux marker remains appropriate for its native
Windows ICMP adapter; development needs icmplib on Windows too for the installed
library inspection regressions. Neither library becomes an unconditional runtime
dependency. The cross-platform development lock now includes icmplib without a
Linux marker; colorama retains its Windows marker.

Following the existing exact-version pip-list approach, the lock was regenerated
from the clean installed distributions, excluding pip and the editable project,
while retaining existing package names/order and the colorama marker. The generated
set matched all **32 existing pinned package versions**, including setuptools;
there were no unrelated upgrades, additions or removals. This remains a version
list without artifact hashes or a locked OS/interpreter, and it is not a substitute
for clean Arch resolution/execution.

`scripts/check_dev_dependencies.py` explicitly imports pytest, HTTPX2, SQLAlchemy,
Alembic, PySNMP and icmplib and prints their versions, failing if any is missing.
The new regression checks the installed project metadata declares both protocol
libraries for the dev extra on Windows and Linux, then imports them without a
skip fallback. This catches an extras-definition regression even if an existing
environment happens to have packages installed manually.

### Actual clean Windows verification

A new `.venv-t07-repro` was created from Python 3.14.3 / SQLite 3.50.4. Only the
existing setuptools pin was bootstrapped. The lock was **not preinstalled**:
the editable **dev extra alone** resolved its dependencies under the existing
version constraints. No manual pysnmp/icmplib installation or feasibility-extra
selection was used. Normal unconstrained `pip install -e ".[dev]"` now selects
these same direct libraries, but the constrained command below preserves all
transitive versions and avoids an unpinned build-isolation backend.

Exact commands executed from the repository root:

```powershell
python -m venv .venv-t07-repro
.\.venv-t07-repro\Scripts\python.exe -m pip install setuptools==82.0.1
.\.venv-t07-repro\Scripts\python.exe -m pip install --no-build-isolation -c requirements-dev.lock -e ".[dev]"
.\.venv-t07-repro\Scripts\python.exe scripts/check_dev_dependencies.py
.\.venv-t07-repro\Scripts\python.exe scripts/check_t07.py
.\.venv-t07-repro\Scripts\python.exe -m pip check
.\.venv-t07-repro\Scripts\python.exe scripts/check_startup.py
git diff --check
```

The lock-generation step enumerated `importlib.metadata.distributions()`, compared
every canonical name/version against the old pins, and rewrote the exact-version
list only after equality assertions passed. The final lock diff changes its
provenance comments and icmplib's platform marker, not package versions.

Observed locally: all six required test-library imports passed (pytest 9.1.1,
HTTPX2 2.16.0, SQLAlchemy 2.0.55, Alembic 1.20.1, PySNMP 7.1.30, icmplib 3.0.4).
Safe Windows regression: **424 passed, 8 safety-skipped, 432 collected in 14.40 s**,
warnings treated as errors. The extra passing case is the new development-contract
test; there were no missing-icmplib skips. Dependency check: **No broken
requirements found.** Startup: **PASS: Uvicorn startup; GET /health -> 200
{"status": "ok"}**. No WAL database was opened on SQLite 3.50.4. Documentation
links/whitespace and historical T06 preservation were checked before committing.

### Scope and remaining acceptance

Only `pyproject.toml`, `requirements-dev.lock`, `README.md`, this report,
`scripts/check_dev_dependencies.py` and `tests/test_development_dependencies.py`
change for this correction. No persistence schema, migration, protocol behavior,
historical T06 evidence or T08–T10 implementation changes.

Pending: capture the actual final Arch suite summary after the reported fix;
repeat the clean constrained dev install/import check and safe suite on this new
revision; record the exact commit/runtime/output. The supplied VM migration,
database, startup and pip-check successes are retained as external evidence,
not represented as Windows-agent observations. T07 acceptance remains incomplete,
Gate A remains conditional rather than fully closed, and PR #1 must not be merged
as part of this task.

## Final T07 Windows/Arch acceptance evidence — 2026-10-23

Verified Arch revision: **aba64f03fc9c7f8968f6fdd9866de5806cc9d226**, the dependency
reproducibility correction on PR #1. Source: the user's final VM verification
report supplied for this documentation task, not a VM execution independently
performed by this Windows agent. This closes the previously recorded final-output
and corrected-clean-install evidence gaps for T07; historical 419/12, 423/8 and
earlier incomplete-acceptance records remain unchanged above.

| Final user-supplied Arch VM evidence | Result |
| --- | --- |
| Runtime | Python 3.14.8; SQLite 3.54.0 |
| Installation | Fresh virtual environment with corrected dev dependencies |
| Required imports | Succeeded, including pysnmp 7.1.30 and icmplib 3.0.4 |
| Dependency consistency | No broken requirements found |
| Safe regression | **424 passed, 8 intentional WAL safety-skips, 432 collected in 4.43 s** |
| Uvicorn / GET /health | HTTP 200 |

The user also confirms the **previous** Arch disposable-database upgrade,
repeated upgrade, check, downgrade, re-upgrade and final check succeeded; DELETE
journal mode, integrity_check=ok and zero foreign-key violations were confirmed.
Those migration/database observations belong to the earlier `fb4225b` VM record
above; they are not relabeled as a fresh migration run on `aba64f0`. No schema or
migration changed between those revisions: `aba64f0` corrected dependency definitions,
checks and documentation only. Together with the final clean-install regression
on `aba64f0`, they provide the T07 Arch verification record supplied by the user.

Windows evidence on `aba64f0` remains **424 passed, 8 safety-skipped, 432 collected
in 14.40 s**, with clean-install imports, dependency consistency and real startup/
health checks passed. These are recorded prior results, not tests rerun for this
documentation-only acceptance update. Both platforms' suites intentionally skip
the eight WAL cases; neither is an unqualified all-cases pass.

T07 Windows/Arch verification is complete within this evidence scope and ready
for maintainer merge review, subject to GitHub conflicts/checks/review requirements.
This does not merge PR #1, fully close Gate A or establish production readiness.
Gate A remains conditionally accepted. Existing T03–T05 gaps, production workload,
sustained/multi-process contention, backup/crash recovery and runtime-policy limits
remain outstanding. T08–T10 are not authorized.

Retain DELETE + FULL, candidate 5000 ms busy timeout and explicit transactions.
Never execute WAL on SQLite 3.50.4; a patched Arch runtime alone does not authorize
changing this branch's journal policy. Existing disposable revision-0001 databases
must be recreated to receive revised constraints. Existing real databases require
a separately designed migration/backup strategy: **do not destroy or downgrade
real data**. Historical T06 evidence is preserved. Only this report and README
change in the repository for this acceptance update; PR #1's description is also
updated. Documentation links, whitespace and changed-file scope are checked before
commit/push. No runtime tests or database operations are performed for this update.
