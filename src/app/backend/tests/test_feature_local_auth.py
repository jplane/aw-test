import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import Settings
from app.main import create_app
from app.project_model import Project


def local_settings(database_url="postgresql+psycopg://localhost/unused"):
    return Settings(
        _env_file=None,
        database_url=database_url,
        auth_mode="local",
        entra_tenant_id="unused",
        entra_api_client_id="unused",
    )


def test_local_mode_uses_one_identity_without_entra():
    with TestClient(create_app(local_settings())) as client:
        first = client.get("/api/v1/me")
        second = client.get("/api/v1/me")
        assert first.status_code == second.status_code == 200
        assert first.json() == second.json()
        assert client.app.state.verifier is None
        mode = client.get("/api/v1/auth-mode")
        assert mode.json() == {"auth_mode": "local"}
        assert mode.headers["Cache-Control"] == "no-store"
        for header in ("Bearer arbitrary", "Basic arbitrary", ""):
            assert (
                client.get(
                    "/api/v1/projects", headers={"Authorization": header}
                ).status_code
                == 409
            )


def test_entra_mode_is_publicly_discoverable_without_token(client):
    response = client.get("/api/v1/auth-mode")
    assert response.status_code == 200
    assert response.json() == {"auth_mode": "entra"}
    assert response.headers["Cache-Control"] == "no-store"


def test_default_and_invalid_modes_fail_closed_without_entra(monkeypatch):
    for name in ("AUTH_MODE", "ENTRA_TENANT_ID", "ENTRA_API_CLIENT_ID"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_url="postgresql+psycopg://localhost/unused")
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            database_url="postgresql+psycopg://localhost/unused",
            auth_mode="LOCAL",
        )


@pytest.mark.skipif(
    "TEST_DATABASE_URL" not in os.environ,
    reason="set TEST_DATABASE_URL to a migrated PostgreSQL test database",
)
def test_local_projects_use_fixed_owner_and_keep_other_owners_isolated():
    app = create_app(local_settings(os.environ["TEST_DATABASE_URL"]))
    foreign_id = uuid4()
    with app.state.session_factory() as session:
        session.add(
            Project(
                id=foreign_id,
                owner_tenant_id=uuid4(),
                owner_object_id=uuid4(),
                name="Other owner",
            )
        )
        session.commit()
    try:
        with TestClient(app) as client:
            created = client.post("/api/v1/projects", json={"name": "Local project"})
            assert created.status_code == 201
            project_id = created.json()["id"]
            try:
                listing = client.get("/api/v1/projects").json()
                assert project_id in {project["id"] for project in listing}
                assert str(foreign_id) not in {project["id"] for project in listing}
                assert client.get(f"/api/v1/projects/{foreign_id}").status_code == 404
                assert (
                    client.put(
                        f"/api/v1/projects/{foreign_id}", json={"name": "Changed"}
                    ).status_code
                    == 404
                )
                assert (
                    client.delete(f"/api/v1/projects/{foreign_id}").status_code == 404
                )
                assert client.get(f"/api/v1/projects/{project_id}").status_code == 200
                assert (
                    client.put(
                        f"/api/v1/projects/{project_id}", json={"name": "Updated"}
                    ).status_code
                    == 200
                )
            finally:
                assert (
                    client.delete(f"/api/v1/projects/{project_id}").status_code == 204
                )
    finally:
        with app.state.session_factory() as session:
            foreign = session.get(Project, foreign_id)
            if foreign is not None:
                session.delete(foreign)
                session.commit()
