"""Isolated Syslog feasibility data; no source-to-device association."""

from dataclasses import dataclass


@dataclass(frozen=True)
class SyslogMessage:
    sender_ip: str
    sender_port: int
    raw_bytes: bytes
    raw_text: str
    pri: int | None
    facility: int | None
    severity: int | None
    timestamp: str | None
    hostname: str | None
    content: str
    parsed: bool
    issues: tuple[str, ...]


@dataclass
class SyslogCounts:
    received: int = 0
    accepted: int = 0
    rejected: int = 0
    malformed: int = 0
