"""IPv4 ICMP feasibility adapters. Not wired into the web application."""

import ctypes
import ipaddress
import math
import socket
import sys
from collections.abc import Callable

from network_monitoring.application.icmp import ProbeResult, ProbeStatus


class ProbeTimeout(Exception):
    """A sent probe received no reply before its deadline."""


class IcmpAdapter:
    def __init__(self, exchange: Callable[[str, float], float]):
        self._exchange = exchange

    def probe(self, target: str, timeout: float = 2.0) -> ProbeResult:
        try:
            address = ipaddress.IPv4Address(target)
            if address.is_multicast or address.is_unspecified or str(address) == "255.255.255.255":
                raise ValueError("Use a unicast IPv4 literal")
            if not math.isfinite(timeout) or not 0.001 <= timeout <= 60:
                raise ValueError("timeout must be finite and between 0.001 and 60 seconds")
            rtt = self._exchange(str(address), timeout)
            if not math.isfinite(rtt) or rtt < 0:
                raise ValueError("Backend returned an invalid RTT")
            return ProbeResult(ProbeStatus.SUCCESS, rtt)
        except ProbeTimeout as error:
            return ProbeResult(ProbeStatus.NO_RESPONSE, detail=_diagnostic(error, "ICMP reply timeout"))
        except Exception as error:
            return ProbeResult(ProbeStatus.EXECUTION_ERROR,
                               detail=_diagnostic(error, f"{type(error).__name__}: {error}"))


def _diagnostic(error: BaseException, message: str) -> str:
    return "; ".join([message, *getattr(error, "__notes__", ())])


class _IpOptions(ctypes.Structure):
    _fields_ = [("Ttl", ctypes.c_ubyte), ("Tos", ctypes.c_ubyte),
                ("Flags", ctypes.c_ubyte), ("OptionsSize", ctypes.c_ubyte),
                ("OptionsData", ctypes.c_void_p)]


class _EchoReply(ctypes.Structure):
    _fields_ = [("Address", ctypes.c_uint32), ("Status", ctypes.c_uint32),
                ("RoundTripTime", ctypes.c_uint32), ("DataSize", ctypes.c_ushort),
                ("Reserved", ctypes.c_ushort), ("Data", ctypes.c_void_p),
                ("Options", _IpOptions)]


def windows_exchange(target: str, timeout: float, *, dll_name: str = "iphlpapi.dll") -> float:
    """Use the OS ICMP service without raw sockets or administrator elevation."""
    api = ctypes.WinDLL(dll_name, use_last_error=True)
    api.IcmpCreateFile.argtypes = []
    api.IcmpCreateFile.restype = ctypes.c_void_p
    api.IcmpCloseHandle.argtypes = [ctypes.c_void_p]
    api.IcmpCloseHandle.restype = ctypes.c_int
    api.IcmpSendEcho.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
                               ctypes.c_ushort, ctypes.c_void_p, ctypes.c_void_p,
                               ctypes.c_uint32, ctypes.c_uint32]
    api.IcmpSendEcho.restype = ctypes.c_uint32
    handle = api.IcmpCreateFile()
    if handle in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    primary_error = None
    try:
        payload = b"network-monitoring-T03"
        request = ctypes.create_string_buffer(payload)
        buffer = ctypes.create_string_buffer(ctypes.sizeof(_EchoReply) + len(payload) + 8)
        destination = int.from_bytes(socket.inet_aton(target), sys.byteorder)
        count = api.IcmpSendEcho(handle, destination, request, len(payload), None,
                                 buffer, len(buffer), math.ceil(timeout * 1000))
        if not count:
            code = ctypes.get_last_error()
            if code == 11010:  # IP_REQ_TIMED_OUT, not a generic execution timeout
                raise ProbeTimeout
            raise OSError(code, "IcmpSendEcho failed")
        reply = _EchoReply.from_buffer(buffer)
        if reply.Status == 11010:
            raise ProbeTimeout
        if reply.Status != 0:
            raise OSError(reply.Status, "ICMP error response (not an echo reply)")
        start = ctypes.addressof(buffer)
        if (reply.Address != destination or reply.DataSize != len(payload)
                or not reply.Data or not start <= reply.Data <= start + len(buffer) - len(payload)):
            raise ValueError("Invalid ICMP echo reply metadata")
        if ctypes.string_at(reply.Data, reply.DataSize) != payload:
            raise ValueError("ICMP reply payload mismatch")
        return float(reply.RoundTripTime)
    except BaseException as error:
        primary_error = error
        raise
    finally:
        try:
            if not api.IcmpCloseHandle(handle):
                raise ctypes.WinError(ctypes.get_last_error())
        except Exception as cleanup_error:
            if primary_error is None:
                cleanup_error.add_note("IcmpCloseHandle cleanup failed after successful probe")
                raise
            primary_error.add_note(
                f"IcmpCloseHandle cleanup failed: {type(cleanup_error).__name__}: {cleanup_error}"
            )


def linux_exchange(target: str, timeout: float) -> float:
    """Low-level API preserves send/permission errors swallowed by ping()."""
    from icmplib import ICMPRequest, ICMPv4Socket, TimeoutExceeded
    from icmplib.utils import unique_identifier

    with ICMPv4Socket(privileged=False) as channel:
        request = ICMPRequest(destination=target, id=unique_identifier(), sequence=0)
        channel.send(request)  # Only receive timeout after a successful send is NO_RESPONSE.
        try:
            reply = channel.receive(request, timeout=timeout)
        except TimeoutExceeded as error:
            raise ProbeTimeout from error
        reply.raise_for_status()
        # receive(request) correlates id/sequence; raise_for_status checks type.
        # icmplib 3.0.4 does not reject nonzero codes on an echo reply.
        if reply.code != 0:
            raise ValueError("Invalid ICMP echo reply code")
        if reply.source != target:
            raise ValueError("ICMP reply source mismatch")
        return (reply.time - request.time) * 1000


def platform_adapter(*, induce_error: bool = False) -> IcmpAdapter:
    if induce_error:
        def fail(target: str, timeout: float) -> float:
            if sys.platform == "win32":
                return windows_exchange(target, timeout, dll_name="network_monitoring_missing_icmp.dll")
            raise PermissionError("Deliberately induced adapter execution failure")
        return IcmpAdapter(fail)
    if sys.platform == "win32":
        return IcmpAdapter(windows_exchange)
    if sys.platform == "linux":
        return IcmpAdapter(linux_exchange)
    def unsupported(target: str, timeout: float) -> float:
        raise OSError(f"Unsupported platform: {sys.platform}")
    return IcmpAdapter(unsupported)
