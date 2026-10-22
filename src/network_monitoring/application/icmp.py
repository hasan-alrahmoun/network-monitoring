"""Isolated feasibility contract; no device state or monitoring policy."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class ProbeStatus(StrEnum):
    SUCCESS = "SUCCESS"
    NO_RESPONSE = "NO_RESPONSE"
    EXECUTION_ERROR = "EXECUTION_ERROR"


@dataclass(frozen=True)
class ProbeResult:
    status: ProbeStatus
    rtt_ms: float | None = None
    detail: str = ""


class ProbeAdapter(Protocol):
    def probe(self, target: str, timeout: float = 2.0) -> ProbeResult: ...
