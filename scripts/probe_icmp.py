"""Single-shot T03 prototype; JSON results, no monitoring state changes."""

import argparse
import json
import time
from dataclasses import asdict

from network_monitoring.application.icmp import ProbeStatus
from network_monitoring.infrastructure.icmp import platform_adapter

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("target", help="Unicast IPv4 literal (no DNS)")
parser.add_argument("--timeout", type=float, default=2.0)
parser.add_argument("--induce-error", action="store_true", help="Exercise execution failure handling")
args = parser.parse_args()
started = time.monotonic()
result = platform_adapter(induce_error=args.induce_error).probe(args.target, args.timeout)
print(json.dumps({"target": args.target, "timeout_s": args.timeout,
                  **asdict(result), "elapsed_s": round(time.monotonic() - started, 4)}))
raise SystemExit({ProbeStatus.SUCCESS: 0, ProbeStatus.NO_RESPONSE: 1,
                  ProbeStatus.EXECUTION_ERROR: 2}[result.status])
