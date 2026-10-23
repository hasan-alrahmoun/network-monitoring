"""Start a real local Uvicorn process and verify its health endpoint."""

import base64
import json
import os
from pathlib import Path
import secrets

from alembic import command
from alembic.config import Config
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
    with tempfile.TemporaryDirectory(prefix="nm-health-") as temporary, tempfile.TemporaryFile(mode="w+") as log:
        database = Path(temporary) / "probe.sqlite"
        cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        cfg.attributes["database_path"] = database
        command.upgrade(cfg, "head")
        environment = dict(os.environ)
        # Disposable probe settings only; no default application secret.
        environment.update(NM_AUTH_MODE="local-development", NM_AUTH_ORIGIN=f"http://127.0.0.1:{port}",
            NM_AUTH_BIND="127.0.0.1", NM_AUTH_DOCS="false", NM_AUTH_WORKERS="1", WEB_CONCURRENCY="1",
            NM_AUTH_TRUSTED_PROXIES="", NM_DATABASE_PATH=str(database),
            NM_AUTH_SECRET=base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("="))
        process = subprocess.Popen(
            [sys.executable, "-m", "network_monitoring.serve", "--no-proxy-headers", "--port", str(port)],
            stdout=log, stderr=log, env=environment,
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
