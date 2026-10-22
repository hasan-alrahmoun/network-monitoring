# T05: bounded UDP Syslog feasibility

## Architecture and defaults

Standard-library Python only; existing Python **3.14** baseline and dependency
pins are unchanged. `application/syslog.py` defines message/count contracts.
`infrastructure/syslog.py` implements best-effort parsing and synchronous IPv4 UDP
reception. `scripts/receive_syslog.py` is a foreground feasibility CLI, completely
outside FastAPI. The separate loopback checker sends only to local sockets.

Defaults: **127.0.0.1:5514**, **10 seconds**. An explicitly supplied `--bind`
selects another IPv4 interface for authorized LAN testing. Port 0 is supported
for ephemeral test sockets. No implicit all-interface bind, socket reuse, DNS,
privileged port, firewall change or elevated process is required. Binding errors
are fatal and safely reported; another listener is not silently displaced.

`receive_for()` uses a monotonic deadline and socket waits capped at **0.1 s**.
An optional threading Event permits early stop. The context manager closes the
socket on completion, exceptions or Ctrl+C; a failed bind closes its socket too.
Duration must be finite, positive and at most 3600 seconds. Scheduling, socket
setup/teardown and callback time mean this is not a hard real-time guarantee.
Any caller-supplied callback is trusted synchronous code and must be bounded;
the default CLI has no callback and retains no message history.

## Datagram size and memory

Accept **1..2048 bytes**, inclusive, measured before decoding. Empty and larger
datagrams increment `rejected` and never reach parsing or a callback.

The receiver calls `recvfrom(65535)`, not `recvfrom(2048)`. That fixed buffer is
larger than the maximum IPv4 UDP payload (65,507 bytes), so an oversized packet
cannot be truncated into an apparently valid 2048-byte message. This also avoids
depending on Linux-specific MSG_TRUNC behavior or Windows small-buffer semantics.
The implementation handles one full datagram at a time, rejects based on its
actual length, and releases it before continuing.

Memory is bounded by a fixed receive buffer, current message/raw text, counters,
and OS-managed socket buffers. No internal list, queue, per-source map or message
backlog accumulates over time. The optional callback may retain data at its own
expense; the CLI does not. The verification harness has a fixed 100-message test
fixture, not a production receiver queue.

Counts: `received` includes all observed datagrams; `accepted` includes all valid
sizes, including parse failures; `rejected` counts size failures; `malformed` is
a subset of accepted messages. Thus received = accepted + rejected. Malformed
messages are retained as structured/raw results, not dropped as transport errors.

## Best-effort RFC 3164 parsing

Reference: [RFC 3164](https://www.rfc-editor.org/rfc/rfc3164). This prototype
extracts the sender's PRI, header timestamp/hostname and remaining message
content. PRI is a canonical ASCII decimal token from 0 through 191; facility is
PRI // 8 and severity PRI % 8. Leading-zero multi-digit PRI, negative, missing,
out-of-range or incomplete tokens are flagged, not replaced with a default.

Timestamp is kept as its literal 15-character `Mmm dd HH:mm:ss` text. Month/day
and clock fields are checked; February 29 is allowed because no year was sent.
There is no inferred year, timezone, UTC conversion or receive-time substitution.
Space-padded and zero-padded single-digit days are accepted as best effort.

After a recognizable timestamp, an ASCII hostname token using letters/digits,
dot, underscore and hyphen is extracted. No reverse DNS or device lookup occurs.
A missing/invalid timestamp prevents hostname guessing. Missing/invalid hostname
or content marks an incomplete message; any fields actually recognized remain
available. Ambiguous sender formats cannot always distinguish a hostname from a
message token, and some legal/vendor hostname formats may be rejected. This is
explicitly a heuristic, not full RFC or vendor-format conformance.

Raw bytes are retained exactly for every accepted message, including parse failure.
Raw text is decoded as UTF-8; invalid sequences are replaced for the text view,
with an `invalid_utf8` issue and parsed=False. Content is never executed, evaluated,
formatted into a shell command, or emitted to diagnostic logs. The library parser
returns untrusted content to the caller; downstream rendering/logging must apply
its own escaping policy. The CLI prints only aggregate counts and fixed errors.

The requested 2048-byte acceptance limit is a project feasibility choice, not
strict RFC 3164 packet-length conformance. No RFC 5424 parser, tag/PID extraction,
timestamp normalization, multiline framing or relay header insertion is included.

## Sender identity and UDP limitations

UDP sender IPv4/port are captured from `recvfrom()` independently of the claimed
hostname. Tests use sender `192.0.2.9` with claimed `claimed-host`; both remain
separate. Neither a supplied hostname nor an unauthenticated UDP source proves
device identity. Unknown sources receive no existing-device association. No
discovery, source registry, deduplication, storage, device-state transition or
Syslog-triggered alert is implemented.

UDP offers no guaranteed delivery/order, acknowledgement, retransmission,
authentication or encryption. Kernel queues can overflow even on loopback.
Untrusted public exposure, hostile floods and production backpressure remain
outside this local feasibility result. Use only authorized interfaces/networks.

## Windows commands and actual evidence

Actual environment: Windows x86-64, standard CPython **3.14.3**, pytest **9.1.1**,
existing `.venv-t02`. No dependency additions or network setting changes.
Initial Git status was clean.

Commands executed from the checkout root:

```powershell
.\.venv-t02\Scripts\python.exe -m pytest -W error
.\.venv-t02\Scripts\python.exe scripts/check_syslog_loopback.py
.\.venv-t02\Scripts\python.exe -m pip check
.\.venv-t02\Scripts\python.exe scripts/check_startup.py
.\.venv-t02\Scripts\python.exe scripts/receive_syslog.py --duration 0.2
git diff --check
```

| Check | Actual observation |
| --- | --- |
| Full regressions, including ICMP/SNMP/application | **177 passed in 1.03s**, warnings treated as errors |
| Dependency check | `No broken requirements found.` |
| Real application startup and health | `PASS: Uvicorn startup; GET /health -> 200 {"status": "ok"}` |
| Receiver idle shutdown at 0.2 s | Exit 0, received/accepted/rejected/malformed all **0** |
| Whitespace check | Exit 0; LF/CRLF notices informational |

Final repeat after completing documentation: **177 passed in 0.97s**; dependency,
startup/health and whitespace checks passed again with the commands above.

Real loopback validation used default port **5514** with seven packets: valid
RFC-style message, malformed header, invalid UTF-8, empty packet, 2049-byte packet,
65,507-byte packet, and a valid exactly-2048-byte packet.

**First unpaced observation:** sent 7, received 6, accepted 3, rejected 3,
malformed 2, **unobserved/lost 1**, send duration **0.0005 s**, receive window 1 s.
The checker exited 1 because expected counts were not met; burst was not run in
that invocation. Loss followed submission of the maximum-sized packet, consistent
with queue pressure, but no packet capture establishes the exact drop location.

**Paced mixed-size repeat:** a 0.01-second inter-send delay was added to the
verification harness only (no receiver or OS queue change). Sent **7**, received
**7**, accepted **4**, rejected **3**, malformed **2**, unobserved/lost **0**;
send duration **0.0732 s**, receive window **1 s**. This demonstrates empty and
oversized rejection, invalid-input recovery and exact-limit acceptance over real
Windows UDP, including a 65,507-byte packet with no prefix acceptance.

**Separate unpaced burst:** **100 sent within 0.0012 s**, **100 received**,
**100 accepted**, **0 rejected**, **0 malformed**, **0 unobserved/lost**, in a
**1-second receive window**, using a local ephemeral port. The harness reports
`unobserved = sent - received`; it is not packet-capture loss attribution or an
ordering/deduplication check. This small local observation does **not** prove
production capacity, remote delivery, or sustained-load reliability.

The checker binds before starting its receiver thread, joins after the bounded
window, and closes sockets. Deterministic tests use fake clocks/sockets rather
than relying on OS scheduling or network delivery for correctness assertions.
Tests cover PRI boundaries and bad tokens, incomplete/invalid dates and hostnames,
raw byte preservation, invalid UTF-8, payload boundaries, source independence,
multiple messages, malformed recovery, idle timeout, Event stop, callback failure,
bind failure and socket cleanup.

## Running locally and on an authorized LAN

Follow T02 environment setup; no additional packages are needed.

```powershell
python scripts/receive_syslog.py --duration 10
python scripts/check_syslog_loopback.py
# Explicit authorized LAN bind only; replace with an actual local interface:
python scripts/receive_syslog.py --bind AUTHORIZED_LOCAL_IPV4 --port 5514 --duration 10
```

The first two commands are alternative foreground runs; avoid running the
loopback checker while another receiver already occupies 5514. The LAN command
was not executed. The CLI deliberately provides no raw-message diagnostic mode.

## Arch Linux verification — not executed

After T02 Python 3.14 venv setup:

```bash
source .venv/bin/activate
python --version
python -m pytest -W error
python -m pip check
python scripts/check_startup.py
python scripts/receive_syslog.py --duration 0.2
python scripts/check_syslog_loopback.py
git diff --check
```

Record OS/kernel, Python version, mixed/burst counts and timings, return codes
and clean socket shutdown. Port 5514 normally needs no root privileges. Do not
change firewall policy or bind to all interfaces just to make a test pass.
No actual Arch installation, socket behavior, LAN delivery or burst was verified.

## Changed files and acceptance

- `application/syslog.py`: independent message/count contracts.
- `infrastructure/syslog.py`: bounded receiver and best-effort parser.
- `scripts/receive_syslog.py`: safe-default foreground CLI.
- `scripts/check_syslog_loopback.py`: repeatable real UDP size/burst observations.
- `tests/test_syslog.py`: deterministic parsing, size, recovery and lifecycle tests.
- `README.md`: prototype entry points and T06 review boundary.
- `docs/T05-syslog-feasibility.md`: decisions, observations and limitations.

- [x] Local-only default 5514; explicit configurable IPv4 binding.
- [x] Empty/oversized rejection without accepted truncation; 2048-byte acceptance.
- [x] Best-effort PRI/header/content parsing; exact raw bytes on parsing failure.
- [x] Sender IPv4 separate from claimed hostname; no device association.
- [x] Bounded streaming reception and clean shutdown; safe diagnostics.
- [x] Deterministic tests and existing full regressions pass.
- [x] Actual Windows UDP loopback and short 100-message burst recorded.
- [ ] Actual Arch execution and authorized LAN verification remain pending.
- [x] No production background listener, scheduler, database, alerts or dashboard.
- [x] No ICMP/SNMP modifications; no T06 work. Stop for review.

## Final review correction: enforce burst acceptance

The loopback harness now fails unless its burst observation has exactly **100
received, 100 accepted, 0 rejected, 0 malformed and 0 unobserved**. Sending for
**10 seconds or longer** also fails. A successful script exit therefore requires
the recorded burst counts to meet the acceptance criteria, rather than merely
printing incomplete reception. Receiver/parser behavior and dependencies are
unchanged. The historical first unpaced mixed-size observation above (one lost
packet) remains unchanged.

`tests/test_syslog_loopback_harness.py` injects observations into the real harness
entry point. It proves that 99 received/accepted with one unobserved packet fails,
and independently tests each incorrect count and the 10-second boundary. A
complete observation below 10 seconds passes. These tests use no network traffic
and do not depend on an actual packet being lost.

Changed files for this correction: `scripts/check_syslog_loopback.py`,
`tests/test_syslog_loopback_harness.py`, and this document only.

Exact commands executed on Windows CPython 3.14.3:

```powershell
.\.venv-t02\Scripts\python.exe -m pytest -W error
.\.venv-t02\Scripts\python.exe scripts/check_syslog_loopback.py
.\.venv-t02\Scripts\python.exe -m pip check
.\.venv-t02\Scripts\python.exe scripts/check_startup.py
git diff --check
```

Results: **186 passed in 1.00s**, warnings treated as errors. Real paced mixed
loopback: **7 sent/received, 4 accepted, 3 rejected, 2 malformed, 0 unobserved**,
send duration **0.0726 s**. Real unpaced burst: **100 sent/received/accepted,
0 rejected/malformed/unobserved**, send duration **0.0009 s**, receive window
**1 second**; checker exit **0**. Dependency check: **No broken requirements
found.** Startup: **PASS: Uvicorn startup; GET /health -> 200 {"status": "ok"}**.
Whitespace check exit **0**, with an informational LF/CRLF notice.

These remain small local observations, not production-performance evidence.
Arch/LAN execution remains unverified. No production receiver/parser or T06
changes were made. Stop for review.
