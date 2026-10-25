# PB-11 extension: historical ifAdminStatus

Baseline main: `56cbf8b31bc57c46ec61fa1e38d68cd9d7933be8`.
Branch: `codex/pb11-ifadminstatus`, separate clean-baseline worktree.
Status: implemented locally under the approved IMPLEMENTATION-DESIGN; developer
verification is recorded below. No commit, push, PR or merge is authorized.

## Contract and implementation

The fixed [IF-MIB ifAdminStatus OID](https://www.rfc-editor.org/rfc/rfc2863.html),
`1.3.6.1.2.1.2.2.1.7.<ifIndex>`, is appended to the existing GET columns.
Preserve the original integers **1=up, 2=down, 3=testing**. These observations do
not imply ifOperStatus or ICMP availability; no consistency inference, SET or
administrative control is added. Both native ASN.1 decoding and parent JSON IPC
validate the field independently. Boolean/string/float/invalid-range values,
missing keys, bad OID/order/count and false unsupported claims remain errors.
NoSuchObject/NoSuchInstance retain partial SUCCESS with NULL and transient exact
unsupported-OID tracking. No precise missing-value reason is newly persisted.

The new nullable `interface_metrics.administrative_status` belongs to the same
stable device/collection/interface/timestamp sample and atomic INSERT as its
operational status and counters. No cache, backfill or carry-forward exists.
Administrative state changes and absence alone do not affect identity. Existing
uptime/description continuity, restart epochs, claim/config/vault fences,
retirement and historical metric links remain. Failed/incomplete collections
write no partial metric samples and never invent administrative state.

T04 and operational collection share the strict fixed schema; feasibility output
also adds nullable ifAdminStatus, with unchanged CLI inputs and foreground budget.
No new dependency or arbitrary OID input is introduced.

## Bounds and performance

Eight interfaces remain one metric batch: full GETs increase from **33 to 41
varbinds**. At most 256 discovered interfaces still produce at most 32 metric
GET batches; discovery remains the same fixed ifIndex subtree and termination
bound. Tests exercise 8/9/256 interfaces, exact 41/6 varbind boundaries and genuine
protocol absence. A 41-varbind GET receiving tooBig produces AGENT_ERROR with
preserved inventory/history, without fallback splitting or retries beyond policy.

Two-second attempts, one protocol retry, five concurrent collections, persisted
intervals, default 60-second whole-collection deadline (configured maximum 125),
1 MiB native result cap, redaction/private stdin, cancellation/reaping and ownership
drainage remain unchanged. Larger packets can affect agent size tolerance/timing;
retaining the old caps may reject a near-limit response. No real-agent capacity
or compatibility claim follows from synthetic tests.

One nullable integer adds storage to new metric rows, with no new tables, indexes,
rows per sample, DB jobs or transactions. Shared 32-job executor, fair writers,
DELETE/FULL/FK ON/NullPool/5000 ms and ICMP/alerts/Syslog isolation are unchanged.

## Explicit schema lifecycle

Migration `0006_snmp_administrative_status`, parent 0005, adds only a nullable
INTEGER column with named CHECK: NULL or integer in (1,2,3), no default/backfill.
Old revisions 0001–0005 are unmodified. Metadata appends the column after the old
metric columns. Existing sample IDs, times, counters, links, indexes and history
are retained; legacy status is NULL. Original Python input type is constrained at
IPC; SQLite affinity can coerce numeric SQL inputs before its storage-class CHECK.

Stop/drain the service and use the explicit offline migration/backup procedure;
startup never migrates. Adding CHECK can scan historical rows. Downgrade removes
the column and its newly stored administrative values, while preserving other
sample fields/IDs; it can rewrite table content. Re-upgrade leaves those values
NULL rather than reconstructing them. See [SQLite ALTER TABLE](https://www.sqlite.org/lang_altertable.html).

| Mode | Supported revisions with this source |
| --- | --- |
| Auth-only / offline authentication maintenance | 0002–0006 |
| ICMP monitoring | 0003–0006 |
| Syslog receiver | 0005 / 0006 |
| Updated operational SNMP writer | **0006 only** |

The old binary's revision allowlists reject 0006. Upgrade/rollback is coordinated
offline, including matching child/parent result schemas; no mixed-version live
support or silent old-SNMP-schema fallback is claimed.

## Focused verification

The initial Windows focused set passed **473 tests in 52.26 s**, warnings as
errors. Its command selected administrative-status, SNMP decoding/IPC, collection
uptime, discovery, monitoring, operational Syslog/isolation and persistence tests.
After tightening the tooBig fixture to fail specifically at a 41-varbind GET and
adding persistence assertions, the targeted administrative-status/discovery set
passed **44 tests in 9.18 s**, warnings as errors. These are developer results.

New tests cover enum values and native types; true absence vs malformed data;
strict IPC and old payload rejection; mixed multi-batch absence; tooBig/denial/
later-batch failure with no partial writes; >1 MiB native output and reaping;
stable IDs through 1/2/3/NULL changes; failure and restart epoch separation;
unchanged ICMP DOWN/acknowledged alert and Syslog rows; populated 0005 upgrade,
injected migration rollback, CHECKs/parity/index preservation and downgrade/
re-upgrade NULL semantics. Existing transaction rollback, native cancellation,
uptime correction, cross-protocol scheduling and revision modes remain exercised.

## Final frozen developer verification

Detailed commands, safe outputs, all individual hashes and the exact changed-file
inventory are in [PB-11-ifadminstatus-verification.json](PB-11-ifadminstatus-verification.json).
The snapshot is uncommitted, based on the baseline above; no new commit SHA is
claimed. The final test fixture strengthening described above preceded freezing.

| Platform | Runtime | WAL-safe suite, warnings as errors | Syslog 100 receive + commit |
| --- | --- | --- | --- |
| Windows 11 build 26200 | Python 3.14.3 / SQLite 3.50.4 | **1538 passed, 8 intentional WAL skips**, 286.41 s | **1.426063 s** |
| Arch Linux 7.0.12-arch1-1 / glibc 2.43 | Python 3.14.5 / SQLite 3.53.2 | **1538 passed, 8 intentional WAL skips**, 377.11 s | **0.249623 s** |

Arch independently executed the final developer focused command over the same
nine test modules: **473 passed in 45.19 s**. This is a second-platform developer
run, not independent reviewer acceptance. Full suites contain the new tests too.
On both platforms, the real Syslog harness reported exactly 100 sent/received/
accepted/committed, zero size rejection/malformed/queue/persistence/shutdown drops,
exact bytes/content/source/UTC metadata and restart durability; integrity was
`ok`, FK violations zero. Startup/health/shutdown, pinned dependency imports and
`pip check` passed. SNMP synthetic loopback/native integration is included in
the focused/full commands, including metric-GET tooBig and 256-interface bounds.

All **133 runtime/test/configuration SHA-256 hashes match** between platforms,
with zero mismatches. Each runner validated source before/after execution, and
the final local check matches the frozen source. Documentation/README and private
verification helpers are excluded. The frozen manifest file SHA-256 is:
`74448e1e7bcb893018010e91a3aa0215b8672c62925849665096bb85f7e9a496`.
Old migrations 0001–0005 and `git diff --check` passed unchanged/clean respectively.

The original PB-13 branch/HEAD, all 44 modified/untracked files and staged/unstaged
diffs are unchanged. PB-14's branch/HEAD/clean state and four plan/audit artifacts
also match their preservation fingerprints. The separate PB-14 plan was not
edited. Only this extension worktree contains feature changes; nothing is staged,
committed, pushed or merged. No blocking failure was found by these developer
checks; independent focused review is still required before acceptance.

## PB-14 and qualifications

The [PB-14 plan delta](PB-14-ifadminstatus-plan-delta.md) records the nullable
projection/new revision assumptions without editing the separate PB-14 worktree.
PB-13's unapproved files remain untouched. This extension adds no APIs, frontend,
hardware discovery, speed/error/discard metrics, physical port mapping, topology,
alert rules, SNMP SET or PB-15 retention.

Independent focused review is required before acceptance. PB-11 remains qualified
MVP work with real SNMP-agent acceptance absent and its timing/identity/vault/
filesystem assumptions retained. Syslog live secondary-address/LAN/appliance
testing remains pending. Preserve all T08 qualifications: 35/36 official
performance passes, unresolved Arch p95 293.910 ms >250 ms, pending HTTPS/browser
acceptance, conditional/open Gate A, P1-EX-WIN-NOSWAP-01 and P1/P4/P5/platform
limits. Prior forced-lock evidence is unchanged. No T08 performance campaign,
host network/firewall changes or production-readiness claim is part of this work.
