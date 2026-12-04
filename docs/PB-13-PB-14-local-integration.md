# PB-13 and PB-14 local integration checkpoint

Branch `codex/pb13-pb14-local-integration` is based on
`397fbc404240611aae72d90894605cff76402b9f`. The working tree combines the
[PB-13 workspace](PB-13-monitoring-workspace.md) and
[PB-14 pagination corrections](PB-14-review-corrections.md).

- **Monitoring** provides the device register, alert overview, and stored ICMP history.
- **Administration** retains the protected device and user management controls.
- **Stored SNMP** shows the summary, current inventory, and paged interface and collection history on device detail.
- **Stored Syslog** serves global and device views at `/syslog` and `/syslog?device_id=<id>`. Scope follows the stored association, including deleted devices and reused addresses.

## Checkpoint verification

The tested source consists of 252 files. The SHA-256 of the local source
manifest is `5ba29728597f68a68799bb5a06bcc05eeb38a40bee6e5c6c3d66c4216eac9804`.
The manifest and logs are retained under `.venv-integration-checkpoint/`. This
status note was added after verification.

| Check | Result |
| --- | --- |
| Corrected Windows full regression | **Passed.** 1,681 passed, eight intentional WAL skips in 297.32 seconds. Warnings were errors and the DELETE-only safeguard was active. Vault and pytest temporary paths were isolated under system temp outside the worktrees. |
| Earlier Windows full regression | **Failed.** 1,680 passed, one failed, eight intentional WAL skips. The launcher placed the synthetic vault under the checkout, where provisioning deliberately rejects it. |
| Isolated check of the earlier failure | **Passed** with the system temporary directory outside the checkout. |
| Wheel | Built `network_monitoring-0.1.0-py3-none-any.whl` offline. All ten workspace assets and the route modules matched the frozen source bytes. |
| Browser | Syslog passed on desktop and at 390 px after restoring the visible sign-out error. The earlier Stored SNMP desktop and narrow results cover the unchanged SNMP behavior. The synthetic servers shut down. |

Local evidence is retained separately under `.venv-integration-checkpoint/`.
The corrected regression is in `windows-corrected/`, the earlier run is in
`windows/`, and the isolated check is in `focused-vault.log`. The corrected run
verified unchanged source and earlier evidence.

## Synthetic preview

From the integration worktree in PowerShell, use the existing pinned Python environment.

```powershell
$preview = New-Item -ItemType Directory ('.venv-integration-preview-' + [guid]::NewGuid().ToString('N'))
Write-Output (Join-Path $preview.FullName 'origin.txt')
$env:PYTHONPATH = (Join-Path (Get-Location) 'src')
& ..\.venv-t08-p1\Scripts\python.exe -B -W error tests\browser\snmp_fixture.py serve $preview.FullName syslog
```

Read the loopback origin from the printed `origin.txt` path and open
`/auth/login` there. Sign in as `smoke-admin` or `smoke-viewer` with the
synthetic password defined in `tests/browser/snmp_fixture.py`. Press Enter in
the preview terminal to stop the server. The fixture uses disposable SQLite
data and leaves protocol collectors disabled.

## Acceptance

**Sustained performance acceptance remains DEFERRED, NOT PASSED.** T08 Gate A
remains conditional, with the P1/P4/P5, timing, HTTPS/browser, and platform
qualifications intact. Deployed SNMP-agent and Syslog LAN validation remain open.
[Existing deployment qualifications](PB-14-draft-review-publication.md#open-qualifications-and-publication-concerns)
