from urllib.parse import urlsplit
from uuid import UUID

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str


class Settings(DatabaseSettings):
    entra_tenant_id: UUID
    entra_api_client_id: UUID
    entra_scope: str = "access_as_user"
    cors_origins: list[str] = ["http://localhost:5173"]
    otel_enabled: bool = False
    otel_service_name: str = "enterprise-api"
    otel_service_version: str = "0.1.0"
    otel_deployment_environment: str = "development"
    otel_exporter_otlp_endpoint: str = "http://127.0.0.1:4318"
    otel_exporter_otlp_protocol: str = "http/protobuf"
    otel_exporter_otlp_timeout: float = 2.0
    otel_traces_sampler: str = "parentbased_traceidratio"
    otel_traces_sampler_arg: float = 1.0

    @model_validator(mode="after")
    def validate_telemetry(self):
        if not self.otel_enabled:
            return self
        import re

        for value in (
            self.otel_service_name,
            self.otel_service_version,
            self.otel_deployment_environment,
        ):
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", value):
                raise ValueError(
                    "OTel service identity must contain only letters, digits, ._-"
                )
        endpoint = urlsplit(self.otel_exporter_otlp_endpoint)
        try:
            valid_port = endpoint.port is None or 1 <= endpoint.port <= 65535
        except ValueError:
            valid_port = False
        if (
            endpoint.scheme not in ("http", "https")
            or not endpoint.hostname
            or endpoint.username is not None
            or endpoint.password is not None
            or endpoint.query
            or endpoint.fragment
            or not valid_port
        ):
            raise ValueError(
                "OTEL_EXPORTER_OTLP_ENDPOINT must be an HTTP(S) URL without credentials or query"
            )
        if self.otel_exporter_otlp_protocol != "http/protobuf":
            raise ValueError("OTEL_EXPORTER_OTLP_PROTOCOL must be http/protobuf")
        if self.otel_traces_sampler != "parentbased_traceidratio":
            raise ValueError("OTEL_TRACES_SAMPLER must be parentbased_traceidratio")
        if not 0 <= self.otel_traces_sampler_arg <= 1:
            raise ValueError("OTEL_TRACES_SAMPLER_ARG must be between 0 and 1")
        if not 0 < self.otel_exporter_otlp_timeout <= 10:
            raise ValueError(
                "OTEL_EXPORTER_OTLP_TIMEOUT must be greater than 0 and at most 10 seconds"
            )
        return self
