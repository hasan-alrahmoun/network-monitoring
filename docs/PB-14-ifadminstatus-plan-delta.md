# PB-14 planning delta: stored administrative status

This is a companion to the existing PB-14 backend plan. That separate worktree
and its plan have not been edited. No PB-14 endpoint, frontend or read repository
is implemented here. The extension remains subject to verification/review.

After acceptance of the [PB-11 extension](PB-11-ifadminstatus-extension.md):

- Use the accepted extension's source/schema baseline for PB-14, without mixing
  in PB-13 changes. New SNMP read paths require 0006; migrated older samples are
  readable with NULL administrative status. Syslog reads can support 0005/0006.
- Project `interface_metrics.administrative_status` as nullable integer 1/2/3 in
  each latest/history sample, tied to its stable interface and collection ID.
  It is not a field inferred from device monitoring enablement or ifOperStatus.
- Remove the assumption that administrative status is always NOT_COLLECTED and
  remove the constant `administrative_status_supported: false` projection.
  Collector capability is not proof a particular agent supports the OID.
- NULL preserves both migrated historical absence and genuinely unavailable
  protocol data. No persisted per-field cause distinguishes these, so no API
  should invent a precise reason, carry forward an earlier status or substitute
  zero/up/down. Do not reparse/requery hardware on a read request.
- Keep the proposed endpoint inventory, READ_BUSINESS authorization, keysets,
  query/payload/work guards, current-vs-historical metadata distinction, freshness
  and last-success interpretation, existing alerts API reuse and exclusions.
  Projecting this column needs no additional PB-14 migration or index. A future
  measured query/index issue remains a separate reviewed decision.

No sysObjectID/ENTITY-MIB, hardware model, speed/error/discard counters, physical
ports, topology, SNMP SET, new alerts, visualization or retention are included.
The original PB-14 plan stays preserved until its own authorized update.
