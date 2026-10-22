"""Foreground Syslog feasibility receiver; diagnostics contain counts only."""

import argparse
import json
from dataclasses import asdict

from network_monitoring.infrastructure.syslog import UdpSyslogReceiver

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--bind", default="127.0.0.1")
parser.add_argument("--port", type=int, default=5514)
parser.add_argument("--duration", type=float, default=10)
args = parser.parse_args()
try:
    with UdpSyslogReceiver(args.bind, args.port) as receiver:
        counts = receiver.receive_for(args.duration)
    print(json.dumps(asdict(counts)))
except KeyboardInterrupt:
    print("Syslog receiver stopped")
except Exception:
    print("Syslog receiver configuration or execution failed")
    raise SystemExit(2)
