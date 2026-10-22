"""Authorized local-only UDP observations; no remote target or raw output."""

import json
import socket
import threading
import time
from dataclasses import asdict

from network_monitoring.infrastructure.syslog import UdpSyslogReceiver

VALID = b"<34>Oct 11 22:14:15 claimed-host app: local feasibility"


def observe(payloads, duration, port, *, interval=0):
    result = {}
    with UdpSyslogReceiver(port=port) as receiver:
        def receive():
            try:
                result["counts"] = receiver.receive_for(duration)
            except Exception:
                result["failed"] = True
        thread = threading.Thread(target=receive)
        thread.start()
        started = time.monotonic()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            for payload in payloads:
                sender.sendto(payload, receiver.address)
                if interval:
                    time.sleep(interval)
        send_elapsed = time.monotonic() - started
        thread.join(duration + 2)
        if thread.is_alive() or result.get("failed"):
            raise RuntimeError("Loopback receiver failed or exceeded join deadline")
    counts = result["counts"]
    return {"sent": len(payloads), **asdict(counts),
            "unobserved": len(payloads) - counts.received,
            "send_elapsed_s": round(send_elapsed, 4), "window_s": duration}


def main():
    mixed = observe([VALID, b"malformed", b"\xff", b"", b"x" * 2049, b"x" * 65507,
                     VALID + b"x" * (2048 - len(VALID))], 1, 5514, interval=0.01)
    print(json.dumps({"mixed_loopback": mixed}))
    if (mixed["received"], mixed["accepted"], mixed["rejected"], mixed["malformed"]) != (7, 4, 3, 2):
        raise RuntimeError("Unexpected mixed loopback counts")
    burst = observe([VALID + f" {i}".encode() for i in range(100)], 1, 0)
    print(json.dumps({"burst_loopback": burst}))
    if (burst["received"], burst["accepted"], burst["rejected"],
            burst["malformed"], burst["unobserved"]) != (100, 100, 0, 0, 0):
        raise RuntimeError("Unexpected burst loopback counts")
    if burst["send_elapsed_s"] >= 10:
        raise RuntimeError("Burst submission exceeded ten seconds")


if __name__ == "__main__":
    main()
