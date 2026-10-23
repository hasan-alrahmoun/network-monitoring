# T08 P6 Phase B: trusted TLS/browser readiness

Read-only assessment begun 2026-10-23 under Phase A authorization. This is a
checklist, not executed HTTPS/browser acceptance. No CA/certificate generation,
trust-store installation, hosts-file edit or system-security change was performed.
The authoritative procedure is [design section 9.1](T08-security-design-and-plan.md#91-reproducible-deployed-https-procedure-windows-and-arch).

## Readiness observations

- Windows: mkcert and Caddy not found on PATH. Microsoft Edge executable version
  156.0.4314.42 is present. Public CurrentUser/LocalMachine root-store metadata
  contained zero mkcert-labelled roots. This does not prove browser trust for a
  future certificate or rule out a differently labelled CA. Source binding to
  127.0.0.2 succeeded. The current Windows host is not a confirmed disposable
  Windows test guest; an isolated environment remains an operator prerequisite.
- Arch: the established SSH-accessible Arch VM is available (kernel
  7.2.9-arch1-1, Python 3.14.8). mkcert, Caddy, chromium, firefox and google-chrome
  were not found on PATH. Public `trust list --filter=ca-anchors` contained zero
  mkcert-labelled entries. Browser/NSS trust is not established. Source-binding
  results are recorded by the safe preflight probe in the Phase A evidence.
- The approved launcher is present: one worker, loopback backend,
  `python -m network_monitoring.serve --no-proxy-headers --port 8000`.
  It enforces proxy_headers=False. No automatic proxy rewriting or wildcard
  trusted peer is supported. Actual ASGI peer identity must be checked before
  application-side interpretation of the approved forwarding metadata.
- Private artifact locations must be outside the source tree, on local storage,
  writable only by trusted test application/maintenance accounts. Suggested future
  locations: a new user-private Windows temporary directory in a disposable guest,
  and a new mode-0700 `/home/hasan/t08-p6-tls-*` directory in a disposable Arch VM.
  Verify ACLs/permissions and snapshot/discard plans before placing private keys.
  No certificate directory or key is created by this readiness assessment.

## Execution checklist for separately approved Phase B

1. Select disposable Windows and Arch guests/snapshots. Confirm tooling/browser
   versions, storage, source hashes and one-worker configuration. Obtain explicit
   operator approval for missing tooling installation and any required CA trust
   installation/removal. Existing CA trust, if supplied later, must be verified
   against the actual CA fingerprint and chosen browser; do not infer it from a
   file or issuer label alone. No privileged trust changes are authorized by Phase A.
2. In the approved private directory, follow section 9.1's mkcert installation and
   certificate generation procedure only after the relevant approval. Keep CA and
   leaf private keys local; record public fingerprints only. Check that the chosen
   browser trusts the chain, including Linux NSS where applicable. Never use
   insecure bypasses, certificate-warning overrides or ignored TLS errors.
3. Prepare a fresh disposable revision-0002 DELETE database with authorized isolated
   fixtures or the narrow first-Administrator CLI, never a default/committed
   credential or a recovery shortcut. Configure an ephemeral private auth secret,
   deployed mode, external origin https://localhost:8443, docs disabled, trusted
   actual peer exactly 127.0.0.1 and the supported raw-peer backend on 127.0.0.1.
   Preserve FULL/FK ON/5000 ms and all admission/session policies.
4. Copy the exact Caddy strip/replace configuration from section 9.1, validate it,
   then run it in the disposable environment with access logging disabled/redacted.
   Host/X-Forwarded-Host must match the external authority, X-Forwarded-Proto must
   be HTTPS, X-Forwarded-For must come from the actual client, and Forwarded and
   X-Forwarded-Port must be stripped. Loopback is an operational trust assumption,
   not cryptographic proof of Caddy identity. Restrict backend/host access.
5. In the trusted browser, observe login-context and session __Host- cookies:
   Secure, HttpOnly, SameSite=Lax, Path=/, no Domain; clearing must match the same
   scope. Verify JavaScript cannot read HttpOnly cookies, same-origin login and
   authenticated routes work, responses are no-store and docs are absent. Keep
   passwords, cookie values and CSRF/session material in memory; no HAR/cookie-jar
   export or credential-bearing screenshots/logs/evidence.
6. With a trusted TLS client, explicitly supply in-memory cookies/proofs to test
   valid, missing, wrong and cross-session CSRF; wrong Origin/scheme/port; absent
   Origin with valid/invalid Referer; invalid Origin not rescued by Referer. Check
   exact status and no activity/revocation/business changes on denial. Exercise
   first/repeated logout 204, subsequent protected 401 and unknown-token handling.
7. Direct backend HTTP with the external Host and no validated HTTPS assertion
   must return generic 400 without auth cookies or database touches, never redirect
   a credential body. Observe browser Secure-cookie transport on real HTTP. If
   localhost browser exemptions prevent the claim, stop that claim and obtain
   separate explicit approval for the section 9.1 t08.test hosts/certificate repeat;
   do not weaken Secure or modify hosts under Phase A permission.
8. Send forged/duplicate/conflicting forwarding values through Caddy and verify
   replacement/removal, Host/Origin enforcement and correct limiter identity. Bind
   a direct backend client to 127.0.0.2 and observe that actual socket peer; forged
   HTTPS/client metadata must still yield 400 with no session activity. Distinguish
   real socket evidence from injected-ASGI tests; record an unavailable real test
   as incomplete, requiring a reviewed isolated-network alternative.
9. Record every platform's statuses, redacted cookie attributes, public certificate
   fingerprints, source/runtime/tool/browser versions, original/validated peer
   observations and integrity/FK checks. Stop services and close all connections.
   Remove only approved temporary artifacts; uninstall test trust only under the
   explicit cleanup approval or discard the isolated guest/snapshot. Never export
   CA/leaf private keys or generalize loopback test acceptance to a production LAN.

Phase B is not ready for execution until the missing tools, isolated Windows
environment and browser-specific trust prerequisites are resolved. This checklist
does not grant approval for those changes. Gate A remains conditional/open;
P1-EX-WIN-NOSWAP-01 is unresolved. P4 overall HTTP concurrency and cancelled-insert
limitations and all three P5 coverage gaps remain. Phase A alone cannot fully
accept T08 or establish production readiness.

## Phase A continuation status — 2026-10-24

Pending Arch startup, migrations, integrity/FK and dependency checks passed on
the unchanged 104-file source snapshot. The official HTTP campaign then stopped
at Windows shared-session concurrency 5, repetition 1: 218 generic 503 responses
failed the zero-other-failures gate. Three prior Windows runs passed. Remaining
32 planned runs and both formal forced-lock experiments were not executed.
Phase B remains pending; no tool installation, browser operation, CA/trust/hosts
change or TLS acceptance execution occurred. See the [Phase A report](T08-P6-phase-a.md).
