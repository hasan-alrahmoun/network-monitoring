"""Single-shot SNMPv2c GET; NM_SNMP_COMMUNITY is read from the environment."""

import argparse
import json
import os
import time
from dataclasses import asdict

from network_monitoring.application.snmp import SnmpConfig, SnmpStatus
from network_monitoring.infrastructure.snmp import SnmpAdapter

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("target", help="Authorized unicast IPv4 agent")
parser.add_argument("--port", type=int, default=161)
parser.add_argument("--if-index", type=int, action="append", required=True,
                    help="Known ifIndex to query; repeat for additional interfaces")
args = parser.parse_args()
config = SnmpConfig(args.target, os.environ.get("NM_SNMP_COMMUNITY", ""), tuple(args.if_index), args.port)
started = time.monotonic()
result = SnmpAdapter().probe(config)
print(json.dumps({**asdict(result), "elapsed_s": round(time.monotonic() - started, 4)}))
raise SystemExit(0 if result.status == SnmpStatus.SUCCESS else 1)
