"""T11 job/result contracts and finite operator settings."""
from dataclasses import dataclass
from ipaddress import IPv4Address
import math

from .icmp import ProbeResult, ProbeStatus


class MonitoringError(RuntimeError):
    """Fixed safe diagnostic; never native errors or probe details."""


@dataclass(frozen=True)
class ProbeTicket:
    device_id: int
    address: int
    generation: int
    sequence: int
    owner: str
    checked_at: int

    @property
    def target(self):
        return str(IPv4Address(self.address))


@dataclass(frozen=True)
class MonitoringSettings:
    enabled: bool = False
    concurrency: int = 20
    timeout_s: float = 2.0
    tick_s: float = 0.25

    def __post_init__(self):
        if (type(self.enabled) is not bool or type(self.concurrency) is not int or
                not 1 <= self.concurrency <= 20 or type(self.timeout_s) not in (int,float) or
                not math.isfinite(self.timeout_s) or not 0.001 <= self.timeout_s <= 60 or
                type(self.tick_s) not in (int,float) or not math.isfinite(self.tick_s) or not 0.05 <= self.tick_s <= 5):
            raise ValueError('invalid_monitoring_configuration')

    @classmethod
    def from_environment(cls,environ):
        try:
            enabled=environ.get('NM_ICMP_MONITORING','false')
            if enabled not in {'true','false'}:raise ValueError
            return cls(enabled=='true',int(environ.get('NM_ICMP_CONCURRENCY','20')),
                       float(environ.get('NM_ICMP_TIMEOUT_SECONDS','2')))
        except (ValueError,TypeError):
            raise ValueError('invalid_monitoring_configuration') from None


def safe_result(result):
    if not isinstance(result,ProbeResult) or type(result.status) is not ProbeStatus:
        return ProbeResult(ProbeStatus.EXECUTION_ERROR)
    if result.status is ProbeStatus.SUCCESS:
        if type(result.rtt_ms) not in (int,float) or not math.isfinite(result.rtt_ms) or result.rtt_ms < 0:
            return ProbeResult(ProbeStatus.EXECUTION_ERROR)
        return ProbeResult(result.status,float(result.rtt_ms))
    if result.rtt_ms is not None:return ProbeResult(ProbeStatus.EXECUTION_ERROR)
    return ProbeResult(result.status)
