# T08 P4: secure HTTP authentication integration

Date: 2026-10-23. Status: **qualified P4 acceptance**, based on the earlier P4
review and the supplied focused independent correction-review decision recorded
below. **P4-REV-01 is resolved within its approved bounded-database-work scope.**
No production readiness, unconditional security approval or full T08 acceptance
is claimed. Gate A remains
conditional/open and **P1-EX-WIN-NOSWAP-01 remains unresolved**. Formal P6 real
HTTP contention and deployed-TLS/browser acceptance remain outstanding.
This acceptance is prepared for the local P4 commit; no P5/P6 work, push or merge
is included.

## Baseline and exact scope

Branch `feature/t08-p4-http-auth-integration` starts from merged P3 baseline
`1e516c909346a3cc9c3b47b5eaced0455113e1c4`, matching fetched origin/main.
The initial working tree was clean. Read the full design and existing P1/P2/P3
contracts, tests, composition root and lifecycle before implementation. The user
explicitly approved the proxy enforcement amendment after the initial preparation
identified the conflict; implementation resumed under that amendment.

Changed/new files:

| File | Change |
| --- | --- |
| docs/T08-security-design-and-plan.md | Approved section 9.1 trust amendment and exact replacement startup command; Caddy strip/replace configuration retained. |
| README.md | Current configuration, private database/secret requirements and supported launcher instructions. |
| .env.example | Secret-free P4 configuration/launcher guidance. |
| src/network_monitoring/main.py | Lifespan composition, raw-peer launch contract, explicit route policy and safe error handlers. |
| src/network_monitoring/serve.py | Supported loopback, one-worker server with mandatory --no-proxy-headers and server configuration checks. |
| src/network_monitoring/infrastructure/auth/runtime.py | Lifespan-owned P1-P3 wiring, explicit existing-database validation and read-only username display adapter. |
| src/network_monitoring/presentation/security.py | Original-peer and forwarded metadata boundary, Host/Origin policy, strict cookie/header parsing and cookie helpers. |
| src/network_monitoring/presentation/auth.py | Routes, capability dependencies, exact response mapping and bounded credential reads. |
| src/network_monitoring/presentation/login_page.py | Minimal HTML and static same-origin JSON submission behavior. |
| scripts/check_startup.py | Disposable configured/migrated startup probe using the supported launcher. |
| tests/test_smoke.py | Explicit disposable configuration while preserving public health response assertions. |
| tests/test_http_auth.py | Deterministic ASGI and actual loopback HTTP security/lifecycle tests. |
| docs/T08-P4-http-auth-integration.md | This report. |
| docs/T08-P4-verification.json | Portable platform/source/command evidence. |
| src/network_monitoring/application/auth.py | Narrow scheduler injection at the five P3 store-offload sites; authentication ordering/policies retained. |
| src/network_monitoring/infrastructure/auth/database_work.py | Approved 32-worker/32-job nonblocking DB admission and native drainage. |
| tests/test_auth_database_work.py | Deterministic executor accounting, cancellation, failure and shutdown coverage. |

The original 14-file scope is now 17 files. P3 orchestration changes only to
inject/use the approved scheduler. No P1/P2 implementation, P3 authentication
policy, security setting policy, admission/hash/transaction numerical limit,
dependency pin or migration 0001/0002 changed. Historical T06/T07 and earlier
acceptance/verification records remain untouched. No implicit migrations or account
seeding occur in the application. No bootstrap/cleanup CLI is introduced.

The correction itself changes ten files relative to the reviewed P4 snapshot:
this report, its verification JSON, the security design, application/auth.py,
infrastructure/auth/runtime.py, infrastructure/auth/database_work.py, main.py,
presentation/auth.py, tests/test_auth_database_work.py and tests/test_http_auth.py.
DatabaseExecutor and its focused test file are the two new correction files.

## Approved transport amendment and operational trust

The former section 9.1 command enabled Uvicorn proxy middleware, which rewrites
scope.client and scope.scheme before application code runs and does not preserve
the original socket peer. The user approved application-owned enforcement instead:

```text
python -m network_monitoring.serve --no-proxy-headers --port 8000
```

The launcher validates P1 settings, fixes workers=1, proxy_headers=False and
access_log=False, and binds only the validated loopback address. RawPeerConfig
rejects conflicting proxy mode, multiple workers, non-loopback/UDS/inherited-fd
transport and backend TLS. Unknown CLI host/worker/proxy-trust overrides are
rejected. A direct Uvicorn app-factory launch lacks the internal raw-peer contract
and fails startup. No wildcard trust or automatic rewriting is enabled.

The internal launch marker is a configuration guard, not cryptographic attestation
against privileged host code. Only the supported launcher guarantees the expected
server middleware order; arbitrary custom ASGI servers/wrappers are unsupported.
A trusted developer/host operator could deliberately bypass a Python configuration
guard or transform scopes before the boundary. That is not a supported trust path.

The boundary preserves the original ASGI peer tuple before normalization, validates
its IP, then rejects an untrusted deployed peer **before reading forwarding values**.
It independently validates Host, plain-HTTP backend scheme and the exact forwarding
set. It requires exactly one of each:

- X-Forwarded-Proto: https.
- X-Forwarded-Host: the configured external authority, including its port.
- X-Forwarded-For: one canonical individual IPv4/IPv6 address, without a chain,
  port suffix or whitespace.

Missing/duplicate/contradictory/invalid values are rejected with generic 400, no
auth cookie or state work. Forwarded, X-Forwarded-Port, X-Real-IP and other
X-Forwarded-* fields are not accepted. The approved Caddy rules still strip or
replace security-relevant forwarded fields. Unexpected upstream scheme rewriting
fails closed. Local-development requires a loopback socket peer, HTTP and no
forwarding metadata; deployed proxy trust is not silently enabled locally.

RequestContext separates original_peer, normalized actual peer and validated
forwarded client. Downstream scope.client retains the actual peer; scheme becomes
the validated external scheme only after trust. Forwarding headers are removed
from the downstream scope. Admission explicitly uses RequestContext.client, not
request.client or an arbitrary header. Cookie/security decisions use validated
settings and request context only.

Loopback source IP is an operational trust assumption, **not cryptographic proof
of Caddy identity**. Other trusted-host processes can bind a trusted source or
connect as 127.0.0.1 and supply assertions; restrict host/backend access accordingly.
No claim of protection against a malicious privileged local process is made.

## Routes, minimal presentation and authorization

| Route | Contract |
| --- | --- |
| GET /health | Public, backward-compatible 200 and status=ok; no principal or device-status claim. |
| GET /auth/login | Separate context admission; signed ten-minute P3 context in HttpOnly cookie and matching HTML proof. |
| GET /auth/login.js | Static same-origin JSON submission script; no token or credential embedded in the script. |
| POST /auth/login | Validated Origin/Referer and matching context proof, bounded JSON credentials, P3 admission/verification/insert. Set session cookie only after commit, return csrf_token and clear login context on success. |
| GET /auth/me | Resolve current principal through P3/P2; return id, username and role only. |
| GET /auth/csrf | Resolve current ordinary session, then return its session-bound proof. |
| POST /auth/logout | Exact syntax/proof/terminal revocation sequence without ordinary principal resolution or activity touch. |

The login form submits POST even without JavaScript; its JSON fetch explicitly
uses same-origin credentials and X-CSRF-Token. No credentials enter URLs or logs.
HTML has restrictive self-only script/connect/form CSP and no client-side UTF-16
maxlength restriction that would truncate P1's valid Unicode code-point inputs.
Server-side P1 bounds remain authoritative. There is no frontend framework,
business/device endpoint, dashboard or account provisioning flow.

require_capability selects domain roles before atomic touch; unsafe calls verify
session CSRF first. The application-wide declaration guard denies registered
business handlers lacking an explicit capability dependency, even for an
Administrator. It has a closed inventory of health/auth handlers implementing
their own contracts. Unknown paths still return 404. Tests add sentinel routes
only to isolated app instances and verify the production route inventory excludes
them. No browser-supplied role grants access and no denied request extends activity.
Future business mutations must also recheck authorization in their data transaction.

The username adapter reads display data after P2's committed authorization result;
it does not grant a principal or cache authorization. The role describes the
P2 transaction's check, not a promise to cancel in-flight work after a later role
change. Username display is not claimed atomic with the earlier role/touch check.

## Host, Origin, cookies and CSRF

Host must occur once and exactly match the configured external authority. Unsafe
methods require one exact Origin; Referer fallback is allowed only when Origin is
absent and its parsed origin matches. Invalid/duplicate Origin is never rescued
by Referer. The checks precede any activity/revocation. No credential POST redirect
is used; slash redirects are disabled. No credentialed cross-origin CORS is added.

Local cookies: nm_session and nm_login_csrf, Secure=false only in validated local
HTTP mode. Deployed cookies: __Host-nm_session and __Host-nm_login_csrf, Secure=true.
All are HttpOnly, SameSite=Lax, Path=/, without Domain or persistent Max-Age/Expires.
Clearing responses retain matching scope/security flags and use Max-Age=0/expired
Expires to remove the cookie. Server-side expiry is authoritative.

Target cookie occurrences are counted across Cookie headers; duplicates, quoted,
empty or noncanonical session values fail before storage. P3 handles canonical
token syntax and cryptographic proofs. Login-context cookie/proof correspondence
and expiry are checked before reading credentials; P3 verifies again before use.
Wrong/missing/cross-session proofs fail without activity or revocation. P3's
retained logout replay/secret-rotation policies are unchanged. Context cookies
are cleared on successful login; no new one-time nonce store is invented.

Authentication responses, including boundary errors and authenticated responses,
use Cache-Control: no-store. Access logging is disabled by the supported launcher;
application code introduces no credential, cookie, proof or raw driver-error logs.
Fixed error bodies do not echo input or private security diagnostics.

## Response and request-resource contracts

| Outcome | HTTP behavior |
| --- | --- |
| Wrong, unknown or disabled login / unauthenticated access | Generic 401; unauthenticated-session responses defensively clear the session cookie. |
| Malformed session syntax or duplicate session cookies | Generic 400 and clear session cookie after valid request boundary. |
| Host/peer/forwarding/transport rejection | Generic 400 without auth cookies or state work; no redirect. |
| CSRF, Origin or capability denial | Generic 403, no activity extension or valid-cookie clearing. |
| Already authenticated login | 409. |
| Credential/context admission limit | 429 with P1's exact rounded Retry-After. |
| Hash/storage/capacity/limiter saturation or invalid server clock | Generic 503; preserve specified P1/P3 Retry-After values. No success cookie clearing on failed logout. |
| Unsupported credential type / oversize / invalid fields | 415 / 413 / 422 respectively, preserving P1 safe-code distinctions. |
| Credential receive deadline | 408, with no credential/session issuance. |
| Valid first or retained repeated logout | Empty 204, clear session cookie; retain original revocation/activity on replay. |
| Correct logout proof for missing/cleaned row | 401, clear cookie; never report successful replay. |

Credential reads retain at most 4096 bytes and 4096 receive chunks without trusting
Content-Length. The approved design required a receive-time bound but gave no
numeric value; P4's explicit reviewable operational default is a **five-second
total receive deadline**, separate from hashing/SQLite timeouts. Timeout=408 is
a transport mapping choice for review, not a changed P1/P2/P3 policy. Invalid
body/timeout paths charge source/global admission once with username=None; a later
P3 parse attempt is not double-charged. CSRF rejection precedes body work.

P1's two native hash jobs, cancellation-retained capacity and no waiting hash
backlog are unchanged. P3's database scheduling now uses the approved bounded
executor described below; no application retry, authorization cache or write
debounce is added. Bounding DB jobs does not certify aggregate HTTP capacity or
production throughput.

## Lifespan, configuration and cancellation

P1 settings are required and validated before resource use. The operator must
supply a persistent private canonical secret; no default secret is generated by
the application. NM_DATABASE_PATH must identify an existing explicitly migrated
revision-0002 file. Missing/wrong/unreadable revision fails startup with a fixed
diagnostic. Application startup neither creates schema nor seeds accounts.

Lifespan owns the P4 engine and existing HashExecutor, closes resources on failure
and drains hashing on shutdown. The startup probe explicitly migrates a disposable
file and generates a private ephemeral secret solely for that isolated test
process. This is not an application/default operator secret or bootstrap CLI.

Coroutine cancellation cannot forcibly stop a native hash or running DB worker.
The cancellation test demonstrates a real insertion worker committing **after**
the HTTP task is cancelled, with no successful response/cookie/token delivered.
An orphan row can remain and is bounded by expiry, capacity and explicit cleanup.
The code does not claim a cancelled request rolled back a potentially committed
transaction. Lost commit acknowledgments can also leave physical state uncertain;
pre-commit fault tests do not prove recovery from every OS/storage failure.
UPDATE guards are not protection against privileged direct delete/reinsert or
DDL; SQLite file/write access must stay restricted to trusted processes.

## Verification method and provenance

Targeted tests use real migrated DELETE SQLite files and existing P1/P2/P3 code.
Controlled clocks/peers and focused failure injections test exact behaviors. The
ASGI BackendHTTP test wrapper represents an external HTTPS URL delivered over a
plain HTTP proxy-backend scope; it is explicitly **not real TLS/browser evidence**.

Deterministic ASGI coverage includes trusted/untrusted original peers, forged
scheme/client headers, missing/duplicate/conflicting metadata, invalid Host/IP,
identity separation and validated-client limiter accounting; both cookie modes;
login/failure parity, exact logout/replay, malformed/duplicate cookies, CSRF and
Origin/Referer denials; direct POST/PUT/PATCH/DELETE capability bypass attempts and
GET mutation rejection; default-denied unassigned routes; receive bounds/timeouts;
hash saturation/cancellation; database commit failure/cancel uncertainty; startup
configuration/cleanup; public health and production route inventory.

The actual loopback test launches the supported Uvicorn process on 127.0.0.1,
uses real TCP clients bound to 127.0.0.1 and **127.0.0.2**, and checks health,
direct insecure/missing metadata, forged headers from the untrusted source,
wrong scheme/Host, trusted-metadata login, current identity, wrong-Origin logout,
first/repeated logout and revoked-session denial. Cookie/proof material stays only
in test memory. http.client explicitly carries cookies to the backend; this is
not evidence that a browser sends Secure cookies over HTTP. No Caddy/TLS proxy,
CA, certificate, browser-trust store or P6 procedure was installed/executed.

Per-platform actual final results and matching source hashes follow below and in
[T08-P4-verification.json](T08-P4-verification.json). Earlier development snapshots
were superseded when final tests/corrections were added; they are not represented
as the final before/after hash-verified source. Windows and Arch results are
agent-executed verification, not an independent review outcome.


## Historical Windows and Arch results before P4-REV-01 correction

| Check | Windows | Arch Linux |
| --- | --- | --- |
| Runtime | CPython 3.14.3 / SQLite 3.50.4 / Windows 11 | CPython 3.14.8 / SQLite 3.54.0 / kernel 7.2.9-arch1-1 |
| Applicable lock pins | 36 matched | 35 matched; Windows-only colorama excluded |
| HTTP + health targeted selection | 90 passed in 30.15 s | 90 passed in 39.89 s |
| Separate actual loopback selection | 1 passed in 2.31 s | 1 passed in 2.34 s |
| P2 lifecycle/storage selection | 127 passed in 4.53 s | 127 passed in 4.64 s |
| Explicit migration cycle | 1 passed in 0.51 s | 1 passed in 0.54 s |
| Full safe DELETE-only regression | 821 passed, 8 skipped in 60.09 s | 821 passed, 8 skipped in 63.29 s |
| Dependency imports / pip check | All ten imports; no broken requirements | All ten imports; no broken requirements |
| Startup/health probe | Real supported-launcher process, GET /health 200 | Real supported-launcher process, GET /health 200 |
| Integrity/FK and shutdown checks | All assertions passed | All assertions passed |

The HTTP selection includes 89 new P4 cases plus the existing health smoke case.
The full safe suite collected 829 cases on each platform with warnings treated
as errors. Eight skips are the unchanged WAL exclusions: six module-level and
two at SQLite feasibility line 43, including on newer Arch SQLite. No WAL or
historical all-mode runner was executed. Targeted/loopback/lifecycle/cycle checks
overlap the full suite and are not additive unique-test counts.

Windows used the existing isolated .venv-t08-p1 after exact-pin validation. Arch
used a fresh environment in `/home/hasan/t08-p4-verify.BugeXsFQ`, with unchanged
lock installation and editable --no-build-isolation --no-deps installation; all
setup commands exited zero. SSH used the established local key, IdentitiesOnly,
BatchMode, no password prompts and strict host-key checks. No private keys were
copied, and previous P1-P3 guest artifacts were preserved. The VM was already
running. Both operating systems successfully used the actual 127.0.0.2 TCP source
in the loopback negative test; neither substituted a simulation or safety skip.

Historical pre-correction 91-file source manifest SHA-256:
`6454d9a184c83c85a541e504056c6aff42529721fb55599b88ac1efae33da64e`.
Both platforms checked every source hash before and after verification. This
identifies an uncommitted P4 snapshot on the merged P3 baseline, not a new commit.
The two later P4 report/evidence files are excluded to avoid circular hashes.
Local orchestration/raw results remain in `.venv-t08-p4-verification`; the
portable JSON includes commands, outputs, versions/pins, full manifest, runner
and Arch bootstrap source. No final verification command failed.

Development corrections are recorded rather than hidden: lazy FastAPI route
inventory assertions now inspect generated paths; test portal invocation uses
positional arguments; test-only context inspection declares its capability and
accounts for the login context budget. HTTP mapping was corrected to preserve
P1 invalid_username/invalid_password as 422, and HTML UTF-16 maxlength attributes
were removed to preserve valid Unicode input. The final snapshot was fully
rerun on both platforms after these corrections and the undelivered-commit test.

## P4-REV-01 approved correction, 2026-10-23

Independent static review reported medium-severity P4-REV-01. The bounded
investigation confirmed that P3's default-executor offloads could queue without
an explicit finite bound: on the Windows runtime, 256 held GETs produced 24
running jobs and 232 queued jobs; cancellation of three 64-request waves left
168 cancelled physical queue entries behind 24 running calls. This was an
instrumented disposable-database investigation, not P6 performance acceptance.

The user explicitly approved a dedicated executor with **32 workers and at most
32 total admitted outstanding jobs**. The implementation is in
`infrastructure/auth/database_work.py`. Under one thread-safe lock, it checks
closed/capacity state, reserves and submits without waiting. Saturation or
submission failure maps to existing generic storage-unavailable 503, without a
new Retry-After policy, success cookie, SQL details or secret diagnostic output.
The private ThreadPoolExecutor has an internal queue, but the external reservation
caps all submitted nonterminal jobs at 32, including transient worker startup.
There is no additional admission queue and no unbounded semaphore waiter set.

Native futures remain private and are never cancelled by the caller. A separate
async waiter carries results, so cancelling HTTP only cancels that waiter. Native
completion releases its reservation exactly once; submission failure releases
the reserved slot immediately. Queued admitted jobs can execute after caller
cancellation, within the same 32-job bound. No token is delivered before commit,
and insertion may still commit without token delivery if its caller disappears.

The completion bridge consumes abandoned errors without sending their private
diagnostics to the event loop. A new regression exposed CPython 3.14.3's
`asyncio.shield` logging an exception from an abandoned inner future even with
a consuming callback; the DB runner therefore uses an explicit non-propagating
waiter bridge. This development failure was corrected before both final runs.
Existing safe AuthFailure results are preserved; unexpected native errors are
converted to the generic storage failure. There is no application retry or cache.

Shutdown closes admission before joining and never cancels accepted native jobs.
The join executes in the separate default pool, not in the DB pool being joined.
Repeated lifespan cancellation is deferred until native drainage finishes, then
propagated. Runtime cleanup closes the hash executor and disposes the engine only
after DB drainage, including startup-failure cleanup. Tests verify zero remaining
reservations and joined DB threads after shutdown. This is not a hard shutdown
deadline for arbitrary OS/filesystem hangs.

### Complete scheduling audit

P4 always injects `database_executor.run` into P3 Authentication. Its five store
sites (account, insert, resolve, revoke, existing offline cleanup) use that
scheduler; P4's separate username display read uses the same executor. Login's
existing-session check and capability dependencies reuse resolve. Store failure
diagnosis stays inside its one admitted callable and may contain several
transactions. No synchronous repository or ORM transaction was rewritten.

Remaining production `asyncio.to_thread` references are accounted for:

- P3 constructor's default scheduler preserves standalone P3 composition. Supported
  P4 composition explicitly supplies the bounded runner; the HTTP scheduling test
  asserts that binding and records every relevant operation on nm-auth-db workers.
- `build_runtime` offloads Argon2Passwords construction during startup; it performs
  no HTTP SQLite operation.
- Unchanged P1 HashExecutor.aclose offloads the hash-pool join, not database work.
- DatabaseExecutor.aclose uses default `run_in_executor` solely to join its pool.
  HTTP database operations no longer use the shared default executor.

P1 source/username/context budgets, attempt charging, two hash jobs, P2 row cap,
bounded cleanup, NullPool, DELETE/FULL/FK ON, 5000 ms busy timeout, atomic touch,
expiry/role/CSRF/logout policies and migrations remain unchanged. In particular,
capacity failure after credential admission does not refund that attempt.
/auth/me's authorization/touch and username read remain separate transactions:
a later display-read 503 does not roll back an earlier committed authorized touch.

### Final correction verification: Windows and Arch

The original top-level JSON Windows/Arch evidence remains the historical 821/8
snapshot. The **remediation** object in
[T08-P4-verification.json](T08-P4-verification.json) contains the new complete
command results, source hashes, overload counters, runner and setup provenance.

| Check | Windows | Arch Linux |
| --- | --- | --- |
| Runtime | CPython 3.14.3 / SQLite 3.50.4 / Windows 11 | CPython 3.14.8 / SQLite 3.54.0 / kernel 7.2.9-arch1-1 |
| Applicable unchanged lock pins | 36 matched | 35 matched; Windows-only colorama excluded |
| Focused DB executor tests | 8 passed in 0.27 s | 8 passed in 0.39 s |
| All P4 HTTP + health | 94 passed in 44.87 s | 94 passed in 44.80 s |
| Separate bounded HTTP overload reproduction | 1 passed in 2.88 s | 1 passed in 1.98 s |
| Real TCP source/HTTP selection | 1 passed in 2.30 s | 1 passed in 2.37 s |
| P2 lifecycle/storage | 127 passed in 4.56 s | 127 passed in 4.73 s |
| Explicit migration cycle | 1 passed in 0.49 s | 1 passed in 0.47 s |
| Full safe regression | 833 passed, 8 intentional WAL skips in 65.02 s | 833 passed, 8 intentional WAL skips in 68.65 s |
| Dependencies / pip check | Ten imports / no broken requirements | Ten imports / no broken requirements |
| Startup / health / integrity / FK / drainage | All assertions passed | All assertions passed |

The safe suite collected 841 cases per platform. Twelve added regression cases
are eight focused executor cases and four HTTP cases. The HTTP selection now
contains 93 P4 cases and one health case. Warnings are errors; the unchanged eight
WAL exclusions remain enforced on both platforms. Selections overlap the full
suite and are not additive. No WAL or historical all-mode workload ran.

New deterministic coverage includes 32 occupied slots and immediate rejection,
128 further rejected submissions without queue growth, context propagation,
success/failure reuse, submission failure, concurrent/cancelled shutdown, startup
allocation failure, silent abandoned exceptions, real SQLite lifecycle drainage,
shared scheduling across every auth path, unchanged P1 accounting, and repeated
cancelled HTTP waves with recovery. One focused test deliberately limits worker
startup to one thread to verify 31 queued admitted jobs retain their reservations
after cancellation; production worker capacity remains 32.

The bounded overload test uses injected local ASGI requests and real disposable
P2 SQLite. On **each** platform: 224 attempts, 32 admitted native jobs, 32 cancelled
HTTP callers, 192 generic 503 rejections across three 64-request waves; peak
reservations 32, sampled queue peak during submission 0, queue samples during
rejected waves [0, 0, 0], all 32 native operations completed, zero reservations
after drain, and a subsequent /auth/me returned 200. HTTP fixture teardown then
asserts closed admission, zero reservations and no live DB worker threads.
Queue sampling is diagnostic; the admission invariant supplies the finite bound.
No native job is claimed rolled back merely because its HTTP caller was cancelled.

Both platforms verified the same **93 source-file hashes before and after** the
final runs. The two later report/evidence files are excluded to avoid circular
hashing; all implementation/tests/design/dependency/migration files are included.
The portable JSON records the exact new manifest SHA-256. There are now 95 total
source files. Windows reused the pin-validated isolated environment. Arch used a
fresh private directory `/home/hasan/t08-p4-rev01-verify.7LlO02st`, fresh venv,
unchanged lock and editable --no-build-isolation --no-deps install; all setup and
verification exits were zero. Established SSH used IdentitiesOnly, BatchMode and
strict host checking; prior guest evidence and local review packages were retained.
Local orchestration remains in `.venv-t08-p4-rev01-verification`.

After the usage-limit interruption, recovery confirmed that every one of the 93
tested files still matched both platform manifests. All ten verification commands
on each platform had completed successfully; none required repeating. No relevant
local test/server processes or verification SQLite files remained, and the Arch
read-only recovery check found no relevant processes, open SQLite handles, kernel
locks or verification database artifacts. Remaining work was evidence JSON
assembly and final documentation/scope checks. The historical and completed test
records were preserved; no implementation or test was changed during recovery.

### Compatibility and connection limits

The 32 DB execution threads match the approved section 3.1 experimental capacity;
the event loop and existing startup/shutdown/hash threads are distinct and must
be recorded separately. One app worker, concurrency 1/5/20, 18 runs per platform,
1000 requests per run, timeouts, latency/error gates and SQLite policies are
unchanged. Twenty closed-loop clients have at most 20 simultaneous DB jobs because
/auth/me's two calls are sequential; the bound therefore does not mandate normal
profile rejection. This arithmetic and repository testing do not prove the P6
thresholds. Future measured overload 503s must not be disguised as tolerated
SQLite busy failures or omitted from latency/error accounting.

Bounding DB work is not complete HTTP overload control. Uvicorn still has no
configured total connection/task cap: TCP connections, idle/slow requests, response
buffers and unrelated HTTP work remain separate resources. A further connection/
request guard needs deployment-specific availability review before later
acceptance, including Caddy behavior, keep-alive counting, fairness, trusted-proxy
identity and health/logout availability. No arbitrary global limit was introduced
in this correction. Cancelled native jobs can temporarily occupy all slots;
saturation may deny logout or session reads, and there is no reserved logout lane.
Fixed 32 threads also impose native stack/connection overhead and do not remove
SQLite single-writer serialization.

The supplied independent correction-review decision below resolves P4-REV-01
within this approved DB-work scope and supports qualified P4 acceptance together
with the earlier P4 review. P6 real HTTP contention and deployed TLS/browser
acceptance, conditional/open Gate A and unresolved P1-EX-WIN-NOSWAP-01 remain
unchanged. No P5/P6 work, push or merge is included.

## Qualified P4 acceptance, 2026-10-23

Independent static review identified medium-severity P4-REV-01: unbounded pending
DB offloads. The independent correction-review decision supplied by the user on
2026-10-23 records that the reviewer inspected the actual correction implementation
and tests, verified package integrity and source hashes, and independently ran:

- Eight bounded database executor tests: passed.
- Four correction-focused HTTP tests: passed.

No blocking issue was identified within the reviewed correction scope. The
earlier independent P4 review and this focused correction review together support
**qualified P4 acceptance**. This is neither production readiness nor unconditional
security approval, a guarantee of absence of vulnerabilities, or full T08 acceptance.

**P4-REV-01: resolved within its approved bounded-database-work scope.** One
lifespan-owned executor allows at most **32 total outstanding admitted database
jobs**, counting both running jobs and temporarily queued work, with at most 32
worker threads. Admission is nonblocking; excess work receives generic 503.
Cancelled callers retain the native job's reservation until physical completion.
This resolution does not bound total HTTP connection or request concurrency.

The evidence sources remain distinct:

| Evidence | Scope and provenance |
| --- | --- |
| Independent source inspection | Actual correction implementation/tests and package integrity/source hashes; no blocking issue within that reviewed scope. |
| Independent execution | Eight executor tests and four correction-focused HTTP tests passed, as recorded in the supplied review decision. |
| Recorded Windows verification | 833 passed, 8 intentional WAL skips; executed by the implementation agent, not independently rerun by the reviewer. |
| Recorded Arch verification | 833 passed, 8 intentional WAL skips; executed by the implementation agent, not independently rerun by the reviewer. |

The platform records, commands and manifests in T08-P4-verification.json are
preserved as pre-acceptance verification evidence, including their then-pending
review status. The current acceptance decision is recorded here; the independent
reviewer's 12 targeted passes do not imply an independent rerun of either complete
833-test platform suite and are not additional unique cases to add to that total.
The accepted implementation/tests match the reviewed correction package; only
this report is updated to record the supplied acceptance decision.

Final local pre-commit verification on 2026-10-23 ran
`python -W error scripts/check_t07.py`: **833 passed, 8 intentional WAL skips**
in 55.57 seconds, with 841 collected. The unchanged DELETE-only guard excluded
the same eight WAL cases; no historical all-mode workload ran. This final run
was executed by the implementation agent. `git diff --check` passed. Implementation,
tests, migrations and the historical verification JSON were unchanged during
acceptance recording.

### Remaining acceptance obligations

Remaining risks/obligations include trusted-local-process impersonation of a
loopback proxy; dependency on the supported raw-peer launcher; DB commit/cancel
uncertainty and orphan rows; separate display-name reading; runtime thread-pool
and overall network capacity not formally measured; and privileged direct SQL
outside the application's trust boundary. No production-readiness claim follows.

P6 must still run section 3.1's 18 HTTP contention runs per platform (1000
requests per run with all specified latency/error/integrity gates and forced-lock
recovery), and section 9.1's real trusted-TLS/Caddy/browser/cookie/Origin/CSRF
procedure under the approved --no-proxy-headers amendment. No actual Caddy header
sanitization, TLS trust chain or browser Secure-cookie behavior was accepted from
these backend checks. P5 bootstrap/cleanup CLIs and P6 work were not begun.

Total HTTP connection concurrency remains outside this correction's bound.
Cancelled session insertions may still commit without token delivery. Formal P6
HTTP contention and HTTPS/browser gates remain outstanding. Gate A remains
conditional/open, P1-EX-WIN-NOSWAP-01 remains unresolved/unproven, and full T08
acceptance is not granted. The verification/review-package snapshots described
above were uncommitted; this report records qualified acceptance for the local
P4 commit. No push or merge is included.
