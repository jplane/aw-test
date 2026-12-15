from uuid import UUID

from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str


class Settings(DatabaseSettings):
    entra_tenant_id: UUID
    entra_api_client_id: UUID
    entra_scope: str = "access_as_user"
    cors_origins: list[str] = ["http://localhost:5173"]
