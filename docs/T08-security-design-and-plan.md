# T08 security decision record and acceptance plan

## 2026-10-24 owner decision: qualified MVP scope, incomplete acceptance

This continuation supersedes the original planning-only authorization statements
below. The owner authorized the transaction-time correction and bounded fair
writer admission, then stopped further performance redesign for the university
MVP. Functional/security verification in the tested scope passed on both OSes;
the full section 3.1 performance gate did not pass: 35/36 runs passed, and Arch
separate-session concurrency 20 repetition 3 p95 293.909902 ms >250 ms remains
unresolved (T08-P6-EX-ARCH-P95-01). Thresholds and SQLite policies are unchanged.

The owner explicitly authorized independent held-writer failure/recovery checks
despite that miss. Both passed with bounded generic 503, recovery, integrity/FK
and session/shutdown invariants. This sequence deviation does not retroactively
pass performance acceptance. University MVP development readiness is submitted
for owner review with that exception; Gate A remains conditional/open. Phase B
HTTPS/browser acceptance remains unverified. No full T08 acceptance or production
certification is granted. P1 Windows no-swap and prior P4/P5 limitations remain.
See [qualified status and evidence](T08-P6-MVP-qualified-status.md).

The original plan and prior amendments below are historical; their original
authorization and unexecuted-check statements describe their respective dates.

---

Status: final review corrections to the conditionally accepted architecture,
2026-10-23; detailed policies remain subject to independent acceptance.
This record itself authorizes no implementation. The subsequent user request
explicitly authorizes P1 only, on `feature/t08-authentication-access-control`;
see [P1 implementation evidence](T08-P1-password-security.md). P2–P6 remain
unauthorized. Baseline: `main`,
`b403b464fafa9d68c28ab7a7230d9587e113adba`; initially clean and aligned with
local `origin/main`. No network fetch or new platform verification is implied.
Gate A remains conditional; production readiness is not granted.

## 1. Authority, evidence and boundary

The recovered attachment from conversation `6ada2a5f-0c30-83eb-9277-720c20d2b153`
(title: `تحليل نطاق المشروع`) has SHA-256
`5848622a877d23ce538f333bb0be8f572d1a8fe8d264dd379369b86c190bc867`.
It was re-read for this plan; its temporary preview is not a durable repository
source. References below identify attachment line numbers, not invented SRS IDs.

| ID | Verified source and requirement |
| --- | --- |
| R1 | Sprint 1 plan 1692–1698: login/logout, password hashes, sessions, protected routes and Administrator/Viewer authorization. |
| R2 | 1698: reject wrong passwords; logout invalidates the session; Viewer cannot modify business data through direct HTTP. |
| R3 | 1761–1762: valid/invalid login, logout, expiry, Administrator allowed, Viewer denied, direct HTTP tests. |
| R4 | 1756 and 1766: actual Windows and Arch execution; mocks alone do not establish platform acceptance. |
| B1 | 1700–1706 and 1763: account creation, role changes, disabling, password reset and last-Administrator protection belong to T09. |

The architecture security table at 789–802 proposes suitable hashing such as
Argon2id, secure sessions, backend checks, cookie-related CSRF, localhost exposure
and secret-safe auditing. It does not specify numerical security settings.
The complete SRS v1.3 and detailed Use Case Analysis v1.1 remain unavailable.
No conflict was found in the recovered excerpts; absence of a conflict in the
complete unavailable documents cannot be established.

The current request adopts the design directions for detailed review. All
numerical policies below are T08 design choices, not recovered SRS provisions or
production capacity claims. Recovered R1–R4 remain authoritative.

T08 includes authentication, sessions, reusable backend access policy, minimal
login presentation and the expressly requested first-Administrator CLI exception
to B1. No general account CRUD, self-registration, password reset, MFA, OAuth,
device operations, dashboard or T09/T10 implementation is included.

Existing evidence: [T07 report](T07-data-model-migrations.md),
[conditional Gate A](Gate-A-conditional-decision.md),
[User/Role metadata](../src/network_monitoring/infrastructure/persistence/models.py),
[DELETE connection policy](../src/network_monitoring/infrastructure/persistence/database.py),
[application factory](../src/network_monitoring/main.py) and
[current health route](../src/network_monitoring/presentation/routes.py).
Users currently have unique, case-sensitive usernames, password hashes, enabled
flags and role references. Roles are Administrator/Viewer; no sessions or default
credentials exist. Preserve these contracts.

## 2. Passwords, input and resource policy

- Use `argon2-cffi`, explicitly selecting Argon2id v19: memory 65536 KiB,
  time cost 3, parallelism 1, random 16-byte salt and 32-byte hash output.
  Store the encoded hash only. No pepper, truncation or password normalization.
- New bootstrap passwords: 15–128 Unicode code points and at most 512 UTF-8
  bytes; allow spaces and Unicode, without composition rules. Login accepts
  1–128 code points subject to the same byte limit, allowing verification of
  existing valid hashes. Reject unencodable input and NUL consistently.
- Username input: 1–128 code points, at most 512 UTF-8 bytes, no NUL/control
  characters. Preserve case and whitespace exactly; no case-folding or trimming.
  Existing out-of-policy stored usernames require explicit review, not mutation.
- Login accepts a bounded JSON credential body, maximum 4096 bytes enforced while
  reading, even without Content-Length; unsupported content types return 415,
  oversize 413, invalid field structure 422. The minimal login page submits JSON
  with a CSRF header. Never put credentials in URLs. No form parser dependency.
- Validate encoded stored hashes before allocating Argon2 resources. For T08,
  accept only the selected algorithm/version/parameter profile and output/salt
  sizes. Unsupported or malformed hashes fail closed, require operator review,
  and use dummy verification for a generic credential failure. No automatic
  interpretation of arbitrary hash parameters or silent password conversion.
- Unknown and disabled accounts run the same bounded dummy Argon2 verification
  as incorrect credentials; return the same 401 body. This reduces enumeration
  signals without claiming timing indistinguishability.
- One dedicated executor, at most two running hash jobs and no waiting backlog.
  Acquire capacity before submission; third concurrent request receives 503 with
  Retry-After 1. Cancellation retains its permit until native work actually ends.
  Run hashing outside database transactions and the event loop. The two jobs use
  about 128 MiB of Argon2 working memory plus process/library overhead; measure it.

Before acceptance, pin an exact `argon2-cffi` version and its transitive binding
using the existing lock approach, after clean Python 3.14 installations on both
platforms. No version or wheel compatibility is claimed verified today.
Benchmark 20 sequential hashes and verifies after warm-up plus two concurrent
jobs; record median, p95, wall time and observed memory on each platform. The
proposed responsiveness target is p95 <= 1 second per operation without swapping;
a miss blocks acceptance pending parameter/resource review, not automatic weakening.
Measure request cancellation and executor shutdown too. No hard native-call
deadline is claimed: Python cancellation cannot forcibly stop an Argon2 call.

## 3. Session schema and lifecycle

Add Alembic revision `0002` with parent `0001`; never edit revision 0001.
Add `auth_sessions` only, with identical metadata and migration constraints:

| Column | Storage and invariant |
| --- | --- |
| token_digest | TEXT primary key, exactly 64 lowercase hexadecimal characters; explicit `typeof() = 'text'`. SHA-256 of 32 random token bytes. |
| user_id | Required INTEGER, `typeof() = 'integer'`, FK users.id ON DELETE RESTRICT. |
| created_at_us | Required INTEGER >= 0; UTC epoch microseconds, explicit storage check. |
| last_seen_at_us | Required INTEGER >= created_at_us and < absolute_expires_at_us. |
| absolute_expires_at_us | Required INTEGER, exactly created_at_us + 43,200,000,000 (12 hours); guard SQLite integer range. |
| revoked_at_us | NULL or INTEGER >= created_at_us. Terminal: once non-NULL it cannot be cleared or changed. |

Use database checks for all storage/range rules. An update trigger enforces
immutable digest, user, creation and absolute expiry; nondecreasing last-seen;
terminal revocation; and no last-seen modification after revocation. Mirror it
in metadata creation and migration. Index user_id, absolute_expires_at_us,
last_seen_at_us and revoked_at_us for bounded lookup/cleanup. No raw token, CSRF
token, password, IP address or copied role is persisted in this table.

Generate a fresh 32-byte random token on each successful login, encode canonical
unpadded base64url for transport; decode and validate exact length before lookup.
Multiple sessions are permitted. A new login creates a new row without revoking
other sessions. Issue the cookie only after commit. Recheck enabled status and
that the password hash has not changed in the short session-creation transaction
after password verification. On a race, fail the login and require a new attempt.

For every protected request, atomically validate the token, nonrevocation, current
enabled user and recognized current role, then touch last_seen_at_us. Expire when
`now >= absolute_expires_at_us` OR `now - last_seen_at_us >= 1,800,000,000` (30 min).
Equality expires. Capture session transaction-evaluation time once, immediately
after the existing BEGIN IMMEDIATE writer reservation succeeds and before
authorization/expiry predicates or the activity update; never extend absolute
expiry. Approved T08-P6 transaction-time amendment (2026-10-24): this replaces
the prior pre-lock request-entry sample for live authenticated session resolution,
including an existing-session check during login. It prevents writer-lock
overtaking from misclassifying an earlier request as clock rollback. Keep the
injectable validated clock; its one evaluation occurs in the native DB worker.
Failure-only diagnosis reuses that exact sample without reading the clock again.
Explicit integer evaluation times remain supported for deterministic tests and
storage operations. Requests expiring while waiting for the writer reservation
fail at transaction-evaluation time; genuine time behind stored creation or
last-seen still fails closed. Login proof/issuance, logout and cleanup time
contracts remain unchanged outside this session-resolution amendment.
Use a conditional UPDATE with these predicates and require one affected row;
failure means unauthenticated. Resolve the role in the same short transaction.
Evaluate the route's required capability before touching activity; a denied
request must not extend expiry. Commit before returning a principal; no
sliding-write debounce in T08. Application-layer checks remain required too.
Clock moving behind last-seen or creation fails closed with a safe diagnostic;
UTC synchronization is an operational requirement. Test boundary/race cases.

Approved T08-P6 bounded writer-admission amendment (2026-10-24): each application
SQLite engine owns one FIFO-style writer gate shared by all its existing
`sqlite_begin_immediate=True` transactions (session insert/touch/revoke/cleanup
and same-engine bootstrap). Ticket order is defined at gate enqueue, not HTTP
entry or executor submission. One owner plus waiters is capped at 32. In the
running application every waiter is native work already counted inside the
unchanged DatabaseExecutor 32-outstanding-job bound; no extra HTTP/executor queue
is introduced. Full admission rejects immediately. Waiting tickets have a
separate five-second monotonic deadline and withdraw safely on expiry, with the
existing generic storage-failure HTTP mapping. Contended synchronous event-loop
misuse rejects instead of waiting. Normal writers wait only in native workers;
the short bookkeeping mutex is never held across SQLite calls.

Acquire the ticket before BEGIN IMMEDIATE and retain it through actual native
COMMIT/ROLLBACK or connection close, including failed commit/cleanup paths. A
SQLAlchemy pre-commit event is not transaction completion. Cancelled callers do
not cancel native work, release the writer ticket or free its executor slot
early; shutdown drains native work before disposing the engine. Reads keep their
independent deferred transactions and bypass the gate. NullPool connection
initialization/PRAGMA verification precedes admission; DELETE/FULL/FK ON and the
native 5000 ms busy timeout remain unchanged. The admission deadline is distinct
from that busy timeout and from HTTP deadlines; combined native time is not a
six-second execution guarantee. Sample live session time only after the actual
BEGIN succeeds, never on ticket admission. Atomic authorization, expiry/rollback
checks and commit-before-principal remain unchanged. No fairness is claimed for
separate engines/processes or independent external writers; SQLite still governs
their locking. Existing migration/fixture deferred SQL is outside live flagged
writer admission, not a bypass used by any current application write path.

Touching every authenticated request intentionally creates DELETE-mode write
contention. Do not conceal lock errors with retries. Return generic 503 on
storage contention/failure, never authenticate from a stale cache. Authorization
reflects state at the transaction's check, not a promise to cancel in-flight work
after a later T09 role change. Future business mutations must recheck their
authorization within their own transaction.

### 3.1 DELETE-mode concurrent session-touch gate

Keep the atomic checks and per-authorized-request touch above unchanged. The
following is a reproducible experimental acceptance workload, not an approved
production workload or a device-count limit. Run on Windows and Arch at the same
implementation commit, on local storage, one app worker and the existing NullPool,
DELETE/FULL/FK ON and candidate 5000 ms timeout. Record CPU/RAM, storage, OS,
Python/SQLite/dependency versions, server thread capacity (fix at 32 for this
experiment), load-driver version and settings. No proxy, TLS, hashing or login
admission activity is included in this isolated session contention measurement.

Approved P4-REV-01 correction (2026-10-23): the authentication DB execution pool
has 32-worker capacity and at most 32 admitted outstanding jobs, with nonblocking
rejection rather than an additional waiting backlog. This is the 32-thread DB
service capacity for this experiment; record other lifecycle/hash threads
separately rather than claiming a 32-thread total-process limit. Keep one app
worker and every matrix, workload and acceptance threshold below unchanged.

Use a real loopback HTTP server and independent SQLAlchemy connections; no shared
SQLite connection or solely in-process HTTP transport. Before each run, prepare a
fresh disposable revision-0002 file with enabled Administrator/Viewer fixtures,
valid nonexpired sessions and credentials kept only in test memory. No fixture
secrets or raw tokens appear in results. Exercise GET /auth/me and assert its
expected identity/role, thus including the production authorization/touch path.

Run both profiles: (A) all clients share one session; (B) each client uses its
own session, alternating the two roles. For each profile, use concurrency 1, 5
and 20, with 3 independent repetitions per level: 18 measured runs. Warm up with
100 successful sequential requests, reset activity/metrics, then perform exactly
1000 requests per run. Use a start barrier and fixed closed-loop clients, at most
one outstanding request per client, no think time or retries, HTTP keep-alive;
each client performs 1000/concurrency requests. Record actual achieved throughput
rather than claiming a fixed offered rate. Give each request a 6-second client
deadline and each measured run a 120-second wall-clock deadline; stop and fail on
deadline, counting unfinished requests instead of excluding them. Close clients,
server and connections before deleting disposable files.

Record attempted/completed/200 counts, all status/error counts, specifically
SQLite busy/locked errors mapped to generic 503, elapsed time, requests/second,
and nearest-rank p50/p95/p99/max request latency (monotonic start through complete
body). Include successful and failed completed requests in latency distributions;
report timeouts/unfinished work separately, never omit them. Report successful-only
latencies too. Verify immutable session fields, nondecreasing activity, no
revocations, expected row counts, integrity_check=ok and zero FK violations.

Every measured run must meet all gates: 1000 completed, no client/run deadline,
overall p95 <=250 ms and p99 <=1000 ms, busy-error rate <=0.1% (at most 1/1000),
zero other failures or incorrect/unauthorized responses, and all integrity checks
passing. These numerical thresholds are proposed T08 review gates. Report each
run separately; do not average away a failure. A small tolerated handled busy rate
is not a promise of outage-free operation. Separately inject a held writer lock
beyond the busy timeout to prove bounded, generic 503 and subsequent recovery;
this deliberate failure is excluded from normal-load rate/latency gates but must
be reported. A threshold miss blocks implementation acceptance and requires design
review. Do not silently debounce touches, cache authorization, increase timeouts,
add retries, change atomic semantics, or switch journal mode to obtain a pass.

### 3.2 Exact logout and replay policy

Logout is a narrow terminal-state operation, not a bypass of the ordinary
principal dependency. Process POST /auth/logout in this order: validate allowed
Host/HTTPS/Origin (or Referer fallback), parse one canonical session cookie,
validate its bound CSRF header under the current key, then look up its digest in
a dedicated short transaction. Duplicate session cookies are malformed. CSRF and
origin failures return 403, do not touch storage or clear a valid cookie. Missing
cookie returns 401; malformed encoding/length/duplicates return 400; both clear
the session cookie defensively and never query an attacker-supplied raw token.

| State after valid cookie syntax and CSRF | Exact outcome |
| --- | --- |
| Row exists and is not revoked | Atomically set revoked_at_us once, commit, clear cookie, return empty 204. Allow revoking an expired session or a now-disabled user's session; this grants no principal or business access. |
| Same row already revoked | Confirm terminal state, leave revoked_at_us and last_seen_at_us unchanged, clear cookie, return empty 204. This is the only successful replay path. |
| Digest has no row (never issued or already cleaned up) | Generic 401 and clear cookie after successful lookup; never insert a row or claim a valid replay. |
| Lookup/update/commit fails | Generic 503, no success cookie-clearing response; rollback and retain terminal-state guarantees. |

Use conditional revocation and a transactional re-read if another logout won the
race; two simultaneous valid logouts may both return 204 but set only one terminal
timestamp. No activity touch, principal creation, session creation or other
session revocation occurs. Ordinary protected routes still reject this cookie.
The replay exception applies only to logout, requires the original cookie and
matching CSRF proof, and does not depend on the user remaining enabled. A copied
cookie without the proof is insufficient. Wrong or other-session CSRF returns
403, even for an unknown digest; status differences are not a public token oracle
without first possessing a valid CSRF proof. Secret rotation invalidates old CSRF
proofs (403); cleanup removes replay recognition (401). Thus idempotent success is
guaranteed while the revoked row is retained and its CSRF key remains current,
not forever. Test replay explicitly by resending the captured cookie/header from
memory after the browser has processed the clearing response.

Cleanup is an explicit offline maintenance CLI, not a scheduler: delete only
revoked or expired rows in batches <=100, at most 10 batches per invocation, one
transaction per batch. Report counts only; never remove active sessions. Expiry
is enforced independently of cleanup. At 10,000 retained rows, login may perform
one eligible-row batch cleanup, then reject creation with 503 if still full;
serialize count/insert under a write reservation. This cap is an experimental
session-storage bound, not a device limit or approved production requirement.
GETs do not trigger cleanup. Operators must schedule maintenance outside T08.

## 4. Cookies, CSRF and deployment

Two explicit modes; no auto-detection or silent downgrade:

- `local-development`: one worker, bind 127.0.0.1, HTTP allowed solely for local
  development; cookie `nm_session`, HttpOnly, SameSite=Lax, Path=/, no Domain,
  Secure=false. Only loopback hosts/origins are configured. Refuse a non-loopback
  bind in the supplied launcher. Other programs on the host remain a threat.
- `deployed`: HTTPS required; cookie `__Host-nm_session`, Secure, HttpOnly,
  SameSite=Lax, Path=/, no Domain. Reject insecure authentication traffic rather
  than redirecting credential POST bodies. TLS termination needs explicit trusted
  proxy addresses and a fixed external origin; never trust arbitrary forwarded
  headers. Public HTTP LAN authentication is unsupported.

Use a browser-session cookie without persistent Max-Age; server expiry is
authoritative even if the browser restores cookies. Set Cache-Control: no-store
on login, token and authenticated responses. Credentialed cross-origin CORS is
disabled; validate configured Host and Origin. Development docs are opt-in in
local-development only; `/docs`, `/redoc`, `/openapi.json` are absent in deployed
mode. Unsafe HTTP methods must never perform business mutations without policy.

Require an operator-generated, persistently configured secret of >=32 random
bytes, separate from passwords and token digests, shared across restarts; fail
startup without it. No generated default secret or committed value. Use HMAC-SHA256
with separate domain labels for login-CSRF, session-CSRF and throttle keys.

Login CSRF uses a signed double-submit context: GET /auth/login creates a 32-byte
nonce and signed expiry (10 minutes), set in a matching host-only HttpOnly cookie
(`nm_login_csrf` locally; `__Host-nm_login_csrf` deployed). Return the signed value
in the page for an X-CSRF-Token header. Require exact constant-time equality to
the cookie, valid HMAC, canonical encoding and unexpired context. No database
pre-sessions are created. Wrong credentials may reuse the context until expiry;
success clears it. Reject POST login from an already authenticated session with
409; users must log out before switching accounts.

Authenticated CSRF token = base64url HMAC over the decoded session token with
the session-CSRF domain label; expose it only via same-origin login response or
GET /auth/csrf. Validate X-CSRF-Token in constant time on every authenticated
state-changing request, including logout, before any session touch or business
mutation. Also reject cross-origin Origin (fallback Referer; reject if neither
is usable for these browser unsafe requests). SameSite is defense in depth.
No tokens in URLs, logs or database; token endpoints have no CORS access.
Tokens are stable within a session, independently bound across sessions, and
rotate at new login; revoked/expired sessions cannot authorize business mutations
or ordinary protected routes. Only the terminal logout operation in section 3.2
accepts their previously bound proof; it never supplies a principal.
Secret rotation invalidates outstanding CSRF contexts; active clients must fetch
a new authenticated token. It does not itself revoke session cookies.

## 5. Throttling and failure behavior

Supported T08 deployment: exactly one application worker/process. Persistent
sessions survive restart, but throttling is process-local and resets at restart.
Multiple instances/workers are unsupported until a shared limiter is reviewed;
known multi-worker launcher configuration must fail validation. Another unmanaged
process cannot reliably be detected; enforce this operationally as well.

Under one lock, admit login attempts using monotonic rolling windows: at most
5 per exact username per 15 minutes, 20 per source IPv4/IPv6 address per 15 minutes,
and 60 globally per minute. Apply to known and unknown names identically, before
lookup/hash; successes count too. Derive username keys with keyed HMAC and use
the actual connection peer unless the proxy is explicitly trusted. Blocked
requests return generic 429 plus rounded-up Retry-After until the limiting window
opens; they neither append entries nor extend blocking. No user-account lockout
state or T09 changes. Per-name throttling allows deliberate denial of another
user's login; source/global limits and recovery windows bound, but do not remove,
this tradeoff. It is not distributed-attack protection.

Bound maps to 1024 username keys and 1024 source keys; per-key deque lengths to
their limits, global deque to 60. Purge expired entries during admission, never
evict live entries to bypass limits; full live maps return generic 503,
Retry-After 60. Reserve all applicable attempt slots atomically, then try the
two-job Argon2 capacity gate. Capacity rejection still consumes reserved attempts.
Invalid structural credential requests consume a credential source/global slot
only. GET /auth/login uses a completely separate context-issuance limiter:
30 requests per source per minute and 300 globally per minute. Each successful
page response issues a fresh context; reloads count. No username is accepted or
looked up by this path; it consumes no credential-attempt slot and performs no
Argon2 work. Conversely credential POSTs consume no context-issuance slots.
Exhausting either limiter cannot consume, reset or extend the other's counters.

The context limiter has its own lock, at most 1024 source keys, deques of at most
30 timestamps per key and a global deque of at most 300. Apply the same monotonic
expiry, peer/proxy rules and atomic reservation; blocked GET returns 429 with the
correct Retry-After and issues no cookie/context. A full live source map returns
503 with Retry-After 60; never evict active keys. It creates no persistent rows or
unbounded pre-sessions. Both limiters are enforced before their expensive work,
and neither successful nor unsuccessful requests reveal whether a username
exists. Bounded memory and no unbounded waiting queue are acceptance conditions.

Credential failures: generic 401. Missing/expired session: 401 and clear expired
cookie. Role denial or CSRF failure: 403, without extending session activity.
Malformed request/token: bounded generic rejection; never echo attacker input.
The exact logout-specific 204/400/401/403/503 behavior in section 3.2 takes
precedence over ordinary session rejection; it never enables another endpoint.
Storage/hash service failures: generic 503 with fixed diagnostic codes, not SQL,
encoded hashes or raw exception text. Do not log request bodies, cookies,
Authorization/CSRF headers, passwords or returned tokens. Structured auth events
may record outcome codes and known user ID; throttle keys are not logged.
No redirect destination input is supported in T08, avoiding open redirects.
No authentication result implies ICMP/SNMP/device state.

Approved P4-REV-01 DB scheduling boundary: every HTTP authentication SQLite
offload, including /auth/me's separate username read, uses one lifespan-owned
32-worker executor with at most 32 total admitted jobs. Reserve capacity atomically
before submission without waiting; saturation is generic 503, without a new
Retry-After policy. Keep P1 attempt accounting and P2 transactions/settings intact.
Caller cancellation cannot release a running or queued native job's reservation;
retain it until actual completion, consume abandoned exceptions without logging
their arguments, stop admission on shutdown and drain before engine disposal.
No repository rewrite, retries, authorization cache or debounce is permitted.

This job bound does not bound total TCP connections, idle requests, response
buffers or unrelated HTTP work. Broader connection/request admission remains a
separate deployment-availability review item; this correction does not introduce
an arbitrary Uvicorn concurrency limit or claim complete HTTP overload protection.
Per-call admission also does not make an entire HTTP request one transaction:
/auth/me may commit its authorized touch before a later display read returns 503.

## 6. Route and permission inventory

| Route | Access and behavior |
| --- | --- |
| GET /health | Public; preserve existing response and startup smoke contract. |
| GET /auth/login | Public, separate context-issuance limiter; no credential-attempt consumption or business mutation. |
| POST /auth/login | Public credentials + login CSRF, throttle and hash capacity gates. |
| GET /auth/me | Enabled Administrator or Viewer; return ID, username, role only. |
| GET /auth/csrf | Enabled authenticated session; return only its derived CSRF token. |
| POST /auth/logout | Dedicated terminal-state handler per section 3.2; valid retained replay returns 204, never a principal. |
| Documentation URLs | Local-development opt-in only; otherwise 404. |
| Unknown routes | 404; no permissive fallback authorization. |

Administrator and Viewer may perform their own login/logout: R2's modification
ban means protected business mutations, not prohibition of session lifecycle.
Future business endpoints require explicit capability assignment, deny-by-default
backend enforcement and application-layer checks. T08 adds no account-management
or device endpoints. Tests mount read/admin-mutation sentinel routes on a separate
test app only; enumerate production routes to prove sentinels cannot ship.
Test direct POST/PUT/PATCH/DELETE and any attempted GET mutation, independent of UI.

## 7. First-Administrator bootstrap

An offline CLI prompts for username and password twice using hidden password
input. No password arguments, environment password, defaults or startup seeding.
Validate/hash before opening the transaction. Then acquire BEGIN IMMEDIATE on a
dedicated connection using the existing DELETE/FULL/FK/timeout configuration:
recheck that users is empty, find/create the two fixed roles, insert the first
enabled Administrator and commit together. Refuse if any user exists, even if all
are disabled; recovery is outside this exception. Do not create a general CLI
user-management facility.

Use a reviewed transaction hook/mode for this dedicated path; do not nest BEGIN
IMMEDIATE inside the existing SQLAlchemy BEGIN hook or weaken ordinary connections.
Two simultaneous invocations: at most one commits; the other either waits and
refuses after recheck, or reports a handled busy error. Roll back role/user writes
on every failure, close the connection, and print no credentials/hash. Retrying
is an explicit operator action, never a hidden retry loop. Hashing failure leaves
the database untouched. CLI and application data files require OS access controls.

## 8. Implementation sequence and acceptance gates

These are planned tasks, not work performed. Each gate must pass before the next.

| Step | Work and expected files | Gate |
| --- | --- | --- |
| P0 | Review this record against recovered authoritative criteria; record unavailable SRS/UC material; freeze policies and deployment mode. | Explicit implementation authorization; no conflict with available authoritative requirements. |
| P1 | Password/config adapters, bounded input/admission/executor; `pyproject.toml`, lock, dev import check, secret-free example config. | Clean Python 3.14 installation on Windows/Arch; exact compatible pins, hashes, Unicode/input/redaction tests; benchmark evidence. |
| P2 | `auth_sessions` metadata, additive `migrations/versions/0002_*`, session repository and explicit transaction mode. | Metadata/migration parity, storage/terminal constraints, disposable upgrade/repeated upgrade/check/downgrade/re-upgrade/check; rollback/FK/integrity tests. Preserve 0001. |
| P3 | Domain capabilities; application auth/session ports and use cases; infrastructure implementations. | Deterministic lifecycle, expiry, multiple-session isolation, exact replay/cleanup/cap/race/failure tests. |
| P4 | Presentation auth routes/dependencies/login template and minimal static submission, config/composition-root wiring. | Full route/CSRF/cookie/Host/Origin/RBAC/throttle tests; no test sentinel routes in production. |
| P5 | Narrow bootstrap and cleanup CLIs with usage documentation. | Concurrent bootstrap, rollback, existing-user refusal, bounded cleanup and secret-free output tests. |
| P6 | Full safe regression, section 3.1 benchmark and section 9.1 TLS/browser procedure on both platforms; update this record with actual commands/results. | Every per-run threshold and security assertion passes; independent acceptance review; no automatic T09/T10 start, push, merge or Gate A closure. |

Candidate source locations: `domain/permissions.py`, `application/auth.py` and
auth ports, `infrastructure/auth/` adapters, persistence metadata/session repository,
`presentation/auth.py` and dependencies/templates/static, `main.py`, bootstrap
and cleanup scripts, `tests/test_auth*.py`, session/migration tests, README and
secret-free configuration documentation. These paths are proposals, not existing
files or changes made by this planning task. Keep dependencies outward from
domain/application; preserve the modular monolith and T03–T07 contracts.

## 9. Windows and Arch acceptance matrix

All rows require actual execution and separately recorded results on Windows and
Arch, against the same implementation commit. Tests use injected clocks/fakes
where appropriate plus real file-backed disposable DELETE databases.

| Coverage | Evidence required on each platform | Basis |
| --- | --- | --- |
| Passwords | Correct/wrong/unknown/disabled login; input boundaries/Unicode; malformed/oversized hash parameters; no plaintext storage/logging; Argon2 benchmark and dependency import. | R1/R2 + design |
| Sessions | Idle 30 min / absolute 12 h exact boundaries, sliding updates, restart persistence, two sessions independent; first/repeated/concurrent logout 204 without timestamp changes; missing/unknown/cleaned 401, malformed/duplicate 400, wrong/cross-session CSRF 403, storage failure 503; no principal/resurrection, backward clock. | R1–R3 + design |
| Concurrency | Section 3.1: 18 runs/platform, each 1000 complete requests, p95 <=250 ms, p99 <=1000 ms, <=1 handled busy failure, zero other failures; simultaneous touches/logout, disabled/hash-change race, cap/cleanup races, separate forced-lock recovery. | Design |
| RBAC | Anonymous denied; Viewer reads but cannot mutate; Administrator permitted; fresh role/enabled lookup; missing/unknown roles denied; application-layer bypass attempts. | R1–R3 |
| CSRF/cookies | Missing/wrong/expired/cross-session/login context, forged signature, login fixation, Origin/Referer checks, logout replay, flags/scopes, no CORS/cache/token leak; real local HTTP and deployed HTTPS browser flow. | Design |
| Resource controls | Independent GET-context (30/source/min, 300/global/min) and POST-credential budgets; flooding GET cannot consume POST slots or vice versa; exact rolling boundaries, unknown-name parity/flood, bounded maps/deques, IPv4/IPv6 peers, spoofing, atomic admission, third hash job rejected, cancellation retains capacity. | Design |
| Schema/bootstrap | All timestamp storage and FK rules, immutable fields/terminal revocation, migration parity/cycle, two independent CLI processes, induced rollback, existing user refusal. | Design |
| HTTPS deployment | Section 9.1 trusted local TLS on both OSes; browser cookie flags/transport, Host/Origin/CSRF denials, proxy sanitization and untrusted-peer rejection. No insecure certificate bypass. | Design |
| Regression | Existing ICMP/SNMP/Syslog/persistence tests, startup and /health, dependency consistency and clean lock installation. No historical evidence changes. | R4 + preservation |

Planned commands (not executed for this documentation task): follow the README's
fresh-environment locked installation; `python scripts/check_dev_dependencies.py`,
`python -m pip check`, `python scripts/check_t07.py` (safe runner uses `-W error`),
`python scripts/check_startup.py`, and `git diff --check`. Add explicit T08 migration,
resource benchmark, concurrent CLI and browser commands during implementation.
Run `python -m alembic upgrade head`, repeated upgrade and `python -m alembic check`
on a disposable configured database, then downgrade to 0001, re-upgrade and check;
never downgrade a real database. Verify DELETE, FULL, FK, integrity_check and zero
foreign-key violations before/after failures. Record exact skip reasons/counts.

Preserve the existing WAL safety guard and eight intentional excluded WAL cases;
new WAL-marked cases must be safety-skipped before fixtures run. No WAL on SQLite
3.50.4, no historical all-mode T06 runner, and no regeneration of T06/T07 evidence.
Retain DELETE/FULL, FK ON, NullPool, short transactions and candidate 5000 ms busy
timeout. A pass does not prove zero future contention or production capacity.

### 9.1 Reproducible deployed-HTTPS procedure (Windows and Arch)

#### Approved original-peer trust amendment, 2026-10-23

The user explicitly approved moving proxy-header trust enforcement into the P4
application boundary. Uvicorn proxy processing rewrites ASGI client/scheme before
application middleware executes and does not preserve the original socket peer.
It therefore must be disabled using --no-proxy-headers in the supported launcher.
The application must preserve the original ASGI peer before normalization, reject
untrusted deployed peers, then independently validate forwarded metadata. Never
infer proxy trust from a forwarded client address or asserted HTTPS alone.

Only one X-Forwarded-Proto=https, one X-Forwarded-Host matching the configured
external authority and one X-Forwarded-For containing a canonical individual IP
are accepted from an explicitly trusted peer. Missing, duplicate, malformed,
contradictory or additional security-relevant forwarding metadata is rejected.
Forwarded and X-Forwarded-Port remain stripped by Caddy; local-development mode
accepts no proxy metadata. The validated forwarded client is used for admission
only after peer trust is established. Cookie/authorization context comes from
this validated boundary, never arbitrary headers.

Loopback source IP is an operational trust assumption, not cryptographic proof
of Caddy identity. Restrict backend/host access to trusted processes. A malicious
local process able to impersonate a trusted loopback peer remains outside that
identity guarantee. The existing Caddy strip/replace rules below are unchanged.

Required tests cover valid trusted forwarding, untrusted actual peers with forged
scheme/client headers, direct HTTP, missing/duplicate/conflicting metadata,
invalid client IP/Host/scheme, separate original and forwarded identities,
limiter source accounting and launcher refusal of proxy rewriting/multiple
workers. Run injected-ASGI tests and real loopback socket-source checks on both
platforms, identifying each as such. Neither replaces P6's trusted TLS/browser
procedure or formal HTTP contention gate.


This is a future acceptance procedure, not executed evidence. On each OS use a
disposable VM/test environment, the same implementation commit, one app worker,
a disposable DELETE database, browser, mkcert and Caddy; record exact versions.
TLS/proxy tools are test tooling, not application dependencies. Later operators
must authorize installing tooling/trusting the test CA. Do not change trust stores
or create certificates during this documentation task.

1. In a private directory outside the repository, run `mkcert -install`, then
   `mkcert -cert-file t08-cert.pem -key-file t08-key.pem localhost 127.0.0.1`.
   On Windows use PowerShell; on Arch use its shell and ensure the selected browser
   trusts this CA (including its NSS store where applicable). Record CA/leaf
   fingerprints and browser trust success, never private keys. Keep the CA private
   key and leaf private key local with restricted access. No `-k`, `--insecure`,
   certificate-warning override or ignored browser TLS errors is acceptable.
2. Configure deployed mode with external origin exactly `https://localhost:8443`,
   allowed external Host `localhost:8443`, authentication secret supplied privately,
   docs disabled and trusted proxy peer exactly `127.0.0.1` (not wildcard or all
   private networks). Start the backend on `127.0.0.1:8000`, one worker, with
   the supported launcher with Uvicorn proxy rewriting disabled:

   ```text
   python -m network_monitoring.serve --no-proxy-headers --port 8000
   ```

   Supply the validated settings above and NM_DATABASE_PATH pointing to an
   explicitly migrated database. The launcher binds the configured loopback
   address with one worker, disables access logging and enforces proxy_headers=False.
   Use
   isolated fixtures or the narrow bootstrap, never committed/default credentials.
3. Run Caddy using the following test configuration from that private directory.
   It binds loopback, disables automatic HTTP redirects, terminates TLS using the
   trusted leaf and replaces security-relevant forwarded headers. Validate with
   `caddy validate --config Caddyfile --adapter caddyfile`, then
   `caddy run --config Caddyfile --adapter caddyfile`. Keep access logs disabled or
   explicitly redacted. Start background helpers hidden on Windows if scripted.

   ```caddyfile
   {
       auto_https off
       admin off
   }
   https://localhost:8443 {
       bind 127.0.0.1
       tls t08-cert.pem t08-key.pem
       reverse_proxy 127.0.0.1:8000 {
           header_up Host localhost:8443
           header_up -Forwarded
           header_up X-Forwarded-Proto https
           header_up X-Forwarded-Host localhost:8443
           header_up X-Forwarded-For {remote_host}
           header_up -X-Forwarded-Port
       }
   }
   ```

4. In the trusted browser, open `https://localhost:8443/auth/login`, obtain the
   context and log in. Assert login-context and session Set-Cookie headers have
   their `__Host-` names, Secure, HttpOnly, SameSite=Lax, Path=/ and no Domain;
   assert clearing responses use matching scope. Browser storage confirms flags,
   JavaScript cannot read either HttpOnly cookie, and same-origin authenticated
   requests work. Confirm no-store and 404 for documentation URLs. Preserve only
   redacted observations; do not export credentialed HAR files or cookie jars.
5. Using a trusted TLS HTTP client with cookies/tokens held only in memory, assert
   valid same-origin CSRF requests succeed; missing/wrong/cross-session CSRF,
   Origin `https://attacker.invalid`, different scheme/port, and missing usable
   Origin plus Referer return 403 with no activity/revocation/business change.
   A valid Referer fallback succeeds only when Origin is absent; invalid Origin
   must not be rescued by a valid Referer. Repeat these cases for login and logout.
   Browser SameSite suppression alone is not the server-side CSRF test: explicitly
   supply cookies in the client to exercise enforcement. Verify valid repeated
   logout 204, protected access afterward 401 and unknown-token behavior per 3.2.
6. Request the backend directly over HTTP with Host `localhost:8443` and no scheme
   assertion. GET/POST authentication routes must return generic 400, set no auth
   cookie and perform no touch/revocation. No credential-body redirect is allowed.
   The browser must not attach Secure cookies to plain-HTTP requests; inspect an
   actual loopback HTTP request in this test environment. If the selected browser
   treats localhost specially, record that behavior and block the transport claim
   until verified with a locally resolved non-localhost test hostname/certificate;
   never weaken Secure. For that repeat, add `127.0.0.1 t08.test` to the disposable
   VM's hosts file (Windows system hosts file or Arch `/etc/hosts`), generate a
   leaf with `mkcert -cert-file t08-cert.pem -key-file t08-key.pem t08.test`, and
   substitute `t08.test` for `localhost` in the external origin, allowed Host,
   Caddy site/header and browser URLs. Repeat the full HTTPS/HTTP sequence; remove
   only the added hosts entry during cleanup. Trust/hosts changes require the
   later operator's authorization. The application's insecure-request rejection
   must still pass independently of browser behavior.
7. Send forged `Forwarded`, X-Forwarded-Proto/Host/For/Port through Caddy, including
   HTTP-scheme and attacker-origin values. Confirm proxy replacement/removal,
   effective scheme HTTPS, effective Host localhost:8443, and actual peer-based
   source-limiter accounting rather than the injected address. Proxy sanitization
   may yield a normal valid response; it must never confer attacker-selected
   origin or limiter identity. Invalid Origin remains 403 even with forged proxy
   headers. Client Host other than the configured TLS site must never reach
   authenticated handling (reject or unmatched-site response, no auth cookie).
8. For the real untrusted-peer negative test, bind a test client's source to
   `127.0.0.2`, connect directly to backend `127.0.0.1:8000`, and submit canonical
   Host plus forged HTTPS/client-address headers. Confirm the observed socket peer
   is 127.0.0.2; its headers must not be trusted, auth traffic returns 400, and no
   cookie/session activity is created. Also test this trust decision with injected
   ASGI peer addresses deterministically. If source binding is unavailable on an
   OS, report the real test incomplete and require a reviewed isolated-network
   alternative; do not substitute a claimed pass from a spoofable header.
9. Stop all test services, remove only test artifacts and uninstall the test CA
   with `mkcert -uninstall` in the disposable environment (or discard the VM).
   Record actual status codes, cookie attributes, peer identities, database
   assertions and versions for each platform; secrets remain redacted.

This loopback TLS setup tests deployed-mode semantics, not LAN exposure or a real
production certificate chain. Trusting 127.0.0.1 cannot distinguish Caddy from a
malicious local process; the backend must remain loopback/private and the host
must be trusted. A public deployment needs separately reviewed TLS termination,
firewall/proxy topology and trust settings. Proxy injection tests prove only the
configured boundary, not protection against an attacker controlling that proxy.

## 10. Review status, tradeoffs and remaining gates

- [ ] Review accepts the exact security policies and single-process limitation.
- [x] Explicit authorization to implement P1 only is received; P2–P6 are not authorized.
- [ ] Unavailable full SRS/use-case material is recorded; recovered T08 criteria
  govern as directed in this request. Reconcile additional material if supplied.
- [ ] Exact dependency pins and Argon2 resource target are verified on both OSes.
- [ ] Session migration, transaction behavior and every R1–R4/design test pass.
- [ ] Every section 3.1 run meets latency, busy-rate and integrity gates on both OSes;
  any miss goes back to design review without policy changes.
- [ ] Independent context/credential admission and exact logout replay outcomes pass.
- [ ] Section 9.1 trusted TLS/cookie/CSRF/proxy tests are observed on both OSes;
  unavailable trust, browser or peer-binding evidence is reported as incomplete.
- [ ] Safe full regression, migration and independent review evidence is recorded.

No unresolved mechanism choice is silently deferred: the design above specifies
the proposed implementation. Remaining uncertainties are review acceptance,
unavailable full requirements, package compatibility, measured hashing costs,
session-write contention and the eventual deployment TLS/proxy origin values.
No live secret/host values should be placed in this record. Per-user throttling
can deny legitimate login temporarily; restart resets limits; one worker is an
operational restriction; native hashing has no forced deadline; per-request session
touches increase write load. None is evidence of production readiness.

The original planning task created and revised only this document. It ran no T08 tests, installed no
packages, executed no SQLite experiment, and changed no implementation or historical
evidence. Windows/Arch T07 evidence remains historical, not T08 acceptance.

Security references consulted for this design (parameter and policy choices above
remain project proposals): [OWASP password storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html),
[argon2-cffi parameter guidance](https://argon2-cffi.readthedocs.io/en/stable/parameters.html),
[OWASP sessions](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html),
[OWASP CSRF](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html).
TLS test-tool references: [Caddy proxy/header configuration](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy),
[mkcert trust and certificates](https://github.com/FiloSottile/mkcert) and
[Uvicorn proxy settings](https://www.uvicorn.org/settings/).
