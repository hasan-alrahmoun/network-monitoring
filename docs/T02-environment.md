# T02: Windows and Arch Linux environment

## Decision and scope

Select standard, GIL-enabled CPython **3.14.x**, with **3.14.3** as the actual
Windows test baseline. `requires-python = ">=3.14,<3.15"` prevents accidentally
using another minor release; `.python-version` documents the minor series for
version managers (plain Python does not enforce that file).
Use a maintained 3.14 patch for new installations and rerun the checks below.
3.14.3 is an evidence baseline, not a recommendation to downgrade newer patches.

The existing application dependencies already installed and ran on 3.14.3.
Keeping that minor avoids an unnecessary interpreter migration. Python publishes
[Windows installers and source releases](https://www.python.org/downloads/release/python-3143/).
Arch's [official Python package](https://archlinux.org/packages/core/x86_64/python/)
listed 3.14.8-1 during this review. These establish availability, not successful
application execution on Arch. Neither other patch versions nor free-threaded
Python were tested here.

## Planned protocol libraries: documentation review only

No protocol libraries were added or executed; the supplied approved context does
not name a final library selection. Treat these as candidates for later approval:

| Candidate | Published compatibility evidence | Remaining uncertainty |
| --- | --- | --- |
| [icmplib 3.0.4](https://pypi.org/project/icmplib/) | Pure Python; documents Python 3.7+ and Windows/Linux | Broad version claim does not establish testing on 3.14.3; raw sockets, privileges and real ICMP behavior remain untested |
| [PySNMP](https://pypi.org/project/pysnmp/) | Publisher states Python 3.10+ and testing on 3.10–3.14 | No project install/import or SNMP operation tested; optional cryptography/MIB dependencies need separate review |

No documented blocker forces leaving Python 3.14, but protocol compatibility is
provisional pending the separately approved feasibility task. No Syslog, database,
authentication, or device work is included.

## Dependency baseline and warning

Runtime versions retained: FastAPI 0.159.1, Starlette 1.9.0, Uvicorn 0.54.0,
Pydantic 2.14.1 / pydantic-core 2.50.1. Tests use pytest 9.1.1 and HTTPX2 2.16.0.
All transitive and build versions are in `requirements-dev.lock`; setuptools is
pinned at 82.0.1. pip in the actual clean environment is 25.3.

Inspection of installed `starlette/testclient.py` confirmed it first imports
`httpx2`, then falls back to deprecated `httpx` and emits the observed warning.
The [Starlette TestClient documentation](https://www.starlette.io/testclient/)
recommends HTTPX2. Replace only the direct test client dependency with
`httpx2>=2.16,<3`; do not downgrade Starlette, suppress warnings, or change tests.
The clean pinned environment excludes legacy HTTPX/httpcore/certifi. HTTPX2 adds
httpcore2 and truststore. Runtime dependencies were not upgraded.

The lock is a pip-compatible exact-version list, not a hash-verified artifact
lock. Its Windows-only colorama marker permits Linux resolution but Linux wheels
and dependency completeness are unverified. pip itself and the OS are not locked.
Install the lock first, then use `--no-build-isolation --no-deps` for the local
editable package so build isolation cannot fetch an unpinned setuptools.
Do not use an unconstrained editable install for reproduction. When changing
dependencies, refresh the complete list in a fresh environment, review platform
markers, and rerun all checks; do not freeze unrelated global packages.

## Windows PowerShell instructions

Install standard CPython 3.14 from Python.org, then run from the checkout root:

```powershell
py -3.14 --version
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.lock
python -m pip install --no-build-isolation --no-deps -e ".[dev]"
python -m pytest -W error
python -m pip check
python scripts/check_startup.py
python -m uvicorn network_monitoring.main:create_app --factory --host 127.0.0.1 --port 8000
```

In another PowerShell: `Invoke-RestMethod http://127.0.0.1:8000/health`.
Stop the interactive server with Ctrl+C, and leave the venv with `deactivate`.
If local policy blocks activation, use `.\.venv\Scripts\python.exe` in place of
`python`; changing machine execution policy is unnecessary.

## Arch Linux instructions — not executed

```bash
sudo pacman -Syu python python-pip
python --version
# Continue only with Python 3.14.x; Arch's rolling version may change.
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.lock
python -m pip install --no-build-isolation --no-deps -e '.[dev]'
python -m pytest -W error
python -m pip check
python scripts/check_startup.py
python -m uvicorn network_monitoring.main:create_app --factory --host 127.0.0.1 --port 8000
```

In another shell: `curl --fail http://127.0.0.1:8000/health`.
Stop with Ctrl+C; `deactivate` leaves the virtual environment. Install project
packages inside the venv, not into Arch's managed system Python. If Arch moves
to another minor, obtain a separate CPython 3.14 interpreter without replacing
system Python, or review the project baseline before proceeding.

## Actual verification

Windows x86-64, CPython 3.14.3, clean `.venv-t02` (separate from T01 `.venv`).
Commands and final output are recorded below after execution. Activation and
OS-level Python installation are instructions, not operations performed here.

Exact environment-changing and verification commands executed, in order (all
completed with exit code 0):

```powershell
# Preliminary warning investigation in the original T01 environment:
.\.venv\Scripts\python.exe -m pip install httpx2
# Independent reproduction from the checked-in pins:
python -m venv .venv-t02
.\.venv-t02\Scripts\python.exe -m pip install -r requirements-dev.lock
.\.venv-t02\Scripts\python.exe -m pip install --no-build-isolation --no-deps -e ".[dev]"
.\.venv-t02\Scripts\python.exe -m pytest -W error
.\.venv-t02\Scripts\python.exe -m pip check
.\.venv-t02\Scripts\python.exe --version
.\.venv-t02\Scripts\python.exe -m pip --version
.\.venv-t02\Scripts\python.exe scripts/check_startup.py
```

| Check | Actual result |
| --- | --- |
| Fresh lock install | All 24 pinned packages installed successfully |
| Editable project install | network-monitoring 0.1.0 installed successfully |
| pytest, warnings treated as errors | `1 passed in 0.64s`, no warnings |
| pip check | `No broken requirements found.` |
| Interpreter / installer | Python 3.14.3 / pip 25.3 |
| Real server and HTTP request | `PASS: Uvicorn startup; GET /health -> 200 {"status": "ok"}` |

The startup checker uses the current interpreter, an ephemeral loopback port,
a 15-second readiness deadline, and always terminates its child server. It makes
no external request and does not exercise monitoring. Port selection has the
usual small bind/rebind race; retry if another process takes the selected port.

Read-only inspection commands included `git status -sb`, `rg --files`,
`Get-Content pyproject.toml`, `Get-Content README.md`,
`.\.venv\Scripts\python.exe -m pip freeze`,
`Get-Content .venv\Lib\site-packages\starlette\testclient.py -TotalCount 65`,
`Get-Content tests\test_smoke.py`, `rg --files -g AGENTS.md -g '! .venv'`,
and `py -0p`. Official source pages linked above were consulted for compatibility.

Changed files: `pyproject.toml` (Python range and supported test client),
`.python-version` (minor baseline), `requirements-dev.lock` (exact versions),
`.gitignore` (additional isolated environments), `scripts/check_startup.py`
(repeatable real-server check), `README.md` (current setup), and this report
(platform instructions, evidence and acceptance). Application layers and smoke
test code are unchanged.

## Acceptance checklist

- [x] Inspect current project without changing the layer architecture.
- [x] Evaluate 3.14.3 app dependencies and document protocol-library evidence.
- [x] Select a common Python minor and record the actual tested patch.
- [x] Pin runtime, test, transitive and build dependencies.
- [x] Investigate TestClient warning and use the documented replacement.
- [x] Provide PowerShell and Arch installation/run/test instructions.
- [x] Record clean-install, startup, health, pytest and dependency-check results.
- [ ] Actual Arch execution: unavailable; remains explicitly unverified.
- [x] No protocol implementation or T03 work.
