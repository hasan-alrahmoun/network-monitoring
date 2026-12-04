# PB-13 monitoring workspace

Implementation branch: `codex/pb13-monitoring-workspace`, based on verified
`origin/main` **56cbf8b31bc57c46ec61fa1e38d68cd9d7933be8**. No push, PR or merge.
See [the implementation plan](PB-13-plan.md) for decisions recorded before changes.

## Implemented inventory

| Area | Behavior |
| --- | --- |
| Authenticated shell | Existing login lands on `/monitoring`; `/` also serves Monitoring. Existing sessions, CSRF and raw-peer security boundary retained. |
| Shared Monitoring | Viewer and Administrator receive the same read-only overview. Admin-only acknowledgement action uses the existing protected API. |
| Administration | Server-protected `/administration`; device name and monitoring-admission edits; user role and disable actions. Admin always has Monitoring navigation. |
| Snapshot API | `/monitoring-snapshot`: limit 1–100 (default 50), device and alert keyset cursors, literal bounded name/status filter or exact full IPv4. No browser fleet crawl. |
| Fleet summary | All registered, non-deleted devices, including disabled monitoring; independent UP/DOWN/UNKNOWN counts; OPEN/ACKNOWLEDGED/RESOLVED totals. |
| RTT summary | Mean across devices whose latest persisted attempt succeeded, with device denominator. Missing latest RTT remains null. |
| Device investigation | Searchable ledger, docked quick inspector, stable `/monitoring/devices/{id}` page, admin management destination. Deleted-device alerts remain visible without broken device links. |
| Time and freshness | Server snapshot time, browser display time, last attempt and last success have separate labels. Fresh/stale/never/disabled/unconfigured/clock-ahead state is separate from availability. Stale threshold is max(60 seconds, 3 configured ICMP intervals). |
| History | Existing PB-10 API, fixed 1h/6h/24h periods, 100 checks per request and explicit next-page loading. Failure breaks the RTT line; separate discrete outcome timeline and text observations. |
| Keyboard | Optional j/k, /, Enter, Shift+Enter, Esc and ?; single keys default off for assistive-technology compatibility. Native controls work independently. Inputs, interactive controls, modifiers, composition and dialogs suppress global shortcuts. Shift+Enter also works on a focused device button. |
| States | Static loading skeletons, empty inventory, no matches, history empty/error/retry, unavailable snapshot with retained values, snapshot age warning, disabled monitoring and never checked devices. |
| Visual system | A's warm paper, Manrope, olive measurements and red exceptions; C's ledger and inspector workflow. Self-hosted fonts with notices. Prototype JavaScript and synthetic measurements are absent from production assets. |

## Explicit staging

PB-13 includes an administration foundation using current back-end capabilities,
not a complete administration product. Device/user creation, device deletion,
password reset and broader settings UI are staged beyond this slice; existing
protected APIs remain unchanged. There is no user-enable API to invent in the UI.
PB-14 owns SNMP/interface presentation and general/device Syslog views, including
unassociated events in the general view. No fake future links or operational-health
claims were added. No collectors, retention policies, migrations or new services.

Snapshots refresh on explicit request. The browser warns after 60 seconds without
silently changing retained device status. The server computes per-device freshness
at snapshot time; this is not continuous polling or a collector-health guarantee.

### Stored SNMP on the device detail page

Viewer and Administrator can inspect the SNMP summary, current interface inventory,
interface samples, and collection outcomes. The history window defaults to 24 hours
ending at the initial device snapshot. Choose 1 hour, 24 hours, or 7 days and
optionally set an earlier UTC end time. Both endpoints of the applied window are
inclusive. Each page shows up to 25 records. Applying a window restarts both
histories, and selecting an interface starts its sample history at the first page.
Reload SNMP starts the inventory and collection pages over for the applied window.
Collection uptime is in hundredths of a second, and raw counters are in octets.

The focused browser check uses the existing Playwright and Edge tooling and an
isolated synthetic SQLite database. Run `python -B -W error tests/browser/snmp_fixture.py`
with the pinned development environment. Set `NM_PLAYWRIGHT_MODULE` and
`NM_BROWSER_EXECUTABLE` if the existing Windows locations differ.

### Stored Syslog

Viewer and Administrator can open `/syslog` from workspace navigation. Device
detail links to `/syslog?device_id=<id>`. Device scope follows the event's stored
association, including deleted devices whose addresses were reused. Global
results label events without a stored device ID as **Unassociated**.

History defaults to one hour ending when the view opens. The range selector
offers 15 minutes, one hour, six hours, and 24 hours. Set a UTC end time to inspect
an earlier window. With the end blank, Refresh events moves the anchor forward.
Applying filters starts a new 25-event page. Detail shows parsed and raw text
separately and labels truncation. Where original bytes are available, detail
offers the API's Base64 representation of up to 2,048 original bytes.

Run `python -B -W error tests/browser/snmp_fixture.py syslog` with the same
Playwright and Edge setup to check the Syslog view on a disposable fixture.

## Verification and provenance

See [verification evidence](PB-13-verification.json) for actual commands, results,
source hashes and limitations. The initial Windows full run exposed only the
closed route-inventory test expecting pre-PB-13 paths (1512 passed, one failed,
eight intentional WAL skips). Its exact expected set was extended by the six new
protected routes; the assertion was preserved. **Final Windows result: 1516 passed, 8 intentional WAL skips in 263.07 seconds,
with warnings as errors.** Thirty browser checks passed. A subsequent full run is recorded
separately; the earlier failed run is not represented as a pass.

The initial generic `.venv` lacked SQLAlchemy/Alembic and `.venv-t02` lacked
Argon2. Verification used existing `.venv-t08-p1`, Python 3.14.3. Restricted
attempts stalled and were stopped; completed runs used the local execution
permission granted for disposable test databases. Warnings remained errors, and
the existing DELETE-only/WAL-denying safety plugin remained active.

Browser checks use real local FastAPI application routes, session login and a
**disposable synthetic SQLite fixture**, never production data or measurements.
Loading delays and failures are injected; empty/aged snapshot scenarios intercept
responses explicitly. Screenshots verify presentation, not physical network health.
Headless Microsoft Edge: desktop **1440×900**, mobile **390×844**, plus full-page
captures. No screen-reader certification, deployed HTTPS/proxy acceptance, real
LAN validation or production readiness is claimed.

Arch: WSL unavailable, and SSH to the known prior Arch host timed out. **No PB-13
Arch tests passed or were completed in this session.** Older Arch PB-12 results
are not evidence for these changes.

## Reproduce local browser verification

From the repository root with the pinned development dependencies installed:

1. Set `PYTHONPATH=src` and run `python scripts/pb13_browser_fixture.py`.
   This creates `.venv-pb13-evidence/browser.sqlite` and listens only on loopback
   port 8814; protocol collectors stay disabled. Use this isolated fixture only.
2. Set `NM_PLAYWRIGHT_MODULE` to an installed Playwright package directory and
   `NM_BROWSER_EXECUTABLE` to a local Edge/Chromium executable. Playwright is a
   verification tool, not a new application dependency.
3. Run `node scripts/check_pb13_browser.cjs` and
   `node scripts/check_pb13_browser_states.cjs`. Output goes into the ignored
   `.venv-pb13-evidence` directory.
4. Stop the fixture server after review. The fixture sign-in accounts and password
   are documented in the fixture source and have no production significance.

Run the full Windows/Python regression with `python -W error scripts/check_t07.py`,
using a fresh temporary root and `PYTEST_ADDOPTS=-p no:cacheprovider` if the old
local pytest cache is not writable. Existing `tests/conftest.py` installs the WAL
safety guard. No WAL benchmark or migration to WAL is authorized.

## Screenshots

All values in these screenshots are synthetic fixture observations.

- [Desktop viewport, 1440×900](pb13-evidence/desktop-viewport-1440x900.png)
- [Desktop ledger and inspector, full page](pb13-evidence/desktop-inspector.png)
- [Mobile viewport, 390×844](pb13-evidence/mobile-viewport-390.png)
- [Mobile inspector, full page](pb13-evidence/mobile-inspector.png)
- [Administration](pb13-evidence/administration.png)
- [Loading](pb13-evidence/loading.png), [empty](pb13-evidence/empty.png),
  [unavailable](pb13-evidence/unavailable.png), [aged snapshot](pb13-evidence/stale-snapshot.png)

## Remaining qualifications

T08 Gate A remains **conditional/open**: 35/36, Arch p95 **293.910 ms >250 ms**,
pending deployed HTTPS/browser acceptance and existing P1/P4/P5 qualifications.
PB-11 real SNMP-agent validation and PB-12 live Syslog LAN/secondary IPv4 validation
remain open. This local PB-13 browser exercise does not close any of those gates.
Large-fleet usability/performance and a full assistive-technology audit remain
unmeasured. Optional single-key preference is scoped to the current page.


## Corrective verification and active desktop preview

The new implemented app is available locally at http://127.0.0.1:8814/auth/login,
then `/monitoring` and (Administrator only) `/administration`.
Disposable fixture credentials: `review-admin` or `review-viewer`, password
`PB13 browser fixture only`. This is synthetic stored history, not live network
measurements; collectors remain disabled. Production data was not opened.
The server was started hidden in the background and verified by authenticated
Edge login and a final HTTP 200 check across separate work commands. It is not
installed as a service and is not guaranteed to survive logout or reboot.

To restart from PowerShell, leave the following foreground command running:

```powershell
Set-Location 'C:\Users\ASUS\Documents\ChatGPT\netwoek-monitoring'
$env:PYTHONPATH='src'
New-Item -ItemType Directory -Force .venv-pb13-evidence | Out-Null
& .\.venv-t08-p1\Scripts\python.exe scripts/pb13_browser_fixture.py
```

Do not start another copy while port 8814 is already occupied. Only the fixed
`.venv-pb13-evidence/browser.sqlite` fixture is used by that script.

Corrections: administration device/user cursor histories now expose Previous
and First controls; Refresh retrieves both current administration pages and the
snapshot. Initial snapshot/identity failure removes skeletons, clears aria-busy,
and leaves a recoverable error with Refresh. A detail snapshot computes RTT only
for its requested device, identified by `rtt_scope=device`; fleet summaries retain
`rtt_scope=fleet`. Distribution and alert totals continue to describe the fleet.

Windows full regression: **1517 passed, 8 intentional WAL skips, 310.77 seconds**,
warnings as errors, existing WAL-denying guard active. Targeted PB-13: **16 passed**
on Windows (9.20s) and **16 passed** on reachable Arch (13.30s). Arch full regression
was not rerun. It used a separate source-only copy at
`/home/hasan/pb13-fixes-20261025/project`, existing test Python environment,
and disposable migrated databases. No production database was transferred.

Desktop Edge acceptance passed for 106 devices and 106 users across three pages,
including Previous/First, administration Refresh, first-load failure and recovery.
No new mobile work or acceptance is claimed. To reproduce after starting the fixture,
run `python scripts/seed_pb13_pagination_fixture.py` with PYTHONPATH=src, configure
NM_PLAYWRIGHT_MODULE and NM_BROWSER_EXECUTABLE as above, then run
`node scripts/check_pb13_fixes.cjs`. The older 16-row browser helper expects the
original fixture size and should not be run against this expanded fixture.

[Corrective evidence](PB-13-corrections-verification.json),
[Windows output](pb13-evidence/fixes-windows.txt),
[Arch targeted output](pb13-evidence/fixes-arch.txt), and
[RTT SQL and query plans](pb13-evidence/fixes-query-plan.json).
The regression asserts primary-key device lookup, device/time index use and no
fleet device scan in the scoped RTT aggregation. A separate 30-query synthetic
106-device measurement averaged 0.0488ms scoped versus 0.1338ms fleet; this measures
only RTT SQL, not whole endpoint latency or a large-fleet performance guarantee.

T08 Gate A, deployed HTTPS acceptance and real SNMP/Syslog device validation remain
open. No commit, push, PR or merge was performed.
