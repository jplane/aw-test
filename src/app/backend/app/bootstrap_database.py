"""Create least-privilege managed-identity roles from an in-network admin Job."""

import os
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text

from .config import DatabaseSettings
from .db import create_database_engine


@dataclass(frozen=True)
class Principal:
    name: str
    object_id: str


def revoke_migration_metadata(connection, runtime_name):
    if connection.exec_driver_sql(
        "SELECT to_regclass('public.alembic_version')"
    ).scalar():
        role = connection.dialect.identifier_preparer.quote(runtime_name)
        connection.exec_driver_sql(
            f"REVOKE ALL PRIVILEGES ON TABLE public.alembic_version FROM {role}"
        )


def grant_runtime_access(connection, runtime_name, migration_name):
    quote = connection.dialect.identifier_preparer.quote
    runtime, migration = quote(runtime_name), quote(migration_name)
    database = quote(connection.engine.url.database)
    connection.exec_driver_sql(f"GRANT {migration} TO CURRENT_USER")
    connection.exec_driver_sql(f"REVOKE CREATE ON DATABASE {database} FROM PUBLIC")
    connection.exec_driver_sql(f"GRANT CREATE ON DATABASE {database} TO {migration}")
    connection.exec_driver_sql(f"ALTER SCHEMA public OWNER TO {migration}")
    connection.exec_driver_sql("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
    connection.exec_driver_sql(f"GRANT USAGE ON SCHEMA public TO {runtime}")
    connection.exec_driver_sql(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {runtime}"
    )
    connection.exec_driver_sql(
        f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {runtime}"
    )
    connection.exec_driver_sql(
        f"ALTER DEFAULT PRIVILEGES FOR ROLE {migration} IN SCHEMA public "
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {runtime}"
    )
    connection.exec_driver_sql(
        f"ALTER DEFAULT PRIVILEGES FOR ROLE {migration} IN SCHEMA public "
        f"GRANT USAGE, SELECT ON SEQUENCES TO {runtime}"
    )
    revoke_migration_metadata(connection, runtime_name)


def bootstrap():
    runtime = Principal(
        os.environ["DATABASE_RUNTIME_NAME"],
        str(UUID(os.environ["DATABASE_RUNTIME_OID"])),
    )
    migration = Principal(
        os.environ["DATABASE_MIGRATION_NAME"],
        str(UUID(os.environ["DATABASE_MIGRATION_OID"])),
    )
    if runtime.name == migration.name or runtime.object_id == migration.object_id:
        raise ValueError("Runtime and migration principals must be distinct")
    settings = DatabaseSettings()
    engine = create_database_engine(settings, isolation_level="AUTOCOMMIT")
    quote = engine.dialect.identifier_preparer.quote
    try:
        with engine.connect() as connection:
            for principal in (runtime, migration):
                if not connection.execute(
                    text("SELECT 1 FROM pg_roles WHERE rolname=:name"),
                    {"name": principal.name},
                ).scalar():
                    connection.execute(
                        text(
                            "SELECT * FROM pgaadauth_create_principal_with_oid(:name,:oid,'service',false,false)"
                        ),
                        {"name": principal.name, "oid": principal.object_id},
                    )
            connection.exec_driver_sql(
                f"GRANT CONNECT ON DATABASE enterprise TO {quote(runtime.name)}, {quote(migration.name)}"
            )
        app_settings = settings.model_copy(
            update={
                "database_url": str(
                    engine.url.set(database="enterprise").render_as_string(
                        hide_password=False
                    )
                )
            }
        )
        app_engine = create_database_engine(app_settings, isolation_level="AUTOCOMMIT")
        try:
            with app_engine.connect() as connection:
                grant_runtime_access(connection, runtime.name, migration.name)
        finally:
            app_engine.dispose()
    finally:
        engine.dispose()


if __name__ == "__main__":
    bootstrap()
