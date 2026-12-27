import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete

from app.project_model import Project

PROJECTS = "/api/v1/projects"
pytestmark = pytest.mark.skipif(
    "TEST_DATABASE_URL" not in os.environ,
    reason="set TEST_DATABASE_URL to a migrated PostgreSQL test database",
)


def test_project_lifecycle(client, issue_token):
    owner = {"Authorization": f"Bearer {issue_token()}"}

    assert client.get("/health/live").status_code == 200
    assert client.get("/health/ready").status_code == 200
    assert client.post(PROJECTS, headers=owner, json={"name": "  "}).status_code == 422
    created = client.post(PROJECTS, headers=owner, json={"name": " Private "})
    assert created.status_code == 201
    project = created.json()
    assert project["name"] == "Private"
    url = f"{PROJECTS}/{project['id']}"

    try:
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


def test_project_listing_pages_newest_first(client, issue_token, settings):
    owner_id = uuid4()
    owner = {"Authorization": f"Bearer {issue_token(oid=str(owner_id))}"}
    # Insert the lower id first so insertion order cannot mask a missing id tie-break.
    low_id, high_id = sorted([uuid4(), uuid4()])
    newest_id = uuid4()
    shared = datetime(2024, 1, 1, tzinfo=UTC)
    with client.app.state.session_factory() as session:
        for project_id, name, created_at in [
            (low_id, "Tied low", shared),
            (high_id, "Tied high", shared),
            (newest_id, "Newest", shared + timedelta(days=1)),
        ]:
            session.add(
                Project(
                    id=project_id,
                    owner_tenant_id=settings.entra_tenant_id,
                    owner_object_id=owner_id,
                    name=name,
                    created_at=created_at,
                )
            )
        session.commit()

    def listed_ids(query=""):
        response = client.get(f"{PROJECTS}{query}", headers=owner)
        assert response.status_code == 200
        return [project["id"] for project in response.json()]

    try:
        assert listed_ids() == [str(newest_id), str(high_id), str(low_id)]
        assert listed_ids("?limit=2") == [str(newest_id), str(high_id)]
        assert listed_ids("?offset=2&limit=2") == [str(low_id)]
    finally:
        with client.app.state.session_factory() as session:
            session.execute(delete(Project).where(Project.owner_object_id == owner_id))
            session.commit()


def test_project_listing_link_headers(client, issue_token, settings):
    owner_id = uuid4()
    owner = {"Authorization": f"Bearer {issue_token(oid=str(owner_id))}"}
    other = {"Authorization": f"Bearer {issue_token()}"}
    with client.app.state.session_factory() as session:
        for index in range(5):
            session.add(
                Project(
                    owner_tenant_id=settings.entra_tenant_id,
                    owner_object_id=owner_id,
                    name=f"Page {index}",
                    created_at=datetime(2024, 1, 1, tzinfo=UTC) + timedelta(days=index),
                )
            )
        session.commit()

    def links(query, headers=owner):
        response = client.get(f"{PROJECTS}{query}", headers=headers)
        assert response.status_code == 200
        return response.headers.get("link", "")

    try:
        first = links("?limit=2")
        assert first == f'<{PROJECTS}?limit=2&offset=2>; rel="next"'
        middle = links("?limit=2&offset=2")
        assert middle == (
            f'<{PROJECTS}?limit=2&offset=0>; rel="prev", '
            f'<{PROJECTS}?limit=2&offset=4>; rel="next"'
        )
        last = links("?limit=2&offset=4")
        assert last == f'<{PROJECTS}?limit=2&offset=2>; rel="prev"'
        assert (
            links("?limit=2&offset=6") == f'<{PROJECTS}?limit=2&offset=4>; rel="prev"'
        )
        assert links("?limit=2&offset=7") == ""
        assert links("?limit=2&offset=2147483647") == ""
        assert links("?limit=2&offset=1") == (
            f'<{PROJECTS}?limit=2&offset=0>; rel="prev", '
            f'<{PROJECTS}?limit=2&offset=3>; rel="next"'
        )
        assert links("?limit=5") == ""
        # Another account's projects never make a page look non-empty.
        assert links("?limit=2&offset=0", headers=other) == ""
        assert links("?limit=2&offset=1", headers=other) == ""
    finally:
        with client.app.state.session_factory() as session:
            session.execute(delete(Project).where(Project.owner_object_id == owner_id))
            session.commit()


def test_search_sort_and_pagination_are_scoped_to_owner(client, issue_token, settings):
    owner_id, other_id = uuid4(), uuid4()
    owner = {"Authorization": f"Bearer {issue_token(oid=str(owner_id))}"}
    low, high = sorted([uuid4(), uuid4()])
    timestamp = datetime(2024, 1, 1, tzinfo=UTC)
    with client.app.state.session_factory() as session:
        for project_id, project_owner, name, description, updated in [
            (low, owner_id, "Alpha", "Find 100%", timestamp),
            (high, owner_id, "Alpha", "Find 100%", timestamp),
            (uuid4(), owner_id, "Zebra", "Find it", timestamp + timedelta(days=1)),
            (uuid4(), other_id, "Hidden", "Find 100%", timestamp),
            (uuid4(), owner_id, "Other", "Find 100x", timestamp + timedelta(hours=1)),
        ]:
            session.add(
                Project(
                    id=project_id,
                    owner_tenant_id=settings.entra_tenant_id,
                    owner_object_id=project_owner,
                    name=name,
                    description=description,
                    created_at=timestamp,
                    updated_at=updated,
                )
            )
        session.commit()
    try:
        first = client.get(
            PROJECTS,
            headers=owner,
            params={"search": "find 100%", "sort": "name", "limit": 1},
        )
        assert first.status_code == 200
        assert [p["id"] for p in first.json()] == [str(low)]
        assert 'search=find+100%25&sort=name>; rel="next"' in first.headers["link"]
        second = client.get(
            PROJECTS,
            headers=owner,
            params={"search": "find 100%", "sort": "name", "limit": 1, "offset": 1},
        )
        assert [p["id"] for p in second.json()] == [str(high)]
        assert 'search=find+100%25&sort=name>; rel="prev"' in second.headers["link"]
        updated = client.get(
            PROJECTS, headers=owner, params={"search": "find", "sort": "updated"}
        )
        assert [p["name"] for p in updated.json()] == [
            "Zebra",
            "Other",
            "Alpha",
            "Alpha",
        ]
        assert [p["id"] for p in updated.json()][-2:] == [str(high), str(low)]
        assert (
            client.get(PROJECTS, headers=owner, params={"search": "zEbRa"}).json()[0][
                "name"
            ]
            == "Zebra"
        )
        assert (
            client.get(PROJECTS, headers=owner, params={"sort": "invalid"}).status_code
            == 422
        )
        assert (
            client.get(
                PROJECTS, headers=owner, params={"search": "x" * 121}
            ).status_code
            == 422
        )
    finally:
        with client.app.state.session_factory() as session:
            session.execute(
                delete(Project).where(Project.owner_object_id.in_([owner_id, other_id]))
            )
            session.commit()
