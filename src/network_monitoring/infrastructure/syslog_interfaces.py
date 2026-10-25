"""Read local IPv4 masks, without DNS, privileges or interface changes."""
import socket
import struct
import sys


def local_unicast(address):
    pairs = []
    if sys.platform == 'win32':
        import ctypes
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
        import fcntl
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as channel:
            for _, name in socket.if_nameindex():
                request = struct.pack('256s', name.encode()[:15])
                try:
                    ip = fcntl.ioctl(channel.fileno(), 0x8915, request)[20:24]
                    mask = fcntl.ioctl(channel.fileno(), 0x891b, request)[20:24]
                except OSError:
                    continue  # Interfaces without IPv4 are irrelevant.
                pairs.append((ip, mask))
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
