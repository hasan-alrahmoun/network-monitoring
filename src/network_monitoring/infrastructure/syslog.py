"""Bounded-memory UDP reception and best-effort RFC 3164 parsing."""

import calendar
import ipaddress
import math
import re
import socket
import time
from threading import Event

from network_monitoring.application.syslog import SyslogCounts, SyslogMessage

MAX_PAYLOAD = 2048
# Larger than the maximum IPv4 UDP payload: never accept a truncated prefix.
RECEIVE_BUFFER = 65535
_PRI = re.compile(r"^<(0|[1-9][0-9]{0,2})>")
_TIMESTAMP = re.compile(r"^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) ([ 0-2][0-9]|3[01]) ([0-2][0-9]):([0-5][0-9]):([0-5][0-9])(?: |$)")
_HOST = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def parse_datagram(payload: bytes, sender: tuple[str, int]) -> SyslogMessage:
    if not 0 < len(payload) <= MAX_PAYLOAD:
        raise ValueError("Rejected Syslog datagram size")
    issues = []
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError:
        text = payload.decode("utf-8", errors="replace")
        issues.append("invalid_utf8")
    remaining = text
    pri = None
    match = _PRI.match(remaining)
    if match and int(match[1]) <= 191:
        pri = int(match[1])
        remaining = remaining[match.end():]
    else:
        issues.append("missing_or_invalid_pri")
    timestamp = hostname = None
    content = remaining
    match = _TIMESTAMP.match(remaining)
    if match:
        month = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec").index(match[1]) + 1
        day, hour = int(match[2]), int(match[3])
        if 1 <= day <= calendar.monthrange(2000, month)[1] and hour <= 23:
            timestamp = remaining[:15]  # Sender's literal: no year/timezone invented.
            tail = remaining[match.end():]
            host, separator, body = tail.partition(" ")
            if _HOST.fullmatch(host):
                hostname = host
                content = body
                if not separator or not body:
                    issues.append("missing_content")
            else:
                content = tail
                issues.append("missing_or_invalid_hostname")
    if timestamp is None:
        issues.append("missing_or_invalid_timestamp")
    return SyslogMessage(sender[0], sender[1], payload, text, pri,
                         pri // 8 if pri is not None else None,
                         pri % 8 if pri is not None else None,
                         timestamp, hostname, content, not issues, tuple(issues))


class UdpSyslogReceiver:
    """Explicit context manager; synchronous streaming, no message backlog."""

    def __init__(self, bind="127.0.0.1", port=5514, *, socket_factory=socket.socket,
                 clock=time.monotonic):
        address = ipaddress.IPv4Address(bind)
        if address.is_multicast or str(address) == "255.255.255.255":
            raise ValueError("Invalid Syslog bind address")
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError("Invalid Syslog UDP port")
        self.bind = str(address)
        self.port = port
        self._factory = socket_factory
        self._clock = clock
        self._socket = None

    def __enter__(self):
        if self._socket is not None:
            raise RuntimeError("Syslog receiver already open")
        channel = self._factory(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            channel.bind((self.bind, self.port))
            self.address = channel.getsockname()
        except BaseException:
            channel.close()
            raise
        self._socket = channel
        return self

    def __exit__(self, *args):
        channel, self._socket = self._socket, None
        if channel is not None:
            channel.close()

    def receive_for(self, duration=10.0, *, stop: Event | None = None, on_message=None):
        if not math.isfinite(duration) or not 0 < duration <= 3600:
            raise ValueError("Duration must be between 0 and 3600 seconds")
        if self._socket is None:
            raise RuntimeError("Syslog receiver is not open")
        counts = SyslogCounts()
        deadline = self._clock() + duration
        while stop is None or not stop.is_set():
            remaining = deadline - self._clock()
            if remaining <= 0:
                break
            self._socket.settimeout(min(0.1, remaining))
            try:
                payload, sender = self._socket.recvfrom(RECEIVE_BUFFER)
            except socket.timeout:
                continue
            counts.received += 1
            if not 0 < len(payload) <= MAX_PAYLOAD:
                counts.rejected += 1
                continue
            message = parse_datagram(payload, sender)
            counts.accepted += 1
            if not message.parsed:
                counts.malformed += 1
            if on_message is not None:
                on_message(message)
        return counts
