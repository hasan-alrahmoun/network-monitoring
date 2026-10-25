"""Private bounded-process worker. Only GET is imported; credentials use stdin."""

import asyncio
import json
import sys
from dataclasses import asdict

from network_monitoring.application.snmp import COLUMNS, UPTIME, SnmpConfig, SnmpResult, SnmpStatus, requested_oids
from network_monitoring.infrastructure.snmp import validate


def decode_response(config, indication, status, error_index, bindings):
    try:
        return _decode_response(config, indication, status, error_index, bindings)
    except Exception:
        return SnmpResult(SnmpStatus.MALFORMED_RESPONSE, detail="Invalid response structure or value")


def _decode_response(config, indication, status, error_index, bindings):
    from pysnmp.proto import errind, rfc1902, rfc1905

    if indication:
        if indication == errind.requestTimedOut:
            return SnmpResult(SnmpStatus.REQUEST_TIMEOUT, detail="No agent reply; community failure is indistinguishable")
        if indication in (errind.authenticationFailure, errind.unknownCommunityName):
            return SnmpResult(SnmpStatus.AUTH_ERROR, detail="Agent or library reported authentication failure")
        if indication in (errind.parseError, errind.invalidMsg, "badResponse"):
            return SnmpResult(SnmpStatus.MALFORMED_RESPONSE, detail="Invalid SNMP response reported")
        return SnmpResult(SnmpStatus.EXECUTION_ERROR, detail="SNMP engine reported a failure")
    if int(status):
        if int(status) in (6, 16):  # noAccess, authorizationError
            return SnmpResult(SnmpStatus.AUTH_ERROR, detail="Agent denied read access")
        return SnmpResult(SnmpStatus.AGENT_ERROR, detail="Agent returned a PDU error")
    if int(error_index):
        return SnmpResult(SnmpStatus.MALFORMED_RESPONSE, detail="Unexpected SNMP error index")
    expected = requested_oids(config)
    if len(bindings) != len(expected):
        return SnmpResult(SnmpStatus.MALFORMED_RESPONSE, detail="Unexpected varbind count")
    values = {}
    missing = []
    for expected_oid, (oid, value) in zip(expected, bindings):
        if str(oid) != expected_oid:
            return SnmpResult(SnmpStatus.MALFORMED_RESPONSE, detail="Unexpected response OID or order")
        if isinstance(value, (rfc1905.NoSuchObject, rfc1905.NoSuchInstance)):
            values[expected_oid] = None
            missing.append(expected_oid)
            continue
        base = expected_oid.rsplit(".", 1)[0]
        if expected_oid == UPTIME:
            valid = isinstance(value, rfc1902.TimeTicks)
        elif base == COLUMNS["ifDescr"]:
            valid = isinstance(value, rfc1902.OctetString)
        elif base == COLUMNS["ifOperStatus"]:
            valid = isinstance(value, (rfc1902.Integer, rfc1902.Integer32)) and 1 <= int(value) <= 7
        elif base == COLUMNS["ifAdminStatus"]:
            valid = isinstance(value, (rfc1902.Integer, rfc1902.Integer32)) and 1 <= int(value) <= 3
        else:
            valid = isinstance(value, rfc1902.Counter64)
        if not valid:
            return SnmpResult(SnmpStatus.MALFORMED_RESPONSE, detail="Unexpected SNMP value type or range")
        values[expected_oid] = (value.asOctets().decode("utf-8", errors="replace")
                                if base == COLUMNS["ifDescr"] else int(value))
    interfaces = {str(index): {name: values[f"{base}.{index}"] for name, base in COLUMNS.items()}
                  for index in config.indices}
    return SnmpResult(SnmpStatus.SUCCESS, values[UPTIME], interfaces, tuple(missing))


async def exchange(config):
    from pysnmp.hlapi.v3arch.asyncio import (
        SnmpEngine, CommunityData, ContextData, UdpTransportTarget, ObjectType, ObjectIdentity, get_cmd,
    )
    engine = SnmpEngine()
    try:
        target = await UdpTransportTarget.create((config.target, config.port), timeout=config.timeout, retries=1)
        response = await get_cmd(
            engine, CommunityData(config.community, mpModel=1), target, ContextData(),
            *(ObjectType(ObjectIdentity(oid)) for oid in requested_oids(config)), lookupMib=False,
        )
        return decode_response(config, *response)
    finally:
        engine.close_dispatcher()


def main():
    try:
        config = SnmpConfig(**json.load(sys.stdin))
        validate(config)
        result = asyncio.run(exchange(config))
    except Exception:
        result = SnmpResult(SnmpStatus.EXECUTION_ERROR, detail="SNMP worker execution failed")
    print(json.dumps(asdict(result)))


if __name__ == "__main__":
    main()
