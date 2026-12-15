from datetime import datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import DateTime, Index, String, Text, delete, func, select, update
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import ColumnElement, Select

from .auth import CurrentIdentity, Identity
from .db import Base, DbSession

router = APIRouter(prefix="/projects", tags=["projects"])


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (Index("ix_projects_owner", "owner_tenant_id", "owner_object_id"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_tenant_id: Mapped[UUID]
    owner_object_id: Mapped[UUID]
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ProjectInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
    ]
    description: Annotated[str, StringConstraints(max_length=4000)] | None = None


class ProjectOutput(ProjectInput):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    created_at: datetime
    updated_at: datetime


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
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
) -> list[Project]:
    query = for_owner(owner).order_by(Project.created_at.desc(), Project.id.desc())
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


@router.get("/count")
def count_projects(owner: CurrentIdentity, session: DbSession) -> dict[str, int]:
    return {"count": session.scalar(select(func.count()).select_from(Project)) or 0}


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
