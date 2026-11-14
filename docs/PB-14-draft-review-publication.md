# PB-14 Draft architectural review publication

This publication packages the complete previously uncommitted PB-14 backend
snapshot on `codex/pb14-backend-implementation`, parent/latest-main
`ae66a16f578089fda6a460e67b8f7b3a1c5affd5`. User authorized local commit,
push and a Draft PR after preliminary approval of the source/time index.
This record supersedes publication/status wording in historical reports; it
does not rewrite those reports, manifests, measurements or acceptance decisions.

## Scope and provenance

Authenticated stored SNMP summary, inventory, interface detail, history and
collection reads; Syslog event list/detail with original device association and
bounded stored bytes/text. Existing alert list/detail/acknowledgement APIs are
reused unchanged; no duplicate alert API or lifecycle is introduced. Existing
READ_BUSINESS RBAC, transaction-local reauthorization, no-store responses,
strict keyset pagination and capped windows/pages/JSON remain. Four active reads
share the existing 32-job executor; the original cooperative 250ms/1M-instruction
read guard, admission, scheduling and authorization policies are unchanged.

Revision 0007 follows 0006 and adds only nonunique
`ix_syslog_messages_source_time(source_address, received_at)`; metadata and
revision gates agree. Downgrade drops only the index, preserving rows and IDs,
leaving freed pages available for reuse without shrinking the file. Existing
migrations 0001?0006 are byte-for-byte unchanged. Startup does not migrate;
use the established stopped/drained, backed-up offline migration procedure.
No frontend, PB-15, retention, additional SNMP feature or dependency changes.

All 146 reviewed runtime/test/script hashes and the reviewed README hash
matched before publication, including the index fix and explicit connection
cleanup. No unexplained source change was found. Existing PB-13 files/branch/
HEAD/diffs and all four planning artifacts were checked against preserved
references. All three other worktrees were additionally captured for a final
post-publication content/branch/HEAD/staging comparison.

## Developer verification

- Current focused suite: Windows 591 passed; Arch 591 passed, warnings as errors
  and the existing DELETE-only/WAL-denying pytest guard active. Historical broader
  suite results are qualified by their own earlier manifests, not this final tree.
- Final publication safety run: 104 passed in 41.70s (read APIs, timestamps,
  migration lifecycle, keyset ties, RBAC and guard behavior); no source changed.
- Four bounded full-volume baseline/indexed phases, two platforms: actual UDP
  receiver/parser/persistence at 20 events/s alongside 5 HTTP reads/s for 60s.
  All 4,796 events committed, zero drops/write failures; all 1,200 reads HTTP 200.
  Full integrity=ok and zero FK violations for every disposable copy.
- Index storage: +27,987,968 bytes (26.69 MiB) per million fixture events.
  Upgrade/downgrade Windows 1.042/0.043s, Arch 2.415/0.478s; ordered historical
  Syslog digests identical through upgrade/downgrade/re-upgrade.
- Arch advised-cache absent-source SQL: 669.178 to 5.439ms; approximately 500,000
  to fewer than 1,000 SQLite instructions. Cache advice is not controlled OS-cold
  state and these SQL completion timings are not guarded HTTP acceptance.
- Windows short-run HTTP p95 increased 35.312 to 49.123ms; native read p95 fell
  26.624 to 17.475ms. Arch HTTP p95 68.987 to 57.260ms. First-sample outliers,
  cache-order caveats and fair per-query cache comparisons are retained in the
  source-index report and verification JSON.

## Independent focused review (separate from developer runs)

The independent AI-agent review of the index migration/metadata/gates,
pagination/data safety, evidence and diagnostic cleanup found no blocking
findings and independently ran two new tests (2 passed in 1.80s). Its P3 raw
SQLite connection-cleanup finding was corrected with explicit closing; follow-up
confirmed resolved, with 84 Windows and 86 Arch probe connections closed and
identical digests. This was not an independent full PB-14 audit or an independent
rerun of either full suite or either performance campaign. This Draft PR requests
the broader GitHub architectural review.

## Open qualifications and publication concerns

- Original Windows requests windows-r1-syslog20-8841 and -8875 remain unexplained.
  Inventory 1/693 = 0.144300% exceeded the unchanged 0.1% per-repetition limit.
  Passing short replays do not resolve the exception; pooled rates do not erase it.
- Sustained performance acceptance of the final revision-0007 snapshot and Arch
  cold-start HTTP confirmation remain pending. No full six-round/platform campaign
  was repeated for publication. Thresholds remain native p95 <=200ms, HTTP p95
  <=500ms and 503 <=0.1%; the 250ms cooperative guard is unchanged.
- T08 Gate A remains conditional/open: prior 35/36 results, Arch p95 293.910ms
  >250ms, HTTPS/browser and P1/P4/P5/platform qualifications remain. Real SNMP-agent
  and Syslog LAN/secondary-address/appliance validation remain pending.
- Historical reports intentionally retain then-current 'no commit/PR', old schema,
  pending-platform and suspended-campaign statements. Read this publication record
  and the source-index report for the latest qualified status.
- Eight historical evidence logs are UTF-16 and intentionally preserved; GitHub
  may display them as binary. Evidence contains synthetic fixtures/local test
  paths, not a deployment configuration. Credential-pattern scanning found no
  private keys or recognized access-token formats; that is not a guarantee that
  arbitrary secrets can be detected automatically.
- The archived `docs/pb14-evidence/p2-only.patch` retains unified-diff blank-context
  markers which trigger Git's generic trailing-whitespace check when the patch
  itself is added as a file. The staged check excluding that historical artifact
  is clean; the original evidence bytes are preserved rather than reformatted.
- Several diagnostic scripts depend on the retained private, ignored
  `.venv-pb14-campaign` harness and local control artifacts. They are evidence
  tooling, not a standalone clean-checkout reproduction bundle. Disposable data,
  private orchestration, local environments and unrelated worktrees are excluded.
- The index costs disk/write work and needs migration space and write access;
  measured build times and 60s ingestion tests are not capacity guarantees.

No production-readiness or full acceptance claim. Keep this PR Draft; do not merge.

## Exact full PB-14 publication inventory ? 53 files

- `README.md`
- `docs/PB-14-P2-performance-review.md`
- `docs/PB-14-P2-source-manifest.json`
- `docs/PB-14-P2-targeted-diagnostics.md`
- `docs/PB-14-P2-timestamp-fix.md`
- `docs/PB-14-P2-verification.json`
- `docs/PB-14-backend-implementation.md`
- `docs/PB-14-draft-review-publication.md`
- `docs/PB-14-preservation-after.json`
- `docs/PB-14-preservation-before.json`
- `docs/PB-14-source-index-implementation.md`
- `docs/PB-14-source-index-verification.json`
- `docs/PB-14-source-manifest.json`
- `docs/PB-14-verification.json`
- `docs/pb14-evidence/p2-only.patch`
- `docs/pb14-evidence/windows-before-snapshot-fix.json`
- `docs/pb14-evidence/windows-integration-before-snapshot-fix.log`
- `docs/pb14-evidence/windows-loaded-diagnostic.json`
- `docs/pb14-evidence/windows-loaded-diagnostic.log`
- `docs/pb14-evidence/windows-p2-focused.log`
- `docs/pb14-evidence/windows-p2-regression.log`
- `docs/pb14-evidence/windows-pb14-focused.log`
- `docs/pb14-evidence/windows-regression-before-final-freeze.log`
- `docs/pb14-evidence/windows-regression-final.log`
- `docs/pb14-evidence/windows-snapshot-focused.log`
- `migrations/versions/0007_syslog_source_time.py`
- `scripts/check_pb14_diagnostic_regressions.py`
- `scripts/check_pb14_reads.py`
- `scripts/check_pb14_source_index.py`
- `scripts/diagnose_pb14_arch_cold.py`
- `scripts/diagnose_pb14_indexes.py`
- `scripts/diagnose_pb14_windows.py`
- `scripts/summarize_pb14_diagnostics.py`
- `src/network_monitoring/application/telemetry_reads.py`
- `src/network_monitoring/infrastructure/auth/maintenance.py`
- `src/network_monitoring/infrastructure/auth/runtime.py`
- `src/network_monitoring/infrastructure/persistence/models.py`
- `src/network_monitoring/infrastructure/persistence/snmp_reads.py`
- `src/network_monitoring/infrastructure/persistence/syslog.py`
- `src/network_monitoring/infrastructure/persistence/syslog_reads.py`
- `src/network_monitoring/infrastructure/persistence/telemetry_reads.py`
- `src/network_monitoring/main.py`
- `src/network_monitoring/presentation/auth.py`
- `src/network_monitoring/presentation/snmp.py`
- `src/network_monitoring/presentation/syslog.py`
- `src/network_monitoring/presentation/telemetry_reads.py`
- `tests/test_http_auth.py`
- `tests/test_operational_syslog.py`
- `tests/test_snmp_administrative_status.py`
- `tests/test_snmp_monitoring.py`
- `tests/test_syslog_source_index.py`
- `tests/test_telemetry_read_timestamps.py`
- `tests/test_telemetry_reads.py`

Canonical reviewed 146-file SHA-256 map digest: `717696051a5f51e73305dfec7cd73ef86bc25e36482bccf757e5fe6c3758578a`. The committed Git tree normalizes line endings according to existing repository settings; historical manifests retain their original measured Windows byte hashes. The publication record itself is a documentation-only addition after source review.
