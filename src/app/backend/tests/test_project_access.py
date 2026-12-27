import os
from uuid import uuid4

import pytest
from sqlalchemy import delete

from app.project_model import Project

PROJECTS = "/api/v1/projects"


@pytest.mark.parametrize(
    ("method", "single"),
    [("GET", False), ("POST", False), ("GET", True), ("PUT", True), ("DELETE", True)],
)
def test_project_routes_require_authentication(client, method, single):
    url = f"{PROJECTS}/{uuid4()}" if single else PROJECTS
    body = {"json": {"name": "Project"}} if method in {"POST", "PUT"} else {}
    assert client.request(method, url, **body).status_code == 401


@pytest.mark.skipif(
    "TEST_DATABASE_URL" not in os.environ,
    reason="set TEST_DATABASE_URL to a migrated PostgreSQL test database",
)
@pytest.mark.parametrize(
    "foreign_tenant", [False, True], ids=["other-owner", "other-tenant"]
)
def test_project_owner_isolation(client, issue_token, settings, foreign_tenant):
    caller_id = uuid4()
    owner_id = caller_id if foreign_tenant else uuid4()
    headers = {"Authorization": f"Bearer {issue_token(oid=str(caller_id))}"}
    project_id = uuid4()
    with client.app.state.session_factory() as session:
        session.add(
            Project(
                id=project_id,
                owner_tenant_id=uuid4() if foreign_tenant else settings.entra_tenant_id,
                owner_object_id=owner_id,
                name="Private",
            )
        )
        session.commit()

    url = f"{PROJECTS}/{project_id}"
    try:
        assert client.get(PROJECTS, headers=headers).json() == []
        assert client.get(url, headers=headers).status_code == 404
        assert (
            client.put(url, headers=headers, json={"name": "Changed"}).status_code
            == 404
        )
        assert client.delete(url, headers=headers).status_code == 404
        if not foreign_tenant:
            owner = {"Authorization": f"Bearer {issue_token(oid=str(owner_id))}"}
            response = client.get(url, headers=owner)
            assert response.status_code == 200
            assert response.json()["name"] == "Private"
            assert {"owner_object_id", "owner_tenant_id"}.isdisjoint(response.json())
    finally:
        with client.app.state.session_factory() as session:
            project = session.get(Project, project_id)
            if project is not None:
                session.delete(project)
                session.commit()


def test_project_creation_rejects_spoofed_ownership(client, issue_token):
    headers = {"Authorization": f"Bearer {issue_token()}"}
    for field in ("owner_object_id", "owner_tenant_id"):
        response = client.post(
            PROJECTS, headers=headers, json={"name": "Private", field: str(uuid4())}
        )
        assert response.status_code == 422


@pytest.mark.skipif(
    "TEST_DATABASE_URL" not in os.environ,
    reason="set TEST_DATABASE_URL to a migrated PostgreSQL test database",
)
@pytest.mark.parametrize(
    "foreign_tenant", [False, True], ids=["other-owner", "other-tenant"]
)
def test_paginated_listing_never_includes_other_owners(
    client, issue_token, settings, foreign_tenant, monkeypatch
):
    caller_id, other_id = uuid4(), uuid4()
    headers = {"Authorization": f"Bearer {issue_token(oid=str(caller_id))}"}
    ids = [uuid4() for _ in range(3)]
    with client.app.state.session_factory() as session:
        for project_id, tenant, owner, name in [
            (ids[0], settings.entra_tenant_id, caller_id, "Own one"),
            (ids[1], settings.entra_tenant_id, caller_id, "Own two"),
            (
                ids[2],
                uuid4() if foreign_tenant else settings.entra_tenant_id,
                caller_id if foreign_tenant else other_id,
                "Foreign",
            ),
        ]:
            session.add(
                Project(
                    id=project_id,
                    owner_tenant_id=tenant,
                    owner_object_id=owner,
                    name=name,
                )
            )
        session.commit()
    try:
        pages = [
            client.get(f"{PROJECTS}?limit=1&offset={offset}", headers=headers)
            for offset in range(3)
        ]
        assert all(response.status_code == 200 for response in pages)
        assert {project["id"] for response in pages for project in response.json()} == {
            str(ids[0]),
            str(ids[1]),
        }
        assert pages[2].json() == []

        seen_options = []

        def feature_filters(options):
            seen_options.append(options)
            return (Project.name.in_(["Own one", "Foreign"]),)

        monkeypatch.setattr("app.project_routes.project_list_filters", feature_filters)
        filtered = client.get(f"{PROJECTS}?limit=2&offset=0", headers=headers)
        assert filtered.status_code == 200
        assert [project["id"] for project in filtered.json()] == [str(ids[0])]
        assert (seen_options[0].limit, seen_options[0].offset) == (2, 0)
    finally:
        with client.app.state.session_factory() as session:
            session.execute(delete(Project).where(Project.id.in_(ids)))
            session.commit()
