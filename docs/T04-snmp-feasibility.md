# T04: SNMPv2c read-only feasibility

## Decision and evidence

Select **PySNMP 7.1.30**, using its `v3arch.asyncio.get_cmd` API with
`CommunityData(..., mpModel=1)` (SNMPv2c). Installed successfully under standard
Windows CPython **3.14.3**. The publisher declares Python >=3.10 and testing on
3.10–3.14 on [PyPI](https://pypi.org/project/pysnmp/7.1.30/).
See the official [GET API documentation](https://docs.lextudio.com/pysnmp/v7.1/docs/hlapi/v3arch/asyncio/manager/cmdgen/getcmd).

Installed package metadata shows one runtime dependency, **pyasn1>=0.6.4**;
the lock pins **pyasn1 0.6.4**. Both are pure Python. No PySMI compiler,
cryptography extras, external MIB download or native Net-SNMP build is required
for these numeric SNMPv2c GETs. Existing dependency versions remain unchanged.
Python import, response decoding and mocked API invocation were exercised on
Windows; package metadata is not proof of Arch execution or real-agent behavior.
The Linux-only icmplib pin and T03 contracts are untouched.

## Prototype boundary

- `application/snmp.py`: independent configuration, result/status and OID list.
- `infrastructure/snmp.py`: validation, isolated child process and secret-safe
  result normalization.
- `infrastructure/snmp_worker.py`: PySNMP GET, typed response validation, and
  engine dispatcher cleanup.
- `scripts/probe_snmp.py`: one foreground invocation; no background service.

The caller supplies a unicast IPv4 literal, UDP port (default **161**), community,
and known interface indices. No DNS, discovery, GETNEXT/walk, SET, scheduler,
FastAPI integration, persistence, alerts or device-state policy is included.
Subnet-directed broadcast detection is outside this prototype; provide known
unicast addresses only. No assumption that ifIndex 1 exists is made.

## OIDs and association

| OID | Result |
| --- | --- |
| `1.3.6.1.2.1.1.3.0` | sysUpTime as TimeTicks, raw hundredths of a second |
| `1.3.6.1.2.1.2.2.1.2.INDEX` | ifDescr, decoded UTF-8 with replacement |
| `1.3.6.1.2.1.2.2.1.8.INDEX` | ifOperStatus integer 1–7 |
| `1.3.6.1.2.1.31.1.1.1.6.INDEX` | ifHCInOctets, Counter64 |
| `1.3.6.1.2.1.31.1.1.1.10.INDEX` | ifHCOutOctets, Counter64 |
| `1.3.6.1.2.1.2.2.1.7.INDEX` | ifAdminStatus integer 1=up, 2=down, 3=testing; nullable when unavailable |

Table-column roots are not scalar instances: GET requires appending a known
ifIndex. Supply `--if-index` repeatedly; the adapter requests uptime plus all five
columns for each index in **one GET PDU**. Output is keyed by the explicit index,
with named fields. Full returned OIDs/order/count and ASN.1 types are validated;
values are never associated by an inferred contiguous row number.

The fifth column is the later [PB-11 ifAdminStatus extension](PB-11-ifadminstatus-extension.md).
The shared fixed OID/decoder/IPC contract adds this field to feasibility output
as well as operational collection. Original T04 evidence below remains historical
and predates this addition. CLI inputs, two-second attempts, one retry and the
six-second default foreground deadline are unchanged. No SET is supported.

`noSuchObject` and `noSuchInstance` become null fields plus an `unsupported`
list of full instance OIDs. They do not become zero counters or a failed device.
This also handles unsupported uptime or absent interface rows. Counter64 values
remain Python integers, without float conversion; consumers using JavaScript
must account for integers above 2^53. No fallback to Counter32 or rate calculation
is implemented. A partial success can have missing values. Large multi-interface
requests may exceed an agent's PDU size: batch splitting/walking is deferred.

## Failure classification

| Status | Meaning |
| --- | --- |
| SUCCESS | Valid response; unsupported fields may be null |
| REQUEST_TIMEOUT | PySNMP exhausted the request timeout/retry budget without a response |
| AUTH_ERROR | Explicit authentication/unknown-community indication, or agent noAccess/authorizationError |
| AGENT_ERROR | Other explicit SNMP PDU error, such as genErr/tooBig; not mislabeled as malformed |
| MALFORMED_RESPONSE | Library-reported invalid message, bad structure, OID/count/order/type/range mismatch |
| EXECUTION_ERROR | Configuration, transport/library execution, worker failure, or total deadline |

An incorrect v2c community is commonly silently discarded and is therefore
**indistinguishable from timeout, loss, filtering or an unreachable agent**.
Malformed/unrelated packets may also be discarded internally and ultimately
produce timeout; do not promise wire-level diagnosis from every library error.
Explicit authorization failures do not prove whether a community is wrong or
an agent access policy denied the request. SNMP outcomes never alter ICMP status
or imply device DOWN. CLI exit 0 indicates SUCCESS; other statuses exit 1.

## Timeout, retry and execution bound

Default **2 seconds per attempt**, **retries=1**, at most **two attempts** for
one GET transaction. No application retry loop or nested retry is added.
`SnmpConfig.timeout` configures the per-attempt value; retries remain fixed at 1.
Default `total_timeout` is **6 seconds**, independently configurable (positive,
finite, at most 125 seconds; per-attempt timeout at most 60 seconds).

The parent executes the worker through `subprocess.run(timeout=...)`, which kills
and waits for it when its execution budget expires. Library imports, engine setup,
network waiting and dispatcher cleanup all occur in that child. Credentials are
sent through stdin. This avoids relying exclusively on cooperative asyncio
cancellation. A total deadline is EXECUTION_ERROR, because the parent cannot
establish that a valid network attempt occurred. No partial data is returned.

Nominal network wait is about 4 seconds, not an exact wall-clock promise:
dispatcher timer resolution, setup, scheduling and teardown add overhead. The
6-second worker budget is not a hard real-time bound on the whole caller:
parent validation/serialization, OS process creation and kill/wait latency can
extend elapsed time. The configured budget can also truncate network retries
when set too low. The worker may finish earlier on a reply or local failure.

## Security review

No community defaults, command-line community arguments, stored credentials or
SNMP SET support. `SnmpConfig.community` is excluded from repr. The CLI reads
`NM_SNMP_COMMUNITY`; parent-to-child transfer is stdin, not the process command
line. Secrets exist in process/environment memory and are not encrypted there.
Environment variables are not a dedicated secret vault; use a short-lived shell
and clear the variable after execution.

No raw library exceptions, worker stderr or packet content is printed or logged.
Diagnostics are fixed classifications. Agent-controlled description values have
the configured community replaced with `[REDACTED]` before returning the result.
Captured child output is held only in memory. Do not enable PySNMP debug logs or
add config dumps. Tests use a synthetic token, not an actual credential.
SNMPv2c itself sends the community in cleartext over UDP: use only authorized,
trusted management networks. A read-only community must be enforced by the agent;
this client only imports and performs GET but cannot audit agent ACLs.

## Windows instructions

Follow T02 to activate a standard Python 3.14 venv. From the checkout root:

```powershell
python -m pip install -r requirements-dev.lock
python -m pip install --no-build-isolation --no-deps -e ".[dev,feasibility]"
python -m pytest -W error
python -m pip check
python scripts/check_startup.py
$env:NM_SNMP_COMMUNITY = [System.Net.NetworkCredential]::new('', (Read-Host 'Read-only community' -AsSecureString)).Password
try {
    python scripts/probe_snmp.py AUTHORIZED_IPV4 --port 161 --if-index KNOWN_INDEX
} finally {
    Remove-Item Env:NM_SNMP_COMMUNITY
}
```

Replace uppercase target/index placeholders with authorized agent details; do not
paste actual credentials into source, command arguments or chat. Live commands
above were **not executed**, because no authorized target/credential was supplied.

## Arch instructions — not executed

Use T02's Python 3.14 environment instructions, then:

```bash
source .venv/bin/activate
python -m pip install -r requirements-dev.lock
python -m pip install --no-build-isolation --no-deps -e '.[dev,feasibility]'
python -m pytest -W error
python -m pip check
python scripts/check_startup.py
read -rs -p 'Read-only community: ' NM_SNMP_COMMUNITY; printf '\n'
export NM_SNMP_COMMUNITY
python scripts/probe_snmp.py AUTHORIZED_IPV4 --port 161 --if-index KNOWN_INDEX
unset NM_SNMP_COMMUNITY
```

No root or privileged local port is needed: the manager uses an ephemeral UDP
source port. Agent/firewall access must already be authorized. Record OS/kernel,
Python/library versions, known indices, elapsed duration, status, missing OIDs
and values from the lab agent, but never record the community. No network
settings, agent permissions or firewall rules were changed during this work.

## Exact executed verification and observations

Actual environment: Windows x86-64, CPython **3.14.3**, pytest **9.1.1**,
existing `.venv-t02`. Initial Git status was clean. An environment inspection
printed only SNMP variable **names**, not values; none were present. No authorized
SNMP agent was identified. **No live SNMP request was sent.**

```powershell
.\.venv-t02\Scripts\python.exe -m pip install pysnmp==7.1.30
.\.venv-t02\Scripts\python.exe -m pip install --no-build-isolation --no-deps -e ".[dev,feasibility]"
.\.venv-t02\Scripts\python.exe -m pytest -W error
.\.venv-t02\Scripts\python.exe -m pytest tests/test_snmp.py::test_total_deadline_kills_stalled_real_child -s -q -W error
.\.venv-t02\Scripts\python.exe -m pip check
.\.venv-t02\Scripts\python.exe scripts/check_startup.py
git diff --check
```

| Check | Observed result |
| --- | --- |
| PySNMP installation | pysnmp 7.1.30 and pyasn1 0.6.4 installed successfully |
| Full regression suite | **75 passed in 0.90s**, warnings treated as errors |
| Real stalled child, no network | Budget **0.2 s**, elapsed **0.2138 s**, EXECUTION_ERROR; isolated test passed in **0.27 s** |
| Dependency consistency | `No broken requirements found.` |
| Existing server/health check | `PASS: Uvicorn startup; GET /health -> 200 {"status": "ok"}` |
| Whitespace check | Exit 0; LF/CRLF notices are informational |

Installed source/metadata were inspected using `inspect.getsource` on
`GetCommandGenerator.process_response_pdu` and `importlib.metadata.requires`.
Deterministic tests call the **installed retry implementation** with fake timer
expirations: initial request + one resend, then timeout callback on second expiry.
No extra resend occurs. A separate test asserts UdpTransportTarget timeout=2,
retries=1, SNMPv2c model=1, and lookupMib=False. These establish configuration and
retry logic, not observed packet counts or live agent timing.

Tests cover successful typed GET values (indices 2 and 7), Counter64 values above
32 bits, unsupported counters, invalid config, malformed bindings, explicit auth
errors, worker failures, secret redaction, dispatcher cleanup, real subprocess
deadline termination, and existing ICMP/app regressions. An initial run exposed
that PySNMP Integer32 is not an instance of its Integer subclass; validation now
accepts both legitimate representations. That initial run had 4 failures/64
passes, corrected before the final passing regression run.

## Acceptance and remaining limits

- [x] PySNMP evaluated and exact runtime/transitive versions pinned.
- [x] Isolated read-only v2c GET with configurable address/port/community/timeout.
- [x] One retry, indexed OIDs, missing counters and explicit failure classes.
- [x] Parent-enforced execution budget tested with a real stalled process.
- [x] No credential printing/storage or SET operations; security limits documented.
- [x] Deterministic tests and ICMP/application regressions pass on Windows.
- [ ] Real-agent GET/retry/unsupported-counter/incorrect-community behavior: unavailable.
- [ ] Arch installation and actual execution: unverified.
- [x] No scheduler, persistence, device CRUD/state, alerts, dashboard or Syslog.
- [x] Stop for T04 review; T05 not started.

This is a feasibility prototype, not production readiness. Real agents may have
different access policies, packet-size limits, counter support or malformed packet
behavior. Interface discovery, request splitting, rate computation, SNMPv3,
IPv6, production cancellation/load and a hard real-time deadline are deferred.

## T04 review corrections: worker JSON validation and secret containment

The parent now treats the worker's decoded JSON as untrusted input. It validates
the entire schema before constructing `SnmpResult`; malformed worker content
returns a fixed, secret-safe **EXECUTION_ERROR**, never raw stdout/stderr. A valid
SNMP MALFORMED_RESPONSE from the worker remains distinct from a malformed worker
envelope, and all valid SNMP failure classifications remain independent of ICMP.

Validation rules:

- Exactly `status`, `uptime_ticks`, `interfaces`, `unsupported`, and `detail`
  must appear at the top level. Duplicate JSON keys and unknown/missing fields
  are rejected. Status must be a recognized string; detail must be a string.
- Uptime is null or a strict integer in 0..2^32-1. Booleans and floats are not
  accepted as integers.
- SUCCESS must contain exactly the requested canonical ifIndex string keys.
  Each row must have exactly the four supported interface field names.
  Description is string/null; operational status is integer 1..7/null;
  counters are integers 0..2^64-1/null.
- `unsupported` is a list of unique strings, exactly matching the full requested
  OIDs whose returned values are null, including uptime when missing. Arbitrary
  OIDs, noncanonical indices, duplicates and mismatched missing values fail.
  The validated list becomes a tuple, preserving the declared result contract.
- Non-SUCCESS statuses require null uptime, empty interfaces and no unsupported
  measurements. Partial measurement data cannot sneak through a failure result.

Secret handling uses a schema allowlist instead of recursively copying arbitrary
worker dictionaries. Unapproved keys or unexpected nested containers at any
accepted level cause rejection; no worker-controlled key is echoed in an error.
After validation, the only free-text values (detail and interface descriptions)
are redacted by literal string replacement after JSON unescaping. This handles
Unicode, quotes, backslashes, newlines and regex metacharacters without interpreting
the community as a pattern. Interface-index keys and fixed schema/OID names are
structural identifiers and are preserved: if community text happens to equal
`2`, an authorized ifIndex `2` stays `2`; this does not expose a credential taken
from an arbitrary worker key. Arbitrary nested JSON is rejected, not supported
as a new result feature.

Exactly three files changed for this correction:

- `src/network_monitoring/infrastructure/snmp.py`: strict worker-schema validation,
  duplicate-key rejection and allowlisted output construction/redaction.
- `tests/test_snmp_worker_result.py`: focused malformed schema, nested secret,
  Unicode/special-character, numeric-index preservation and failure-state tests.
- `docs/T04-snmp-feasibility.md`: this correction record.

Actual regression commands, Windows CPython 3.14.3 in existing `.venv-t02`:

```powershell
.\.venv-t02\Scripts\python.exe -m pytest -W error
.\.venv-t02\Scripts\python.exe -m pip check
.\.venv-t02\Scripts\python.exe scripts/check_startup.py
git diff --check
```

Observed: **138 passed in 0.98s**, no warnings; **No broken requirements found.**;
**PASS: Uvicorn startup; GET /health -> 200 {"status": "ok"}**; whitespace check
exit 0 (Git's LF/CRLF conversion notice is informational). The full suite includes
existing ICMP tests, retry-policy verification and the real stalled-child deadline
test. No public contracts, dependency versions, worker GET behavior, retry count,
process deadline or ICMP implementation changed.

Remaining limits are unchanged: no real-agent verification, no Arch execution,
SNMPv2c cleartext transport, ambiguous silent community rejection, and OS overhead
outside a hard real-time deadline. Validation contains malformed worker output;
it does not authenticate agent data or make the child process a security sandbox.
No T05 work was performed. Stop for review.
