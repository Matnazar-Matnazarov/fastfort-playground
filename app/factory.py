"""Application factory.

`create_app()` builds a fully wired FastAPI application: its own engine and
session factory, the REST routes, and a FastFort admin sharing that session
factory. `app.main` calls it once for uvicorn; the tests call it per test.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastfort import __version__ as fastfort_version

from app import __version__
from app.admin import build_fort, sync_admin_user
from app.api import health_router, records_router
from app.core.config import Settings, get_settings
from app.core.database import create_engine, create_session_factory

__all__ = ["create_app"]

logger = logging.getLogger("app")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    engine = create_engine(settings)
    session_factory = create_session_factory(engine)
    fort = build_fort(settings, session_factory)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        try:
            result = await sync_admin_user(settings, session_factory, fort)
            app.state.admin_sync = result
        except Exception:
            # Most likely the migrations have not been run yet. The API still
            # starts, and /health/ready tells the platform what is wrong.
            logger.exception("Could not create or update the admin account at start-up.")
            app.state.admin_sync = None
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        description=(
            "A FastAPI demonstration of FastFort's admin and authentication on PostgreSQL. "
            "The admin lives at [/admin](/admin)."
        ),
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.fort = fort

    @app.get("/", tags=["meta"], summary="Service overview")
    async def index() -> dict[str, object]:
        return {
            "name": settings.app_name,
            "version": __version__,
            "fastfort_version": fastfort_version,
            "environment": settings.app_env,
            "links": {
                "docs": "/docs",
                "openapi": "/openapi.json",
                "health": "/health",
                "readiness": "/health/ready",
                "records": "/api/v1/records",
                "admin": "/admin/",
            },
        }

    app.include_router(health_router)
    app.include_router(records_router)
    fort.mount(app)
    return app
