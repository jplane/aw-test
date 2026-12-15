import os

import pytest

PROJECTS = "/api/v1/projects"
pytestmark = pytest.mark.skipif(
    "TEST_DATABASE_URL" not in os.environ,
    reason="set TEST_DATABASE_URL to a migrated PostgreSQL test database",
)


def test_project_lifecycle_and_owner_isolation(client, issue_token):
    owner = {"Authorization": f"Bearer {issue_token()}"}
    other = {"Authorization": f"Bearer {issue_token()}"}

    assert client.get("/health/live").status_code == 200
    assert client.get("/health/ready").status_code == 200
    assert client.post(PROJECTS, headers=owner, json={"name": "  "}).status_code == 422
    assert (
        client.post(
            PROJECTS,
            headers=owner,
            json={"name": "Private", "owner_object_id": "spoof"},
        ).status_code
        == 422
    )

    created = client.post(PROJECTS, headers=owner, json={"name": " Private "})
    assert created.status_code == 201
    project = created.json()
    assert project["name"] == "Private"
    assert "owner_object_id" not in project
    url = f"{PROJECTS}/{project['id']}"

    try:
        assert client.get(PROJECTS, headers=other).json() == []
        assert client.get(url, headers=other).status_code == 404
        assert (
            client.put(url, headers=other, json={"name": "Changed"}).status_code == 404
        )
        assert client.delete(url, headers=other).status_code == 404
        assert client.get(url, headers=owner).json() == project
        assert client.get(PROJECTS, headers=owner).json() == [project]
        assert client.get(f"{PROJECTS}?limit=101", headers=owner).status_code == 422

        updated = client.put(
            url, headers=owner, json={"name": "Renamed", "description": "Notes"}
        )
        assert updated.status_code == 200
        assert client.get(url, headers=owner).json()["description"] == "Notes"
    finally:
        assert client.delete(url, headers=owner).status_code == 204
    assert client.get(url, headers=owner).status_code == 404
