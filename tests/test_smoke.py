from fastapi.testclient import TestClient

from network_monitoring.main import create_app


def test_application_starts_and_serves_health() -> None:
    # The context manager runs the application's startup and shutdown lifecycle.
    with TestClient(create_app()) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
