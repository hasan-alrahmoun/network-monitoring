# T08 P3: authentication domain and application services

Date: 2026-10-23. Status: **P3 qualified acceptance**, based on the supplied
independent static-review outcome recorded below. Acceptance is limited to P3
within the reviewed scope and documented integration/verification limitations.
No production readiness or full T08 acceptance is claimed. Gate A remains
conditional/open; P1-EX-WIN-NOSWAP-01 remains unresolved. P4/P6 real HTTP
contention and deployed-TLS/browser acceptance remain outstanding. P4-P6 remain
unimplemented. The current task authorizes a P3 commit only, not push or merge.

## Preparation and exact scope

Fetched origin and checked out the existing tracking branch
`feature/t08-p3-auth-domain-services`. Both origin/main and the P3 branch started
at merged P2 commit `36f928d754219fd68230742428604ba8d27f4113`, with a clean
working tree. Read the complete approved design, P1 password/admission/executor/
configuration services, P2 repository, connection policy and user/role metadata
before implementation. The current task authorizes P3; older scope restrictions
in historical planning/evidence documents retain their original provenance.

All changes are new files:

- `src/network_monitoring/domain/permissions.py`
- `src/network_monitoring/application/auth_ports.py`
- `src/network_monitoring/application/auth.py`
- `src/network_monitoring/infrastructure/auth/__init__.py`
- `src/network_monitoring/infrastructure/auth/crypto.py`
- `src/network_monitoring/infrastructure/auth/adapters.py`
- `tests/test_auth_services.py`
- `docs/T08-P3-authentication-services.md`
- `docs/T08-P3-verification.json`

P1/P2 code and numerical policies, migrations 0001/0002, historical T06/T07
records, P2 verification JSON, dependencies and application composition are
unchanged. No new dependency or database schema is introduced.

## Domain policy

The framework-independent Principal carries current user ID/role and enabled
status. Explicit capability grants are:

| Role | Read business data | Manage business data | Manage own session |
| --- | --- | --- | --- |
| Administrator | Yes | Yes | Yes |
| Viewer | Yes | No | Yes |
| Unknown, disabled or anonymous | No | No | No |

Administrator grants list each capability explicitly; new capability enum
members receive no automatic grant. Arbitrary strings are not accepted as
capabilities. No extra positive-ID constraint is imposed beyond integer IDs:
the existing user schema does not impose that restriction. Future business
operations need explicit capability assignment and application-layer enforcement;
these coarse capabilities introduce no business endpoint or account CRUD.

Domain and application modules import neither FastAPI nor SQLAlchemy nor
infrastructure. A deterministic AST check verifies this boundary.

## Ports and orchestration

`auth_ports.py` defines AuthStore, PasswordVerifier, AdmissionPort and Proofs
protocols; Account, Resolution and SessionMaterial results; and AuthFailure with
fixed codes and optional retry interval. Account/session material suppress repr.
No HTTP status, response header or cookie behavior is encoded in these results.

Authentication coordinates these ports:

- `issue_login_context`: independent P1 context admission, captured integer UTC
  microsecond clock, signed context issuance. No account lookup or database row.
- `login`: validate signed matching context, bounded P1 credential parsing,
  reserve credential admission exactly once, check an optional existing session,
  read the account, run P1 Argon2 verification through its bounded executor, then
  create random session material and insert only its digest through P2. Invalid
  body structure reserves the source/global budget with username=None. P1's safe
  validation codes remain distinct for later P4 input/status mapping. Blocked
  requests neither perform account/hash work nor refund an earlier reservation.
- Unknown/disabled/wrong-password attempts return the same invalid_credentials
  outcome. P1 performs bounded dummy verification for unknown/disabled accounts.
  The optional existing-session check rejects an authenticated session with
  already_authenticated; an invalid/revoked session is not authenticated. Storage
  and clock errors are not swallowed as absence of a session. The existing valid
  session is resolved/touched by the normal self-session path before conflict.
- Session insertion rechecks enabled state and unchanged verified password hash
  in P2's writer reservation. Failure returns no token material. Each successful
  login creates an independent 32-byte random token; no other session is revoked.
- `resolve`: canonical token validation, select allowed roles from domain policy,
  P2 conditional atomic touch/current account-role lookup, then domain authorize.
  Denied capabilities have no successful touch. Ordinary resolve never cleans up
  or trusts cached roles. Expired/revoked/disabled sessions fail closed.
- `authorize`: reusable pure application capability check. A principal describes
  the earlier transaction's result; future business mutations must recheck current
  authorization in their own transaction rather than treat it as a durable cache.
- `issue_session_proof` and `verify_session_proof`: ordinary authenticated-session
  resolution; invalid proofs fail before touch. These paths reject expired and
  revoked sessions. Session-proof issuance after rotation can produce a new proof
  without revoking the session token.
- `logout`: canonical syntax and current-key bound proof before storage; P2
  conditional revocation and terminal reread. It never resolves a principal or
  touches activity. First and retained replay outcomes differ internally but may
  map to the same success in P4. Expired/disabled accounts can be revoked. Missing
  or cleaned-up rows fail unauthenticated, including with a correct proof.
- `cleanup`: explicit offline coordination primitive, retaining P2's bounds;
  no maintenance CLI, scheduler or GET-triggered cleanup is added.

## Adapters and transaction contracts

PasswordAdapter calls the existing P1 HashExecutor/Argon2Passwords. Two native
jobs maximum and cancellation-retained capacity remain P1 behavior. Capacity
failure carries retry interval 1; worker/native failures map to hash_unavailable.

StoreAdapter reads account data in a short transaction, then closes it before
password verification. It delegates insertion, touch, revocation and cleanup to
the unchanged P2 SessionRepository. Synchronous database operations are offloaded
with asyncio.to_thread; they do not block the application event loop. No hashing
runs inside a database transaction.

P2 retains BEGIN IMMEDIATE for mutations, commit-before-success, conditional
expiry/enabled/role predicates and atomic count/cleanup/insert. DELETE/FULL,
foreign_keys=ON, NullPool and 5000 ms busy timeout remain unchanged. No retry,
authorization cache or write debounce is introduced. Storage failures map to the
fixed storage_unavailable outcome; session capacity has its own fixed code.

A failed touch may be followed by failure-only reads to distinguish denial or
backward clock from unauthenticated state. **Those reads never grant a principal**.
They are separate transactions, so diagnostic classification may reflect a later
concurrent change; successful authentication comes only from P2's committed
conditional touch and same-transaction current role. Backward activity/creation
time is rejected with invalid_clock. Inputs outside the signed SQLite epoch
range fail closed before binding; absolute-expiry arithmetic is bounded.

## Cryptographic policy

CryptoProofs accepts the configured private secret as 32..128 bytes, consistent
with P1 settings. P4 must supply the validated persistent secret; no default or
startup generation is added. Independent login-csrf and session-csrf HMAC-SHA256
keys are derived with distinct domain labels; P1 throttle labeling is unchanged.

Session tokens are 32 random bytes, canonical unpadded base64url (43 characters).
Exact length, alphabet, decoded size and re-encoding equality reject padding,
noncanonical unused bits, malformed/non-ASCII or oversized values before storage.
Only SHA-256 hex digests reach the session repository.

Signed login contexts contain a 32-byte random nonce, 8-byte big-endian expiry in
UTC microseconds and a 32-byte HMAC (72 bytes, 96 encoded characters). Expiry is
exactly issue time plus 600,000,000 microseconds. Verify canonical encoding,
constant-time equality of cookie/proof values and MAC, and now < expiry <= now
+ lifetime. Equality at expiry and backward time before issue fail. No database
pre-session or one-time nonce store exists: failed credentials may reuse context
until expiry. P4 must clear the context cookie on success. Possession of an old
signed context alone is not represented as a server-enforced one-time token.

Session proofs are HMACs bound to decoded token bytes and differ across sessions.
Comparison uses constant-time byte comparison after bounded canonical parsing.
Rotation invalidates old login contexts and session proofs, not persisted session
digests. A retained revoked session can support logout replay only with a proof
under the current key; ordinary principal/proof-issuance paths still reject it.

No application logging is introduced. Fixed diagnostic messages contain no raw
token, credential, hash, SQL or private exception text. Test-only credentials and
secrets are fixtures. This does not permit P4/access logs to record request bodies,
Cookie/Authorization/CSRF headers or returned material.

## Coverage and verification provenance

Tests use controlled clocks, actual migrated disposable SQLite DELETE files,
real P1 Argon2/dummy verification and the actual P2 adapter. Focused fault fakes
inject password-change/disable races after verification, native failures and
commit failures; they do not replace the entire persistence path with mocks.

The 74 P3 cases cover explicit role/capability policy; login/generic failure;
encoding/expiry/backward time; current-role changes; disabled accounts; denied
access without activity; independent concurrent sessions and existing-session
conflict; retained/missing/cleaned/concurrent logout; CSRF expiry, tampering,
malformed/noncanonical encoding, replay and rotation; independent budgets;
hashing capacity/cancellation reservation; storage cap/cleanup; failed commit
rollback; real SQLite writer contention with recovery; diagnostics/repr/logs;
and framework dependency boundaries.

The contention test injects busy_timeout=0 on new test-only connections for a
deterministic immediate lock error, then removes that hook and verifies recovery.
Production settings stay 5000 ms. Separate unchanged P2 tests exercise its
migration/trigger/capacity/rollback behavior; all P1/P2 tests run in full regression.

Recorded Windows/Arch counts, timings and source manifest are retained below
and in [T08-P3-verification.json](T08-P3-verification.json). This is agent-executed
verification, not independent reviewer execution. No unsafe WAL workload is run.

## Recorded Windows and Arch platform results

| Check | Windows | Arch Linux |
| --- | --- | --- |
| Runtime | Python 3.14.3 / SQLite 3.50.4 / Windows 11 | Python 3.14.8 / SQLite 3.54.0 / kernel 7.2.9-arch1-1 |
| Applicable lock pins | 36 matched | 35 matched; Windows-only colorama excluded |
| P3 targeted | 74 passed in 11.01 s | 74 passed in 13.97 s |
| P2 lifecycle/storage | 127 passed in 4.68 s | 127 passed in 4.42 s |
| Explicit migration cycle | 1 passed in 0.58 s | 1 passed in 0.61 s |
| Full safe regression | 732 passed, 8 skipped in 27.78 s | 732 passed, 8 skipped in 25.70 s |
| Dependency imports / pip check | All ten imports; no broken requirements | All ten imports; no broken requirements |
| Startup / health | Real Uvicorn startup; GET /health 200 | Real Uvicorn startup; GET /health 200 |
| Integrity/FK/PRAGMAs | All lifecycle fixture assertions passed | All lifecycle fixture assertions passed |

The full suite collected 740 cases on each platform. The same eight WAL safety
exclusions remain (six module-level, two at SQLite feasibility line 43), even on
newer Arch SQLite. Tests used -W error and the unchanged DELETE-only guard. The
separate targeted/cycle selections overlap the full suite and must not be added
as unique-test totals. No platform-specific policy change was required.

Windows reused `.venv-t08-p1` after exact applicable-pin validation. Arch used a
fresh sibling `venv` beside the new project in
`/home/hasan/t08-p3-verify.6XjaVWuf`, with unchanged lock installation and editable
no-build-isolation/no-deps installation. SSH used the existing local private key,
IdentitiesOnly, BatchMode, no password prompts and strict host-key checking; no
keys were copied. P1/P2 guest artifacts were preserved. No services/trust stores
or certificates were changed; the existing VM was already running.

Both final runs checked the same 83-file manifest before and after execution.
Manifest SHA-256:
`bccaefa2e2a40b900f4090d6102557d2e7ff959a70b8cd60c938c0ec33f3d061`.
This identifies the uncommitted verification snapshot at the merged P2 baseline,
not a new commit. The two later P3 report/evidence files are excluded from that
manifest to avoid circular hashing. Raw local orchestration/results are retained
under `.venv-t08-p3-verification`; the portable evidence JSON includes commands,
outputs, versions, pins, manifest, runner and guest-bootstrap source.

An early development assertion incorrectly expected a username-blocked attempt
to consume another source slot; the test was corrected to the unchanged P1
policy. Later review retained P1's distinct input failure codes and removed an
unapproved positive-user-ID assumption. The final snapshot above was rerun in
full on both platforms. Final commands all exited zero; no new exception is
claimed. These agent-executed results retain their original provenance; the
supplied static-review outcome is recorded separately below.

## Qualified acceptance decision and independent-review provenance

On 2026-10-23, the user supplied the outcome that an independent static review of
the P3 security review package **identified no blocking finding within the
reviewed scope**. The user permits **P3 qualified acceptance**, subject to its
documented integration and verification limitations. This section records that
supplied decision; it is not an independent review performed by the assistant
or acceptance inferred solely from passing tests.

The reviewed package is based on merged P2 baseline
`36f928d754219fd68230742428604ba8d27f4113` on
`feature/t08-p3-auth-domain-services`. Review ZIP SHA-256:
`5f8503f40cb343738fd942042c84462182b4638cc8f71e71b1ce9734c756ddb3`.
Its patches, complete source and hash manifests identify the reviewed snapshot.
The original ZIP is unchanged and does not contain this later acceptance-record
update. Implementation, tests and verification JSON retain their reviewed bytes.
No separate reviewer identity or independent test-execution log was supplied or
invented.

Independent static source inspection is distinct from the recorded agent-executed
Windows/Arch verification. The historical results remain **732 passed and eight
intentional WAL skips on each platform**, with the timings, versions, source
manifest and command outputs retained above and in `T08-P3-verification.json`.
The supplied outcome does not establish that the independent reviewer reran
those tests, migration cycles, benchmarks or platform checks. A final local
safe regression before this task's authorized commit is recorded separately.

Qualified acceptance does not satisfy P4/P6 HTTP contention or deployed-TLS
acceptance, resolve the Windows no-swap exception, close Gate A, grant production
readiness or fully accept T08. No P4-P6 implementation, push or merge is authorized.

## Limitations and P4 integration obligations

- The supplied static review found no blocker within its reviewed scope; P3
  qualified acceptance retains every limitation below. No production readiness,
  full T08 acceptance or Gate A closure is inferred from source inspection/tests.
- P4 must enforce actual peer/proxy trust, TLS and fixed external origin,
  Host/Origin/Referer, canonical nonduplicate cookie extraction, secret-safe
  logging, body receive deadlines, appropriate status mapping, no-store/CORS,
  secure cookie attributes, CSRF integration and clearing contexts on successful
  login. P3 contains none of that HTTP integration. Peer values here must already be trusted.
- P4 must compose singleton P1 admission/hash services and validated settings,
  manage executor lifespan and draining shutdown, and provide server request-work
  bounds. Database calls use the runtime thread pool; repository tests do not
  establish HTTP admission/queue/thread-capacity behavior or production throughput.
- Cancellation cannot forcibly stop native hashing or a running database worker.
  A cancelled caller can leave an insertion already in flight to commit without
  material being delivered; expiry/offline cleanup bounds retained orphan rows.
  No raw token is persisted or returned before a successful commit.
- A commit acknowledgment failure can leave physical outcome uncertain. Injected
  pre-commit failures prove rollback paths, not recovery from every OS/storage
  fault. No hidden retry is used to conceal it.
- UPDATE triggers do not protect against a privileged writer deleting/reinserting
  records or changing DDL. Restrict SQLite file/write access to trusted processes.
  Cleanup batches commit independently and may leave partial earlier progress on
  a later failure, as documented by P2.
- P4/P6's separate real HTTP contention gate remains outstanding: 18 runs/platform,
  1000 requests/run with approved latency, busy-rate and integrity gates plus
  forced-lock recovery. P3 repository tests and health smoke checks do not satisfy
  it. Deployed TLS/browser/proxy/CSRF acceptance also remains outstanding.
- Gate A remains conditional/open; P1-EX-WIN-NOSWAP-01 remains unproven. No new
  hashing benchmark or swap evidence is claimed. P4-P6 remain unimplemented.


## Final local pre-commit verification

On 2026-10-23, after recording the supplied static-review outcome, the assistant
ran the final Windows CPython 3.14.3 / SQLite 3.50.4 safe regression:

```powershell
.\.venv-t08-p1\Scripts\python.exe scripts/check_t07.py
# 740 collected; 732 passed, 8 intentional WAL safety skips in 23.11 s; -W error.
git diff --check
```

This is a new agent-executed local run, not independent-reviewer execution or a
new Arch run. The historical Windows/Arch evidence JSON and its recorded results
remain unchanged. The final intended scope is exactly the nine P3 files listed
above. Implementation, tests and verification JSON retain their reviewed bytes;
only this acceptance report changed after review packaging. All tracked baseline
files, including P1/P2 code, migrations 0001/0002 and historical T06/T07 evidence,
are unchanged.

Scope, report-link/consistency and whitespace checks passed, including the nine
new files. Targeted secret-pattern checks found no private keys, GitHub tokens,
AWS access keys, bearer values or credential URLs in those files. Synthetic test
fixtures remain for reproducibility; no production authentication secret was
identified. No environments, caches, review ZIPs or generated artifacts are in
the commit scope. The current request authorizes this P3 commit after successful
checks; it does not authorize push, merge, P4-P6 work, production readiness or
full T08 acceptance. P3 qualified acceptance retains all limitations above.
