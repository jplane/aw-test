from typing import Literal, Self
from uuid import UUID

from pydantic import ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str


class Settings(DatabaseSettings):
    auth_mode: Literal["entra", "local"] = "entra"
    entra_tenant_id: UUID | None = None
    entra_api_client_id: UUID | None = None
    entra_scope: str = "access_as_user"
    cors_origins: list[str] = ["http://localhost:5173"]

    @field_validator("entra_tenant_id", "entra_api_client_id", mode="before")
    @classmethod
    def empty_entra_id(cls, value, info: ValidationInfo):
        if info.data.get("auth_mode") == "local":
            return None
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def require_entra_config(self) -> Self:
        if self.auth_mode == "entra" and (
            self.entra_tenant_id is None or self.entra_api_client_id is None
        ):
            raise ValueError("Entra tenant and API client IDs are required.")
        return self
