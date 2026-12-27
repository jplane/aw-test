from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from sqlalchemy import delete, select, update
from sqlalchemy.sql import ColumnElement, Select

from .auth import CurrentIdentity, Identity
from .db import DbSession
from .project_model import Project
from .projects import (
    ProjectInput,
    ProjectLimit,
    ProjectListOptions,
    ProjectOffset,
    ProjectOutput,
    project_list_filters,
    project_order,
)

router = APIRouter(prefix="/projects", tags=["projects"])


def owner_filters(owner: Identity) -> tuple[ColumnElement[bool], ColumnElement[bool]]:
    return (
        Project.owner_tenant_id == owner.tenant_id,
        Project.owner_object_id == owner.object_id,
    )


def for_owner(owner: Identity) -> Select[tuple[Project]]:
    return select(Project).where(*owner_filters(owner))


def require_project(project: Project | None) -> Project:
    if project is None:
        raise HTTPException(404, "Project not found")
    return project


@router.get("", response_model=list[ProjectOutput])
def list_projects(
    owner: CurrentIdentity,
    session: DbSession,
    limit: ProjectLimit = 25,
    offset: ProjectOffset = 0,
) -> list[Project]:
    options = ProjectListOptions(limit=limit, offset=offset)
    query = (
        select(Project)
        .where(*project_list_filters(options))
        .order_by(*project_order(options))
        .where(*owner_filters(owner))
    )
    return list(session.scalars(query.offset(offset).limit(limit)))


@router.post("", response_model=ProjectOutput, status_code=201)
def create_project(
    body: ProjectInput, owner: CurrentIdentity, session: DbSession
) -> Project:
    project = Project(
        owner_tenant_id=owner.tenant_id,
        owner_object_id=owner.object_id,
        name=body.name,
        description=body.description,
    )
    session.add(project)
    session.commit()
    return project


@router.get("/{project_id}", response_model=ProjectOutput)
def get_project(
    project_id: UUID, owner: CurrentIdentity, session: DbSession
) -> Project:
    return require_project(
        session.scalar(for_owner(owner).where(Project.id == project_id))
    )


@router.put("/{project_id}", response_model=ProjectOutput)
def update_project(
    project_id: UUID, body: ProjectInput, owner: CurrentIdentity, session: DbSession
) -> Project:
    statement = (
        update(Project)
        .where(*owner_filters(owner), Project.id == project_id)
        .values(name=body.name, description=body.description)
        .returning(Project)
    )
    project = require_project(session.scalar(statement))
    session.commit()
    return project


@router.delete("/{project_id}", status_code=204)
def delete_project(
    project_id: UUID, owner: CurrentIdentity, session: DbSession
) -> Response:
    statement = (
        delete(Project)
        .where(*owner_filters(owner), Project.id == project_id)
        .returning(Project.id)
    )
    if session.scalar(statement) is None:
        raise HTTPException(404, "Project not found")
    session.commit()
    return Response(status_code=204)
