"""Read local IPv4 masks, without DNS, privileges or interface changes."""
import ctypes
from ipaddress import IPv4Address
import socket
import struct
import sys


class _Sockaddr(ctypes.Structure):
    _fields_ = [('family', ctypes.c_ushort), ('data', ctypes.c_ubyte * 14)]


class _SockaddrIn(ctypes.Structure):
    _fields_ = [('family', ctypes.c_ushort), ('port', ctypes.c_ushort),
                ('address', ctypes.c_ubyte * 4), ('padding', ctypes.c_ubyte * 8)]


class _Ifaddrs(ctypes.Structure):
    pass


_Ifaddrs._fields_ = [
    ('next', ctypes.POINTER(_Ifaddrs)), ('name', ctypes.c_char_p),
    ('flags', ctypes.c_uint), ('address', ctypes.POINTER(_Sockaddr)),
    ('netmask', ctypes.POINTER(_Sockaddr)), ('destination', ctypes.c_void_p),
    ('data', ctypes.c_void_p),
]


def _linux_ipv4_pairs():
    # Linux getifaddrs returns one entry per address, including secondary IPv4s.
    # sockaddr/ifaddrs layouts here are Linux ABI layouts, not BSD layouts.
    libc = ctypes.CDLL(None)
    libc.getifaddrs.argtypes = [ctypes.POINTER(ctypes.POINTER(_Ifaddrs))]
    libc.getifaddrs.restype = ctypes.c_int
    libc.freeifaddrs.argtypes = [ctypes.POINTER(_Ifaddrs)]
    libc.freeifaddrs.restype = None
    head = ctypes.POINTER(_Ifaddrs)()
    if libc.getifaddrs(ctypes.byref(head)) != 0:
        raise RuntimeError('syslog_interface_validation_failed')
    try:
        pairs = []
        current = head
        while current:
            item = current.contents
            if (item.address and item.netmask
                    and item.address.contents.family == socket.AF_INET
                    and item.netmask.contents.family == socket.AF_INET):
                ip = ctypes.cast(item.address, ctypes.POINTER(_SockaddrIn)).contents
                mask = ctypes.cast(item.netmask, ctypes.POINTER(_SockaddrIn)).contents
                pairs.append((bytes(ip.address), bytes(mask.address)))
            current = item.next
        return pairs
    finally:
        libc.freeifaddrs(head)


def local_unicast(address):
    candidate = IPv4Address(address)
    if (candidate.is_unspecified or candidate.is_multicast or candidate.is_reserved
            or int(candidate) == 0xffffffff):
        return False
    pairs = []
    if sys.platform == 'win32':
        from ctypes import wintypes
        api = ctypes.WinDLL('iphlpapi').GetIpAddrTable
        api.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG), wintypes.BOOL]
        api.restype = wintypes.ULONG
        size = wintypes.ULONG(0)
        if api(None, ctypes.byref(size), False) != 122:
            raise RuntimeError('syslog_interface_validation_failed')
        data = ctypes.create_string_buffer(size.value)
        if api(data, ctypes.byref(size), False) != 0:
            raise RuntimeError('syslog_interface_validation_failed')
        raw = data.raw
        for index in range(struct.unpack_from('=I', raw)[0]):
            offset = 4 + index * 24
            pairs.append((raw[offset:offset+4], raw[offset+8:offset+12]))
    elif sys.platform == 'linux':
        pairs = _linux_ipv4_pairs()
    else:
        raise RuntimeError('syslog_interface_validation_failed')
    target = socket.inet_aton(address)
    for ip, mask in pairs:
        if target == ip:
            host_mask = (~int.from_bytes(mask, 'big')) & 0xffffffff
            # /31 and /32 have no directed broadcast address.
            host = int.from_bytes(ip, 'big') & host_mask
            return host_mask <= 1 or 0 < host < host_mask
    return False
