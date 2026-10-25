"""Bounded fixed-subtree v2c discovery and approved GET batches; private stdin."""
import asyncio
from dataclasses import asdict, replace
import json
import sys
from time import monotonic

from network_monitoring.application.snmp import UPTIME, SnmpConfig, SnmpResult, SnmpStatus, requested_oids
from .icmp_worker import bind_parent
from .snmp import validate
from .snmp_worker import decode_response

INDEX_ROOT = '1.3.6.1.2.1.2.2.1.1'
MAX_INTERFACES = 256
MAX_OUTPUT = 1_048_576


async def collect(config):
    from pysnmp.hlapi.v3arch.asyncio import (
        SnmpEngine, CommunityData, ContextData, UdpTransportTarget,
        ObjectType, ObjectIdentity, get_cmd, next_cmd,
    )
    from pysnmp.proto import rfc1902, rfc1905
    engine = SnmpEngine()
    try:
        target = await UdpTransportTarget.create((config.target, config.port), timeout=2, retries=1)
        auth, context = CommunityData(config.community, mpModel=1), ContextData()
        async def request(command, oids):
            return await command(engine, auth, target, context,
                *(ObjectType(ObjectIdentity(oid)) for oid in oids), lookupMib=False)

        cursor = INDEX_ROOT
        indices = []
        for _ in range(MAX_INTERFACES + 1):
            indication, status, error_index, bindings = await request(next_cmd, [cursor])
            if indication or int(status) or int(error_index):
                return decode_response(replace(config, indices=()), indication, status, error_index, [])
            if len(bindings) != 1:
                return SnmpResult(SnmpStatus.MALFORMED_RESPONSE)
            oid, value = bindings[0]
            oid = str(oid)
            numeric = tuple(int(part) for part in oid.split('.'))
            if isinstance(value, rfc1905.EndOfMibView):
                if oid != cursor:
                    return SnmpResult(SnmpStatus.MALFORMED_RESPONSE)
                break
            if numeric <= tuple(int(part) for part in cursor.split('.')):
                return SnmpResult(SnmpStatus.MALFORMED_RESPONSE)
            if not oid.startswith(INDEX_ROOT + '.'):
                break
            suffix = oid[len(INDEX_ROOT) + 1:]
            if (not suffix.isascii() or not suffix.isdecimal() or str(int(suffix)) != suffix or
                    not 1 <= int(suffix) <= 2147483647 or
                    not isinstance(value, (rfc1902.Integer, rfc1902.Integer32)) or int(value) != int(suffix)):
                return SnmpResult(SnmpStatus.MALFORMED_RESPONSE)
            if len(indices) == MAX_INTERFACES:
                return SnmpResult(SnmpStatus.EXECUTION_ERROR)
            indices.append(int(suffix))
            cursor = oid
        else:
            return SnmpResult(SnmpStatus.EXECUTION_ERROR)

        rows, unsupported = {}, []
        uptime = None
        uptime_missing = False
        uptime_origin = uptime_started = None
        batches = [indices[i:i+8] for i in range(0, len(indices), 8)] or [[]]
        for batch in batches:
            selected = replace(config, indices=tuple(batch))
            batch_started = monotonic()
            result = decode_response(selected, *(await request(get_cmd, requested_oids(selected))))
            if result.status != SnmpStatus.SUCCESS:
                return result
            if result.uptime_ticks is None:
                # Missing in any batch breaks collection-wide continuity, even
                # when later batches return a valid value. Keep the last known
                # observation separately so a decrease across a gap still fails.
                uptime_missing = True
            else:
                if uptime is None:
                    uptime_origin, uptime_started = result.uptime_ticks, batch_started
                elif (result.uptime_ticks < uptime or
                        result.uptime_ticks-uptime_origin > (monotonic()-uptime_started)*100+200):
                    # Use the full first-GET-start/current-response window and
                    # existing two-second sampling margin, not an assumed exact
                    # varbind sample time. Mixed reboot/inconsistent data cannot
                    # establish a coherent inventory or retire active identities.
                    return SnmpResult(SnmpStatus.EXECUTION_ERROR)
                uptime = result.uptime_ticks
            for row in result.interfaces.values():
                description = row['ifDescr']
                if description is not None and len(description.encode('utf-8')) > 1024:
                    return SnmpResult(SnmpStatus.MALFORMED_RESPONSE)
            rows.update(result.interfaces)
            unsupported.extend(oid for oid in result.unsupported if oid != UPTIME)
        if uptime_missing:
            uptime = None
        if uptime is None:
            unsupported.insert(0, UPTIME)
        return SnmpResult(SnmpStatus.SUCCESS, uptime, rows, tuple(unsupported))
    finally:
        engine.close_dispatcher()


def main():
    try:
        bind_parent(int(sys.argv[1]))
        payload = sys.stdin.buffer.read(4097)
        if len(payload) > 4096:
            raise ValueError()
        config = SnmpConfig(**json.loads(payload))
        validate(config)
        if config.indices or config.timeout != 2:
            raise ValueError()
        result = asyncio.run(collect(config))
        output = json.dumps(asdict(result))
        if len(output.encode('utf-8')) > MAX_OUTPUT:
            raise ValueError()
    except Exception:
        output = json.dumps(asdict(SnmpResult(SnmpStatus.EXECUTION_ERROR)))
    print(output, flush=True)


if __name__ == '__main__':
    main()
