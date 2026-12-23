"""Test fixtures backed by a real, temporary PostgreSQL database.

TEST_DATABASE_URL points at a PostgreSQL server the tests may create databases
on (default: the `docker compose up -d db` container). For each test session a
fresh database named `ffpg_test_<random>` is created, migrated with Alembic and
dropped at the end. There is no SQLite fallback: if PostgreSQL is unreachable,
the suite errors instead of passing without having tested anything.
"""

from __future__ import annotations

import asyncio
import os
import re
import secrets
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import asyncpg
import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings, normalise_database_url
from app.factory import create_app

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SERVER_URL = "postgresql://playground:playground@localhost:55432/postgres"

ADMIN_USERNAME = "playground-admin"
ADMIN_PASSWORD = "correct-horse-battery-" + secrets.token_hex(4)


def _server_url() -> str:
    return os.environ.get("TEST_DATABASE_URL", DEFAULT_SERVER_URL)


def _with_database(url: str, name: str) -> str:
    """`url` with its database name replaced by `name`."""
    base, _, _ = url.partition("?")
    return base.rsplit("/", 1)[0] + "/" + name


def _asyncpg_dsn(url: str) -> str:
    return re.sub(r"^postgres(ql)?(\+asyncpg)?://", "postgresql://", url)


async def _create_database(server_url: str, name: str) -> None:
    conn = await asyncpg.connect(_asyncpg_dsn(server_url), timeout=5)
    try:
        await conn.execute(f'CREATE DATABASE "{name}"')
    finally:
        await conn.close()


async def _drop_database(server_url: str, name: str) -> None:
    conn = await asyncpg.connect(_asyncpg_dsn(server_url), timeout=5)
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    finally:
        await conn.close()


def alembic_config(database_url: str) -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    config.attributes["database_url"] = database_url
    return config


class TempDatabase:
    """A PostgreSQL database that exists only for the duration of a test run."""

    def __init__(self, server_url: str) -> None:
        self.server_url = server_url
        self.name = f"ffpg_test_{uuid.uuid4().hex[:12]}"
        self.url = _with_database(server_url, self.name)

    def create(self) -> None:
        try:
            asyncio.run(_create_database(self.server_url, self.name))
        except (OSError, asyncpg.PostgresError) as exc:
            raise RuntimeError(
                f"Cannot reach PostgreSQL at TEST_DATABASE_URL ({type(exc).__name__}: {exc}). "
                "Start one with `docker compose up -d db`."
            ) from exc

    async def acreate(self) -> None:
        """`create`, for use inside a running event loop."""
        await _create_database(self.server_url, self.name)

    def drop(self) -> None:
        asyncio.run(_drop_database(self.server_url, self.name))


@pytest.fixture(scope="session")
def server_url() -> str:
    return _server_url()


@pytest.fixture(scope="session")
def database_url(server_url: str) -> Iterator[str]:
    """A migrated, empty database shared by the session."""
    db = TempDatabase(server_url)
    db.create()
    try:
        command.upgrade(alembic_config(db.url), "head")
        yield db.url
    finally:
        db.drop()


@pytest.fixture
def make_temp_database(server_url: str) -> Iterator[type[TempDatabase]]:
    """Create extra throwaway databases inside a test; all are dropped afterwards."""
    created: list[TempDatabase] = []

    class _Tracked(TempDatabase):
        def __init__(self) -> None:
            super().__init__(server_url)
            created.append(self)

    yield _Tracked  # type: ignore[misc]
    for db in created:
        db.drop()


def make_settings(database_url: str, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "database_url": database_url,
        "secret_key": secrets.token_urlsafe(48),
        "admin_username": ADMIN_USERNAME,
        "admin_password": ADMIN_PASSWORD,
        "app_env": "test",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


@pytest.fixture
async def clean_db(database_url: str) -> str:
    """The shared database, emptied: no records and no admin accounts."""
    engine = create_async_engine(normalise_database_url(database_url))
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE records, admin_users RESTART IDENTITY"))
    await engine.dispose()
    return database_url


@pytest.fixture
def settings(clean_db: str) -> Settings:
    return make_settings(clean_db)


class RunningApp:
    """An application with its lifespan running, plus an HTTP client for it."""

    def __init__(self, app: FastAPI, client: httpx.AsyncClient) -> None:
        self.app = app
        self.client = client


async def start_app(settings: Settings) -> tuple[FastAPI, httpx.AsyncClient, object]:
    app = create_app(settings)
    lifespan = app.router.lifespan_context(app)
    await lifespan.__aenter__()
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
    return app, client, lifespan


async def stop_app(client: httpx.AsyncClient, lifespan: object) -> None:
    await client.aclose()
    await lifespan.__aexit__(None, None, None)  # type: ignore[attr-defined]


@pytest.fixture
async def running(settings: Settings) -> AsyncIterator[RunningApp]:
    app, client, lifespan = await start_app(settings)
    try:
        yield RunningApp(app, client)
    finally:
        await stop_app(client, lifespan)


@pytest.fixture
async def client(running: RunningApp) -> httpx.AsyncClient:
    return running.client
