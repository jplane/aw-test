import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from .auth import CurrentIdentity, Identity, TokenVerifier
from .config import Settings
from .db import DbSession, create_database_engine
from .project_routes import router
from .telemetry import Telemetry

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    engine = create_database_engine(settings, pool_pre_ping=True)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if app.state.telemetry is not None:
                app.state.telemetry.shutdown()
            engine.dispose()

    app = FastAPI(title="Enterprise API", lifespan=lifespan)
    app.state.session_factory = sessionmaker(engine, expire_on_commit=False)
    app.state.auth_mode = settings.auth_mode
    app.state.verifier = (
        TokenVerifier(settings) if settings.auth_mode == "entra" else None
    )
    if settings.auth_mode == "local":
        logger.warning(
            "Local authentication mode is enabled; API requests are unauthenticated."
        )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )
    app.include_router(router, prefix="/api/v1")

    @app.get("/api/v1/auth-mode")
    def auth_mode(response: Response) -> dict[str, str]:
        response.headers["Cache-Control"] = "no-store"
        return {"auth_mode": app.state.auth_mode}

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    def ready(session: DbSession) -> dict[str, str]:
        try:
            session.execute(text("SELECT 1"))
        except SQLAlchemyError as exc:
            logger.warning("Database readiness probe failed", exc_info=True)
            if app.state.telemetry is not None:
                app.state.telemetry.readiness_failed()
            raise HTTPException(503, "Database unavailable") from exc
        return {"status": "ok"}

    @app.get("/api/v1/me")
    def me(identity: CurrentIdentity) -> Identity:
        return identity

    app.state.telemetry = Telemetry(app, settings) if settings.otel_enabled else None
    return app
