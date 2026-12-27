from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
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
    ProjectSearch,
    ProjectSort,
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


MAX_OFFSET = 2_147_483_647


def page_link(
    path: str, limit: int, offset: int, rel: str, search: str, sort: ProjectSort
) -> str:
    # Relative to the request path only; the Host header is never reflected.
    params: dict[str, str | int] = {"limit": limit, "offset": offset}
    if search:
        params["search"] = search
    if sort != "created":
        params["sort"] = sort
    return f'<{path}?{urlencode(params)}>; rel="{rel}"'


@router.get("", response_model=list[ProjectOutput])
def list_projects(
    request: Request,
    response: Response,
    owner: CurrentIdentity,
    session: DbSession,
    limit: ProjectLimit = 25,
    offset: ProjectOffset = 0,
    search: ProjectSearch = "",
    sort: ProjectSort = "created",
) -> list[Project]:
    options = ProjectListOptions(limit=limit, offset=offset, search=search, sort=sort)
    query = (
        select(Project)
        .where(*project_list_filters(options))
        .order_by(*project_order(options))
        .where(*owner_filters(owner))
    )
    # One extra row reveals whether another owned project follows this page.
    rows = list(session.scalars(query.offset(offset).limit(limit + 1)))
    projects = rows[:limit]

    links = []
    if offset > 0:
        prev_offset = max(offset - limit, 0)
        if projects or session.scalar(query.offset(prev_offset).limit(1)) is not None:
            links.append(
                page_link(request.url.path, limit, prev_offset, "prev", search, sort)
            )
    next_offset = offset + limit
    if len(rows) > limit and next_offset <= MAX_OFFSET:
        links.append(
            page_link(request.url.path, limit, next_offset, "next", search, sort)
        )
    if links:
        response.headers["Link"] = ", ".join(links)
    return projects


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
