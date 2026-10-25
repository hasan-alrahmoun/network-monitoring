"""Actual loopback UDP discovery, fixed OIDs, one retry and native worker lifecycle."""
import asyncio
from dataclasses import replace

import pytest
from pysnmp.proto import rfc1902

from network_monitoring.application.snmp import SnmpConfig, SnmpStatus
from network_monitoring.application.snmp_monitoring import SnmpSettings, SnmpTicket
from network_monitoring.infrastructure.snmp_collection_worker import collect, INDEX_ROOT
from network_monitoring.infrastructure.snmp_runtime import SnmpProcesses
from test_snmp_monitoring import vault, REF, SECRET, OWNER
from snmp_agent_fixture import Agent


@pytest.mark.parametrize('mode,expected', [('normal', SnmpStatus.SUCCESS),
    ('denied', SnmpStatus.AUTH_ERROR), ('agent-error', SnmpStatus.AGENT_ERROR),
    ('bad-counter', SnmpStatus.MALFORMED_RESPONSE), ('repeated', SnmpStatus.MALFORMED_RESPONSE)])
def test_real_loopback_fixed_subtree_and_metric_gets(mode, expected):
    async def run():
        agent = Agent(SECRET, mode=mode); port = await agent.start()
        try:
            result = await collect(SnmpConfig('127.0.0.1', SECRET, port=port))
            assert result.status == expected
            if expected == SnmpStatus.SUCCESS:
                assert result.interfaces['2']['ifHCInOctets'] == 2**64-1
                assert result.interfaces['2']['ifHCOutOctets'] is None
                assert len(agent.requests) == 3
                assert agent.requests[0][1] == (INDEX_ROOT,)
        finally:
            await agent.close()
    asyncio.run(run())


def test_interface_limit_is_incomplete_failure():
    async def run():
        agent = Agent(SECRET)
        for index in range(1, 258):
            agent.values[f'{INDEX_ROOT}.{index}'] = rfc1902.Integer32(index)
        port = await agent.start()
        try:
            result = await collect(SnmpConfig('127.0.0.1', SECRET, port=port))
            assert result.status == SnmpStatus.EXECUTION_ERROR and not result.interfaces
            assert len(agent.requests) == 257
        finally:
            await agent.close()
    asyncio.run(run())


def test_actual_protocol_retry_is_one_with_two_second_attempts():
    async def run():
        agent = Agent(SECRET, mode='silent'); port = await agent.start()
        try:
            start = asyncio.get_running_loop().time()
            result = await collect(SnmpConfig('127.0.0.1', SECRET, port=port))
            assert result.status == SnmpStatus.REQUEST_TIMEOUT
            assert len(agent.requests) == 2
            assert asyncio.get_running_loop().time()-start >= 3.8
        finally:
            await agent.close()
    asyncio.run(run())


def test_native_operational_worker_and_shutdown(vault):
    async def run():
        agent = Agent(SECRET); port = await agent.start()
        probe = SnmpProcesses(SnmpSettings(), vault.value, port=port)
        try:
            result = await probe.probe(SnmpTicket(1, 2130706433, 0, 1, OWNER, 1, REF))
            assert result.status == SnmpStatus.SUCCESS
            assert result.interfaces['2']['ifHCInOctets'] == 2**64-1
            assert result.interfaces['2']['ifAdminStatus'] == 1
        finally:
            await probe.aclose(); await agent.close()
        assert probe.closed and not probe.processes and probe.active == 0
    asyncio.run(run())
