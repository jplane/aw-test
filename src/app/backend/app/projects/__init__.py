from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import Query
from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator
from sqlalchemy.sql import ColumnElement

from ..project_model import Project

ProjectLimit = Annotated[int, Query(ge=1, le=100)]
ProjectOffset = Annotated[int, Query(ge=0, le=2_147_483_647)]


class ProjectFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
    ]
    description: Annotated[str, StringConstraints(max_length=4000)] | None = None


class ProjectInput(ProjectFields):
    # Normalization applies only to writes. ProjectOutput must not inherit it,
    # so previously stored descriptions are returned unchanged.
    @field_validator("description", mode="after")
    @classmethod
    def normalize_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class ProjectOutput(ProjectFields):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class ProjectListOptions:
    limit: int
    offset: int


def project_list_filters(
    _options: ProjectListOptions,
) -> tuple[ColumnElement[bool], ...]:
    return ()


def project_order(
    _options: ProjectListOptions,
) -> tuple[ColumnElement[datetime], ColumnElement[UUID]]:
    return Project.created_at.desc(), Project.id.desc()
