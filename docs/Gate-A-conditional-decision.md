# Gate A: conditional technical feasibility decision

Status: **proposed conditional decision pending explicit user approval**.
Prepared 2026-10-22 against repository commit
`9bcaea0`. **T07 is not started or authorized by this record.**

## Decision and scope

Propose Gate A as **conditional**, pending explicit user approval and limited to
the Windows feasibility evidence.
Retain SQLite for the upcoming persistence design with **DELETE journaling and
synchronous=FULL**, and **5000 ms as a candidate busy timeout per connection**.
The timeout is not a final production setting. This proposed decision does not establish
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

The recoverable assistant replies in the source chat are reference placeholders;
the last detailed verification explicitly left Gate A undecided. This record
therefore presents a proposed conditional decision pending explicit user approval,
without attributing prior agreement, approval or authorization to the user.

## Planning consequences and outstanding work

| Item | Disposition |
| --- | --- |
| PB-02 / T03–T06 | Windows feasibility evidence retained with report limitations; no unconditional acceptance |
| PB-01 / T02 and Arch compatibility | Arch installation and live execution remain unverified; no full support claim |
| PB-03 / T07 | Not started; requires explicit authorization after review of this documentation |
| T03 | Controlled silent-endpoint validation remains pending |
| T04 | Real-agent SNMP verification remains pending |
| T05 | Authorized LAN and Arch validation remain pending; UDP delivery is not guaranteed |
| Persistence design | Resolve workload/rates, payloads, latency criteria, fairness, retry/admission, pooling, indexes and retention |
| Release validation | Sustained/multi-process contention, crash/power-loss recovery, disk-full/I/O failures and backup remain unevaluated |

Arch remains in the approved project scope; deferring verification does not
remove it or satisfy its acceptance criteria. No production guarantee follows
from FULL, integrity_check or the small successful DELETE run. Reassess the
proposed conditional decision when platform/runtime/workload evidence changes.

## Validation of this proposal

This is a documentation-only proposal. Review the diff for the decision,
candidate timeout, WAL prohibition, evidence provenance, open conditions and
T07 boundary. Validate relative links, whitespace and the changed-file list.
Do not run the historical all-mode benchmark or unfiltered SQLite tests on
3.50.4: both can open WAL databases. No benchmark, application code, tests,
dependencies or historical JSON is changed by this proposal. No new runtime
test result is claimed.
