import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.project_model import Project
from app.projects import ProjectInput, ProjectOutput

PROJECTS = "/api/v1/projects"
requires_database = pytest.mark.skipif(
    "TEST_DATABASE_URL" not in os.environ,
    reason="set TEST_DATABASE_URL to a migrated PostgreSQL test database",
)


@pytest.mark.parametrize(
    ("submitted", "expected"),
    [
        ("  Notes  ", "Notes"),
        ("\n  First line\n\n  Second line  \n", "First line\n\n  Second line"),
        ("   \n\t  ", None),
        ("", None),
        (None, None),
    ],
)
def test_input_descriptions_are_trimmed_or_nulled(submitted, expected):
    assert ProjectInput(name="Project", description=submitted).description == expected


def test_omitted_description_stays_null():
    assert ProjectInput(name="Project").description is None


def test_description_length_limit_applies_to_submitted_text():
    assert ProjectInput(name="P", description="x" * 4000).description == "x" * 4000
    with pytest.raises(ValidationError):
        ProjectInput(name="P", description="x" * 4001)


@pytest.mark.parametrize("stored", ["   ", "  Old notes \n"])
def test_stored_descriptions_are_not_normalized_on_read(stored):
    row = Project(
        id=uuid4(),
        name="Legacy",
        description=stored,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    assert ProjectOutput.model_validate(row).description == stored


@requires_database
def test_description_normalization_through_api(client, issue_token):
    owner = {"Authorization": f"Bearer {issue_token()}"}
    created = client.post(
        PROJECTS,
        headers=owner,
        json={"name": "Notes", "description": "  Line one\n\n  line two  "},
    )
    assert created.status_code == 201
    assert created.json()["description"] == "Line one\n\n  line two"
    url = f"{PROJECTS}/{created.json()['id']}"

    try:
        blank = client.put(
            url, headers=owner, json={"name": "Notes", "description": " \n\t "}
        )
        assert blank.status_code == 200
        assert blank.json()["description"] is None
        assert client.get(url, headers=owner).json()["description"] is None
    finally:
        assert client.delete(url, headers=owner).status_code == 204


@requires_database
def test_existing_descriptions_are_read_unchanged(client, issue_token, settings):
    owner_id = uuid4()
    headers = {"Authorization": f"Bearer {issue_token(oid=str(owner_id))}"}
    project_id = uuid4()
    with client.app.state.session_factory() as session:
        session.add(
            Project(
                id=project_id,
                owner_tenant_id=settings.entra_tenant_id,
                owner_object_id=owner_id,
                name="Legacy",
                description="  Stored \n",
            )
        )
        session.commit()

    url = f"{PROJECTS}/{project_id}"
    try:
        assert client.get(url, headers=headers).json()["description"] == "  Stored \n"
        listed = client.get(PROJECTS, headers=headers).json()
        assert [project["description"] for project in listed] == ["  Stored \n"]
    finally:
        assert client.delete(url, headers=headers).status_code == 204
