import os

from alembic import context
from sqlalchemy import pool

from app.bootstrap_database import revoke_migration_metadata
from app.config import DatabaseSettings
from app.db import create_database_engine
from app.project_model import Base

settings = DatabaseSettings()
database_url = settings.database_url
runtime_name = os.getenv("DATABASE_RUNTIME_NAME")
if settings.database_auth_mode == "managed-identity" and not runtime_name:
    raise ValueError("Managed-identity migrations require the runtime database role")

if context.is_offline_mode():
    context.configure(
        url=database_url, target_metadata=Base.metadata, literal_binds=True
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_database_engine(settings, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
            if settings.database_auth_mode == "managed-identity":
                revoke_migration_metadata(connection, runtime_name)
    engine.dispose()
