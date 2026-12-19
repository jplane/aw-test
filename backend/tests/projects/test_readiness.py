from fastapi.testclient import TestClient

from app.main import create_app

UNREACHABLE_DATABASE_URL = "postgresql+psycopg://127.0.0.1:1/unused"


def test_readiness_is_503_when_database_is_unreachable(settings):
    app = create_app(
        settings.model_copy(update={"database_url": UNREACHABLE_DATABASE_URL})
    )

    with TestClient(app) as client:
        ready = client.get("/health/ready")
        assert ready.status_code == 503
        assert ready.json() == {"detail": "Database unavailable"}
        assert client.get("/health/live").status_code == 200
