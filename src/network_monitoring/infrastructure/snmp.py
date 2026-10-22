"""Read-only PySNMP adapter with a parent-enforced process deadline."""

import ipaddress
import json
import math
import subprocess
import sys
from dataclasses import asdict

from network_monitoring.application.snmp import SnmpConfig, SnmpResult, SnmpStatus


def validate(config: SnmpConfig) -> None:
    address = ipaddress.IPv4Address(config.target)
    if address.is_multicast or address.is_unspecified or str(address) == "255.255.255.255":
        raise ValueError
    if not isinstance(config.community, str) or not config.community or len(config.community.encode()) > 255:
        raise ValueError
    if type(config.port) is not int or not 1 <= config.port <= 65535:
        raise ValueError
    if any(type(i) is not int or not 1 <= i <= 2147483647 for i in config.indices):
        raise ValueError
    if len(set(config.indices)) != len(config.indices):
        raise ValueError
    if (not math.isfinite(config.timeout) or not 0 < config.timeout <= 60
            or not math.isfinite(config.total_timeout) or not 0 < config.total_timeout <= 125):
        raise ValueError


class SnmpAdapter:
    def __init__(self, runner=subprocess.run):
        self._runner = runner

    def probe(self, config: SnmpConfig) -> SnmpResult:
        try:
            validate(config)
        except Exception:
            return SnmpResult(SnmpStatus.EXECUTION_ERROR, detail="Invalid SNMP configuration")
        try:
            completed = self._runner(
                [sys.executable, "-m", "network_monitoring.infrastructure.snmp_worker"],
                input=json.dumps(asdict(config)), text=True, capture_output=True,
                timeout=config.total_timeout, check=False,
            )
            if completed.returncode:
                return SnmpResult(SnmpStatus.EXECUTION_ERROR, detail="SNMP worker failed")
            # Defensive redaction also covers agent-controlled interface descriptions.
            data = json.loads(completed.stdout)
            def redact(value):
                if isinstance(value, str):
                    return value.replace(config.community, "[REDACTED]")
                if isinstance(value, dict):
                    return {key: redact(item) for key, item in value.items()}
                if isinstance(value, list):
                    return [redact(item) for item in value]
                return value
            status = SnmpStatus(data.pop("status"))
            return SnmpResult(status, **redact(data))
        except subprocess.TimeoutExpired:
            # Not a network timeout: the parent cannot know whether a valid request was sent.
            return SnmpResult(SnmpStatus.EXECUTION_ERROR, detail="SNMP total execution deadline exceeded")
        except Exception:
            # Never propagate library exceptions, stderr, credentials, or raw packets.
            return SnmpResult(SnmpStatus.EXECUTION_ERROR, detail="SNMP local execution failed")
