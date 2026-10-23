from fastapi.testclient import TestClient
from alembic import command
from alembic.config import Config
from pathlib import Path

from network_monitoring.main import create_app, RAW_PEER_CONTRACT
from network_monitoring.infrastructure.security.config import SecuritySettings


def test_application_starts_and_serves_health(tmp_path) -> None:
    database = tmp_path / "smoke.sqlite"
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.attributes["database_path"] = database
    command.upgrade(cfg, "head")
    settings = SecuritySettings("local-development", "http://127.0.0.1:8000",
                                "127.0.0.1", (), False, bytes(range(32)))
    with TestClient(create_app(settings=settings, database_path=database,
                              transport_contract=RAW_PEER_CONTRACT)) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
