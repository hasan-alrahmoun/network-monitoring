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

T08 **P1 only** adds isolated password, configuration and resource-control services,
not yet wired into FastAPI. See the [design and acceptance plan](docs/T08-security-design-and-plan.md)
and [P1 implementation evidence](docs/T08-P1-password-security.md).
No sessions, revision 0002, authentication routes, login UI or bootstrap exist yet.
Run the separate Argon2 benchmark with `python scripts/benchmark_argon2.py`;
it outputs timing and process-memory observations without credentials.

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
python -m uvicorn network_monitoring.main:create_app --factory --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000/health> for `{"status":"ok"}` or
<http://127.0.0.1:8000/docs> for API documentation. Stop with Ctrl+C.
The health response confirms only that the app can serve requests.

## Configuration

`.env.example` documents the optional `NM_APP_NAME` setting and contains no
secrets. The application reads process environment variables; it does not
automatically load `.env` files. For example, before starting the app:

PowerShell: `$env:NM_APP_NAME = 'Network Monitor'`

Arch shell: `export NM_APP_NAME='Network Monitor'`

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

HTML templates/HTMX, authentication and device management are deferred.
T07 provides storage infrastructure only. T03–T06 provide isolated feasibility prototypes;
production monitoring is deferred. Both Windows and the user-verified Arch VM
record 424 passing tests and 8 intentional WAL safety-skips; see the T07 report
for commit provenance, historical evidence and remaining Gate A limitations.
The assistant conditionally accepted the Windows SQLite approach for storage-layer
design following verification of `8a51bd6`. The user subsequently explicitly
authorized T07 in the 2026-10-22 continuation request. Full Gate A closure and
production readiness have not been granted. T08–T10 remain outside this work.
