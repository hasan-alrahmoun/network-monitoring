# Gate A: conditional technical feasibility decision

## T07 authorization update — 2026-10-22

The user explicitly authorized starting **only T07** in the continuation request
against `4dd12b4`, delegating reasonable technical decisions. The implementation
and Windows results are recorded in [the T07 report](T07-data-model-migrations.md).
Arch acceptance is incomplete. This authorization does not close Gate A, approve
production readiness, or authorize T08–T10. The original decision and proposal
below are retained as the historical record before that explicit authorization;
their statements that T07 was not authorized describe that earlier point in time.

## Original decision/proposal record

Status: **assistant's conditional technical acceptance of the Windows SQLite
approach; no user authorization for T07; no full Gate A closure or production
readiness approval**.
Updated 2026-10-22 against repository commit `8a51bd6` (initial proposal
prepared against `9bcaea0`). **T07 is not started or authorized by this record.**

## Decision and scope

Record the assistant's **conditional technical acceptance**, limited to proceeding
with the storage-layer design on Windows and based on the Windows feasibility evidence.
Retain SQLite for the upcoming persistence design with **DELETE journaling and
synchronous=FULL**, and **5000 ms as a candidate busy timeout per connection**.
The timeout is not a final production setting. This assistant technical acceptance does not establish
production safety, capacity, zero future lock contention, cross-platform support,
or completion of Sprint 1.

**WAL is unsafe on the verified SQLite 3.50.4 runtime and must not be used or
retested on that runtime.** DELETE avoids the specific WAL-reset defect; it does
not patch SQLite. A patched runtime and separate validation are prerequisites
to reconsidering WAL. Keep short explicit transactions, atomic state/alert
mutations, bounded connection lifetimes and visible lock-error handling without
hidden retries as design constraints; no application configuration is changed.

## Evidence and provenance

Reviewed repository T02–T06 reports, README and the historical T06 JSON. The
repository contains no standalone planning/backlog documents. The supplied
`Yapıştırılan metin.txt` attachment to [تحليل نطاق المشروع](chatgpt-conversation://6ada2a5f-0c30-83eb-9277-720c20d2b153)
contains Product Backlog & Sprint Planning v1.0 / Planning Package v1.0 and
Sprint 1 Execution Plan v1.0. Its Gate A section requires review after T03–T06
and resolution of critical blockers before broad implementation. PB-02 covers
feasibility; PB-03 and T07 cover schema/migrations. These source documents are
not silently rewritten or declared fully satisfied here.

The same conversation supplies the following later DELETE-only verification.
These are **reported prior results, not measurements rerun for this documentation
change**, and their raw output is not checked into this repository:

| Observation | Reported result |
| --- | --- |
| Runtime | Windows; Python 3.14.3; SQLite 3.50.4; SQLAlchemy 2.0.55 |
| Read-back PRAGMAs | journal_mode=delete; busy_timeout=5000; synchronous=2 (FULL) |
| Writes / reads | 160/160 / 160/160 successful |
| Failed operations / lock failures | 0 / 0 |
| Elapsed / write throughput | 1.5435 s / 103.66 commits/s |
| Write / read p95 | 157.406 / 32.675 ms |
| Missing, unexpected, duplicate committed records / partial state-alert updates | 0 / 0 |
| Injected rollback / recovery / integrity_check | passed / passed / ok |
| SQLAlchemy explicit commit/rollback | passed |
| Regression | 195 passed, 8 WAL cases safety-skipped, 203 collected; 1.90 s; warnings as errors |
| Other checks | dependency check and startup/health passed; clean working tree reported |

No WAL database was opened in that later verification. The temporary in-memory
pytest plugin skipped only the eight WAL cases without editing existing tests.
This is **not an unqualified full-suite pass**. The earlier 203-pass result and
WAL timings in [T06](T06-sqlite-concurrency.md) and its
[JSON](T06-sqlite-results.json) remain historical observations, not current WAL
safety evidence. They are preserved rather than replaced with conversation data.

Workload assumptions remain four independent writers, two readers, 2 ms
transaction holds, 1 ms think time and 20 synthetic keys. They are experimental
fixtures, not production requirements, a device limit or proof of the planned
20-device acceptance workload.

Approval provenance: as clarified by the user for this correction, the assistant's
review following verification of commit `8a51bd6` stated:

> I approve Gate A conditionally, limited to proceeding with the storage-layer design on Windows.

This statement is the source of the assistant's conditional technical acceptance.
The subsequent user message "لنتابع" was a request to continue, not the source
of that acceptance and not explicit authorization to implement T07. No independently
identifiable explicit user approval of Gate A is recorded here. The recovered prior
chat's assistant replies are reference placeholders; the quotation above is supplied
by the user's present provenance clarification, not independently recovered text.

Keep three decisions separate: the assistant's Windows-only conditional technical
acceptance; explicit user authorization for T07 implementation, which has not been
given; and full Gate A closure and production readiness, neither of which has been
granted. No broader authorization follows from the technical acceptance or the
continuation request.

For this update, the cached `Yapıştırılan metin.txt` attachment was accessible
and its Planning Package v1.0 and Sprint 1 Execution Plan v1.0 sections were
read directly. Planning Package approval is explicitly present in the attachment;
the execution-plan text ends with approval choices, not a recoverable explicit
plan-approval reply. Treat its T07 definition as the supplied scope reference,
without inventing a separate approval event. The attachment also contains Domain
Model and Architecture v1.1 material, but no complete standalone SRS v1.3 was
available. The source remains a cached attachment outside the repository; it is
not a checked-in, independently versioned planning document.

## Planning consequences and outstanding work

| Item | Disposition |
| --- | --- |
| PB-02 / T03–T06 | Windows feasibility evidence retained with report limitations; no unconditional acceptance |
| PB-01 / T02 and Arch compatibility | Arch installation and live execution remain unverified; no full support claim |
| PB-03 / T07 | Not started; explicit user implementation authorization has not been given and is required separately |
| T03 | Controlled silent-endpoint validation remains pending |
| T04 | Real-agent SNMP verification remains pending |
| T05 | Authorized LAN and Arch validation remain pending; UDP delivery is not guaranteed |
| Persistence design | Resolve workload/rates, payloads, latency criteria, fairness, retry/admission, pooling, indexes and retention |
| Release validation | Sustained/multi-process contention, crash/power-loss recovery, disk-full/I/O failures and backup remain unevaluated |

Arch remains in the approved project scope; deferring verification does not
remove it or satisfy its acceptance criteria. No production guarantee follows
from FULL, integrity_check or the small successful DELETE run. Reassess the
conditional decision when platform/runtime/workload evidence changes.

## T07 execution proposal — review only, not authorized

Source scope: Sprint 1 Execution Plan v1.0, section 4, **T07: Data Model &
Migrations** (attachment lines 1684–1690), mapped to **PB-03** in Product Backlog
v1.0. Goal: convert the approved Domain Model to an initial schema. Required
outputs: tables, relationships, constraints, basic indexes and an initial
migration applicable to a new database. Acceptance explicitly requires creation
on **Windows and Arch**, unique IPv4 among non-deleted devices, soft deletion,
historical relationships and data-integrity constraints. The six-hour estimate
is a planning estimate, not a deadline or evidence of completion.

Proposed sequence after separate implementation authorization:

1. Produce a traceable schema mapping from the supplied Domain Model and
   Architecture v1.1: User/Role, Device/MonitoringConfiguration, ICMPCheck,
   SNMPCollection, NetworkInterface/InterfaceMetric, SyslogMessage, Alert and
   StatusTransition. Review columns, nullability, keys, enum/check constraints,
   delete behavior and basic device/time indexes before writing the migration.
   Keep stable internal device/interface IDs; unknown-source Syslog may have no
   device; historical interface identity must not rely on reused ifIndex alone.
   Resolve missing SRS details explicitly rather than inventing requirements.
2. Propose SQLAlchemy infrastructure metadata/models and an Alembic initial
   revision, configuration and pinned dependencies. Keep domain independent of
   ORM/framework code. Apply migrations explicitly to disposable local file-backed
   databases; do not auto-migrate during FastAPI startup or modify existing data.
   Use DELETE + FULL and candidate 5000 ms per connection, verify actual PRAGMAs
   and enable/verify foreign keys on every connection. Keep transactions short,
   explicit and atomic; surface lock errors without hidden retries. No network
   wait belongs inside a transaction.
3. Verify migration from an empty database to head and a second upgrade without
   schema/data loss. Test rejection of duplicate active IPv4, soft-delete then
   IPv4 reuse, retention of old-device history, foreign-key/check/uniqueness
   violations and rollback without partial records. Review a conditional unique
   index for active IPv4 as a proposed mechanism, not a newly approved schema.
   Test proposed schema constraints on alerts and current interface identity
   against the source rules; do not implement alert lifecycle services.
4. Record Windows runtime/dependency versions, migration output and targeted
   results, then repeat database creation and integrity checks on actual Arch.
   If Arch is unavailable, retain an explicit incomplete acceptance item; Windows
   success cannot close T07. Use a reviewed DELETE-only regression selection on
   SQLite 3.50.4, report all skips and never invoke the historical all-mode
   benchmark or unfiltered tests. Review dependency and startup/health checks.
5. Deliver the migration/schema diff, source-to-test mapping, exact commands,
   results and unresolved decisions for review. T07 completion remains separate
   from original Gate A closure, Gate B and Sprint completion.

Candidate implementation file areas: infrastructure persistence metadata and
connection setup, Alembic configuration/revisions, dependency/lock files,
focused migration tests and a T07 report/README update. Exact filenames and
schema details are proposals to review before implementation. Excluded: T08–T10
services/routes (authentication, user/device CRUD), monitoring integration,
scheduling, alert generation, dashboard, retention jobs, WAL experiments,
production rollout and changes to historical T06 measurements. Schema support
for later tasks does not authorize implementing those tasks. The outstanding
T03–T05 and Arch gaps above remain open; the original Gate A rule against broad
implementation before resolving critical blockers is not waived by this record.

## Validation of this proposal

This update records the assistant's conditional technical acceptance and a review-only
T07 proposal; it is not user implementation authorization. Review the diff for the decision,
candidate timeout, WAL prohibition, evidence provenance, open conditions and
T07 boundary. Validate relative links, whitespace and the changed-file list.
Do not run the historical all-mode benchmark or unfiltered SQLite tests on
3.50.4: both can open WAL databases. No benchmark, application code, tests,
dependencies or historical JSON is changed by this proposal. No new runtime
test result is claimed.
