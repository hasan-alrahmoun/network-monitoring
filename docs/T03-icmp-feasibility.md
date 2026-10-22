# T03: isolated ICMP feasibility

## Decision

Keep Python 3.14 and the existing modular monolith. The application layer defines
`ProbeAdapter`, `ProbeResult` and `ProbeStatus`; infrastructure owns platform
selection and ICMP operations. A separate CLI performs one probe. FastAPI does
not import, schedule or expose this prototype. No SRS state transitions or
alert/outage policy is introduced.

| Approach | Assessment |
| --- | --- |
| Windows `iphlpapi.dll` through standard-library ctypes | Selected: structured native status and RTT; works in the actual non-elevated Windows session without raw sockets |
| Linux icmplib **3.0.4**, low-level `ICMPv4Socket(privileged=False)` | Selected provisionally: datagram ICMP, exceptions preserved, no root fallback; Arch execution pending |
| icmplib high-level `ping()` on both platforms | Rejected here: Windows forces raw sockets; high-level implementation catches ICMP library errors around send/receive, losing distinctions needed by this task |
| Parsing system `ping` output | Avoided: output/RTT localization and platform-specific exit semantics complicate reliable normalization |

Sources: [Microsoft IcmpSendEcho API](https://learn.microsoft.com/en-us/windows/win32/api/icmpapi/nf-icmpapi-icmpsendecho),
[reply structure and status codes](https://learn.microsoft.com/en-us/windows/win32/api/ipexport/ns-ipexport-icmp_echo_reply),
[icmplib package documentation](https://pypi.org/project/icmplib/),
[upstream high-level ping implementation](https://github.com/ValentinBELYN/icmplib/blob/master/icmplib/ping.py),
and [socket implementation](https://github.com/ValentinBELYN/icmplib/blob/master/icmplib/sockets.py).
Upstream branch source is explanatory; Linux release execution is not claimed.

## Result contract

- `SUCCESS`: Windows reports successful echo, expected source and payload with a
  bounded data pointer; Linux returns a matching reply and passes ICMP status
  validation. RTT is milliseconds; Windows can legitimately report **0 ms**.
- `NO_RESPONSE`: only native `IP_REQ_TIMED_OUT` (11010), or Linux receive
  `TimeoutExceeded` after a successful send. No RTT is attached.
- `EXECUTION_ERROR`: invalid configuration, permission denial, missing library,
  unsupported OS, routing/ICMP error, send failure, invalid reply or other backend
  exception. These must never be interpreted as a device outage.

Explicit destination-unreachable responses are conservatively execution errors,
not receive timeouts. Even `NO_RESPONSE` alone is not a device-state transition:
packet filtering or loss can cause it. The CLI exits **0 / 1 / 2** respectively.
It reports elapsed wall time separately from RTT and the requested timeout.

Input is deliberately restricted to a unicast IPv4 literal, excluding unspecified,
multicast and limited broadcast addresses. No DNS or IPv6 is included. Subnet
directed broadcasts cannot be identified without interface/subnet information;
use only known unicast targets. One request is sent, with no retries or device
count limit. Timeout must be finite, between 0.001 and 60 seconds; the default is
2 seconds. Windows receives milliseconds rounded upward. This is an OS receive
timeout, not a guaranteed end-to-end deadline. Setup, send, cleanup and OS timing
can change measured duration. No production cancellation/concurrency is included.

## Dependencies and permissions

Windows adds **no third-party runtime dependency**. Its native API works in this
standard medium-integrity sandbox token (`whoami /groups`: Users, no enabled
Administrators membership). No elevated execution was used for these probes.
The full web application must remain unprivileged.

Linux-only optional extra: `icmplib==3.0.4`, identically pinned in
`requirements-dev.lock` using `sys_platform == "linux"`. Existing runtime and
test dependency pins are retained. Install `.[dev,feasibility]` for this work;
the lock supplies the Linux package before the no-deps editable installation.
icmplib is pure Python with no additional dependencies, but actual 3.14 behavior
on Arch remains pending.

Unprivileged Linux ICMP datagram sockets depend on the kernel's
`net.ipv4.ping_group_range` and the process group. See the official
[Linux IP sysctl documentation](https://docs.kernel.org/networking/ip-sysctl.html).
Inspect that range and `id`; if excluded, ask the host administrator for a
restricted group-based policy. Do not run Python/FastAPI as root, add capabilities
to the Python interpreter, or silently switch to raw sockets. A permission denial
must be recorded as `EXECUTION_ERROR`. No host permissions/firewall were changed.

## Actual Windows execution evidence

Windows x86-64; CPython **3.14.3**, existing isolated `.venv-t02`, ctypes/native
Windows DLL, pytest **9.1.1**. Initial Git status was clean on `main`.

Exact probe commands executed from the checkout root:

```powershell
.\.venv-t02\Scripts\python.exe scripts/probe_icmp.py 127.0.0.1 --timeout 2
.\.venv-t02\Scripts\python.exe scripts/probe_icmp.py 127.0.0.1 --timeout 2 --induce-error
.\.venv-t02\Scripts\python.exe scripts/probe_icmp.py 192.0.2.1 --timeout 2
whoami /groups
.\.venv-t02\Scripts\python.exe -m pip install --no-build-isolation --no-deps -e ".[dev,feasibility]"
# Repeat the nonresponse observation:
.\.venv-t02\Scripts\python.exe scripts/probe_icmp.py 192.0.2.1 --timeout 2
.\.venv-t02\Scripts\python.exe -m pytest -W error
.\.venv-t02\Scripts\python.exe -m pip check
.\.venv-t02\Scripts\python.exe scripts/check_startup.py
```

| Operation | Actual result |
| --- | --- |
| Loopback | `SUCCESS`, RTT **0.0 ms**, elapsed **0.0021 s**, CLI exit 0 |
| Induced DLL load failure | `EXECUTION_ERROR`, RTT null, `FileNotFoundError` for `network_monitoring_missing_icmp.dll`, elapsed **0.0002 s**, CLI exit 2 |
| 192.0.2.1, first attempt | `NO_RESPONSE`, RTT null, elapsed **1.6168 s**, CLI exit 1 |
| Same target, repeat | `NO_RESPONSE`, RTT null, elapsed **1.9763 s**, CLI exit 1 |
| Editable install | Installed network-monitoring 0.1.0; Linux dependency skipped on Windows |
| Final deterministic tests plus app smoke | **28 passed in 0.36s**, warnings treated as errors |
| Dependency consistency | `No broken requirements found.` |
| Existing real-server startup regression | `PASS: Uvicorn startup; GET /health -> 200 {"status": "ok"}` |

The native call received **2000 ms**, also asserted by deterministic tests. The
observed shorter durations are recorded as-is; precise two-second waiting is not
claimed. `192.0.2.1` is documentation space, **not a controlled silent endpoint**.
No controlled nonresponding device was supplied or available; no firewall rule or
network configuration was changed to manufacture one. This verifies the native
timeout result path, not packet transmission/capture or a known host's outage.
The deliberately missing DLL exercises a real loader failure before any send.

Before native-boundary tests were added, the initial suite was **20 passed in
0.36s**. Read-only inspection included Git status, pyproject/lock/T02 report,
app factory and repository instructions. Final whitespace/status checks are
`git diff --check` and `git status --short`.

## Deterministic coverage

`tests/test_icmp.py` uses fake exchanges/native APIs/Linux socket modules; it
performs no real network traffic. It covers zero RTT, timeout argument forwarding,
receive timeout, generic execution timeout, permission/import/OS/backend errors,
invalid input/RTT, unsupported OS, Windows error codes 11010/5/11003/87,
native handle cleanup, and Linux unprivileged setup/send/receive/status/cleanup.
Linux mocks establish mapping behavior, not Linux library or OS compatibility.
Live probing remains a separate, manually invoked CLI.

## Arch Linux verification — not executed

Use the T02 instructions for a Python 3.14 venv, then:

```bash
source .venv/bin/activate
python --version
python -m pip install -r requirements-dev.lock
python -m pip install --no-build-isolation --no-deps -e '.[dev,feasibility]'
python -m pip show icmplib
id
sysctl net.ipv4.ping_group_range
python -m pytest -W error
python -m pip check
python scripts/probe_icmp.py 127.0.0.1 --timeout 2
python scripts/probe_icmp.py 127.0.0.1 --timeout 2 --induce-error
```

Expected loopback is `SUCCESS`; if permissions disallow it, expect
`EXECUTION_ERROR` and document the policy. On Linux `--induce-error` deliberately
raises PermissionError inside the adapter (it is not a real kernel denial).
For a controlled timeout, use an authorized lab host that intentionally drops
echo requests while the route remains valid:

```bash
python scripts/probe_icmp.py "$CONTROLLED_SILENT_IPV4" --timeout 2
echo $?
```

Record the target's controlled drop configuration, OS/kernel, Python/icmplib
versions, groups/range, requested/elapsed timeout, status and exit code. Expect
`NO_RESPONSE`/1 only on a genuine receive timeout; routing errors must be
`EXECUTION_ERROR`/2. Repeat on Windows with the same controlled target when
available. Do not treat an arbitrary public IP as a controlled fixture.

## Limitations and acceptance

- [x] Repository, architecture and Python 3.14 baseline inspected.
- [x] Approach/versions/permission and timeout behavior evaluated and documented.
- [x] Isolated adapter/CLI with three explicit outcomes and RTT semantics.
- [x] Actual unprivileged Windows loopback and induced execution failure.
- [x] Actual 2-second native timeout request and live timeout outcome recorded.
- [x] Deterministic mapping, timeout forwarding and resource cleanup tests.
- [x] Dependency pins and documentation updated; startup regression passed.
- [ ] Controlled silent endpoint validation: unavailable; observed timeout only.
- [ ] Arch install and live ICMP verification: instructions provided, not executed.
- [x] No scheduler, device transitions, persistence, alerts, SNMP, Syslog or UI.
- [x] Stop for review before T04.

This is a provisional feasibility result, not production monitoring readiness or
proof of cross-platform operation. IPv6, concurrent load, cancellation, packet
capture, Windows 32-bit/ARM, Arch behavior and stricter timing remain unverified.

## T03 review corrections: reply correlation and Windows cleanup

### Exact released library inspection

The Windows environment originally did not contain the Linux-only dependency.
For this review, installed the already-pinned **icmplib 3.0.4** into `.venv-t02`
solely for source inspection and deterministic tests. No repository dependency
declarations or pins changed. This is not Linux execution or a live icmplib probe.

Commands executed from the checkout root:

```powershell
.\.venv-t02\Scripts\python.exe -m pip show icmplib
# Initially: Package(s) not found, exit 1.
.\.venv-t02\Scripts\python.exe -m pip install icmplib==3.0.4
.\.venv-t02\Scripts\python.exe -c "import inspect, importlib.metadata; from icmplib import ICMPv4Socket, ICMPReply; print(importlib.metadata.version('icmplib')); print(inspect.getsource(ICMPv4Socket.receive)); print(inspect.getsource(ICMPv4Socket.send)); print(inspect.getsource(ICMPv4Socket._parse_reply)); print(inspect.getsource(ICMPReply.raise_for_status))"
```

Inspection printed version **3.0.4** and the installed release's implementation:

| Check | Responsibility and actual guarantee |
| --- | --- |
| Request identifier | `receive(request)` discards parsed replies whose identifier differs from the supplied request. On Linux datagram sockets, `send()` updates the request identifier to the kernel-selected socket port first. No duplicate adapter check added. |
| Sequence number | `receive(request)` discards replies with a different sequence number. No duplicate adapter check added. |
| Source address | `receive()` passes the sender into the parsed reply but does not match it to the target. Adapter retains its exact source check. |
| Reply type | Parser retains the outer ICMP type (including errors quoting the original packet). `receive()` does not require echo type; the adapter's existing `reply.raise_for_status()` rejects non-echo types. No duplicate type check added. |
| Echo reply code | `raise_for_status()` accepts IPv4 type 0 regardless of code. Adapter now requires **code 0** before accepting the reply. Invalid code becomes `EXECUTION_ERROR`. |

Discarded identifier/sequence mismatches do not themselves raise execution
errors. If no correlated reply arrives before the library receive timeout, the
result remains `NO_RESPONSE`. Non-echo ICMP errors, wrong source, and invalid
echo code remain `EXECUTION_ERROR`. The library does not authenticate replies;
no payload/checksum or anti-spoofing guarantee beyond its implementation is claimed.
Its receive loop sets a socket timeout and checks a wall-clock deadline after
each received packet; unrelated traffic can lead to a final blocking receive
that extends elapsed time. A strict end-to-end deadline remains unimplemented.

Deterministic release-level tests invoke the **installed** `receive()` with fake
socket/parser results and prove identifier/sequence/unparseable replies are
discarded before a matching reply. Another test invokes the released
`raise_for_status()` on a wrong-type reply. These four inspection tests skip on
Windows if the optional Linux-only library is absent; all ran in this review.
Always-running adapter fakes cover source and echo-code rejection. No extra
Windows dependency is required for normal project installation.

### Windows cleanup policy

Every valid created handle gets exactly one `IcmpCloseHandle()` attempt. Null or
`INVALID_HANDLE_VALUE` creation failures get no send and no close attempt.

- Successful echo + failed cleanup: propagate the cleanup exception, annotated
  as an `IcmpCloseHandle` failure; adapter returns `EXECUTION_ERROR` without RTT.
- Failed probe + failed cleanup: re-raise the original exception and attach a
  cleanup diagnostic using `BaseException.add_note()`. Original timeout remains
  `NO_RESPONSE`; original execution/validation failure remains `EXECUTION_ERROR`.
- Successful cleanup: preserve the original result, without an added diagnostic.

The adapter includes exception notes in `ProbeResult.detail`, including timeout
results, so diagnostics survive normalization rather than disappearing when the
exception is converted into a result. The public contract is unchanged. A failed
close may leave an OS handle unreleased; no retry is made, because cleanup must
be attempted exactly once. Operational handling of that failure is deferred.

New fake native-API tests cover success/timeout/execution/reply-validation failure
combined with failed cleanup, successful cleanup, and both invalid-handle forms.
They assert classifications, diagnostics, RTT absence on failure, and close counts.

### Regression results and changed files

Exact verification commands (existing `.venv-t02`, Windows CPython 3.14.3):

```powershell
.\.venv-t02\Scripts\python.exe -m pytest -W error
.\.venv-t02\Scripts\python.exe -m pip check
.\.venv-t02\Scripts\python.exe scripts/check_startup.py
.\.venv-t02\Scripts\python.exe scripts/probe_icmp.py 127.0.0.1 --timeout 2
git diff --check
```

Initial corrected suite: **41 passed in 0.40s**, no warnings. Dependency check:
`No broken requirements found.` Startup: `PASS: Uvicorn startup; GET /health ->
200 {"status": "ok"}`. Live Windows loopback: `SUCCESS`, RTT **0.0 ms**, elapsed
**0.0021 s**. `git diff --check`: exit 0; Git's LF/CRLF conversion notices are
informational, not whitespace errors. Final verification after tightening the
cleanup diagnostic assertion: **41 passed in 0.37s**, no warnings; dependency
check, real-server startup, loopback (0.0 ms RTT, 0.0021 s elapsed) and whitespace
check all passed again.

Exactly three repository files changed for this review:

- `src/network_monitoring/infrastructure/icmp.py`: missing echo-code check,
  preservation of primary errors during cleanup, and visible exception notes.
- `tests/test_icmp.py`: deterministic reply correlation/validation and cleanup
  policy regression coverage.
- `docs/T03-icmp-feasibility.md`: installed-release findings, policy and evidence.

Review checklist: both requested findings addressed; contract and architecture
preserved; no new dependency declarations; no Linux live execution claimed;
controlled silent endpoint and Arch verification still pending; T04 not started.
