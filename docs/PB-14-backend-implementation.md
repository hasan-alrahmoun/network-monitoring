# PB-14 stored telemetry read APIs — local review candidate

Base: `ae66a16f578089fda6a460e67b8f7b3a1c5affd5`, verified against GitHub main.
Execution branch: `codex/pb14-backend-implementation`, isolated worktree
`.venv-pb14-implementation`. No commit, push or PR. PB-13 and the separate PB-14
planning worktree are excluded. The ifAdminStatus delta is applied; there is no
new migration, index, dependency, collector or frontend change.

## Public surface

All routes are GET, `READ_BUSINESS` for enabled Viewer/Administrator accounts,
no-store, using existing Host/raw-peer/session boundaries. Authorization is
revalidated in the same deferred transaction as business reads. No vault or
protocol is opened by a read. Existing auth resolution may update session activity;
business reads themselves perform no writes.

| Path | Query / result |
| --- | --- |
| `/devices/{device_id}/snmp` | No query keys; current device metadata, stored configuration intent, latest collection, last successful collection, apply/continuity facts, ages and clock skew. |
| `/devices/{device_id}/snmp/interfaces` | `limit` 1..100 default 100, `after_if_index` default 0; nonretired inventory, one bounded join to last successful collection's samples, summary and next cursor. |
| `/devices/{device_id}/snmp/interfaces/{interface_id}` | No query keys; stable interface including retired epoch, latest sample for that ID. Wrong-device IDs are 404. |
| `/devices/{device_id}/snmp/interfaces/{interface_id}/history` | Required inclusive `from_us/to_us`, <=7-day difference, limit 1..100 default 100, optional paired `after_collected_at/after_id`; samples ascending by time/ID. |
| `/devices/{device_id}/snmp/collections` | Same window/limit/cursor contract; collection outcomes and uptime, no interface expansion. |
| `/syslog-events` | Required inclusive <=24-hour window, limit 1..100 default 50; optional exact canonical IPv4 `source_address`, original `device_id`, `association=any|linked|unlinked`, `severity=0..7|unknown`, `parse_status=SUCCESS|FAILED|UNKNOWN`, paired `before_received_at/before_id`. Newest first by time/ID. |
| `/syslog-events/{event_id}` | No query keys; one event with bounded text and exact base64 bytes when present. |

All filters combine with AND. Device ID plus unlinked is invalid. A nonexistent
device filter is an empty Syslog page; a missing device-scoped resource is 404.
Soft-deleted device history and retired interface details/history remain readable.
Current name/address/deletion metadata is not historical target metadata.

Timestamps and IDs remain JSON integers, matching PB-10. Positive IDs and
nonnegative UTC microseconds are bounded to signed int64. Clients must parse
integer tokens losslessly before JavaScript Number rounding and put canonical
decimal strings in query parameters. Counter64 remains a decimal string.

P2 timestamp policy: all required UTC times read for a response or used for ages
or clock-skew calculations must be actual integers in 0..9223372036854775807.
This includes read_at_us, collected_at in every collection/sample, received_at,
latest_applied_at_us, and nested device.deleted_at/interface.retired_at. NULL
remains allowed only for fields already nullable. An unsupported required value
fails the whole read with generic 503 service_unavailable, before serialization;
no clamping, substitution, row skipping or stored-data repair is performed.
Both operands are validated before age subtraction or skew comparison.

PB-14's nonnegative inclusive time windows explicitly exclude negative stored
collection/sample/event timestamps. They are not an all-time legacy export.
Detail/latest reads, or required metadata attached to an in-window result, fail
with 503 if they need an unsupported timestamp. Invalid request windows/cursors
remain 422 invalid_request. No migration, index or query-window change is made.

Sample fields: `id,device_id,interface_id,collection_id,collected_at,
administrative_status,operational_status,in_octets,out_octets`. Administrative
status is stored 1/2/3/null, independent of operational status and availability.
No fixed supported flag, NOT_COLLECTED reason, carry-forward or invented cause.

For read time R and stored observation T: T<R yields age R-T; equality yields 0;
T>R yields null age and skew; null yields null age without skew. Summary skew is
the OR of future latest-attempt, latest-success and latest-applied timestamps.
Absent configuration yields null SNMP configuration facts rather than invented
defaults. Configuration intent and retained inventory do not certify health.

Each page is its own transactional snapshot. Required windows are inclusive;
cursor comparisons are strict. SNMP uses `(collected_at,id)>cursor`, Syslog uses
`(received_at,id)<cursor`; equal timestamps are resolved by ID. Inventory uses
the unique active device/ifIndex index and `if_index>after_if_index`. Fetch
limit+1, emit <=limit, cursor from last emitted row only if another row exists.
No COUNT, client OFFSET, all-epochs listing, frozen multi-page snapshot or
retention-safe permanent cursor identity is promised.

Next cursors are `{after_if_index}`, `{after_collected_at,after_id}` or
`{before_received_at,before_id}`, otherwise null. Preserve the original filters
and window on continuation; restart without a cursor when changing them.

## Schema, bounds, cancellation and errors

SNMP reads require revision 0006; Syslog reads accept 0005/0006. Older supported
startup modes are unchanged; unavailable new schemas return safe 503 after
authorization. Revision lookup pins the SQLite snapshot before authorization
clock sampling. This avoids concurrent session activity appearing spuriously
future between clock sampling and the first SELECT; auth policy is unchanged.
A deterministic writer/read race test and real concurrent HTTP diagnostic cover
this ordering.

The four-read admission is shared across all seven routes and uses the existing
32-job executor. No added waiting queue. Native work is shielded from HTTP
cancellation; failed submission releases admission, cancellation after submission
retains it through native completion/rollback. Existing shutdown drains native
executor work before disposing the engine.

One monotonic budget starts in the native callable before connection setup.
Connection/lock waits, authorization and all SELECTs count in elapsed time.
The read transaction's progress handler checks every 1000 VM instructions;
one million instructions or 250ms causes rollback and generic 503. Boundary
checks cover time spent without progress callbacks. The handler is cleared in
finally. This is cooperative, not a hard HTTP deadline: existing 5000ms SQLite
busy waiting can finish before over-budget work is detected. JSON serialization
and network transmission occur after the transaction closes and are measured
outside that SQLite budget.

Unknown/duplicate query keys, malformed/noncanonical numbers, bad cursor pairs,
invalid enums/IPv4 and excessive windows return 422 invalid_request. Resource
misses return 404 not_found; authentication/authorization uses existing 401/403.
Schema/DB/admission/work failures return 503 service_unavailable with no native
exception or private data. JSON body overflow returns the same safe 503 before
any success body is sent; never partial JSON or silent page shortening.

SQL byte projections precede Python materialization and preserve valid UTF-8
boundaries and explicit truncation flags. Names <=512 bytes, interface descriptions
<=1024, source labels <=64. Syslog list hostname <=128 and each preview <=256;
detail hostname <=512 and each text <=8192. Lists never load raw blobs. Detail
reads blob length and at most 2049 bytes, rejects nonconforming blobs, and returns
every present valid 1..2048-byte blob in full. Legacy raw bytes remain null; legacy
text has no schema length guarantee and may be explicitly truncated. No reparsing.

Actual compact Starlette UTF-8 JSON is checked against 1MiB lists / 128KiB detail.
Conservative 100-row upper bounds (including maximal integer tokens, field names,
escaping and nonnull cursors): inventory 663633 bytes, samples 38816, collections
18503, Syslog 781792; Syslog detail 108122. These are conservative bounds, not
claims that all independent maxima are attainable together. Real HTTP tests seed
long legacy control text and exercise every list and detail cap. Any new field
requires recalculating these bounds.

## Verification and measurement status

Historical pre-P2 frozen Windows results (Python 3.14.3 / SQLite 3.50.4, warnings as errors):
**58 PB-14 focused tests passed in 31.73s**; final full regression
**1596 passed, 8 intentional WAL skips in 331.33s**. All 140 frozen source/test/
script/configuration hashes remain unchanged after the final run. Pinned imports,
pip check, Uvicorn startup/health/shutdown and diff whitespace checks passed.
Preservation checks match all 49 current protected PB-13 files, its branch/HEAD
and staged/unstaged diffs, plus all four planning artifacts and clean plan branch.
The P2-only follow-up and its new source manifest/results are recorded separately
in [PB-14-P2-timestamp-fix.md](PB-14-P2-timestamp-fix.md); the pre-P2 evidence and
manifest above remain historical and are not represented as hashes of the fix.

See `PB-14-verification.json`, `pb14-evidence/` and
`scripts/check_pb14_reads.py`. All data is disposable/synthetic. No real-agent,
LAN, deployed HTTPS or production-readiness claim is made. Windows diagnostic
uses real loopback Uvicorn HTTP, one million Syslog rows (100000 in the 24-hour
window), 100 devices, 4000 interfaces, 10001 SNMP collections including a
10000-failure tail, and 256 metric samples. Each of ten sequential scenarios
has 100 measured requests plus one excluded warm request; a separate phase
executes 100 requests with four clients in flight. This is not the full
seven-day 60-second metric volume or the proposed long-duration campaign.
The diagnostic is unpaced/closed-loop, not the proposed nominal 5 requests/s
profile; concurrent regression execution also adds uncalibrated host load.
Its timings cannot certify or falsify the nominal deployment SLA by themselves.

Initial concurrency exposed 11/100 false 403 responses; snapshot ordering was
corrected with a deterministic regression. The subsequent diagnostic has
100/100 concurrent HTTP 200 responses. During simultaneous Windows regression
CPU/I/O load, the legal nonexistent-source Syslog query returned 1/100 HTTP 503
(1%, above the proposed 0.1% ceiling), HTTP p95 118.084ms and native p95 45.532ms.
Its plan uses ix_syslog_messages_received_at plus residual source filtering,
and a device primary-key left join. Native p95 is not the maximum; the report
does not assert whether the single failure was VM-count or elapsed-time bound.
No query index or budget was changed to hide this result.

Acceptance remains open: first distinguish host-load sensitivity from the
normal deployment profile using repeated isolated/loaded diagnostic runs with
per-request maximum and abort-cause instrumentation outside public responses.
Then review the measured access path; a source/time index is only a candidate
for separate approval, with insertion/space/migration costs assessed. Do not
change limits, indexes or migrations in this increment. The 3x30-minute,
5-minute warmup, 5 requests/s campaign, 20 events/s ingestion, cold-cache phase,
full SNMP metric volume and Arch run are pending review/environment availability.
The existing p95 targets remain native <=200ms and loopback HTTP <=500ms, with
<=0.1% 503 and zero legal-payload failures; no claim of passing them is made.

Arch's pinned SSH target 192.168.137.133:22 timed out; WSL is not installed.
No Arch PB-14 result is inferred from historical evidence. T08 Gate A remains
conditional/open with its existing timing/TLS/platform qualifications; real SNMP
and Syslog LAN/secondary-address/appliance acceptance remains outstanding.

## Reproduction

Use the existing pinned development environment, from this isolated worktree.
Set `PYTHONPATH=src` and `PYTEST_ADDOPTS=-p no:cacheprovider`, with a fresh private
temporary root for each run. The repository conftest keeps the DELETE-only guard
active, including when using pytest directly.

```text
python -W error -m pytest tests/test_telemetry_reads.py -q --basetemp=.venv-new-focused
python -W error scripts/check_t07.py
python scripts/check_dev_dependencies.py
python -m pip check
python scripts/check_startup.py
python -W error scripts/check_pb14_reads.py --directory .venv-new-measurement --events 1000000 --requests 100
```

The measurement helper refuses to overwrite an existing database; explicit
`--reuse-disposable` permits repeating its diagnostic against the same fixture
after verifying the row count. Do not point it at an operational database.
It starts and stops its own loopback server; no service or persistent deployment
is installed. Its reported native time includes authorization and connection
work; HTTP time includes existing auth activity and full body receipt. The
diagnostic instruments repositories only in the private helper, not production.
All eight intentional WAL skips remain mandatory; no WAL benchmark is approved.
