from collections.abc import Iterator
from typing import Annotated

from azure.identity import ManagedIdentityCredential
from fastapi import Depends, Request
from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import DatabaseSettings


def create_database_engine(settings: DatabaseSettings, **options):
    if settings.database_auth_mode == "password":
        return create_engine(settings.database_url, **options)
    url = make_url(settings.database_url)
    if (
        url.drivername != "postgresql+psycopg"
        or not url.host
        or not url.host.endswith(".postgres.database.azure.com")
        or not url.username
        or url.password is not None
        or set(url.query) - {"sslmode", "sslrootcert"}
    ):
        raise ValueError(
            "Managed identity requires a password-free Azure PostgreSQL URL"
        )
    credential = ManagedIdentityCredential(
        client_id=(
            str(settings.database_managed_identity_client_id)
            if settings.database_managed_identity_client_id
            else None
        )
    )
    engine = create_engine(
        url.update_query_dict({"sslmode": "verify-full", "sslrootcert": "system"}),
        **options,
    )

    @event.listens_for(engine, "do_connect")
    def authenticate(dialect, connection_record, args, params):
        params["password"] = credential.get_token(
            "https://ossrdbms-aad.database.windows.net/.default"
        ).token

    @event.listens_for(engine, "engine_disposed")
    def close_credential(disposed):
        credential.close()

    return engine


class Base(DeclarativeBase):
    pass


def get_session(request: Request) -> Iterator[Session]:
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        yield session


DbSession = Annotated[Session, Depends(get_session)]
