"""Fresh-process Argon2 P1 evidence; outputs timings/memory, never credentials.

Run separately from correctness tests on each platform. No database or app access.
Peak RSS includes interpreter/native allocations, not just Argon2 working memory.
"""

import argparse
import asyncio
import ctypes
from importlib.metadata import version
import json
import math
from pathlib import Path
import platform
import secrets
import statistics
import sys
from threading import Barrier
from time import perf_counter

from network_monitoring.infrastructure.security.passwords import Argon2Passwords
from network_monitoring.infrastructure.security.hash_executor import HashExecutor


def peak_rss_mib():
    if sys.platform == "win32":
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in (
                    "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                    "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
                    "PagefileUsage", "PeakPagefileUsage")]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        data = Counters()
        data.cb = ctypes.sizeof(data)
        if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(data), data.cb):
            raise RuntimeError("memory_observation_failed")
        return data.PeakWorkingSetSize / 1024**2
    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1024**2 if sys.platform == "darwin" else 1024)


def distribution(samples):
    return {"samples": len(samples), "median_ms": statistics.median(samples) * 1000,
            "p95_ms": sorted(samples)[math.ceil(.95 * len(samples))-1] * 1000,
            "max_ms": max(samples) * 1000}


async def concurrent_pair(service, password, encoded, operation):
    executor = HashExecutor()
    barrier = Barrier(2)

    def work():
        barrier.wait(timeout=5)
        start = perf_counter()
        if operation == "hash":
            service.hash(password)
        elif not service.verify(password, encoded):
            raise RuntimeError("benchmark_verification_failed")
        return perf_counter() - start

    try:
        start = perf_counter()
        durations = await asyncio.gather(executor.run(work), executor.run(work))
        return {"wall_ms": (perf_counter()-start)*1000, "job_ms": [x*1000 for x in durations]}
    finally:
        await executor.aclose()


def benchmark():
    baseline = peak_rss_mib()
    service = Argon2Passwords()
    password = secrets.token_urlsafe(24)
    encoded = service.hash(password)
    assert service.verify(password, encoded)  # warm-up, excluded
    sequential = {}
    for operation in ("hash", "verify"):
        samples = []
        for _ in range(20):
            start = perf_counter()
            if operation == "hash":
                service.hash(password)
            elif not service.verify(password, encoded):
                raise RuntimeError("benchmark_verification_failed")
            samples.append(perf_counter()-start)
        sequential[operation] = distribution(samples)
    sequential_peak = peak_rss_mib()
    concurrent = {name: asyncio.run(concurrent_pair(service, password, encoded, name))
                  for name in ("hash", "verify")}
    return {
        "python": platform.python_version(), "platform": platform.platform(),
        "processor": platform.processor(),
        "versions": {n: version(n) for n in ("argon2-cffi", "argon2-cffi-bindings", "cffi", "pycparser")},
        "profile": {"algorithm": "argon2id", "version": 19, "memory_kib": 65536,
                    "time_cost": 3, "parallelism": 1, "salt_bytes": 16, "hash_bytes": 32},
        "sequential": sequential, "two_concurrent_jobs": concurrent,
        "observed_peak_rss_mib": {"before_adapter": baseline, "after_sequential": sequential_peak,
                                  "after_concurrent": peak_rss_mib()},
        "memory_method": "OS process peak working set (Windows) or ru_maxrss (Unix)",
        "no_swap_verified": False,
        "limitations": "Process memory includes overhead; swapping not measured. Local microbenchmark, not production capacity.",
        "sequential_p95_target_met": all(x["p95_ms"] <= 1000 for x in sequential.values()),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = benchmark()
    report = json.dumps(result, indent=2)
    if args.output:
        args.output.write_text(report + "\n", encoding="utf-8")
    print(report)
    raise SystemExit(0 if result["sequential_p95_target_met"] else 1)
