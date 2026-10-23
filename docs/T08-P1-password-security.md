# T08 P1: password security, configuration and resource controls

Date: 2026-10-23. Branch: `feature/t08-authentication-access-control`, created
from clean `main` at `b403b464fafa9d68c28ab7a7230d9587e113adba`. Changes are
uncommitted. This is P1 evidence, not full T08 acceptance or Gate A closure.
Current disposition: **P1 qualified acceptance**, with the explicit Windows
process-specific no-swap exception recorded below. Earlier sections preserve
their historical verification/review status; the dedicated decision section is
the current acceptance record.

## Design preflight and scope

Reviewed the [T08 design baseline](T08-security-design-and-plan.md) before coding:

| Independent finding | Incorporated policy and consistency check |
| --- | --- |
| Session-touch contention | Section 3.1 preserves atomic checks/touches and defines 18 runs/platform, 1000 requests/run, p95 <=250 ms, p99 <=1 s, <=0.1% handled busy failures, zero other failures. A miss requires review, not policy weakening. This future session benchmark was not run in P1. |
| Login-page throttling | GET context budget 30/source/minute and 300/global/minute is independent of credential attempts. Implemented as separate bounded limiter state/locks; no routes or contexts are issued. |
| Logout idempotency | Section 3.2 distinguishes retained revoked-row replay with valid CSRF (204), unknown/cleaned row (401 after valid proof), malformed cookie (400), CSRF failure (403) and storage failure (503). Its terminal-state exception supplies no principal and overrides ordinary session rejection only for logout. No logout code exists in P1. |
| HTTPS acceptance | Section 9.1 specifies trusted local certificates, fixed external origin, controlled proxy headers, actual peer-negative tests and localhost-cookie fallback. Unavailable evidence blocks acceptance. P1 validates settings only; no TLS/proxy experiment was run. |

No contradiction requiring a changed P1 policy was found in those four findings.
Recovered Sprint criteria remain authoritative; the complete SRS/use-case text
is still unavailable. No claim of reviewing missing material is made.

There are no sessions, migration 0002, routes, UI, bootstrap or application
composition changes. The original app and /health remain unchanged. Required
secret/deployment validation is implemented in an isolated settings adapter;
startup enforcement and HTTP status mapping must be wired only when P4 is
authorized. No T09/T10 work was performed. T06/T07 evidence and implementations,
SQLite DELETE/FULL configuration, and WAL exclusion are unchanged.

## Implementation and changed files

| Files | Purpose |
| --- | --- |
| `application/security.py` | Input contracts; usernames preserve case/whitespace, bounded Unicode passwords, strict bounded streamed JSON, no credential repr. |
| `application/login_admission.py` | Independent context/credential rolling windows, atomic reservations, keyed username digests, bounded maps/deques and safe decision codes. |
| `infrastructure/security/__init__.py`, `passwords.py` | Explicit Argon2id profile, random salts, strict canonical stored-hash validation before native allocation, dummy work for unknown/disabled/unsupported accounts, safe native-error classification. |
| `infrastructure/security/hash_executor.py` | Dedicated two-thread executor, no waiting backlog; rejected third job, cancellation retains capacity until native completion, asynchronous draining shutdown, safe worker failures. |
| `infrastructure/security/config.py` | Required mode/secret, origin/bind/proxy/worker/docs validation, hidden secret repr, secure-cookie policy values. Does not install middleware or trust headers. |
| `scripts/benchmark_argon2.py` | Standalone fresh-process benchmark, 20 samples each after warm-up, two simultaneous hash/verify jobs, OS-observed peak process memory. |
| `tests/test_security_passwords.py`, `test_security_config.py`, `test_security_resources.py` | 90 deterministic/native correctness cases covering boundaries, strict profile, dummy verification, admission/capacity/expiry/concurrency/cancellation and failures. |
| `pyproject.toml`, `requirements-dev.lock`, `scripts/check_dev_dependencies.py` | Exact hashing dependency, four new resolved pins, import checks including native binding. |
| `.env.example`, `README.md`, this report, design record | Secret-free configuration guidance, scope, design provenance and execution evidence. |
| `T08-P1-argon2-windows.json` | New T08-only benchmark observation; no credentials, hashes or tokens. |

Source paths in the table are relative to `src/network_monitoring/` where prefixed
by application/infrastructure. No default account/password or secret was created.
Test passwords are local fixtures, never users or seeded credentials. The dummy
password is random runtime data; create one adapter per service lifecycle outside
request processing, using bounded initialization when it is later wired.

Argon2id v19 parameters: memory 65536 KiB, time cost 3, parallelism 1, salt 16
bytes, output 32 bytes. Hashing requires 15–128 code points; verification accepts
1–128; both cap UTF-8 at 512 bytes and reject NUL/unencodable text. Usernames
allow 1–128 code points/512 bytes, reject control characters and preserve spelling.
Only this exact canonical encoded profile is eligible for verification. Unsupported
hashes get one dummy verification and cannot authenticate, even if the dummy
comparison happens to match; no automatic hash migration or account mutation.

Credential parsing caps retained body bytes at 4096, rejects duplicate/extra fields,
invalid types/UTF-8 and excessive nesting. Later P4 integration must make exactly
one credential admission decision after bounded parsing, using username=None for
invalid structure. It must do no account lookup/hash before admission; it must not
double-charge source/global counters. Chunk receive deadlines remain P4 work.

Credential limits remain 5/exact username/15 min, 20/source/15 min and 60/global/min;
unknown names follow the same path as known names. Full live maps reject rather
than evict keys. Two native hashing jobs maximum; capacity rejection does not
refund an already reserved attempt. Limiter state is single-process and resets
on restart. No claim of distributed protection or exact response-time equality.

## Dependencies and reproducibility

| New package | Exact version | Windows evidence |
| --- | --- | --- |
| argon2-cffi | 25.1.0 | Python wheel installed/imported; real hash/verify passed. |
| argon2-cffi-bindings | 26.1.0 | cp310-abi3 Windows x64 wheel; native calls succeeded on CPython 3.14.3. |
| cffi | 2.1.1 | cp314 Windows x64 wheel installed/imported. |
| pycparser | 3.12 | Python wheel installed/imported. |

Created `.venv-t08-p1` from Windows CPython 3.14.3, installed the existing lock
plus argon2-cffi==25.1.0, then enumerated `importlib.metadata.distributions()`.
Canonical-name/version assertions confirmed every existing lock pin was unchanged
and exactly these four packages were added. Rewrote the existing pip-compatible
list with those four pins; no unrelated upgrades. Installed the editable project
without build isolation, then checked constrained editable resolution as well.
The lock remains a version list without artifact hashes. Arch installation and
native wheels were unverified at the initial Windows report; the completed Arch
run below now supplies actual evidence. See [argon2-cffi API](https://argon2-cffi.readthedocs.io/en/stable/api.html).

Fresh reproduction (PowerShell shown; Arch uses its virtualenv `bin/python`):

```powershell
python -m venv .venv-t08-p1
.\.venv-t08-p1\Scripts\python.exe -m pip install -r requirements-dev.lock
.\.venv-t08-p1\Scripts\python.exe -m pip install --no-build-isolation --no-deps -e ".[dev]"
.\.venv-t08-p1\Scripts\python.exe scripts/check_dev_dependencies.py
.\.venv-t08-p1\Scripts\python.exe -m pip check
.\.venv-t08-p1\Scripts\python.exe scripts/check_t07.py
.\.venv-t08-p1\Scripts\python.exe scripts/check_startup.py
.\.venv-t08-p1\Scripts\python.exe scripts/benchmark_argon2.py
```

## Commands and observed Windows results

Actual environment: CPython 3.14.3 x64, Windows 11 build 26200, SQLite 3.50.4.
Use `.\.venv-t08-p1\Scripts\python.exe` for each Python command below.

| Command | Observation |
| --- | --- |
| `python -m venv .venv-t08-p1` | Fresh isolated environment created. |
| `python -m pip install -r requirements-dev.lock argon2-cffi==25.1.0` | First sandbox attempt failed with WinError 10013; authorized network retry installed existing pins and the four additions. |
| `python -m pip install --no-build-isolation --no-deps -e ".[dev]"` | Editable installation succeeded. |
| `python -m pip install --no-build-isolation -c requirements-dev.lock -e ".[dev]"` | Constrained editable resolution succeeded; new and old dependencies satisfied. |
| `python -m pytest tests/test_security_passwords.py tests/test_security_config.py tests/test_security_resources.py -W error` | Final targeted run: 90 passed in 0.79 s. |
| `python scripts/check_t07.py` | Final: 514 passed, 8 skipped, 522 collected in 16.15 s; warnings as errors and existing DELETE-only guard. |
| `python scripts/check_dev_dependencies.py` | All 10 declared import checks passed, including native Argon2 bindings/cffi/pycparser. |
| `python -m pip check` | No broken requirements found. |
| `python scripts/check_startup.py` | Real Uvicorn startup and GET /health -> HTTP 200, `{"status":"ok"}`. |
| `python scripts/benchmark_argon2.py --output docs/T08-P1-argon2-windows.json` | Exit 0; timings/memory below. |
| `git diff --check` | Passed; new-file whitespace and documentation links checked separately. |

Development failures are not hidden: the first targeted run had 13 failures/73
passes because test doubles attempted to replace read-only PasswordHasher methods;
tests were corrected to replace the adapter's hasher object. An intermediate full
run passed 510 tests/8 skips before additional coverage. Two later full runs had
1 failure/513 passes/8 skips: the new dependency assertion exposed ignored stale
T01 `src/network_monitoring.egg-info/requires.txt`, preferred after Alembic prepended
src to sys.path. The installed environment metadata had the correct dependencies.
Constrained reinstall alone did not fix that source metadata. Regenerated only
ignored generated metadata using:

```powershell
.\.venv-t08-p1\Scripts\python.exe -c "from setuptools import setup; setup(script_args=['egg_info'])"
```

No tests or dependency assertions were weakened. This repair is unnecessary in a
fresh clone without stale source egg-info. The final full result follows after
that repair: **514 passed, 8 skipped in 16.15 s**, 522 collected. Six cases were
reported skipped at the module level and two at line 43 of
`tests/test_sqlite_feasibility.py`, all with reason
`WAL prohibited on SQLite 3.50.4; DELETE-only T07 regression`.
Historical T06/T07 results were not rewritten.

## Argon2 observations

Raw evidence: [Windows benchmark JSON](T08-P1-argon2-windows.json), captured on the
uncommitted P1 implementation. Each sequential group contains 20 samples after
warm-up; p95 is nearest rank. Concurrent groups contain two barrier-started jobs
using the bounded executor, not 20-sample latency distributions.

| Operation | Median | p95 | Maximum |
| --- | --- | --- | --- |
| Hash | 94.23 ms | 96.56 ms | 97.07 ms |
| Verify | 140.59 ms | 152.47 ms | 155.80 ms |

Two simultaneous hashes: wall 145.79 ms (individual 144.62/131.23 ms).
Two simultaneous verifications: wall 154.73 ms (individual 153.95/153.70 ms).
OS peak working set: 33.78 MiB before adapter, 97.69 MiB after sequential work,
161.99 MiB after concurrency. These are process peaks including Python/native
overhead; they are not a precise allocation measurement for Argon2 alone.
Sequential p95 meets the proposed <=1 second latency gate on this machine.
Swapping was not measured: the no-swapping condition remains unverified.
No production throughput, deadline, constant-time or Arch claim follows.

## Arch verification attempt: execution unavailable

On 2026-10-23, the Arch-only follow-up confirmed branch
`feature/t08-authentication-access-control` and HEAD
`b403b464fafa9d68c28ab7a7230d9587e113adba`. HEAD is the merged T07 baseline,
not a committed P1 implementation. P1 remains in the working tree: five tracked
files modified, the design document staged, and the implementation/tests/benchmark
and P1 reports untracked. This dirty state was preserved; no commit, push, stash
or reset was performed. A clone of HEAD alone would not contain P1.

A raw-byte SHA-256 manifest of the 55 tracked/untracked source, test, script,
migration and dependency/configuration files was captured before this follow-up.
The digest of the sorted `path + NUL + file-SHA256 + newline` records is
`b8d26f32b97b52a77d17ea7929fbf80722c18713235e18c422a5a20b6691b74e`.
Documentation, benchmark JSON and ignored generated files are outside this
implementation fingerprint. Future transfer to Arch must include the uncommitted
P1 files and verify the same content, rather than relying on the branch name/HEAD.

Only Windows-host discovery commands ran in this follow-up:

| Command/check | Actual observation |
| --- | --- |
| `git status --short --branch`, `git rev-parse HEAD`, `git diff HEAD --name-only` | Branch/baseline and uncommitted state above confirmed. |
| `Get-Command wsl,ssh,VBoxManage,vmrun,qemu-system-x86_64,docker,podman -ErrorAction SilentlyContinue` | wsl.exe and ssh.exe on PATH; no other listed command found on PATH. |
| `wsl.exe --list --verbose` | WSL reports it is not installed; no Linux environment was started or installed. |
| VMware inventory/process discovery | Initial sandbox inventory/process access was denied. Authorized read-only retry located a running VMware VM named `arch`. Its name is not proof of its OS/version. |
| `vmrun.exe -T ws list` using the installed VMware Workstation executable | Authorized host query: one running VM, `arch.vmx`; sandbox-only queries had reported zero. |
| `vmrun.exe -T ws checkToolsState <arch.vmx>` | `running`. |
| `vmrun.exe -T ws getGuestIPAddress <arch.vmx>` | `192.168.137.133`. |
| `ssh-add -l`; check for the current user's SSH config | Agent connection failed (`No such file or directory`); no SSH configuration file present. No passwords or private keys were read or guessed. |
| TCP connection to `192.168.137.133:22`, explicit 3-second timeout | Sandbox denied socket access. Authorized retry timed out. This does not prove that SSH is permanently disabled or that another port is unavailable. No port scan was performed. |

The TCP probe used a .NET TcpClient `ConnectAsync('192.168.137.133',22)` with
`Wait(3000)` and disposal in finally. The VMware executable used was
`C:\Program Files (x86)\VMware\VMware Workstation\vmrun.exe`; the selected
VM configuration was `C:\Users\ASUS\Documents\Virtual Machines\arch\arch.vmx`.
No guest command was executed through VMware tools. An existing authorized
SSH username/port/key or another configured guest-execution method was requested;
none was available during this attempt. No VM/network/SSH settings were changed.

Therefore all of the following remain **not executed on Arch**: OS/Python/SQLite
identification, clean Python 3.14 virtualenv, locked installation and exact-pin
comparison, dependency imports, pip check, targeted P1 tests, full safe regression,
real startup/health, Argon2 benchmark and swap observation. There are no Arch test
counts, skips, benchmark timings, package versions or swap conclusions to report.
Earlier user-supplied T07 Arch evidence does not verify this uncommitted P1 tree.

Once authorized access is available, run the existing reproduction commands on
Arch with its virtualenv Python, identify the actual OS via `/etc/os-release`,
and record `python --version`, `sqlite3.sqlite_version` and exact installed package
versions. Compare every applicable lock pin, respecting its platform marker.
Run the 90 targeted cases with `-W error`, the existing DELETE-only safe runner,
dependency checks, startup and the benchmark at this same implementation snapshot.
Record genuine counts/failures/skips rather than assuming Windows results repeat.

The benchmark's `no_swap_verified=false` is intentional and cannot establish the
no-swap gate. Arch verification must separately observe swapping over the Argon2
measurement interval, recording available swap and before/after system swap-in/out
counters plus process swap observations. System-wide activity cannot be attributed
to Argon2 alone; missing or ambiguous observations leave that gate open. Do not
disable swap or change VM memory/network settings to manufacture a pass.

Only this report was edited by the Arch follow-up. P1 source/config/dependency
content was fingerprint-checked unchanged; historical T06/T07 evidence is intact.
No Windows tests were rerun as a substitute, no SQLite experiments or WAL were
executed, and P2–P6/T09/T10 remain unstarted. Arch acceptance and no-swap acceptance
remain pending; Gate A remains conditional.

### Resumed SSH attempt: authentication unavailable

On 2026-10-23 the user supplied the verified target `hasan@192.168.137.133`
(reported Arch Linux x86_64, VMware VMnet8) and explicitly required a stop if
noninteractive authentication was unavailable. The Windows-host command was:

```powershell
ssh -o BatchMode=yes -o NumberOfPasswordPrompts=0 -o StrictHostKeyChecking=yes -o ConnectTimeout=5 hasan@192.168.137.133 'printf "T08_NONINTERACTIVE_OK\n"; uname -sm; cat /etc/os-release'
```

The sandbox attempt returned `ssh: connect to host 192.168.137.133 port 22:
Permission denied`. The authorized network retry reached SSH but failed (reported
host command exit code 1) with
`hasan@192.168.137.133: Permission denied (publickey,password).` No marker or OS
output was returned: authentication did not succeed, so none of the requested
guest commands executed. This supersedes the earlier port-timeout blocker without
changing its historical observation. The guest OS remains user-reported for this
P1 attempt, not independently identified by executed guest commands.

No accepted noninteractive identity was available through this SSH invocation.
No passwords were requested, supplied, stored or logged; interactive fallback and
host-key bypass were not attempted. No files were transferred, and no environment,
dependency, test, startup, benchmark or swap command ran on Arch. All Arch P1
acceptance checks remain pending. The branch and uncommitted state still match
the preceding attempt; only this report was updated.

Safe next step, to be performed by the user rather than executed in this attempt:

1. In Windows PowerShell, choose a new dedicated key path and first verify neither
   it nor its `.pub` file exists. Generate an Ed25519 key with
   `ssh-keygen -t ed25519 -a 64 -f "$env:USERPROFILE\.ssh\network-monitoring-arch"`.
   Do not overwrite another key. Enter any passphrase locally, never in command
   arguments or chat. Load a protected key into the user's configured SSH agent
   with `ssh-add "$env:USERPROFILE\.ssh\network-monitoring-arch"`; agent setup
   may require the user's Windows service configuration.
2. Display/copy only `network-monitoring-arch.pub`. Through an already authorized
   guest console as hasan, create `~/.ssh` if needed, preserve existing contents,
   and append that public-key line to `~/.ssh/authorized_keys`. Use permissions
   700 for the directory and 600 for authorized_keys, owned by hasan. Never copy
   the private key to the VM or repository; do not weaken SSH authentication.
3. Retry locally with explicit identity and noninteractive settings:

   ```powershell
   ssh -i "$env:USERPROFILE\.ssh\network-monitoring-arch" -o IdentitiesOnly=yes -o BatchMode=yes -o NumberOfPasswordPrompts=0 -o StrictHostKeyChecking=yes -o ConnectTimeout=5 hasan@192.168.137.133 'printf "T08_NONINTERACTIVE_OK\n"'
   ```

   If host-key verification ever fails, verify the server fingerprint through the
   trusted VM console; never disable checking. Successful key access is necessary
   before isolated transfer and the genuine Arch verification can resume.

## Completed Arch verification: exact uncommitted P1 snapshot

On 2026-10-23, the subsequent user request supplied a dedicated SSH identity.
Noninteractive authentication succeeded with BatchMode and strict host checking:

```powershell
ssh -i "$env:USERPROFILE\.ssh\network-monitoring-arch" -o IdentitiesOnly=yes -o BatchMode=yes -o NumberOfPasswordPrompts=0 -o StrictHostKeyChecking=yes -o ConnectTimeout=5 hasan@192.168.137.133 'printf "T08_NONINTERACTIVE_OK\n"; cat /etc/os-release; python --version; python -c "import sqlite3; print(sqlite3.sqlite_version)"; free -b; swapon --show --bytes; df -B1 "$HOME"'
```

The earlier failed discovery/authentication attempts above remain historical
evidence; this run supersedes their execution blocker. No passwords were used,
and no SSH security settings were changed.

### Guest and snapshot provenance

| Item | Actually observed on Arch |
| --- | --- |
| OS | `/etc/os-release`: ID=arch, Arch Linux rolling; x86_64, kernel 7.2.9-arch1-1, glibc 2.44. |
| Python / SQLite | CPython 3.14.8 / SQLite 3.54.0. |
| CPUs | 2 logical CPUs reported by os.cpu_count(). |
| RAM | 7,713,087,488 bytes total; 4,406,951,936 bytes available at discovery. |
| Swap | `/dev/zram0`, 3,856,134,144 bytes total, zero used at discovery. Swap remained enabled. |
| Home filesystem | 24,197,648,384 bytes available at discovery on /dev/sda2. |
| Branch / baseline | `feature/t08-authentication-access-control`, HEAD `b403b464fafa9d68c28ab7a7230d9587e113adba`, with the existing uncommitted P1 changes. |
| Isolated destination | `/home/hasan/t08-p1-verify.3NgPJyJT/project`; sibling fresh `venv` and `logs`. Existing guest repositories untouched. |
| Snapshot | 68 selected tracked/untracked files plus transfer manifest; no .git, virtualenvs, caches, ignored build metadata, credentials or private SSH keys. |

Created the private parent with `umask 077; mktemp -d "$HOME/t08-p1-verify.XXXXXXXX"`.
The transfer archive enumerated `git ls-files --cached --others --exclude-standard -z`,
asserted safe file types/paths, excluded private/ignored material, and recorded
SHA-256 for every selected file. Copied via SCP with the same noninteractive SSH
options into the new parent; extracted with Python tarfile `filter="data"` into
a newly created project directory. All 68 hashes matched before installation and
again after verification. No tracked source was edited on either platform.

Full selected-file manifest digest:
`efbe49fe1bb5a3006e07c0e6480045c8e487dcc059be7b40cef2b4ebe17b8028`.
The 55-file implementation digest remained
`b8d26f32b97b52a77d17ea7929fbf80722c18713235e18c422a5a20b6691b74e`,
identical to Windows P1. These identify the actual uncommitted snapshot, not a
claim that HEAD contains P1. Documentation added after the run is outside that
implementation fingerprint.

Two initial SCP attempts failed to read the archive because the sandbox-owned
temporary directory/file ACLs did not permit the Windows SSH user's access. Only
the ignored archive staging directory/file received that user's read/traverse
permission; the next SCP succeeded. No implementation permissions, SSH settings,
guest settings or dependency policies were weakened. The initial sandbox SSH
attempt likewise could not access the key/network; its authorized retry succeeded.

### Executed installation and checks

The following commands ran on Arch from the isolated project directory; `V`
denotes `/home/hasan/t08-p1-verify.3NgPJyJT/venv/bin/python`. The bootstrap invoked
`python -m venv /home/hasan/t08-p1-verify.3NgPJyJT/venv` first. This was a clean
environment, not the earlier T07 VM environment.

| Actual command | Observed result |
| --- | --- |
| `V -m pip install -r requirements-dev.lock` | Exit 0; all applicable lock packages installed, including Linux native wheels. Windows-only colorama correctly excluded by marker. |
| `V -m pip install --no-build-isolation --no-deps -e '.[dev]'` | Exit 0; editable project installed. No stale source egg-info was transferred and no repair was required. |
| Exact-pin comparison using packaging.Requirement markers and importlib.metadata.distributions() | All 35 applicable pins matched exactly; one marker exclusion: colorama==0.4.6 on win32 only. Full package/version mapping is retained in the evidence JSON. |
| `V scripts/check_dev_dependencies.py` | Exit 0; all 10 imports passed, including icmplib, pysnmp and native Argon2 bindings. |
| `V -m pip check` | Exit 0: No broken requirements found. |
| `V -m pytest tests/test_security_passwords.py tests/test_security_config.py tests/test_security_resources.py -W error` | Exit 0: **90 passed in 0.73 s**, 90 collected, no skips. |
| `V scripts/check_t07.py` | Exit 0: **514 passed, 8 skipped in 5.24 s**, 522 collected; warnings as errors. |
| `V scripts/check_startup.py` | Exit 0: real Uvicorn startup and GET /health -> HTTP 200, `{"status":"ok"}`. |
| `V scripts/benchmark_argon2.py --output /home/hasan/t08-p1-verify.3NgPJyJT/argon2-arch.json` | Exit 0; external live swap observation ran for the entire process lifetime. |

The eight full-suite skips are the unchanged DELETE-only policy: six reported at
the SQLite feasibility module and two at line 43, with reason
`WAL prohibited on SQLite 3.50.4; DELETE-only T07 regression`. They remain
intentional even on this patched SQLite runtime; no WAL experiment was run.
There were no Arch installation, test, startup, dependency or benchmark failures.
The transient host access/transfer failures are recorded above, not counted as
successful verification commands.

New dependency versions match Windows exactly: argon2-cffi 25.1.0,
argon2-cffi-bindings 26.1.0, cffi 2.1.1, pycparser 3.12. Other key exact pins:
SQLAlchemy 2.0.55, Alembic 1.20.1, FastAPI 0.159.1, Uvicorn 0.54.0, pytest 9.1.1,
icmplib 3.0.4 and pysnmp 7.1.30. Python/SQLite/OS are recorded above; the guest's
venv pip was 26.2.1 and was not upgraded or represented as lock-pinned.

### Arch Argon2 timings and live swap observations

Profile unchanged: Argon2id v19, 65536 KiB, t=3, p=1, salt=16/output=32 bytes.
Each sequential group has 20 measured samples after warm-up; nearest-rank p95.

| Operation | Median | p95 | Maximum |
| --- | --- | --- | --- |
| Hash | 89.21 ms | 93.23 ms | 101.29 ms |
| Verify | 88.15 ms | 97.98 ms | 117.40 ms |

Two concurrent hashes: wall **240.98 ms**, individual 239.60/102.50 ms.
Two concurrent verifications: wall **105.27 ms**, individual 89.66/104.76 ms.
Process peak RSS: 27.11 MiB before adapter, 91.25 MiB after sequential work,
**155.67 MiB** after concurrent work, measured by ru_maxrss. This includes Python
and native overhead and is not a pure Argon2 allocation measurement. Both
sequential p95 values meet the proposed <=1-second gate in this VM.

The external observer launched the unchanged benchmark as a child and sampled
its `/proc/<pid>/status` VmSwap/VmRSS/VmHWM and `/proc/vmstat` pswpin/pswpout plus
`/proc/meminfo` every nominal 20 ms while it was alive. It also captured before
and after counters, enforced a 120-second deadline, and retained each sample.
It did not merely take before/after snapshots or disable swap.

| Observation | Actual value |
| --- | --- |
| Observed benchmark process interval | 4.391985 seconds. |
| Live samples / samples with VmSwap | 213 / 213. |
| Maximum interval between observed samples | 21.535 ms. |
| Process VmSwap minimum / maximum | 0 / 0 KiB. |
| System pswpin minimum / maximum / delta | 0 / 0 / 0 pages. |
| System pswpout minimum / maximum / delta | 0 / 0 / 0 pages. |
| SwapFree minimum / maximum | 3,765,756 / 3,765,756 KiB, equal to SwapTotal. |
| SwapCached before / after | 0 / 0 KiB. |

**No guest swapping was observed during this Arch benchmark.** System counters
corroborate the sampled per-process observations. Sampling is finite and does not
prove behavior under other workloads; it does not measure Windows-host paging or
VMware host memory reclamation. The unchanged benchmark JSON correctly still
says `no_swap_verified=false`, because the script itself has no swap observer;
the separate live monitor supplies the evidence for this specific run. Do not
rewrite that raw field or extend this result to the earlier Windows benchmark.

Durable summary, exact executed Python orchestration scripts, package versions,
test/startup logs, raw benchmark and swap sample extrema are in
[Arch verification evidence](T08-P1-arch-verification.json). Full 213-sample data
and install logs remain in the private guest directory as `swap-observation.json`,
`argon2-arch.json`, `verification-summary.json`, and `logs/01-locked-install.txt`
through `logs/08-benchmark.txt`. This new T08 evidence changes no historical
T06/T07 JSON or results. All application/dependency/test snapshot hashes matched
again after the run.

Arch P1 execution requirements are now evidenced for this snapshot, subject to
independent review. Windows no-swap verification and review of the documented
defensive refinements remain open. P1 is not an approval of P2–P6, full T08,
production readiness or unconditional Gate A closure. No commit, push or merge
was performed.

## Final Windows resource observation and review package

On 2026-10-23, reran the unchanged P1 Argon2 benchmark under an external Windows
observer. Arch was not rerun. The 55-file implementation fingerprint is still
`b8d26f32b97b52a77d17ea7929fbf80722c18713235e18c422a5a20b6691b74e`.
The original Windows and Arch benchmark records above remain unchanged.

New secret-free evidence: [Windows resource observation](T08-P1-windows-resource-evidence.json),
including all 224 sampled value rows, benchmark output, exact external observer
source and API/interpretation details. The observer ran as:

```powershell
.\.venv-t08-p1\Scripts\python.exe 'C:\Users\ASUS\.codex\visualizations\2026\10\22\01a16480-564b-70e0-9bab-87794de64010\t08-p1-review-20261023\observe_windows.py'
```

It launched the existing `scripts/benchmark_argon2.py` with the same venv Python,
writing a new benchmark JSON in the external review directory. No application,
benchmark, dependency, test, system memory or pagefile setting was changed.

### Observation method and validation

Used ctypes with Windows PSAPI GetProcessMemoryInfo (PROCESS_MEMORY_COUNTERS_EX),
EnumPageFilesW and PDH PdhAddEnglishCounterW/PdhGetRawCounterValue. Nominal
sampling was 20 ms throughout the child benchmark lifetime, with before/after
system snapshots and a 120-second timeout. Language-neutral counter names avoid
depending on the Windows display language. Raw cumulative paging counts, rather
than rounded per-second displays, were retained. Every collected counter status
was valid, and the corrected run had no observation/API errors.

The first run mistakenly followed the venv launcher handle: it reported only
4,313,088 bytes peak working set while the benchmark reported 162.125 MiB. Those
process measurements were rejected. The observer was corrected (not P1 code) to
discover the launcher's Python child with Toolhelp32, query that process, and
validate its observed peak against the benchmark self-report. The corrected peak
matched exactly. Both attempts and observer versions are retained in the external
review package so the failure is not hidden.

### Corrected Windows measurements

Actual runtime: Windows 11 build 26200, Python 3.14.3, same four Argon2 dependency
pins and exact Argon2 profile as the initial Windows and Arch runs.

| Measurement | Observed value |
| --- | --- |
| Benchmark/observer exit | 0; no observation errors. |
| Observation interval | 4.634187 seconds; 224 samples, all with valid process memory data. |
| Maximum observed sample gap | 28.767 ms (20 ms requested interval). |
| Sequential hash median / p95 | 94.17 / 95.64 ms, 20 samples. |
| Sequential verify median / p95 | 94.21 / 97.90 ms, 20 samples. |
| Two-job hash / verify wall time | 108.96 / 115.60 ms. |
| Peak working set | 170,405,888 bytes = 162.51171875 MiB, matching benchmark self-report. |
| Maximum sampled private commit | 157,241,344 bytes; lifetime peak private commit 157,286,400 bytes (150 MiB). |
| Process PageFaultCount | 522 to 786,722: 786,200 combined faults, not a swap count. |
| Actual system pagefile occupancy | 1,944,571,904 bytes in every live sample; no observed occupancy change. |
| System Pages Input cumulative delta | 42 pages. |
| System Page Reads cumulative delta | 5 operations. |
| System Pages Output / Page Writes cumulative deltas | 0 pages / 0 operations. |

The approved sequential p95 <=1-second target is still met. Concurrent timings
are two-job observations, not a percentile distribution or production load test.

### What these counters do and do not establish

- **Private committed virtual memory:** PROCESS_MEMORY_COUNTERS_EX PrivateUsage
  and PagefileUsage describe commit charge. Despite the latter's name, they do
  not measure bytes physically written to pagefile. PeakPagefileUsage is peak
  commit charge. Nonzero values do not prove swapping.
- **Working set:** resident physical pages, including shared pages. It is neither
  total virtual address space nor the same quantity as private commit. Subtracting
  these values does not produce a reliable swapped-byte count.
- **Paging activity:** process PageFaultCount combines soft and hard faults,
  including demand-zero allocations. System page-ins/reads can concern executables
  or mapped data, not only pagefile, and may belong to other processes.
- **Actual pagefile usage:** EnumPageFilesW TotalInUse measures current system-wide
  pagefile occupancy in pages. It is not process-specific disk I/O. Stable nonzero
  occupancy cannot exclude reads of already occupied pages or offsetting changes.

Thus the observed result is **no recorded system page writes/pageouts and stable
pagefile occupancy during this run**. The 42 page-ins/five reads cannot be assigned
to this benchmark or to pagefile versus mapped files with this observer. ETW or
another backing-file/process-attributed trace was not collected. Finite sampling
also cannot rule out every transient event or Windows memory-compression effect.
**Strict process-specific Windows no-swap acceptance remains unproven.** This is
a measurement limitation, not a passing claim or an application defect to bypass.
The raw benchmark's `no_swap_verified=false` remains unchanged. Arch's separate
live no-guest-swap observation is not extended to Windows.

Counter semantics were checked against Microsoft primary documentation:
[PROCESS_MEMORY_COUNTERS_EX](https://learn.microsoft.com/en-us/windows/win32/api/psapi/ns-psapi-process_memory_counters_ex),
[pagefile occupancy fields](https://learn.microsoft.com/en-us/windows/win32/api/psapi/ns-psapi-enum_page_file_information),
and [hard-fault/pagefile counter limitations](https://learn.microsoft.com/en-us/troubleshoot/windows-client/performance/how-to-determine-the-appropriate-page-file-size-for-64-bit-versions-of-windows).

### Independent examination package

An external `t08-p1-review-20261023` package contains a complete unified diff
against baseline `b403b464fafa9d68c28ab7a7230d9587e113adba`, a focused source/test/
dependency diff, a complete changed-file inventory, SHA-256 manifest, snapshots,
and Windows observation scripts/raw diagnostics. The package excludes Git metadata,
venvs, caches, credentials and private keys. It includes staged, unstaged and
untracked P1 files; ordinary `git diff` alone would omit much of this implementation.
Generated package files are external artifacts, not recursively included in their
own patch. Apply checks and exact reconstruction are validated in a separate
baseline tree without changing the user's Git index or working tree.

The review guide lists single-process throttling, restart-reset limits, username
denial risk, exact-profile hash handling, native cancellation limits, input/read
boundaries, configuration-only enforcement at P1, defensive refinements and the
unresolved Windows no-swap proof. Creating and checking this package is **not an
independent security review or P1 acceptance**. No P2–P6 work, historical T06/T07
changes, WAL execution, commit, push or merge occurred.

## Independent review correction: deployed proxy requirement

On 2026-10-23, independent static review reported a medium-severity configuration
finding: deployed mode allowed an empty trusted_proxies tuple, contradicting the
initial TLS-terminating proxy topology. This finding is corrected, not a grant of
overall P1 acceptance.

`SecuritySettings.__post_init__` now rejects deployed mode unless trusted_proxies
is nonempty. The same check covers environment parsing and direct construction.
Existing canonical individual-IP validation, CIDR/wildcard/duplicate rejection,
the 16-peer maximum, HTTPS/docs/loopback requirements and generic safe errors are
preserved. Local-development still accepts no proxy peers and rejects configured
ones. No hashing, session or admission policy changed.

Exactly four repository files changed in this correction:

- `src/network_monitoring/infrastructure/security/config.py`: add the nonempty
  deployed-proxy predicate and clarify the topology comment.
- `tests/test_security_config.py`: add 17 regression cases for missing/empty
  environment values, direct construction, valid IPv4/IPv6 and 16 peers, invalid
  proxy syntax/duplicates/17 peers, and the existing local-development contract.
  Supply a valid proxy in existing deployed HTTP/docs-negative tests so the new
  empty-proxy check does not mask the restriction those tests intend to exercise.
- `.env.example`: clarify that deployed mode always needs an explicit trusted
  TLS-terminating proxy IP, rather than implying a proxy is optional. No secret
  or default credential added; local-development examples are unchanged.
- This report: record the finding, correction, scope and observed verification.

Actual Windows CPython 3.14.3 / SQLite 3.50.4 commands and results:

```powershell
.\.venv-t08-p1\Scripts\python.exe -m pytest tests/test_security_passwords.py tests/test_security_config.py tests/test_security_resources.py -W error
# 107 passed in 0.78 s; 107 collected, no skips.
.\.venv-t08-p1\Scripts\python.exe scripts/check_t07.py
# 531 passed, 8 skipped in 10.65 s; 539 collected; warnings as errors.
git diff --check HEAD
```

All eight skips are the existing WAL safety exclusions (six module-level, two at
line 43 of the SQLite feasibility tests); no WAL was executed. No dependencies,
migrations, application wiring or historical T06/T07 evidence changed. No P2–P6
work, commit, push or merge occurred.

The earlier Windows/Arch resource evidence and full review package deliberately
remain immutable pre-correction snapshots. Their recorded implementation digest
does not identify this corrected configuration/test revision. At that Windows-only
correction step, the change had not been executed on Arch and no new Arch
acceptance was claimed; the subsequent corrected-snapshot run is recorded below. The incremental review
diff identifies these four changes against the pre-correction working tree, so a
reviewer can examine it together with the original package. Existing Windows
process-specific no-swap proof limitations remain open. Stop for independent
review; do not infer overall acceptance from the passing tests.

## Arch regression of the deployed-proxy correction

On 2026-10-23, executed the corrected P1 snapshot on the existing Arch VMware
guest using noninteractive key authentication. Branch remained
`feature/t08-authentication-access-control`, HEAD
`b403b464fafa9d68c28ab7a7230d9587e113adba`; P1 remains uncommitted. SSH used:

```powershell
ssh -i "$env:USERPROFILE\.ssh\network-monitoring-arch" -o IdentitiesOnly=yes -o BatchMode=yes -o NumberOfPasswordPrompts=0 -o StrictHostKeyChecking=yes -o ConnectTimeout=5 hasan@192.168.137.133 'printf "T08_PROXY_REGRESSION_SSH_OK\n"; cat /etc/os-release; python --version; python -c "import sqlite3; print(sqlite3.sqlite_version)"; uname -sm; umask 077; mktemp -d "$HOME/t08-p1-proxy-verify.XXXXXXXX"'
```

Observed marker and OS identification: Arch Linux rolling (`ID=arch`), x86_64,
kernel 7.2.9-arch1-1, CPython 3.14.8, SQLite 3.54.0. The command created the new
private parent `/home/hasan/t08-p1-proxy-verify.5epeoux7`. Extracted only into its
new `project` directory, created a fresh sibling `venv`, and kept new logs there.
The earlier `/home/hasan/t08-p1-verify.3NgPJyJT` evidence was not overwritten.

Selected all 70 current tracked/staged/untracked project files using
`git ls-files --cached --others --exclude-standard -z`, excluding ignored venvs,
caches, generated metadata, private keys and credentials. Included the unchanged
historical documents/results as read-only snapshot inputs. SCP copied the archive
with the same key/BatchMode/strict-host options. The actual destination was
`hasan@192.168.137.133:/home/hasan/t08-p1-proxy-verify.5epeoux7/p1.tar.gz`.
Extraction used tarfile `filter="data"` with no existing project target.

All 70 SHA-256 hashes matched before installation and again after the checks.
Full selected-file digest:
`de8eb30a9b3ef8e879c31722571c7193fbc67e543b5799b5ac4d320e0ff2de42`.
Corrected 55-file implementation digest:
`1ea392b27b8b34fc874a6ccc258d3b03329bf4cf0666be9d1c0cab1a4e9e9799`.
This differs from the original P1 digest because configuration, its regression
tests and the explanatory .env.example comment changed in the preceding fix.
It is not a new Git commit. Current documentation updates follow the transferred
snapshot; they do not change the implementation digest.

### Actual commands and results

Commands below ran in the new guest project directory; `V` denotes
`/home/hasan/t08-p1-proxy-verify.5epeoux7/venv/bin/python`.

| Executed command | Observed result |
| --- | --- |
| `/usr/bin/python -m venv /home/hasan/t08-p1-proxy-verify.5epeoux7/venv` | Exit 0; clean Python 3.14 environment. |
| `V -m pip install -r requirements-dev.lock` | Exit 0; locked packages installed, Windows-only colorama correctly excluded. |
| `V -m pip install --no-build-isolation --no-deps -e '.[dev]'` | Exit 0; editable installation without manual dependency repairs. |
| `V -c <recorded exact-pin comparison>` | Exit 0; all 35 applicable pins matched; one marker exclusion, colorama==0.4.6 for win32. Exact code and package mapping are retained in the evidence JSON. |
| `V scripts/check_dev_dependencies.py` | Exit 0; all 10 imports passed, including native Argon2 bindings. |
| `V -m pip check` | Exit 0: No broken requirements found. |
| `V -m pytest tests/test_security_passwords.py tests/test_security_config.py tests/test_security_resources.py -W error` | Exit 0: **107 passed in 0.69 s**, 107 collected, no skips. |
| `V -m pytest tests/test_security_config.py -k 'deployed or local_proxy_policy' -W error` | Exit 0: **18 passed, 25 deselected in 0.03 s**, 43 collected. Deselections are the explicit name filter, not safety skips or failures. |
| `V scripts/check_t07.py` | Exit 0: **531 passed, 8 skipped in 5.73 s**, 539 collected; warnings as errors. |
| `V scripts/check_startup.py` | Exit 0: real Uvicorn startup, GET /health -> HTTP 200, `{"status":"ok"}`. |

The proxy-specific selection confirms missing/empty trusted proxies are rejected
in deployed mode through environment parsing and direct construction; explicit
canonical IPv4/IPv6 peers and the 16-peer boundary pass; wildcards, CIDR ranges,
duplicates, noncanonical addresses and 17 peers fail; local-development behavior
is preserved. All 43 security configuration tests also ran within the targeted
and complete suites.

Eight full-suite skips remain the existing DELETE-only policy: six reported at
the SQLite feasibility module and two at line 43. The exact reason is
`WAL prohibited on SQLite 3.50.4; DELETE-only T07 regression`. No WAL or historical
all-mode T06 runner was executed, including on this newer SQLite runtime.
There were **no failures** in authentication, transfer, installation, pin checks,
tests, dependency checks or startup during this corrected-snapshot Arch run.

The locked package versions are unchanged; primary security versions remain
argon2-cffi 25.1.0, argon2-cffi-bindings 26.1.0, cffi 2.1.1 and pycparser 3.12.
The exact dependency declarations/lock, password adapter, credential parser,
admission limiter, hash executor and benchmark script were byte-compared with the
prior review snapshot before transfer and found unchanged. **The Argon2 benchmark
and swap measurements were not repeated.** Earlier resource evidence remains
historical with its original snapshot provenance; Windows process-specific
no-swap proof limitations remain open.

[Corrected Arch regression evidence](T08-P1-arch-proxy-regression.json) retains
the full transfer hash manifest, package versions, test/startup output, exact
command arguments and the executed orchestration source. The new guest parent
also retains `run_verification.py`, `verification-summary.json`, and
`logs/00-venv.txt` through `logs/09-startup.txt` (including install logs).

Only this report and the new T08-specific evidence JSON were changed in this
verification task. Implementation, the existing Git index, earlier evidence and
historical T06/T07 material were preserved. The original full review package and
incremental correction patch remain unchanged, so neither is claimed to include
these subsequent documentation additions. Corrected-snapshot Arch regression is
now evidenced, subject to independent review; no overall P1 acceptance, P2–P6
authorization, production-readiness claim or Gate A closure follows. No commit,
push or merge was performed.

## Qualified acceptance decision and controlled closure

Decision recorded 2026-10-23, from the user's acceptance instruction
**"T08 P1 — Record Qualified Acceptance"**, reporting the independent review
outcome. **T08 P1 receives qualified acceptance subject to the explicit Windows
process-specific no-swap exception below.** This records that supplied decision;
it is not a new independent review performed by the assistant, nor acceptance
inferred solely from passing tests or generation of the review package.

Scope: the corrected uncommitted P1 implementation on
`feature/t08-authentication-access-control`, baseline HEAD
`b403b464fafa9d68c28ab7a7230d9587e113adba`, implementation digest
`1ea392b27b8b34fc874a6ccc258d3b03329bf4cf0666be9d1c0cab1a4e9e9799`.
The digest covers the same 55 source/test/script/migration/dependency/config files
as the corrected Arch record, not subsequent report edits. This decision is not
a commit, merge or claim of a clean working tree.

| Acceptance evidence | Source and qualification |
| --- | --- |
| Windows corrected-snapshot regression: 531 passed, 8 intentional WAL skips | The Windows commands/output recorded under [proxy correction](#independent-review-correction-deployed-proxy-requirement); 539 collected, 10.65 s, warnings as errors. |
| Arch corrected-snapshot regression: 531 passed, 8 intentional WAL skips | [Corrected Arch evidence](T08-P1-arch-proxy-regression.json); 539 collected, 5.73 s, warnings as errors, matched snapshot hashes. |
| Independent proxy-correction review: 43 configuration tests passed; no blocking security finding identified in the correction | User-supplied independent-review outcome in the acceptance instruction identified above. No separate independent-review log was supplied or invented here; the agent's own test runs are separately recorded and are not substituted for that review. |
| Resource observations and remaining uncertainty | [Windows live resource evidence](T08-P1-windows-resource-evidence.json), [initial Windows benchmark](T08-P1-argon2-windows.json), and [Arch resource evidence](T08-P1-arch-verification.json), each retaining its original pre-correction snapshot provenance. The correction changed proxy validation/tests and the example comment, not hashing, dependencies or resource controls. |

### Explicit exception P1-EX-WIN-NOSWAP-01

Requirement: demonstrate Windows process-specific no-swap behavior during Argon2
operations. Status: **unproven; accepted as an explicit exception for this qualified
P1 decision only, not a passed check**. The requirement is retained and must not
be silently removed, marked verified, or generalized to deployed workloads.

The corrected Windows observation recorded stable system pagefile occupancy and
zero pageouts/writes, but 42 system page-ins/five reads were not attributed to a
process or backing file. System-wide occupancy/activity cannot establish that
this particular Python process never read pagefile-backed pages. Ordinary page
faults include non-swap events; private commit and the API's PagefileUsage field
are not physical swapped-byte counts. Sampled working-set values also do not
provide process/backing-file attribution. Consequently neither those system
counters nor the earlier Arch no-guest-swap result closes the Windows requirement.
Existing raw `no_swap_verified=false` fields and measurement limitations remain
unchanged. This task ran no new benchmark, tests or paging trace.

Closing or superseding the exception requires a separately authorized observation
with adequate process/backing-file attribution and review, or an explicit later
decision. No additional instrumentation is authorized by recording this exception.

### Remaining P4/P6 integration obligations, not implementation authorization

- **P4:** wire validated settings and fail closed in deployed mode; configuration
  validation alone does not establish a secure HTTP boundary. Require the
  configured TLS/external origin and explicit trusted proxy peers. The proxy must
  strip/replace client-supplied forwarding headers with controlled values, and
  the backend must reject insecure authentication traffic and refuse to trust
  forwarded scheme/client identity from an untrusted actual peer. Reject
  authentication requests from untrusted actual peers, including spoofed HTTPS
  assertions; those headers must not establish trusted transport or a principal. Do not enable
  wildcard proxy trust or let forwarded headers bypass Host/Origin/CSRF policy.
- **P4:** integrate cookie/CSRF enforcement, backend authorization, bounded
  credential reads, admission/status mapping and lifespan-managed hashing services
  per the reviewed design. Resolve source identity through the configured trust
  boundary, not arbitrary client headers. These mechanisms do not exist merely
  because their P1 configuration/service components passed tests.
- **P6:** execute the reviewed deployed-HTTPS acceptance procedure on Windows and
  Arch with trusted local TLS, explicit external origin and controlled proxy
  headers. Include spoofed forwarding headers, a real untrusted-peer request,
  insecure-request rejection, cookie/Origin/CSRF checks, and the planned session
  contention/resource checks. Record actual results and unavailable evidence;
  carry P1-EX-WIN-NOSWAP-01 explicitly unless a later decision resolves it.

See the [design and acceptance plan](T08-security-design-and-plan.md), especially
its deployed-HTTPS procedure and implementation gates. This disposition permits
recording P1's qualified outcome only. **It does not establish production
readiness, fully accept T08, close Gate A, or authorize P2–P6 or T09/T10.** Gate A
remains conditional, and SQLite DELETE/FULL and the WAL safety restrictions remain
unchanged. No implementation/tests, historical T06/T07 evidence, commits, pushes
or merges are part of this acceptance-record task.

## Refinements, limitations and acceptance gates

No approved hashing parameter, credential limit, limiter window, worker limit or
two-job concurrency policy was changed. Two explicit defensive refinements cap
JSON chunk iterations at 4096 (including empty chunks), and encoded configuration
secrets at 128 decoded bytes while preserving the >=32-byte minimum. Secret input
is canonical unpadded base64url. Operators must generate random bytes; validation
cannot prove entropy. Configuration limits trusted proxies to 16 individual IPs,
and the initial deployed backend to loopback, matching the reviewed TLS topology.
These refinements remain explicit security-sensitive assumptions within the
qualified P1 disposition above, not new production requirements or authorization
to extend scope. Earlier requests for review remain historical context.

- [x] Qualified P1 acceptance recorded from the supplied independent-review
  outcome, subject to P1-EX-WIN-NOSWAP-01; not unconditional acceptance.
- [x] Actual Arch Python 3.14 clean installation, import/consistency tests, complete
  safe regression, startup, benchmark and resource observations are recorded;
  corrected-proxy snapshot regression is separately verified above without a
  benchmark repeat.
- [ ] No-swap hashing verification is captured on both platforms; Windows timings
  alone do not close the full performance gate. Arch live observation is complete;
  Windows live resource observation is now complete, but strict process-specific
  no-swap proof remains unverified due to unattributed page-ins/reads. This is
  explicit exception P1-EX-WIN-NOSWAP-01, not a verified requirement.
- [ ] Later HTTP integration applies safe decision/status mapping, time-bounded
  body reads, trusted-peer resolution and lifespan-managed singleton services.
  These are deferred to authorized P4, not missing endpoints to add during P1.

Native Argon2 calls cannot be forcibly killed by Python cancellation: capacity is
retained until work ends, and shutdown drains it. In-process limiters permit
temporary denial of another username and require the single-process deployment.
There is no P2 authorization. SQLite DELETE/FULL and candidate 5000 ms settings,
WAL safety exclusions and conditional Gate A status remain unchanged.
