# PB-14 P2 timestamp range fix — review candidate

Local branch `codex/pb14-backend-implementation`, HEAD/base
`ae66a16f578089fda6a460e67b8f7b3a1c5affd5`. No commit, push or PR.
Only P2 is addressed. The performance campaign remains suspended for review.

## Fix

The shared read projection now rejects required UTC timestamps unless their
Python type is exactly int and their value is 0..9223372036854775807. It raises
the existing storage_unavailable error, mapped to the generic HTTP 503 body
`{"detail":"service_unavailable"}`. Nothing is streamed or serialized before
all required projections succeed. Existing request validation stays 422.

| Timestamp | Validation point |
| --- | --- |
| read_at_us | The authorization clock callback inside the pinned read snapshot, before session predicates. |
| latest/successful collection.collected_at | Before age/skew calculations and when projecting collection records. |
| sample.collected_at | History/detail record projection and the inventory's joined sample projection. |
| latest_applied_at_us | Before age/skew comparison; existing NULL remains valid. |
| device.deleted_at | Shared device projection and the nested Syslog device projection; existing NULL remains valid. |
| interface.retired_at | Shared interface projection for inventory/detail/history; existing NULL remains valid. |
| received_at | Syslog list/detail event projection. |
| Window/cursor timestamps | Existing application/HTTP validation, 422 for invalid input; emitted time cursors come from validated emitted records. |

Protocol uptime ticks and configured polling intervals are durations/counters,
not UTC timestamps; their existing constraints and semantics are unchanged.
Since read time and each age operand are nonnegative signed-int64 values,
successful age subtraction cannot exceed signed int64. Valid future observations
still yield null age and clock_skew=true; equality yields zero age and no skew.
Malformed values are never converted to null/zero or silently skipped.

T07 permits signed legacy timestamps. PB-14's declared nonnegative time windows
exclude negative collection/sample/event timestamps by their SQL predicates;
the feature does not promise retrieval of all signed legacy times. A selected
detail/latest record, or necessary nested metadata, outside the API's time domain
causes 503. No stored data, schema, index, numeric/payload/work guard, query bound,
collector, auth policy, cancellation behavior or frontend is changed.

## Verification

See `PB-14-P2-verification.json`, `PB-14-P2-source-manifest.json` and the P2 evidence
files. The exact P2 diff is captured against the pre-fix local files rather than
confusing it with the entire uncommitted PB-14 implementation against Git HEAD.

New tests use the actual migrated 0006 schema, FK enforcement on and
ignore_check_constraints off. They reproduce Syslog received_at=-1 and SNMP
collected_at=-9223372036854775808 using normal constrained ORM writes, then
require exact generic 503 responses, no partial success, healthy subsequent reads
of independent resources, and identical business rows before/after reads.
Existing session activity writes are not disabled or claimed absent.

Coverage includes negative nested metadata even in later list items, negative
last success beneath a valid latest failure, negative interface samples/apply
time, invalid read clocks, 422 for negative windows, valid 0/MAX boundaries,
equal/older/newer observations, and nonnegative window exclusion of negative rows.
MAX read-time representation is checked without bypassing authentication:
an actual live session at MAX is impossible because its expiry must be greater
than now within the same int64 range. A real authenticated read_at_us=0 is tested.

The new focused timestamp module and existing PB-14 module passed **101 tests
in 45.09 seconds**, warnings as errors, using the existing DELETE-only guard.
Final Windows regression: **1639 passed, 8 intentional WAL skips in 363.90s**,
warnings as errors. All 141 frozen source/test/script/configuration hashes match
after the run. PB-13's 49 protected files/HEAD/branch/diffs and the four planning
artifacts/HEAD/branch/clean status match their preservation baselines. Detailed
commands/results are recorded in the JSON follow-up report. The existing pre-P2
reports/manifests are preserved as history.

The pinned-key strict-host-check Arch SSH connection timed out again; Arch
verification remains pending. The Windows/Arch performance campaigns remain
suspended until this P2-only fix is reviewed; no new performance result or
production-readiness claim is made. Existing T08 and real-agent/LAN qualifications
remain open.
