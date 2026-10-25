# PB-11: operational SNMP contracts

Baseline: `ea808197cb348f9cdec1624fd1e1d381a947e7e4`.
Branch: `codex/pb11-operational-snmp`.
Status: implemented; original verification and PR #13 correction evidence below.

Later extension: [ifAdminStatus samples and migration 0006](PB-11-ifadminstatus-extension.md).
The report below retains the original OID, migration and verification evidence;
the extension report records the new nullable field, compatibility gates, tests
and retained qualifications. Updated SNMP monitoring requires explicit 0006.

## Authority and conflicts

The owner retains the full plan, including SNMP and later Syslog, and approves
an encrypted local external vault and bounded automatic interface discovery.
The local preflight audit was read alongside T04, T10, T11 and the existing
collection/interface/metric schema. Original attachment hashes recorded there:
planning/architecture `5848622a877d23ce538f333bb0be8f572d1a8fe8d264dd379369b86c190bc867`,
use cases `6f88035237cf2ba7cdffac4200d65e5417fcc96f51fb840b4ee495121f215477`,
amendments `fefed1f6969aabf624596d2d813c4ed85c2bffc302210c2512586649e54418ad`.
These are source provenance from the audit, not newly verified attachment hashes.

T04 is a GET-only feasibility adapter, not an operational discovery worker.
Its six-second single-PDU budget does not bound a complete inventory. T10's
reference-only intent becomes resolvable only when the new runtime is enabled;
null references remain valid configuration but fail closed at collection time.
The existing DELETE/FULL policy supersedes the original WAL recommendation.
No changes to ICMP outcomes, counters or alert evaluation are authorized.

## Vault lifecycle

Use an established authenticated-encryption implementation, never custom crypto.
The owner explicitly approved adding `cryptography`. Version **50.0.2** is
pinned in runtime declarations and the development lock; its published wheels
support standard CPython 3.14 on Windows and Linux. Existing cffi/pycparser pins
remain unchanged. Use its established **Fernet** authenticated-encryption recipe.
No fallback to plaintext or authentication/SSH keys. Package provenance:
https://pypi.org/project/cryptography/50.0.2/.

The vault is a bounded encrypted file outside the repository and SQLite, in a
private operator-owned directory. The dedicated random startup key is supplied
privately, separately from that file, and never stored in the database, source,
command arguments, logs, HTTP responses or acceptance evidence. Private OS file
permissions are an operator prerequisite; provisioning must not change global
trust, firewall or operating-system policy.

An authorized local operator provisions, rotates and revokes offline only:
stop the complete monitoring service, wait for worker/persistence drainage and
ownership release, atomically replace the encrypted vault, then restart with
the matching private key. No online reload or secret HTTP API exists. Rotation
keeps the opaque reference but replaces its secret; revocation removes its
mapping. Runtime checks reject currently changed/missing ciphertext when they
observe it. Changes while running are unsupported; the offline lifecycle is
essential. The hash comparison is not latched: restoring byte-identical ciphertext
can pass later checks. No general online change-and-restore/revocation guarantee
is provided. Detected changes must stop admission and reject pending work.
Startup decrypts and validates the complete bounded schema before admission;
malformed files, authentication failure, invalid references and missing mappings
produce only fixed safe diagnostics. No packet is sent with substitute secrets.

References are exactly `snmp-ref:` plus a canonical lowercase hyphenated UUID.
Communities are nonempty UTF-8, at most 255 bytes, excluded from object repr.
Only the intended child receives a community through private stdin; sanitized
worker environments exclude startup keys and unrelated application secrets.
Never emit child stderr, raw exceptions, packets or secret-containing results.
Descriptions must undergo existing literal secret redaction before persistence.
SNMPv2c remains cleartext on the authorized management network; encryption at
rest does not imply memory protection or authenticated agent identity.

## Discovery and historical identity

Read-only v2c, fixed numeric OIDs only. Walk only the `ifIndex` subtree
`1.3.6.1.2.1.2.2.1.1` with GETNEXT; validate strictly increasing complete instance
OIDs, Integer32 index values equal to their OID suffix, no repeats or escapes.
A valid end-of-subtree/end-of-MIB establishes completeness. Bound the walk to
256 interfaces plus one terminator request, metric GETs to batches of eight
interfaces, descriptions to 1024 UTF-8 bytes each and the entire worker envelope
to 1 MiB. Reject malformed responses. Exhausted limits/deadlines and traversal
errors cannot establish disappearance. Do not retire or reconcile inventory on
partial/errored discovery. Fetch only uptime, description, operational status
and HC input/output counters; unsupported measurements remain null.

Historical identity is an observation epoch, not proof of physical identity.
Reuse an active ID only after consecutive complete valid inventories, known
nondecreasing uptime consistent with elapsed wall time, and unchanged unique
nonempty description at the same index. Never match solely by index. Reindexing,
duplicate/missing/changed descriptions, missing uptime, uptime decrease/wrap,
configuration/address change, ownership change or an intervening incomplete
collection breaks continuity. A subsequent complete inventory starts new IDs
for ambiguous rows and retires superseded rows atomically. Never transfer old
metrics to replacement IDs. Even unique descriptions are mutable and cannot
prove physical sameness; this policy deliberately favors separate histories.
No cross-index merge is justified by the approved OID set.

## Scheduling, fencing and schema invariants

Initially five simultaneous SNMP jobs, independently scheduled from persisted
SNMP intervals (initial configuration intent 60 seconds). No overlapping SNMP
jobs per device, unbounded queue, catch-up burst or device-count cap. Each PDU
uses two-second attempts and one protocol retry; no outer retry loop. A separate
finite whole-collection deadline bounds all discovery/GET work. Network waits
occur outside database transactions.

Reuse the existing 32-job DB executor, fair writer admission, FK ON,
busy_timeout=5000, DELETE/FULL and the single per-database monitoring lease.
Both protocols must drain before that lease is released. SNMP-only deployments
also acquire this same lease. Shutdown stops admission, terminates and reaps
native worker PIDs, drains persistence and only then disposes the engine.
The existing `.icmp-owner.lock` filename is retained so older ICMP processes
and the offline vault editor contend on exactly the same ownership resource.

An additive migration must retain durable SNMP generations, issued/applied
sequences, claim owner, due/check/apply watermarks and inventory continuity.
Triggers fence actual device/configuration changes including change-and-restore;
name-only changes do not invalidate measurements. Finalization rechecks owner,
generation, sequence, eligibility, address, reference/vault startup identity and
clock ordering. Deletion, disablement, rotation and ownership changes reject
stale results with no collection or inventory write. Replayed/out-of-order jobs
cannot apply. Claims are recovered under exclusive ownership without inventing
collections. SNMP bookkeeping never uses ICMP failure counters.

Each accepted result, its collection, inventory reconciliation and metrics commit
atomically in a short transaction. Failure collections contain no measurements.
Counter64 is a strict integer in 0..18446744073709551615 and persists as canonical
decimal text, never float, rate, Counter32 replacement or zero-for-missing.
Existing composite device foreign keys and current-index uniqueness remain;
retired rows/history are preserved. Future reads must distinguish current
collection status from the last successful data; a metrics UI is outside PB-11.
The collection timestamp is the ticket's UTC admission time; completion has a
separate apply watermark. It is not a per-varbind timestamp or a hard real-time
completion promise. The 60-second default deadline can truncate a large/slow
inventory; its failure preserves the previous inventory without current metrics.

Acceptance mapping:

| Contract | Focused evidence |
| --- | --- |
| Authenticated external credentials | Fernet wrong-key/tamper rejection, bounds, canonical refs, no secret repr, missing mappings without worker creation, changed-file fencing |
| Offline lifecycle | Lease conflict prevents live provisioning; rotation retains the reference; revocation removes its mapping; private interactive prompts and atomic encrypted replacement |
| Fixed read-only discovery | Actual synthetic loopback GETNEXT/GET responses, subtree termination, nonincreasing OID rejection, 256-interface limit, approved typed counters and missing values |
| Timeout/retry | Silent loopback agent receives exactly two datagrams with two-second attempts; separate real stalled native child deadline terminates/reaps it |
| Stable conservative histories | Continuity reuse, reindex/description/duplicate/missing-uptime/reboot ambiguity, empty complete inventory, no retirement after each failure class |
| Transactional independence | Exact maximum Counter64 TEXT and null storage; unchanged ICMP/device/transition/alert snapshots across SNMP results; rollback at collection, inventory, metric, state and COMMIT boundaries |
| Fencing and ownership | Configuration/address/delete/disable/ABA changes, replay, recovery, vault replacement, five concurrent jobs without overlap, owner conflict and release after drainage |
| Worker/lifetime boundaries | Secret redaction, strict schema, malformed/oversized native output, caller cancellation and native process cleanup; actual HTTP with both protocol workers |
| Migration compatibility | Additive frozen revision 0004, metadata/trigger parity, existing downgrade/re-upgrade checks and explicit offline authentication maintenance compatibility |

## Verification and retained qualifications

Operational configuration: migrate offline to revision **0004**, provide
`NM_SNMP_VAULT_PATH` as an absolute external encrypted file path and privately
supply the dedicated Fernet key in `NM_SNMP_VAULT_KEY` for startup. The composition
root consumes/removes that variable once, never passes it to children, and never
captures it in the application's environment snapshot. Environment input is
private startup delivery, not the persistent vault. Shell/process memory and
host-administrator access remain outside the at-rest guarantee. The operator
must also clear their invoking shell's variable after launching the service.
Set `NM_SNMP_MONITORING=true` with the existing supported one-worker launcher.
The default is network-inactive; `NM_SNMP_CONCURRENCY` is 1..5 (default 5),
`NM_SNMP_DEADLINE_SECONDS` is finite 1..125 (default 60). UDP destination is 161;
test composition can inject an ephemeral loopback fixture port without changing
deployed device configuration. ICMP can be independently disabled.

Provision with `python scripts/provision_snmp_vault.py --database ABSOLUTE_DB
--vault ABSOLUTE_EXTERNAL_VAULT --reference snmp-ref:CANONICAL_UUID` after stopping
the service. The editor requires an interactive private terminal and prompts for
the separately provisioned Fernet key and read-only community; neither is a
command argument. It acquires the same DB monitoring lease, validates/decrypts
existing entries, writes a bounded encrypted temporary file, fsyncs it and
atomically replaces the vault. It refuses a repository-local vault. Repeating
the command rotates that mapping; `--revoke` removes it without prompting for a
community. Use the same canonical database path as the service. Never bypass
the lease with a second DB path or edit the vault while running. A changed or
missing runtime file prevents new SNMP claims and pending finalization while
observed checks differ from startup. Supported offline rotation avoids running
jobs across the change; it is not an online credential-ABA protection mechanism.

On Windows, provision the external directory with private operator/service
ACLs before using this tool; it does not create or validate Windows ACLs or
change system policy. POSIX vault file mode must exclude group/other access.
The startup key must come from a separately protected operator-managed source;
no master-key persistence, recovery, escrow or online key-management service is
provided. Missing/invalid startup vault/key prevents SNMP-enabled service startup.
Missing individual mappings yield local EXECUTION_ERROR collections without
spawning workers or network requests. Offline revocation takes effect on restart.

Original implementation verification at reviewed head
`350e9ce93f3bfaa005116f7858619a496ea7fbc5`, retained as historical evidence:

| Platform | Runtime | Full WAL-safe regression, warnings as errors |
| --- | --- | --- |
| Windows 11 build 26200 | Python 3.14.3 / SQLite 3.50.4 | **1429 passed, 8 intentional WAL skips**, 287.34 s |
| Arch VM, Linux 7.0.12-arch1-1, glibc 2.43 | Python 3.14.5 / SQLite 3.53.2 | **1429 passed, 8 intentional WAL skips**, 342.19 s |

- Focused PB-11 verification: **61 passed in 9.86 s**, followed by the added
  maintenance-compatibility regression (**1 passed**). The full suites contain
  all 62 new cases. An earlier integration batch exercised 333 cases; its fixture
  error was corrected before the final passing runs.
- Both final full runs used `python -W error scripts/check_t07.py`, with the
  existing DELETE-only authorizer and eight exclusions before WAL fixtures.
  Private pytest temp/cache roots preserve the established Windows workaround.
  Initial full suites passed 1428/8 on both, but the following migration check
  exposed the legacy authentication-maintenance revision allowlist. That was
  corrected and regression-tested before the final 1429/8 snapshot above;
  verification was repeated only because the final source changed.
- `python -W error scripts/check_dev_dependencies.py`, `python -W error -m pip
  check` and `python -W error scripts/check_startup.py` passed on both. Only
  cryptography 50.0.2 was newly added to the existing complete project virtual
  environments; existing cffi/pycparser pins were reused. PySNMP 7.1.30 was
  promoted to a runtime dependency without changing its existing version.
- Explicit disposable upgrade, repeated upgrade, schema check, downgrade to
  0001, re-upgrade and schema check passed on both: final revision **0004**,
  `integrity_check=ok`, zero FK violations, DELETE/FULL (2), FK ON (1), and
  busy timeout **5000 ms**. Metadata/migration trigger parity also passes.
- Additional real supported-launcher HTTP checks on both use a synthetic
  ephemeral loopback UDP agent and actual native SNMP/ICMP workers. Health is
  200; unauthenticated protected reads are 401. SNMP SUCCESS persists the exact
  maximum Counter64 and null unavailable output counter. Subsequent explicit
  SNMP denial preserves ICMP UP, failure counter zero, no alerts and the active
  interface. Shutdown leaves zero claimed jobs, active workers or child PIDs,
  empty scheduler task sets, drained/closed DB execution and released ownership.
  Final integrity is `ok` and FK violations zero. The safe HTTP/lifecycle result
  documents are identical across platforms. These are functional observations,
  not a performance campaign or real-device acceptance.
- All **123 runtime/test/configuration SHA-256 hashes match** between platforms,
  checked before and after runs and against the final Windows source. SHA-256
  of sorted compact JSON filename/hash manifest:
  `25428c500924aa53eb0d3d42a490e7ce7849007bace3e85d9de4a6b46badca50`.
  Selection covers nonignored tracked/untracked files in src/tests/scripts/
  migrations, plus README, project/dependency/Alembic/Python/environment-example
  configuration. Only this report was finalized after freezing.
- `git diff --check` passed. Local raw evidence is retained under the ignored
  `.venv-pb11-verification` directory (`windows-final.json`, `arch.json` and the
  corresponding operational HTTP documents). No automated GitHub CI result is
  claimed by these local/VM runs.

Verification uses synthetic/local fixtures, not acceptance against a real
managed device. No new HTTPS tooling or global dependencies are installed.

Original implementation inventory (20 files at the reviewed head):

- `pyproject.toml`, `requirements-dev.lock`, `scripts/check_dev_dependencies.py`.
- `scripts/provision_snmp_vault.py`, `docs/PB-11-operational-snmp.md`.
- `migrations/versions/0004_snmp_monitoring.py`.
- `src/network_monitoring/application/snmp_monitoring.py`.
- `src/network_monitoring/infrastructure/snmp_vault.py`,
  `snmp_collection_worker.py`, `snmp_runtime.py`.
- `src/network_monitoring/infrastructure/persistence/models.py`,
  `snmp_monitoring.py`.
- `src/network_monitoring/infrastructure/auth/runtime.py`, `maintenance.py`.
- `src/network_monitoring/main.py`, `serve.py`.
- `tests/test_snmp_monitoring.py`, `test_snmp_discovery.py`,
  `snmp_agent_fixture.py`, `test_persistence.py` (additive trigger inventory).

Existing migrations, T04 prototype, ICMP adapter/scheduler/persistence,
availability evaluation, alert lifecycle, authentication/session guards,
SQLite settings, writer admission and executor capacity are unchanged.
The authentication maintenance revision allowlist now accepts 0004 while
retaining its existing read-only schema checks. Private verification helpers,
source archives, fixture vaults and raw outputs are not part of the PR.

T08-P6 remains qualified: 35/36 official performance results pass; unresolved
Arch p95 293.910 ms exceeds 250 ms; HTTPS/browser Phase B is pending; Gate A is
conditional/open; P1/P4/P5 limits remain. No performance campaign, CA trust,
firewall, unrelated UI, Syslog, SNMPv3 or external notifications. Open a feature
PR for independent review when the scoped implementation and checks are ready;
do not merge.

## PR #13 P2 correction: collection-wide uptime uncertainty

The independent review identified a multi-batch continuity defect at the original
head above. An unsupported uptime in an earlier GET could be overwritten by a
later valid uptime; aggregation also dropped the earlier unsupported marker.
The unchanged repository could then reuse historical interface IDs on the strength
of that later value despite the approved requirement for collection-wide trust.

The corrected aggregation latches any missing uptime for the entire collection.
A fully completed discovery/metric collection with any unsupported uptime returns
SUCCESS with null uptime and exactly one unsupported-uptime marker. Later valid
values cannot clear that uncertainty. The existing persistence continuity check
then creates fresh observation identities rather than merging into old histories;
the next known collection must also establish a new known epoch before subsequent
coherent collections may reuse its IDs. All previous metric links remain intact.

Known observations are tracked separately from the missing-value latch. Decrease/
wrap, including a decrease across a missing batch, returns EXECUTION_ERROR with
no partial measurements. Implausible forward progression is also rejected using
monotonic time: the full first-valid-GET-start/current-response window at 100 ticks
per second plus the existing two-second sampling allowance. Equal or coherent
increasing values remain usable; unequal values alone are not an error. This is
within-collection validation, not a new scheduler deadline or a change to the
repository's admission-based cross-collection timing rule.

The distinction between unsupported uptime and incomplete discovery is preserved.
Only a completely validated index inventory and successful metric batches may
reconcile interfaces. A timeout, malformed/incomplete walk, failed later GET,
inconsistent uptime or other failure discards measurements and leaves active
interfaces unretired for that failed collection. Conservative replacement after
a subsequent complete inventory remains the approved behavior. No persistence,
schema, scheduler, vault or ICMP/alert implementation change is needed.

Deterministic regression evidence uses nine interfaces/two GET batches and
seventeen interfaces/three batches, actual typed response decoding, production
JSON-result validation and a migrated SQLite repository. The reviewed source
failed the missing-first reproducer after persistence: SUCCESS/uptime=10000
incorrectly reused all nine original IDs. The corrected focused suite passed
**78 tests in 13.44 s**, including **16 new cases**. Cases cover missing-first,
missing-last, all-missing, equal/increasing valid observations, decrease, wrap,
decrease across missing data, implausible forward progression, and longer valid
sampling windows. Partial/malformed discovery and later timeout/agent/auth/type
errors preserve inventory and old metrics. Assertions check actual persisted IDs,
collection uptime/status, old metric rows/foreign-key links, exact counters, and
subsequent continuity restoration. Nontrivial ICMP DOWN/counter-two/transition/
OPEN-alert snapshots remain identical across the SNMP results.

Corrected-snapshot verification, 2026-10-24:

| Platform | Runtime | Full WAL-safe regression, warnings as errors |
| --- | --- | --- |
| Windows 11 build 26200 | Python 3.14.3 / SQLite 3.50.4 | **1445 passed, 8 intentional WAL skips**, 311.41 s |
| Arch Linux 7.0.12-arch1-1, glibc 2.43 | Python 3.14.5 / SQLite 3.53.2 | **1445 passed, 8 intentional WAL skips**, 337.73 s |

Both ran `python -W error scripts/check_t07.py` once after the corrected source
stabilized, preserving the DELETE-only guard, eight pre-fixture exclusions and
private pytest temp/cache workaround. Dependency validation, `pip check`, real
startup/health/shutdown, explicit disposable upgrade/repeated upgrade/schema
check, downgrade to 0001/re-upgrade/schema check all passed. Revision remains
**0004**; SQLite integrity `ok`, FK violations zero; DELETE/FULL (2), FK ON (1),
busy timeout 5000 ms. No dependency installation, schema change, tuning or T08
performance campaign was performed for this correction.

The existing real HTTP/native-worker synthetic-loopback lifecycle check also
passed on both: health 200, protected read 401, SNMP SUCCESS/exact Counter64/null
unavailable measurement followed by explicit denial, ICMP independence, drained
workers and released ownership, integrity `ok` and zero FK violations. These
safe result records match across platforms. Real-agent acceptance is still absent.

All **124 runtime/test/configuration source hashes match** across platforms and
remain unchanged locally, checked before and after verification. The manifest
uses the same selection/sorted compact JSON convention as the original evidence;
its SHA-256 is
`23f552ca0964c3af02980b67fd2c4b168eff5d6459c15c6d97407a7df6cb1ebb`.
Only this report was finalized after freezing. Strict pinned ED25519 SSH and the
existing client key with IdentitiesOnly were retained. Raw safe outputs and
private helpers are kept separately in ignored `.venv-pb11-uptime-fix`; original
1429/8 evidence is preserved in its original directory and table above.

Correction inventory (three files):

- `src/network_monitoring/infrastructure/snmp_collection_worker.py` — sticky
  missing-uptime evidence and conservative within-collection consistency checks.
- `tests/test_snmp_collection_uptime.py` — 16 deterministic regressions through
  the real decoder, result validator and persisted identity/history paths.
- `docs/PB-11-operational-snmp.md` — correction evidence and explicit review limits.

`git diff --check` passed. The persistence guard, migrations, scheduler, vault,
ICMP lifecycle, security/SQLite policies and dependency declarations are unchanged.
Push this correction to the existing PR #13 branch; request focused independent
re-review against the corrected head before considering qualified acceptance.

### Independent review's retained nonblocking observations

- **Collection timing:** persistence timestamps a collection at ticket admission,
  while uptime is sampled later. Variable discovery/GET duration can exceed the
  two-second cross-collection allowance and conservatively split legitimate
  histories. This patch does not change timestamps, add per-varbind sample times,
  tune that allowance or establish precise timing/physical identity guarantees.
- **Filesystem permissions:** Windows vault-directory/service ACL privacy is an
  operator prerequisite, not validated by this implementation. POSIX checks
  reject group/other file-mode access but do not establish parent-directory
  ownership/privacy. Those deployment assumptions were not independently verified.
- **Offline rotation:** `LocalVault.unchanged()` compares current ciphertext with
  its startup digest and does not permanently latch an observed change. Restoring
  identical ciphertext can make it true again. Full stop/drain/shared-lease/
  encrypted-replacement/restart is required; unsupported online mutation or lease
  bypass must not be described as protected live revocation. The provisioner
  replaces/revokes community mappings using the supplied key; master-key migration,
  recovery and escrow procedures remain outside the implementation.
- **Real agents:** typed deterministic tests and synthetic loopback UDP/HTTP
  fixtures do not establish real managed-device compatibility, mutable hardware
  inventory behavior, packet-size tolerance or deployed capacity. No physical
  agent acceptance, memory-erasure guarantee, authenticated SNMPv2c agent identity
  or production readiness is claimed.

The correction requires a focused independent re-review before acceptance. All
T08 qualifications above remain, including the 35/36 performance result, unresolved
Arch p95, both prior forced-lock safety passes, pending HTTPS/browser acceptance,
conditional/open Gate A and P1/P4/P5 limitations. No T08 performance experiment,
TLS/browser installation, trust change or unrelated feature work is part of it.
