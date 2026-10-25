# PB-12 operational UDP Syslog

PB-12, P0, Sprint 3, UC-08 implements reception, best-effort RFC3164 parsing and
durable storage. Approved authority: the user-uploaded 25 October 2026 decision
memo `dfbgdnhm.txt`, including its English implementation instructions, SHA-256
`be102dcd91f4c105c875c0d85ed1e88975229baa613aa59f38e79662b57807f9`.
Work began from clean main `4eaa7da2d791b42dfe9a9aaa603b39bdf1889ee2` on local branch
`codex/pb12-operational-syslog`. No historical migration was edited.

## Operation

Apply migration `0005` explicitly using the existing offline maintenance procedure
(`python -m alembic -x database=PATH upgrade head`). Startup never migrates.
Set `NM_SYSLOG_ENABLED=true` in the supported single-worker launcher to enable;
the default is disabled. Enabled defaults are `NM_SYSLOG_BIND=127.0.0.1` and
`NM_SYSLOG_PORT=5514`. Operational ports are 1–65535. Ephemeral port 0 exists
only as a private test injection. Bind must be an explicit assigned local unicast
IPv4 address. Address/netmask pairs are read through Windows IP Helper or Linux
libc `getifaddrs()` (including secondary IPv4 addresses on the same interface);
wildcard, multicast, limited/directed broadcast and nonlocal binds fail startup.
No DNS, socket reuse, privilege elevation or firewall changes are used.

Unknown sources are accepted. Device registration supplies an association, never
authentication: UDP source IPv4 and sender hostname do not establish identity.
UDP is lossy and unauthenticated; LAN or real appliance compatibility has not
been established by loopback tests. Sender-supplied content can contain sensitive
data and remains subject to existing database/directory/backup permissions.

Datagrams of 1–2048 bytes retain exact bytes, UTF-8 replacement-decoded text and
UTC Unix microsecond receipt time captured immediately after socket receipt.
The receive buffer is 65535 bytes; empty and oversized datagrams are rejected
without accepting a prefix. Available parsed fields survive malformed input.
Invalid UTF-8 or other parse issues produce `FAILED`; valid input produces
`SUCCESS`. Existing rows become `UNKNOWN` with NULL bytes, without reparsing.
Migration 0005 adds only `parse_status` and nullable constrained `raw_bytes`.

The single async producer enqueues without waiting for storage. A 256-message
queue drops newest on overflow, with no pending puts, callback bridge or spool.
One consumer owns at most 32 messages, flushing on batch full or 100 ms measured
from the oldest member's receipt, with a fixed deadline. There is at most one
outstanding native Syslog DB job. These are initial bounds, not measured capacity.
Each atomic batch uses the shared 32-job DatabaseExecutor, existing fair writer
admission and short BEGIN IMMEDIATE transaction. DELETE/FULL/FK ON/NullPool and
5000 ms busy timeout remain intact. Executor/writer/storage failure discards the
batch only after its result is known, with rollback and no retry. A later commit
clears current degraded persistence status; cumulative counters remain.

Association is resolved inside the insert transaction against nondeleted devices,
including polling-disabled devices, by observed source IPv4 only. Queued events
use the registration mapping at persistence time. Unknown sources stay NULL.
Hostname never matches, devices are never created, and saved links are never
rewritten after address edits, deletion or reuse. Existing IDs and restrictive
foreign keys remain intact.

## Lifecycle and private status

Syslog accepts revisions 0005 and 0006; its persistence schema is unchanged by
the [PB-11 ifAdminStatus extension](PB-11-ifadminstatus-extension.md). Auth-only
modes retain 0002–0006, ICMP 0003–0006, and the updated SNMP writer requires 0006.
Original PB-12 verification below used 0005 and predates that extension.
The separate database-scoped
`.syslog-owner.lock` follows the existing cross-process lease pattern, independently
of `.icmp-owner.lock`. Duplicate owners fail even on different ports. Lock files
are not unlinked. Configuration/schema/ownership/bind failures abort enabled
startup with fixed safe diagnostics and cleanup.

The private `auth_runtime.syslog.status` snapshot reports state, queued/held/
in-flight gauges, a fixed failure reason and separate received, size_rejected,
accepted, malformed, queue_dropped, persistence_failed, shutdown_dropped and
committed counters. Malformed is a subset of accepted; committed increments only
after commit. Overflow and kernel/network loss differ: the application cannot
measure datagrams it never received. Diagnostics are fixed, rate-limited to one
per minute per receiver and omit payloads, SQL parameters and exception text.

Terminal receiver/consumer failure closes the Syslog pipeline and requires explicit
restart. Storage failures leave reception alive. Syslog is outside
MonitoringGroup.failed and never generates alerts or changes ICMP/SNMP state.
Shared database outage/contention can still affect every client; absolute latency
isolation is not claimed. Public `/health` behavior is unchanged and does not
attest to Syslog health. There is no new HTTP endpoint.

All protocol admissions close before drainage. Syslog cancels pending receive,
closes its socket, joins the producer and flushes partial batches immediately.
Five seconds from admission closure is the queue-submission budget: unsubmitted
queued/held messages at expiry are counted as shutdown drops. Already-submitted
native work is awaited to its real result, even after caller cancellation and
even beyond five seconds. Only then is ownership released, followed by shared
executor shutdown and engine disposal. Five seconds is **not** a total shutdown
guarantee; writer admission and SQLite waits can extend native completion.

## Verification

`scripts/check_pb12_syslog.py` is a private disposable-database acceptance harness:
100 numbered real loopback UDP messages must all be received and committed within
10 seconds. It restarts the receiver/engine, checks exact content/bytes/source/
UTC metadata, integrity_check=ok and zero foreign_key_check violations. It does
not use receipt-only counters as storage evidence.

Focused tests cover packet bounds, malformed recovery, legacy migration,
association/address reuse, rollback, real queue/executor/writer saturation,
locked storage recovery, cross-process ownership/crash release, startup cleanup,
fixed flush timing, terminal workers and cancellation during native persistence.
Isolation tests retain meaningful ICMP DOWN/open-alert state and SNMP history/
inventory, and verify both schedulers continue during Syslog failure.

Original implementation verification at `bd63ecc` on 25 October 2026 is recorded in
[PB-12-verification.json](PB-12-verification.json), including command output and
130 matching SHA-256 source hashes (zero mismatches). The manifest covers runtime
source, tests, scripts, migrations and five runtime/build configuration files;
documentation is excluded. Both platforms checked unchanged source before/after.

| Platform | Runtime | Focused | WAL-safe full suite | 100 UDP receive + commit |
| --- | --- | --- | --- | --- |
| Windows 11 | Python 3.14.3 / SQLite 3.50.4 | 34 passed | 1479 passed, 8 intentional skips; 316.93 s | 1.427623 s |
| Arch Linux 7.0.12-arch1-1, glibc 2.43 | Python 3.14.5 / SQLite 3.53.2 | 34 passed | 1479 passed, 8 intentional skips; 342.96 s | 0.251795 s |

All suites ran with warnings as errors. Both real UDP harness runs reported sent,
received, accepted and committed =100; size rejection, malformed, queue drop,
persistence failure and shutdown drop =0. After receiver/engine restart, exact
bytes/text/content, source IPv4 and UTC metadata matched; integrity_check was
`ok`, with zero foreign_key_check violations. Startup/health/shutdown and pinned
development dependency checks also passed on both platforms. These are local
developer-run checks, without an independent review or LAN/appliance claim.

The first Arch full run had 1478 passes and one runner-environment failure:
inherited `--basetemp` prevented the nested WAL-safety test from starting. No WAL
request executed. Using `PYTEST_DEBUG_TEMPROOT` corrected the runner; the final
full suite passed, including that test. A pre-final Windows pass was superseded
after tightening stopping status and checking the deadline at executor admission.
The evidence records both superseded runs. Intentional saturation/failure tests
induce and check losses; their counters are separate from the loss-free NFR runs.

The established `scripts/check_t07.py` runner excludes eight intentional WAL cases.
No unsafe WAL case or T08 performance sweep was run.

## Focused P2 correction: Linux secondary IPv4 admission

Independent review of `bd63eccfbcb4b489f828b6ebf11ad7df8e2ea49c` found that the
Linux `if_nameindex()`/`SIOCGIFADDR` path returned only one IPv4 address per
interface, rejecting legitimate explicitly configured secondary addresses.
The correction uses libc's established
[getifaddrs/freeifaddrs API](https://man7.org/linux/man-pages/man3/getifaddrs.3.html)
through standard-library ctypes. It walks all returned entries, selects IPv4
entries with an IPv4 netmask, copies each address with its own netmask, and frees
the native list in `finally`, including on conversion failure. There is no shell
output parsing, new dependency, DNS lookup or network-configuration mutation.

Windows IP Helper enumeration and the common per-address host/broadcast test
remain. An explicit unspecified/multicast/reserved/limited-broadcast guard also
matches the existing operational settings policy. `/31` and `/32` retain their
no-directed-broadcast handling. Missing/non-IPv4 address or netmask entries cannot
authorize a bind. A later socket bind failure still closes the socket and
releases the dedicated database ownership lease through existing startup cleanup.

`tests/test_syslog_interfaces.py` adds deterministic same-interface primary and
secondary entries, exact distinct-mask pairing, network/directed-broadcast and
unassigned rejection, wildcard/multicast/limited-broadcast rejection, loopback,
`/31`/`/32`, missing/non-IPv4 entries, native enumeration failure, native-list
cleanup after conversion failure, mocked Windows IP Helper rows and actual
occupied-port cleanup after successful address validation.

Only interface validation, its regressions, this report and verification evidence
are in the correction. Syslog ingestion/parsing, queue/batch/overflow counters,
database transactions/migrations, association/history, ownership/lifecycle and
ICMP/SNMP/alert isolation implementations are unchanged. Default-disabled and
loopback-only defaults, unknown-source admission and public health policy remain.
The original verification above is retained as historical developer evidence.

Correction verification on 25 October 2026, with warnings treated as errors:

| Platform | Focused Syslog tests | WAL-safe full suite | 100 UDP receive + commit |
| --- | --- | --- | --- |
| Windows 11 / Python 3.14.3 / SQLite 3.50.4 | **56 passed**, 22.38 s | **1501 passed, 8 intentional WAL skips**, 290.55 s | **1.438088 s** |
| Arch Linux 7.0.12 / Python 3.14.5 / SQLite 3.53.2 | **56 passed**, 14.80 s | **1501 passed, 8 intentional WAL skips**, 355.41 s | **0.266638 s** |

Both real UDP runs stored all 100 numbered messages with zero size rejection,
malformed input, queue drops, persistence failures or shutdown drops; exact
bytes/text/content/source/UTC metadata, restart durability, integrity `ok` and
zero FK violations passed. Startup/health/shutdown and pinned dependency checks
passed. All **131 runtime/test/configuration hashes match** between platforms
and were unchanged before/after verification and locally after evidence assembly.
The correction changes one existing manifest source file and adds one test file;
all other original source hashes remain identical to the reviewed implementation.
Detailed command outputs and the new manifest are under
`linux_secondary_ipv4_correction` in [PB-12-verification.json](PB-12-verification.json).
The native Linux path was exercised on the actual Arch VM, while secondary
address scenarios use deterministic native-list fixtures. No IP address, network
interface or firewall was modified; these tests do not establish LAN/appliance
compatibility or remove UDP's delivery/identity limitations.

### Completed independent focused re-review

Focused re-review at unchanged correction head
`70f8acad42e7d32e604dd0c693b53b7dcb483a00` found the Linux secondary-IPv4 P2 defect
resolved, with no new blocking findings. The reviewer checked Linux native ABI
layouts, all-entry traversal and address/netmask pairing, `finally` list cleanup,
negative bind policy and occupied-port socket/ownership cleanup.
`tests/test_syslog_interfaces.py` independently passed **22 tests in 0.46 s**,
with warnings as errors; all **131 source hashes matched** and whitespace checks
passed. The reviewer did not rerun either full suite or the Arch acceptance run.

The 1479/8 results above describe the original implementation. The 1501/8 full
results and 100-message timings in the correction table are subsequent developer
verification of the corrected runtime/test snapshot. The 22-test result is the
independent focused re-review, not an independent full-regression certification.
Secondary-address scenarios remain deterministic fixtures; live secondary-address
and LAN/appliance validation remain pending. The follow-up publication commit
updates only documentation/evidence; the reviewed runtime/test source is unchanged.
This supports qualified PB-12 review with the limitations below. PR publication
does not authorize automatic merging or establish production readiness.

## Remaining project work and qualifications

PB-14 owns authenticated retrieval/UI, including malformed/unassociated events;
PB-15 owns retention. No retrieval API, UI, retention, TCP/TLS, RFC5424 expansion,
automatic Syslog alerts, third-party dependency or authentication/proxy changes
are included.

PB-11 remains qualified MVP closure; real SNMP-agent verification is still absent.
T08 stays conditional/open: 35/36 recorded performance passes, Arch p95
293.910 ms >250 ms, HTTPS/browser acceptance pending, and existing P1/P4/P5 and
platform qualifications retained. Prior forced-lock evidence remains unchanged.
No HTTPS/browser/CA/firewall tools were installed. This does not establish
production readiness.
