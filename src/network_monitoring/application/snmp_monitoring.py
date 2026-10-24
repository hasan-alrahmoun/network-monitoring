"""Finite operational SNMP configuration and durable job identity."""
from dataclasses import dataclass
import math
from .monitoring import ProbeTicket
from .icmp_scheduler import IcmpScheduler


class SnmpScheduler(IcmpScheduler):
    def _fail(self):
        import logging
        self.failed = True
        self.stopping = True
        self.wake.set()
        logging.getLogger(__name__).error('snmp_monitoring_unavailable')


@dataclass(frozen=True)
class SnmpTicket(ProbeTicket):
    reference: str | None


@dataclass(frozen=True)
class SnmpSettings:
    enabled: bool = False
    concurrency: int = 5
    total_timeout: float = 60.0
    tick_s: float = 0.25

    def __post_init__(self):
        if (type(self.enabled) is not bool or type(self.concurrency) is not int or
                not 1 <= self.concurrency <= 5 or type(self.total_timeout) not in (int, float) or
                not math.isfinite(self.total_timeout) or not 1 <= self.total_timeout <= 125 or
                type(self.tick_s) not in (int, float) or not math.isfinite(self.tick_s) or
                not 0.05 <= self.tick_s <= 5):
            raise ValueError('invalid_snmp_monitoring_configuration')

    @classmethod
    def from_environment(cls, environ):
        try:
            enabled = environ.get('NM_SNMP_MONITORING', 'false')
            if enabled not in {'true', 'false'}:
                raise ValueError()
            return cls(enabled == 'true', int(environ.get('NM_SNMP_CONCURRENCY', '5')),
                       float(environ.get('NM_SNMP_DEADLINE_SECONDS', '60')))
        except (ValueError, TypeError):
            raise ValueError('invalid_snmp_monitoring_configuration') from None
