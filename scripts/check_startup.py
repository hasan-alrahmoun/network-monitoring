"""Start a real local Uvicorn process and verify its health endpoint."""

import json
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen


def main() -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    with tempfile.TemporaryFile(mode="w+") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "network_monitoring.main:create_app",
             "--factory", "--host", "127.0.0.1", "--port", str(port)],
            stdout=log, stderr=log,
        )
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError("Uvicorn exited before becoming ready")
                try:
                    with urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as response:
                        status = response.status
                        body = json.load(response)
                    if status != 200 or body != {"status": "ok"}:
                        raise RuntimeError(f"Unexpected health response: {status} {body}")
                    print(f"PASS: Uvicorn startup; GET /health -> {status} {json.dumps(body)}")
                    return
                except (URLError, TimeoutError):
                    time.sleep(0.1)
            raise TimeoutError("Uvicorn did not become ready within 15 seconds")
        except Exception:
            log.seek(0)
            print(log.read(), file=sys.stderr)
            raise
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


if __name__ == "__main__":
    main()
