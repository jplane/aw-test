from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.bootstrap_database import bootstrap, grant_runtime_access
from app.config import DatabaseSettings
from app.db import create_database_engine


def managed(**changes):
    return DatabaseSettings(
        **{
            "database_url": "postgresql+psycopg://api@sample.postgres.database.azure.com/enterprise",
            "database_auth_mode": "managed-identity",
            **changes,
        }
    )


def test_managed_identity_refreshes_token_for_each_new_connection():
    with patch("app.db.ManagedIdentityCredential") as factory:
        credential = factory.return_value
        credential.get_token.side_effect = [
            SimpleNamespace(token="first-token"),
            SimpleNamespace(token="renewed-token"),
        ]
        engine = create_database_engine(managed())
        listener = list(engine.dialect.dispatch.do_connect)[0]
        for expected in ("first-token", "renewed-token"):
            params = {}
            listener(None, None, [], params)
            assert params == {"password": expected}
        assert engine.url.query == {
            "sslmode": "verify-full",
            "sslrootcert": "system",
        }
        engine.dispose()
        credential.close.assert_called_once()


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://api:secret@sample.postgres.database.azure.com/db",
        "postgresql+psycopg://api@localhost/db",
        "postgresql+psycopg://api@sample.postgres.database.azure.com/db?host=other",
        "postgresql+psycopg://sample.postgres.database.azure.com/db",
        "sqlite:///local.db",
    ],
)
def test_managed_identity_rejects_ambiguous_or_credential_bearing_urls(url):
    with pytest.raises(ValueError, match="password-free"):
        create_database_engine(managed(database_url=url))


def test_local_database_does_not_acquire_azure_credentials():
    with patch("app.db.ManagedIdentityCredential", Mock()) as credential:
        engine = create_database_engine(
            DatabaseSettings(database_url="sqlite:///:memory:")
        )
        with engine.connect() as connection:
            assert connection.exec_driver_sql("select 1").scalar() == 1
        engine.dispose()
        credential.assert_not_called()


@pytest.mark.parametrize("same_name", [True, False])
def test_bootstrap_rejects_shared_runtime_and_migration_authority(
    monkeypatch, same_name
):
    identity = str(uuid4())
    monkeypatch.setenv("DATABASE_RUNTIME_NAME", "runtime")
    monkeypatch.setenv("DATABASE_RUNTIME_OID", identity)
    monkeypatch.setenv(
        "DATABASE_MIGRATION_NAME", "runtime" if same_name else "migration"
    )
    monkeypatch.setenv(
        "DATABASE_MIGRATION_OID", str(uuid4()) if same_name else identity
    )
    with patch("app.bootstrap_database.create_database_engine") as engine:
        with pytest.raises(ValueError, match="must be distinct"):
            bootstrap()
        engine.assert_not_called()


def test_runtime_has_application_dml_but_no_schema_or_migration_metadata_access(
    settings,
):
    engine = create_database_engine(settings)
    suffix = uuid4().hex[:12]
    runtime, migration = "test-runtime-" + suffix, "test-migration-" + suffix
    administrator = "test-bootstrap-" + suffix
    table, future = "test_existing_" + suffix, "test_future_" + suffix
    quote = engine.dialect.identifier_preparer.quote
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                connection.exec_driver_sql(
                    f"CREATE ROLE {quote(administrator)} NOLOGIN CREATEROLE CREATEDB"
                )
                connection.exec_driver_sql(
                    f"ALTER DATABASE {quote(engine.url.database)} OWNER TO {quote(administrator)}"
                )
                connection.exec_driver_sql(
                    "CREATE TABLE IF NOT EXISTS public.alembic_version (version_num varchar(32) PRIMARY KEY)"
                )
                connection.exec_driver_sql(f"CREATE TABLE public.{table} (id integer)")
                connection.exec_driver_sql(
                    f"ALTER SCHEMA public OWNER TO {quote(administrator)}"
                )
                tables = (
                    connection.exec_driver_sql(
                        "SELECT tablename FROM pg_tables WHERE schemaname='public'"
                    )
                    .scalars()
                    .all()
                )
                for name in tables:
                    connection.exec_driver_sql(
                        f"ALTER TABLE public.{quote(name)} OWNER TO {quote(administrator)}"
                    )
                connection.exec_driver_sql(f"SET LOCAL ROLE {quote(administrator)}")
                for role in (runtime, migration):
                    connection.exec_driver_sql(f"CREATE ROLE {quote(role)} NOLOGIN")
                grant_runtime_access(connection, runtime, migration)
                connection.exec_driver_sql(f"SET LOCAL ROLE {quote(migration)}")
                connection.exec_driver_sql(f"CREATE TABLE public.{future} (id integer)")
                connection.exec_driver_sql("RESET ROLE")
                for name in (table, future):
                    for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                        assert connection.execute(
                            text(
                                "SELECT has_table_privilege(:role, :table, :privilege)"
                            ),
                            {
                                "role": runtime,
                                "table": "public." + name,
                                "privilege": privilege,
                            },
                        ).scalar()
                assert not connection.execute(
                    text(
                        "SELECT has_table_privilege(:role, 'public.alembic_version', 'SELECT,INSERT,UPDATE,DELETE')"
                    ),
                    {"role": runtime},
                ).scalar()
                assert not connection.execute(
                    text("SELECT has_schema_privilege(:role, 'public', 'CREATE')"),
                    {"role": runtime},
                ).scalar()
                assert connection.execute(
                    text("SELECT has_schema_privilege(:role, 'public', 'CREATE')"),
                    {"role": migration},
                ).scalar()
                assert not connection.execute(
                    text(
                        "SELECT has_database_privilege(:role, current_database(), 'CREATE')"
                    ),
                    {"role": runtime},
                ).scalar()
            finally:
                transaction.rollback()
    finally:
        engine.dispose()
