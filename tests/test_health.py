"""Start-up, service metadata and health checks."""

from __future__ import annotations

import importlib
import sys

import httpx
import pytest
from fastfort import __version__ as fastfort_version

from app import __version__
from tests.conftest import make_settings, start_app, stop_app


async def test_index_describes_the_service(client: httpx.AsyncClient) -> None:
    response = await client.get("/")
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "FastFort Playground"
    assert body["version"] == __version__
    assert body["fastfort_version"] == fastfort_version
    assert body["links"]["admin"] == "/admin/"
    assert body["links"]["docs"] == "/docs"


async def test_health_reports_ok(client: httpx.AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "FastFort Playground",
        "version": __version__,
        "environment": "test",
    }


async def test_readiness_checks_database_and_migrations(client: httpx.AsyncClient) -> None:
    response = await client.get("/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["checks"]["database"] == {"status": "ok"}
    assert body["checks"]["migrations"] == {"status": "ok", "revision": "0001"}


async def test_readiness_is_503_when_database_is_unreachable() -> None:
    # Port 1 on localhost: nothing listens there, so the connection is refused.
    settings = make_settings("postgresql://nobody:nothing@127.0.0.1:1/missing")
    _app, client, lifespan = await start_app(settings)
    try:
        assert (await client.get("/health")).status_code == 200  # liveness unaffected
        response = await client.get("/health/ready")
        assert response.status_code == 503
        body = response.json()
        assert body["status"] == "unavailable"
        assert body["checks"]["database"]["status"] == "error"
    finally:
        await stop_app(client, lifespan)


async def test_readiness_is_503_when_schema_is_not_migrated(make_temp_database) -> None:
    db = make_temp_database()
    await db.acreate()  # exists, but `alembic upgrade` never ran against it
    _app, client, lifespan = await start_app(make_settings(db.url))
    try:
        response = await client.get("/health/ready")
        assert response.status_code == 503
        checks = response.json()["checks"]
        assert checks["database"] == {"status": "ok"}
        assert checks["migrations"]["status"] == "error"
    finally:
        await stop_app(client, lifespan)


async def test_openapi_and_docs_are_served(client: httpx.AsyncClient) -> None:
    docs = await client.get("/docs")
    assert docs.status_code == 200
    assert "swagger" in docs.text.lower()

    schema = (await client.get("/openapi.json")).json()
    paths = schema["paths"]
    assert {"/health", "/health/ready", "/api/v1/records", "/api/v1/records/{record_id}"} <= set(
        paths
    )
    assert set(paths["/api/v1/records/{record_id}"]) == {"get", "patch", "delete"}


def test_module_level_app_starts_from_environment(
    monkeypatch: pytest.MonkeyPatch, settings
) -> None:
    """`uvicorn app.main:app` builds the app purely from environment variables."""
    from app.core.config import get_settings

    monkeypatch.setenv("DATABASE_URL", settings.database_url)
    monkeypatch.setenv("SECRET_KEY", settings.secret_key.get_secret_value())
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("ADMIN_USERNAME", "env-admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "env-admin-password-123")
    monkeypatch.chdir("/")  # make sure no local .env file is picked up
    get_settings.cache_clear()
    sys.modules.pop("app.main", None)
    try:
        main = importlib.import_module("app.main")
        assert main.app.state.settings.app_env == "production"
        assert main.app.state.settings.database_url.startswith("postgresql+asyncpg://")
        # Production marks the admin session cookie Secure.
        assert main.app.state.fort.settings.security.cookie_secure is True
        assert "/health" in main.app.openapi()["paths"]
    finally:
        sys.modules.pop("app.main", None)
        get_settings.cache_clear()


def test_missing_secret_key_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    from pydantic import ValidationError

    from app.core.config import Settings

    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(ValidationError, match="secret_key"):
        Settings(_env_file=None, database_url="postgresql://u:p@h/db")  # type: ignore[call-arg]
