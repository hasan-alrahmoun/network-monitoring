"""Single read-only SNMP feasibility request; no device state policy."""

from dataclasses import dataclass, field
from enum import StrEnum

UPTIME = "1.3.6.1.2.1.1.3.0"
COLUMNS = {
    "ifDescr": "1.3.6.1.2.1.2.2.1.2",
    "ifOperStatus": "1.3.6.1.2.1.2.2.1.8",
    "ifHCInOctets": "1.3.6.1.2.1.31.1.1.1.6",
    "ifHCOutOctets": "1.3.6.1.2.1.31.1.1.1.10",
    "ifAdminStatus": "1.3.6.1.2.1.2.2.1.7",
}


class SnmpStatus(StrEnum):
    SUCCESS = "SUCCESS"
    REQUEST_TIMEOUT = "REQUEST_TIMEOUT"
    AUTH_ERROR = "AUTH_ERROR"
    AGENT_ERROR = "AGENT_ERROR"
    MALFORMED_RESPONSE = "MALFORMED_RESPONSE"
    EXECUTION_ERROR = "EXECUTION_ERROR"


@dataclass(frozen=True)
class SnmpConfig:
    target: str
    community: str = field(repr=False)
    indices: tuple[int, ...] = ()
    port: int = 161
    timeout: float = 2.0
    total_timeout: float = 6.0


@dataclass(frozen=True)
class SnmpResult:
    status: SnmpStatus
    uptime_ticks: int | None = None
    interfaces: dict = field(default_factory=dict)
    unsupported: tuple[str, ...] = ()
    detail: str = ""


def requested_oids(config: SnmpConfig) -> list[str]:
    return [UPTIME, *(f"{base}.{index}" for index in config.indices for base in COLUMNS.values())]
