"""Run disposable T06 experiments with a 120-second child process deadline."""

import subprocess
import sys
import tempfile

with tempfile.TemporaryDirectory(prefix="network-monitoring-t06-") as directory:
    result = subprocess.run(
        [sys.executable, "-m", "network_monitoring.infrastructure.sqlite_feasibility", directory],
        capture_output=True, text=True, timeout=120, check=True,
    )
    print(result.stdout, end="")
