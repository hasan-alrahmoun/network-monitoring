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
    ("status", ProbeStatus.EXECUTION_ERROR), ("source", ProbeStatus.EXECUTION_ERROR),
    ("code", ProbeStatus.EXECUTION_ERROR)])
def test_linux_low_level_contract(monkeypatch, failure, expected):
    from network_monitoring.infrastructure.icmp import linux_exchange
    class ReceiveTimeout(Exception):
        pass
    channel = Mock()
    reply = SimpleNamespace(source="127.0.0.1", code=0, time=10.001, raise_for_status=Mock())
    channel.receive.return_value = reply
    if failure == "receive":
        channel.receive.side_effect = ReceiveTimeout
    if failure == "send":
        channel.send.side_effect = PermissionError("send denied")
    if failure == "status":
        reply.raise_for_status.side_effect = OSError("unreachable")
    if failure == "source":
        reply.source = "127.0.0.2"
    if failure == "code":
        reply.code = 1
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


@pytest.mark.parametrize("outcome,close_ok,expected", [
    ("success", False, ProbeStatus.EXECUTION_ERROR),
    ("timeout", False, ProbeStatus.NO_RESPONSE),
    ("execution", False, ProbeStatus.EXECUTION_ERROR),
    ("validation", False, ProbeStatus.EXECUTION_ERROR),
    ("success", True, ProbeStatus.SUCCESS),
])
def test_windows_cleanup_policy(monkeypatch, outcome, close_ok, expected):
    from network_monitoring.infrastructure.icmp import windows_exchange, _EchoReply

    def send(handle, destination, request, size, options, buffer, length, timeout):
        if outcome in ("timeout", "execution"):
            return 0
        reply = _EchoReply.from_buffer(buffer)
        reply.Address = destination
        reply.Status = 0
        reply.RoundTripTime = 1
        reply.DataSize = size
        reply.Data = ctypes.addressof(buffer) + ctypes.sizeof(_EchoReply)
        ctypes.memmove(reply.Data, request, size)
        if outcome == "validation":
            reply.Address = 0
        return 1

    api = SimpleNamespace(IcmpCreateFile=Mock(return_value=123),
                          IcmpSendEcho=Mock(side_effect=send),
                          IcmpCloseHandle=Mock(return_value=int(close_ok)))
    monkeypatch.setattr(ctypes, "WinDLL", Mock(return_value=api), raising=False)
    monkeypatch.setattr(ctypes, "get_last_error",
                        lambda: 6 if api.IcmpCloseHandle.called else (11010 if outcome == "timeout" else 5),
                        raising=False)
    monkeypatch.setattr(ctypes, "WinError", lambda code: OSError(code, "native failure"), raising=False)
    result = IcmpAdapter(windows_exchange).probe("127.0.0.1")
    assert result.status == expected
    api.IcmpCloseHandle.assert_called_once_with(123)
    if not close_ok:
        assert "IcmpCloseHandle cleanup failed" in result.detail
    if outcome == "execution":
        assert "IcmpSendEcho failed" in result.detail
    if outcome == "validation":
        assert "Invalid ICMP echo reply metadata" in result.detail
    assert (result.rtt_ms is not None) == (expected == ProbeStatus.SUCCESS)


@pytest.mark.parametrize("handle", [None, ctypes.c_void_p(-1).value])
def test_invalid_windows_handle_is_not_closed(monkeypatch, handle):
    from network_monitoring.infrastructure.icmp import windows_exchange
    api = SimpleNamespace(IcmpCreateFile=Mock(return_value=handle),
                          IcmpSendEcho=Mock(), IcmpCloseHandle=Mock())
    monkeypatch.setattr(ctypes, "WinDLL", Mock(return_value=api), raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 6, raising=False)
    monkeypatch.setattr(ctypes, "WinError", lambda code: OSError(code, "invalid handle"), raising=False)
    assert IcmpAdapter(windows_exchange).probe("127.0.0.1").status == ProbeStatus.EXECUTION_ERROR
    api.IcmpSendEcho.assert_not_called()
    api.IcmpCloseHandle.assert_not_called()


@pytest.mark.parametrize("mismatch", ["id", "sequence", "unparseable"])
def test_installed_icmplib_receive_discards_unmatched_replies(monkeypatch, mismatch):
    # Optional on Windows: the Linux-only pinned dependency need not be installed.
    library = pytest.importorskip("icmplib")
    request = library.ICMPRequest(destination="127.0.0.1", id=42, sequence=7)
    matched = SimpleNamespace(id=42, sequence=7)
    unmatched = None if mismatch == "unparseable" else SimpleNamespace(
        id=43 if mismatch == "id" else 42, sequence=8 if mismatch == "sequence" else 7)
    channel = object.__new__(library.ICMPv4Socket)
    channel._sock = Mock()
    channel._sock.recvfrom.return_value = (b"packet", ("127.0.0.1", 0))
    monkeypatch.setattr(library.ICMPv4Socket, "_parse_reply", Mock(side_effect=[unmatched, matched]))
    try:
        assert channel.receive(request, timeout=2) is matched
        assert channel._sock.recvfrom.call_count == 2
    finally:
        channel.close()


def test_installed_icmplib_rejects_wrong_reply_type():
    library = pytest.importorskip("icmplib")
    reply = library.ICMPReply(source="127.0.0.1", family=4, id=42, sequence=7,
                             type=3, code=1, bytes_received=8, time=1)
    with pytest.raises(library.ICMPError):
        reply.raise_for_status()
