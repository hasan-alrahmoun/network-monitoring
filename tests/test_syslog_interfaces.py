"""Deterministic native address lists; never configure host interfaces."""
import asyncio
import ctypes
import socket
import struct
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from network_monitoring.infrastructure import syslog_interfaces as interfaces
from network_monitoring.infrastructure.auth.database_work import DatabaseExecutor
from network_monitoring.infrastructure.icmp_runtime import SchedulerLease
from network_monitoring.infrastructure.persistence.syslog import SyslogRepository
from network_monitoring.infrastructure.syslog_runtime import SyslogRuntime, SyslogSettings
from test_operational_syslog import db


def linux_list(monkeypatch, records):
    nodes, retained = [], []
    for address, mask, family in records:
        node = interfaces._Ifaddrs()
        node.name = b'eth0'  # Primary and secondary belong to the SAME interface.
        for field, value in [('address', address), ('netmask', mask)]:
            if value is not None:
                native = interfaces._SockaddrIn()
                native.family = family
                native.address[:] = socket.inet_aton(value)
                retained.append(native)
                setattr(node, field, ctypes.cast(ctypes.pointer(native),
                                                ctypes.POINTER(interfaces._Sockaddr)))
        nodes.append(node)
    for left, right in zip(nodes, nodes[1:]):
        left.next = ctypes.pointer(right)
    head = ctypes.pointer(nodes[0]) if nodes else ctypes.POINTER(interfaces._Ifaddrs)()
    def get(output):
        ctypes.cast(output, ctypes.POINTER(ctypes.POINTER(interfaces._Ifaddrs)))[0] = head
        return 0
    libc = SimpleNamespace(getifaddrs=Mock(side_effect=get), freeifaddrs=Mock())
    libc.keepalive = (nodes, retained)
    monkeypatch.setattr(interfaces.sys, 'platform', 'linux')
    monkeypatch.setattr(interfaces.ctypes, 'CDLL', Mock(return_value=libc))
    return libc


@pytest.mark.parametrize('records,expected', [
    ([('10.20.30.40', '255.255.255.0', socket.AF_INET)],
     [('10.20.30.40', '255.255.255.0')]),
    ([('10.20.30.40', '255.255.255.0', socket.AF_INET),
      ('192.0.2.129', '255.255.255.128', socket.AF_INET)],
     [('10.20.30.40', '255.255.255.0'), ('192.0.2.129', '255.255.255.128')]),
])
def test_linux_primary_and_secondary_pairs(monkeypatch, records, expected):
    libc = linux_list(monkeypatch, records)
    assert interfaces._linux_ipv4_pairs() == [
        (socket.inet_aton(ip), socket.inet_aton(mask)) for ip, mask in expected]
    for ip, _ in expected:
        assert interfaces.local_unicast(ip)
    assert libc.freeifaddrs.call_count == 1 + len(expected)


@pytest.mark.parametrize('address,mask,accepted', [
    ('192.0.2.127', '255.255.255.0', True),
    ('192.0.2.128', '255.255.255.128', False),
    ('192.0.2.255', '255.255.255.128', False),
    ('192.0.2.0', '255.255.255.254', True),  # /31 has no broadcast.
    ('192.0.2.255', '255.255.255.255', True),  # /32 likewise.
    ('127.0.0.1', '255.0.0.0', True),
])
def test_linux_each_address_uses_its_own_netmask(monkeypatch, address, mask, accepted):
    linux_list(monkeypatch, [('10.0.0.1', '255.0.0.0', socket.AF_INET),
                             (address, mask, socket.AF_INET)])
    assert interfaces.local_unicast(address) is accepted


@pytest.mark.parametrize('address', ['0.0.0.0', '224.0.0.1', '255.255.255.255',
                                    '192.0.2.255', '192.0.2.99'])
def test_linux_rejects_unsafe_or_unassigned(monkeypatch, address):
    linux_list(monkeypatch, [('192.0.2.10', '255.255.255.0', socket.AF_INET)])
    assert not interfaces.local_unicast(address)


def test_linux_skips_missing_and_non_ipv4_entries(monkeypatch):
    libc = linux_list(monkeypatch, [(None, None, socket.AF_INET),
        ('192.0.2.20', None, socket.AF_INET),
        ('192.0.2.30', '255.255.255.0', socket.AF_INET6),
        ('127.0.0.1', '255.0.0.0', socket.AF_INET)])
    assert interfaces._linux_ipv4_pairs() == [(b'\x7f\x00\x00\x01', b'\xff\x00\x00\x00')]
    libc.freeifaddrs.assert_called_once()


def test_linux_native_failure_is_safe(monkeypatch):
    libc = linux_list(monkeypatch, [])
    libc.getifaddrs.side_effect = None
    libc.getifaddrs.return_value = -1
    with pytest.raises(RuntimeError, match='^syslog_interface_validation_failed$'):
        interfaces._linux_ipv4_pairs()
    libc.freeifaddrs.assert_not_called()  # No successful allocation transferred.


def test_linux_native_list_freed_on_decode_failure(monkeypatch):
    libc = linux_list(monkeypatch, [('127.0.0.1', '255.0.0.0', socket.AF_INET)])
    original = interfaces.ctypes.cast
    def broken(value, kind):
        if kind == ctypes.POINTER(interfaces._SockaddrIn):
            raise RuntimeError('fixture')
        return original(value, kind)
    monkeypatch.setattr(interfaces.ctypes, 'cast', broken)
    with pytest.raises(RuntimeError, match='fixture'):
        interfaces._linux_ipv4_pairs()
    libc.freeifaddrs.assert_called_once()


@pytest.mark.parametrize('address,accepted', [('10.0.0.1', True), ('192.0.2.129', True),
    ('192.0.2.255', False), ('192.0.2.20', False), ('127.0.0.1', True)])
def test_windows_table_behavior(monkeypatch, address, accepted):
    from ctypes import wintypes
    pairs = [('10.0.0.1', '255.0.0.0'), ('192.0.2.129', '255.255.255.128'),
             ('127.0.0.1', '255.0.0.0')]
    table = struct.pack('=I', len(pairs)) + b''.join(
        socket.inet_aton(ip) + bytes(4) + socket.inet_aton(mask) + bytes(12)
        for ip, mask in pairs)
    def get(data, size, ordered):
        if data is None:
            ctypes.cast(size, ctypes.POINTER(wintypes.ULONG))[0] = len(table)
            return 122
        ctypes.memmove(data, table, len(table))
        return 0
    api = Mock(side_effect=get)
    monkeypatch.setattr(interfaces.sys, 'platform', 'win32')
    monkeypatch.setattr(interfaces.ctypes, 'WinDLL',
        Mock(return_value=SimpleNamespace(GetIpAddrTable=api)), raising=False)
    assert interfaces.local_unicast(address) is accepted
    assert api.call_count == 2


def test_validated_address_bind_failure_cleans_socket_and_owner(db, monkeypatch):
    from network_monitoring.infrastructure import syslog_runtime
    validator = Mock(return_value=True)
    monkeypatch.setattr(syslog_runtime, 'local_unicast', validator)
    async def run():
        executor = DatabaseExecutor()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as blocker:
            blocker.bind(('127.0.0.1', 0))
            rt = SyslogRuntime(SyslogRepository(db[0]), executor.run,
                              SyslogSettings(True, port=blocker.getsockname()[1]))
            try:
                with pytest.raises(RuntimeError, match='^syslog_startup_failed$'):
                    await rt.start()
                validator.assert_called_once_with('127.0.0.1')
                assert rt.channel.fileno() == -1 and not rt.owned
                assert rt.receiver is None and rt.consumer is None
                lease = SchedulerLease(db[0].url.database, namespace='syslog')
                lease.acquire()
                lease.release()
            finally:
                await rt.aclose()
                await executor.aclose()
    asyncio.run(run())
