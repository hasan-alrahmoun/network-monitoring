# Network Monitoring & Alert Management System

T01 foundation and T02 environment setup. CPython 3.14 and FastAPI, organized as a
modular monolith. Windows is primary; Arch Linux is secondary. Windows Python
3.14.3 is the tested Windows baseline. T07 Windows/Arch verification is complete
within documented limits; user-supplied Arch evidence is recorded in the T07 report.
See [T02 environment report](docs/T02-environment.md) for evidence and limitations.
The isolated [T03 ICMP feasibility prototype](docs/T03-icmp-feasibility.md) is
available via `python scripts/probe_icmp.py 127.0.0.1 --timeout 2`.
The `dev` extra includes both protocol libraries needed by the complete test suite
on Windows and Linux. Operational ICMP runs in separate bounded worker processes.
The [T04 SNMP feasibility prototype](docs/T04-snmp-feasibility.md) uses the
`.[dev,feasibility]` extras on both platforms. With `NM_SNMP_COMMUNITY` safely
provided in the environment, run `python scripts/probe_snmp.py AUTHORIZED_IPV4
--if-index KNOWN_INDEX`. It performs read-only SNMPv2c GET, outside FastAPI.
The isolated [T05 Syslog receiver](docs/T05-syslog-feasibility.md) runs with
`python scripts/receive_syslog.py --duration 10`. It binds only to
`127.0.0.1:5514` by default and reports counts without printing message content.
`python scripts/check_syslog_loopback.py` performs local UDP validation and a
100-message burst observation.
The isolated [T06 SQLite concurrency experiment](docs/T06-sqlite-concurrency.md)
uses disposable file-backed databases and does not configure application
persistence. Its all-mode runner opens WAL databases: **do not run it or the
unfiltered SQLite tests on SQLite 3.50.4**, which has the WAL-reset defect.
See the [conditional Gate A decision and T07 proposal](docs/Gate-A-conditional-decision.md):
Windows DELETE + FULL, candidate 5000 ms timeout, no production guarantee.
The explicitly authorized [T07 persistence implementation](docs/T07-data-model-migrations.md)
adds infrastructure models and initial Alembic migration `0001`. Windows checks
pass; final Arch VM results are user-supplied (Python 3.14.8 / SQLite 3.54.0).
Migrations are explicit, outside startup:
`python -m alembic -x database=DISPOSABLE_PATH.sqlite upgrade head`.

T08 P1-P3 supply password/resource services, session persistence (revision 0002)
and authentication use cases. P4 integrates HTTP authentication under the
[approved proxy-trust amendment](docs/T08-security-design-and-plan.md) and
[P4 integration report](docs/T08-P4-http-auth-integration.md). P1-P4 have qualified
acceptance. P5 adds explicit offline bootstrap/cleanup tools; see the
[P5 report](docs/T08-P5-bootstrap-cleanup.md) for verification and review status.
P6 is submitted for [qualified university MVP review](docs/T08-P6-MVP-qualified-status.md):
functional/security verification in the tested scope and independent lock recovery
passed on both platforms. **Advanced performance acceptance is incomplete (35/36
official runs passed; Arch p95 293.910 ms >250 ms remains an unresolved exception).**
HTTPS/browser acceptance is pending and unverified. This is not full T08 acceptance
or production certification. Gate A stays conditional/open;
P1-EX-WIN-NOSWAP-01 remains unresolved.

[T09 user management](docs/T09-user-management.md) adds Administrator-only JSON
endpoints under `/users` to list/create accounts, change roles, disable accounts
and reset passwords. Mutations require CSRF/Origin checks, recheck authority in
their write transaction and preserve the last enabled Administrator. Role changes,
disable and password reset revoke target sessions atomically. No public
registration or account re-enable endpoint is provided.

[T10 device management](docs/T10-device-management.md) adds `/devices` listing
and detail for both roles, plus Administrator-only creation, partial device and
monitoring-configuration updates, and soft deletion. Creation stores the device
and explicit configuration atomically; deletion preserves history and permits
active IPv4 reuse. This persists monitoring settings; polling, scheduling and
SNMP credential resolution are not operational features of T10.

[T11 ICMP monitoring](docs/T11-icmp-monitoring.md) adds opt-in operational polling
with persisted T10 intervals, bounded workers, one scheduler owner per database
and stale-result rejection. Two valid nonresponses cause DOWN; success causes UP;
execution errors preserve state and counter. Results, transitions and automatic
outage creation/recovery commit atomically. Explicitly upgrade to revision 0003
before setting `NM_ICMP_MONITORING=true` with the supported one-worker launcher.
Acknowledgement APIs, notifications, SNMP and Syslog processing remain outside T11.

[PB-09 alert acknowledgement](docs/PB-09-alert-acknowledgement.md) adds authenticated
`GET /alerts` (status filter and bounded cursor pagination), `GET /alerts/{id}`,
and Administrator-only `POST /alerts/{id}/acknowledge` with an empty JSON object
and the existing CSRF/Origin checks. Acknowledgement atomically records server
time and actor for OPEN alerts; T11 recovery still resolves the outage and retains
that metadata. Historical alerts remain accessible after device soft deletion.
This is a minimal JSON interface, not the final alert browser UI. No migration
or change to existing SQLite/security policies is required.

[PB-10 ICMP history](docs/PB-10-icmp-history.md) adds authenticated, read-only
`GET /devices/{id}/icmp-history?from_us=START&to_us=END` for both roles. It returns
stored check outcomes/timestamps/RTT in chronological order with bounded cursor
pagination, including history for soft-deleted devices. Bounds are inclusive UTC
microseconds; missing data remains an empty list, and unavailable RTT remains null.
No history is removed or synthesized. Browser charts and retention cleanup remain
separate work; monitoring, availability and alerts are unchanged.

## Setup and run

[PB-14 stored telemetry reads](docs/PB-14-backend-implementation.md) adds five
authenticated SNMP GET routes and two Syslog GET routes with bounded keyset
pagination. SNMP reads accept revisions 0006/0007; Syslog reads accept 0005/0006/0007,
independently of collector enablement. This is a local review candidate;
cross-platform and performance acceptance remain qualified in its report.

[PB-11 ifAdminStatus extension](docs/PB-11-ifadminstatus-extension.md) adds nullable
administrative status to each SNMP interface sample: 1=up, 2=down, 3=testing.
Explicitly migrate offline to **0006 before enabling updated SNMP monitoring**.
Legacy and unavailable samples remain NULL. Eight-interface GET batches now hold
up to 41 varbinds; polling/deadline, identity and protocol-isolation policies stay
unchanged. Auth, ICMP, Syslog and offline maintenance explicitly accept 0006.
See the [PB-14 planning delta](docs/PB-14-ifadminstatus-plan-delta.md); no read API
or frontend is implemented by this extension.

[PB-12 operational UDP Syslog](docs/PB-12-operational-syslog.md) adds opt-in
IPv4 reception, best-effort RFC3164 parsing and durable raw-byte storage. Apply
revision 0005 explicitly, then set `NM_SYSLOG_ENABLED=true` with the supported
launcher. Defaults are `127.0.0.1:5514`; other binds must be assigned local unicast
IPv4 addresses. Unknown sources are accepted; UDP is unauthenticated. Bounded
queue/batches, independent ownership and private failure counters preserve
protocol isolation. `/health` does not attest to Syslog health. The private
`python scripts/check_pb12_syslog.py` checks real receive/commit/restart behavior.
Retrieval/views remain PB-14 and retention remains PB-15.

Run from the project root. Create an isolated environment:

```text
python -m venv .venv
```

Activate it on Windows PowerShell with `.\.venv\Scripts\Activate.ps1`,
or on Arch Linux with `source .venv/bin/activate`.
Use `python3` if that is your Python executable name.

```text
python -m pip install -r requirements-dev.lock
python -m pip install --no-build-isolation --no-deps -e ".[dev]"
python scripts/check_dev_dependencies.py
# Configure the required settings described below before these commands.
python -m alembic -x database=ABSOLUTE_PRIVATE_DATABASE_PATH upgrade head
python scripts/bootstrap_admin.py --database ABSOLUTE_PRIVATE_DATABASE_PATH
python -m network_monitoring.serve --no-proxy-headers --port 8000
```

For local-development mode, open <http://127.0.0.1:8000/auth/login> to sign in
with an already provisioned account, or <http://127.0.0.1:8000/health> for
`{"status":"ok"}`. No default account exists; bootstrap explicitly as above.
Documentation URLs are absent unless NM_AUTH_DOCS=true in local-development.
Stop with Ctrl+C. With monitoring enabled, a stopped scheduler makes `/health`
return generic 503. A healthy response does not certify authentication/deployment
acceptance or monitored-device state.

## Configuration

The application reads process environment variables and does not automatically
load .env files. `.env.example` contains no secret values. Startup requires a
privately generated persistent secret and an explicitly migrated SQLite file:

```text
NM_AUTH_MODE=local-development
NM_AUTH_ORIGIN=http://127.0.0.1:8000
NM_AUTH_BIND=127.0.0.1
NM_AUTH_DOCS=false
NM_AUTH_WORKERS=1
WEB_CONCURRENCY=1
NM_AUTH_TRUSTED_PROXIES=
NM_DATABASE_PATH=ABSOLUTE_PRIVATE_DATABASE_PATH
```

Set NM_AUTH_SECRET privately to canonical unpadded base64url of 32..128
cryptographically random bytes. Do not put secrets in command arguments, this
README or version control. Reuse the configured secret across restarts; no
application default/generation exists. Protect the database and its directory
with OS permissions. Migrations remain explicit, never application startup work.
NM_APP_NAME remains optional. Match the origin's port to the launcher port.

Deployed mode requires HTTPS external origin, docs=false, a loopback backend and
explicit canonical proxy IPs. Use the same supported launcher with
--no-proxy-headers. It sets one worker, disables upstream proxy rewriting and
access logs. A direct Uvicorn app-factory launch is unsupported and fails startup;
no wildcard or automatic proxy trust is supported. Follow section 9.1 of the
design for Caddy's unchanged strip/replace rules and trusted local TLS procedure.
Only validated forwarding from an approved original peer supplies external
scheme/Host/client identity. Loopback IP does not cryptographically identify Caddy.

## Offline account bootstrap and session cleanup

Run these tools from the project root in the locked environment. Select an
**absolute filesystem path** with `--database`; neither CLI uses NM_DATABASE_PATH
as a fallback, accepts a database URL, migrates or creates a missing database.
Migrate explicitly to revision `0002` first, then bootstrap, then start HTTP.
Stop if the existing revision or security schema differs; investigate using a
backup and the documented migration procedure rather than forcing a revision.

```text
python -m alembic -x database=ABSOLUTE_PRIVATE_DATABASE_PATH upgrade head
python scripts/bootstrap_admin.py --database ABSOLUTE_PRIVATE_DATABASE_PATH
python scripts/cleanup_auth_sessions.py --database ABSOLUTE_PRIVATE_DATABASE_PATH --batches 10
```

Bootstrap prompts for username and two hidden password entries in an interactive
terminal. No password arguments, environment input, stdin fallback, default
credentials or HTTP-startup seeding exist. Username case and whitespace are
preserved: 1..128 Unicode code points, <=512 UTF-8 bytes, no control characters
or unencodable input. New passwords allow spaces/Unicode without normalization:
15..128 code points, <=512 UTF-8 bytes, no NUL or unencodable input. A mismatch
or invalid input writes nothing. Never put credentials in shell commands,
environment variables, URLs, transcripts or issue reports.

The tool hashes using the unchanged P1 Argon2id profile before its dedicated
`BEGIN IMMEDIATE` transaction. It rechecks that **no user exists**, including
disabled users, finds/creates Administrator and Viewer, and commits one enabled
Administrator atomically. Concurrent invocations cannot create two first users.
Any existing user closes this exception; recovery, reset, registration, role
changes and general user management remain unsupported and outside T08 P5.

Cleanup uses P2's exact revoked/absolute/idle eligibility and one captured UTC
microsecond timestamp. Expiration equality is eligible; active rows stay intact.
Each batch commits separately, deleting <=100 rows; `--batches` accepts only
canonical integers 1..10 (default 10). At most 1000 rows are deleted per
invocation. Repeat explicitly if necessary. Expiry enforcement does not depend
on cleanup. There is no scheduler, daemon, startup cleanup or HTTP endpoint.
Cleanup removes logout replay recognition for deleted rows (later replay 401).

Use only trusted application/maintenance OS accounts with database read/write
access and directory access sufficient for DELETE journals. Restrict directory,
database and backup permissions/ACLs; avoid shared/network filesystems and
untrusted writers. These tools are not an OS privilege or database-tampering
boundary. Do not delete or replace a database while processes use it. SQLite
update triggers do not prevent a privileged writer deleting/reinserting rows.

Exit statuses: 0 success; 2 invalid arguments/input or no hidden terminal;
3 bootstrap refused because a user exists; 4 database/operation unavailable;
5 bootstrap password service unavailable; 130 interrupted. Diagnostics omit
credentials, hashes, SQL and native exception details. Verify the selected file,
revision, permissions and competing locks before an **explicit** retry. No hidden
retries or timeout increases exist. Bootstrap failures roll back its entire write
transaction; cleanup failure/interruption can leave earlier batches committed.
After an ambiguous interruption, inspect account state before retrying bootstrap;
never remove an existing user to reopen bootstrap. Keep system UTC synchronized.

DELETE/FULL, FK ON, NullPool and 5000 ms busy timeout remain unchanged. Maintenance
can contend with HTTP session writes; use a quiet maintenance window and expect
handled failures. P4's DB executor does not bound total HTTP connections, and a
cancelled session insertion may commit without token delivery. Formal P6 real
HTTP contention and deployed TLS/browser acceptance remain outstanding.

## Checks

```text
python scripts/check_t07.py
python -m pip check
python scripts/check_startup.py
```

The reviewed runner skips the eight WAL cases before fixture setup. Do not run
unfiltered pytest or the historical all-mode T06 runner on SQLite 3.50.4.
The smoke test runs application startup/shutdown and checks HTTP status
and the response body of `/health`, without network monitoring or external services.
Dependencies and development extras have bounded ranges in `pyproject.toml`.
`requirements-dev.lock` pins the full test/runtime/build environment. Follow the
two installation commands above in a fresh virtual environment to retain pins.
For a clean dependency-resolution check without preinstalling the lock, install
the pinned build backend (`python -m pip install setuptools==82.0.1`), then run
`python -m pip install --no-build-isolation -c requirements-dev.lock -e ".[dev]"`
and `python scripts/check_dev_dependencies.py`. A plain `pip install -e ".[dev]"`
also selects the required test libraries, but does not pin all transitive versions.

## Structure and boundaries

```text
src/network_monitoring/
    main.py              # composition root and app factory
    domain/              # entities and domain rules
    application/         # use cases and ports
    infrastructure/      # external adapters
    presentation/        # HTTP routes
tests/test_smoke.py       # startup and health smoke test
```

Domain stays independent of the framework and other layers. Application will use
domain and define ports; infrastructure will implement adapters; presentation will
call application use cases. `main.py` wires the layers. Empty layers are intentional
until their tasks are approved.

HTTP login/logout, current principal and CSRF endpoints are integrated in P4;
business/device management endpoints remain absent. P5 CLIs are explicit offline
operations with qualified acceptance. Test-only
capability routes never ship in the production route inventory. T03-T06 remain
isolated feasibility prototypes. Historical T07 platform evidence remains
historical; current P4 evidence and outstanding P6 gates are recorded separately
in the P4 report. Conditional Gate A and P1-EX-WIN-NOSWAP-01 are unchanged.
