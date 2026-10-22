import math
from unittest.mock import Mock
import ctypes
import sys
from types import SimpleNamespace

import pytest

from network_monitoring.application.icmp import ProbeStatus
from network_monitoring.infrastructure.icmp import IcmpAdapter, ProbeTimeout, platform_adapter


def test_success_and_two_second_timeout_forwarded():
    exchange = Mock(return_value=0.0)
    result = IcmpAdapter(exchange).probe("127.0.0.1", 2)
    assert result.status == ProbeStatus.SUCCESS
    assert result.rtt_ms == 0
    exchange.assert_called_once_with("127.0.0.1", 2)


def test_receive_timeout_is_no_response():
    result = IcmpAdapter(Mock(side_effect=ProbeTimeout)).probe("127.0.0.1")
    assert result.status == ProbeStatus.NO_RESPONSE
    assert result.rtt_ms is None


@pytest.mark.parametrize("error", [PermissionError("denied"), OSError("routing failed"),
                                  ImportError("missing library"), RuntimeError("backend failure"),
                                  TimeoutError("execution deadline, not receive timeout")])
def test_execution_errors_are_never_outages(error):
    result = IcmpAdapter(Mock(side_effect=error)).probe("127.0.0.1")
    assert result.status == ProbeStatus.EXECUTION_ERROR
    assert result.rtt_ms is None
    assert str(error) in result.detail


@pytest.mark.parametrize("target,timeout", [("bad", 2), ("::1", 2), ("0.0.0.0", 2),
    ("224.0.0.1", 2), ("255.255.255.255", 2), ("127.0.0.1", 0),
    ("127.0.0.1", math.nan), ("127.0.0.1", math.inf)])
def test_invalid_input_never_sends(target, timeout):
    exchange = Mock()
    assert IcmpAdapter(exchange).probe(target, timeout).status == ProbeStatus.EXECUTION_ERROR
    exchange.assert_not_called()


@pytest.mark.parametrize("rtt", [-1, math.nan, math.inf])
def test_invalid_backend_rtt_is_execution_error(rtt):
    assert IcmpAdapter(Mock(return_value=rtt)).probe("127.0.0.1").status == ProbeStatus.EXECUTION_ERROR


def test_unsupported_platform(monkeypatch):
    monkeypatch.setattr("network_monitoring.infrastructure.icmp.sys.platform", "unsupported")
    assert platform_adapter().probe("127.0.0.1").status == ProbeStatus.EXECUTION_ERROR


@pytest.mark.parametrize("code,expected", [(11010, ProbeStatus.NO_RESPONSE),
    (5, ProbeStatus.EXECUTION_ERROR), (11003, ProbeStatus.EXECUTION_ERROR),
    (87, ProbeStatus.EXECUTION_ERROR)])
def test_native_error_codes_and_handle_cleanup(monkeypatch, code, expected):
    from network_monitoring.infrastructure.icmp import windows_exchange
    api = SimpleNamespace(IcmpCreateFile=Mock(return_value=123),
                          IcmpSendEcho=Mock(return_value=0),
                          IcmpCloseHandle=Mock(return_value=1))
    monkeypatch.setattr(ctypes, "WinDLL", Mock(return_value=api), raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: code, raising=False)
    monkeypatch.setattr(ctypes, "WinError", lambda code: OSError(code, "native error"), raising=False)
    assert IcmpAdapter(windows_exchange).probe("127.0.0.1").status == expected
    assert api.IcmpSendEcho.call_args.args[-1] == 2000
    api.IcmpCloseHandle.assert_called_once_with(123)


@pytest.mark.parametrize("failure,expected", [(None, ProbeStatus.SUCCESS),
    ("receive", ProbeStatus.NO_RESPONSE), ("send", ProbeStatus.EXECUTION_ERROR),
    ("status", ProbeStatus.EXECUTION_ERROR)])
def test_linux_low_level_contract(monkeypatch, failure, expected):
    from network_monitoring.infrastructure.icmp import linux_exchange
    class ReceiveTimeout(Exception):
        pass
    channel = Mock()
    reply = SimpleNamespace(source="127.0.0.1", time=10.001, raise_for_status=Mock())
    channel.receive.return_value = reply
    if failure == "receive":
        channel.receive.side_effect = ReceiveTimeout
    if failure == "send":
        channel.send.side_effect = PermissionError("send denied")
    if failure == "status":
        reply.raise_for_status.side_effect = OSError("unreachable")
    context = Mock()
    context.__enter__ = Mock(return_value=channel)
    context.__exit__ = Mock(return_value=False)
    factory = Mock(return_value=context)
    monkeypatch.setitem(sys.modules, "icmplib", SimpleNamespace(
        ICMPRequest=Mock(return_value=SimpleNamespace(time=10.0)),
        ICMPv4Socket=factory, TimeoutExceeded=ReceiveTimeout))
    monkeypatch.setitem(sys.modules, "icmplib.utils", SimpleNamespace(unique_identifier=lambda: 1))
    assert IcmpAdapter(linux_exchange).probe("127.0.0.1", 2).status == expected
    factory.assert_called_once_with(privileged=False)
    if failure != "send":
        assert channel.receive.call_args.kwargs == {"timeout": 2}
    context.__exit__.assert_called_once()
