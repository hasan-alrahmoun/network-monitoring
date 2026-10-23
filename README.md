# Network Monitoring & Alert Management System

T01 foundation and T02 environment setup. CPython 3.14 and FastAPI, organized as a
modular monolith. Windows is primary; Arch Linux is secondary. Windows Python
3.14.3 is the tested Windows baseline. T07 Windows/Arch verification is complete
within documented limits; user-supplied Arch evidence is recorded in the T07 report.
See [T02 environment report](docs/T02-environment.md) for evidence and limitations.
The isolated [T03 ICMP feasibility prototype](docs/T03-icmp-feasibility.md) is
available via `python scripts/probe_icmp.py 127.0.0.1 --timeout 2`.
The `dev` extra includes both protocol libraries needed by the complete test suite
on Windows and Linux. No probe runs inside FastAPI.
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
[P4 integration report](docs/T08-P4-http-auth-integration.md). P4 remains subject
to independent review. No bootstrap/cleanup CLI, P6 deployment/contention
acceptance or production-readiness claim is included. Gate A stays conditional;
P1-EX-WIN-NOSWAP-01 remains unresolved.

## Setup and run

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
python -m network_monitoring.serve --no-proxy-headers --port 8000
```

For local-development mode, open <http://127.0.0.1:8000/auth/login> to sign in
with an already provisioned account, or <http://127.0.0.1:8000/health> for
`{"status":"ok"}`. No default account exists; P5 provisioning is not implemented.
Documentation URLs are absent unless NM_AUTH_DOCS=true in local-development.
Stop with Ctrl+C. The public health response confirms only request-serving,
not authentication/deployment acceptance or monitored-device state.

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
business/device management endpoints and P5 CLIs remain absent. Test-only
capability routes never ship in the production route inventory. T03-T06 remain
isolated feasibility prototypes. Historical T07 platform evidence remains
historical; current P4 evidence and outstanding P6 gates are recorded separately
in the P4 report. Conditional Gate A and P1-EX-WIN-NOSWAP-01 are unchanged.
