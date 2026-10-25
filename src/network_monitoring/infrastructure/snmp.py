"""Read-only PySNMP adapter with a parent-enforced process deadline."""

import ipaddress
import json
import math
import subprocess
import sys
from dataclasses import asdict

from network_monitoring.application.snmp import COLUMNS, UPTIME, SnmpConfig, SnmpResult, SnmpStatus


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate worker key")
        result[key] = value
    return result


def _worker_result(data, config: SnmpConfig) -> SnmpResult:
    """Allowlist the complete wire schema before exposing any worker content."""
    if type(data) is not dict or set(data) != {
        "status", "uptime_ticks", "interfaces", "unsupported", "detail"
    }:
        raise ValueError("Invalid worker schema")
    if type(data["status"]) is not str or type(data["detail"]) is not str:
        raise ValueError("Invalid worker status or detail")
    status = SnmpStatus(data["status"])
    uptime, interfaces, unsupported = data["uptime_ticks"], data["interfaces"], data["unsupported"]
    if uptime is not None and (type(uptime) is not int or not 0 <= uptime <= 2**32 - 1):
        raise ValueError("Invalid uptime")
    if type(interfaces) is not dict or type(unsupported) is not list:
        raise ValueError("Invalid interface or unsupported mapping")
    if any(type(oid) is not str for oid in unsupported) or len(set(unsupported)) != len(unsupported):
        raise ValueError("Invalid unsupported OIDs")
    if status != SnmpStatus.SUCCESS:
        if uptime is not None or interfaces or unsupported:
            raise ValueError("Failure result contains data")
    else:
        if set(interfaces) != {str(index) for index in config.indices}:
            raise ValueError("Unexpected interface indices")
        missing = {UPTIME} if uptime is None else set()
        for index, row in interfaces.items():
            if type(row) is not dict or set(row) != set(COLUMNS):
                raise ValueError("Invalid interface fields")
            for name, value in row.items():
                if value is None:
                    missing.add(f"{COLUMNS[name]}.{index}")
                elif name == "ifDescr":
                    if type(value) is not str:
                        raise ValueError("Invalid interface description")
                elif name in {"ifOperStatus", "ifAdminStatus"}:
                    maximum = 3 if name == "ifAdminStatus" else 7
                    if type(value) is not int or not 1 <= value <= maximum:
                        raise ValueError("Invalid interface status")
                elif type(value) is not int or not 0 <= value <= 2**64 - 1:
                    raise ValueError("Invalid interface integer")
        if set(unsupported) != missing:
            raise ValueError("Unsupported OIDs disagree with missing values")

    # Only free-text values survive validation. Keys/OIDs are fixed schema or
    # caller-selected canonical indices, never arbitrary worker-controlled text.
    def redact(text):
        return text.replace(config.community, "[REDACTED]")
    safe_interfaces = {
        index: {name: redact(value) if isinstance(value, str) else value for name, value in row.items()}
        for index, row in interfaces.items()
    }
    return SnmpResult(status, uptime, safe_interfaces, tuple(unsupported), redact(data["detail"]))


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
            data = json.loads(completed.stdout, object_pairs_hook=_unique_object)
            return _worker_result(data, config)
        except subprocess.TimeoutExpired:
            # Not a network timeout: the parent cannot know whether a valid request was sent.
            return SnmpResult(SnmpStatus.EXECUTION_ERROR, detail="SNMP total execution deadline exceeded")
        except Exception:
            # Never propagate library exceptions, stderr, credentials, or raw packets.
            return SnmpResult(SnmpStatus.EXECUTION_ERROR, detail="SNMP local execution failed")
