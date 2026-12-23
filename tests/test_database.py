"""Database connectivity, configuration and Alembic migrations on PostgreSQL."""

from __future__ import annotations

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine

import app.models  # noqa: F401
from app.core.config import normalise_database_url
from app.core.database import Base, create_engine, ping, schema_revision
from tests.conftest import alembic_config, make_settings


async def test_can_connect_to_postgresql(settings) -> None:
    engine = create_engine(settings)
    try:
        await ping(engine)
        async with engine.connect() as conn:
            version = await conn.scalar(text("SHOW server_version"))
            database = await conn.scalar(text("SELECT current_database()"))
        assert engine.dialect.name == "postgresql"
        assert engine.dialect.driver == "asyncpg"
        assert int(version.split(".")[0]) >= 13
        assert database.startswith("ffpg_test_")
    finally:
        await engine.dispose()


async def test_database_is_at_alembic_head(settings) -> None:
    head = ScriptDirectory.from_config(alembic_config(settings.database_url)).get_current_head()
    engine = create_engine(settings)
    try:
        assert await schema_revision(engine) == head == "0001"
    finally:
        await engine.dispose()


async def test_migrated_schema_matches_models(settings) -> None:
    """Equivalent to `alembic check`: no difference between models and database."""
    engine = create_engine(settings)
    try:
        async with engine.connect() as conn:
            diff = await conn.run_sync(
                lambda sync_conn: compare_metadata(
                    MigrationContext.configure(sync_conn, opts={"compare_type": True}),
                    Base.metadata,
                )
            )
            columns = await conn.run_sync(
                lambda sync_conn: {c["name"]: c for c in inspect(sync_conn).get_columns("records")}
            )
    finally:
        await engine.dispose()

    assert diff == []
    assert str(columns["id"]["type"]) == "UUID"
    assert columns["title"]["type"].length == 200
    assert columns["title"]["nullable"] is False
    assert columns["content"]["nullable"] is True
    for name in ("created_at", "updated_at"):
        assert columns[name]["type"].timezone is True  # TIMESTAMP WITH TIME ZONE
        assert columns[name]["nullable"] is False


def test_migrations_run_on_a_fresh_database_and_roll_back(make_temp_database) -> None:
    """upgrade head -> downgrade base -> upgrade head, on an empty PostgreSQL database."""
    db = make_temp_database()
    db.create()
    config = alembic_config(db.url)

    def tables() -> set[str]:
        import asyncio

        async def read() -> set[str]:
            engine = create_async_engine(normalise_database_url(db.url))
            try:
                async with engine.connect() as conn:
                    return set(await conn.run_sync(lambda c: inspect(c).get_table_names()))
            finally:
                await engine.dispose()

        return asyncio.run(read())

    assert tables() == set()
    command.upgrade(config, "head")
    assert tables() == {"alembic_version", "records", "admin_users"}
    command.downgrade(config, "base")
    assert tables() == {"alembic_version"}
    command.upgrade(config, "head")
    assert {"records", "admin_users"} <= tables()


async def test_record_timestamps_are_set_by_the_database(settings) -> None:
    """A row inserted outside the API (e.g. with psql) still gets id-less defaults."""
    engine = create_engine(settings)
    try:
        async with engine.begin() as conn:
            row = (
                await conn.execute(
                    text(
                        "INSERT INTO records (id, title) VALUES (gen_random_uuid(), 'raw') "
                        "RETURNING created_at, updated_at"
                    )
                )
            ).one()
        assert row.created_at is not None and row.created_at.tzinfo is not None
        assert row.created_at == row.updated_at
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("postgres://u:p@h:5432/db", "postgresql+asyncpg://u:p@h:5432/db"),
        ("postgresql://u:p@h/db", "postgresql+asyncpg://u:p@h/db"),
        ("postgresql+asyncpg://u:p@h/db", "postgresql+asyncpg://u:p@h/db"),
        ("postgresql+psycopg://u:p@h/db", "postgresql+asyncpg://u:p@h/db"),
        ("postgres://u:p@h/db?sslmode=require", "postgresql+asyncpg://u:p@h/db?ssl=require"),
        (
            "postgresql://u:p@h/db?sslmode=verify-full&application_name=x",
            "postgresql+asyncpg://u:p@h/db?ssl=verify-full&application_name=x",
        ),
        ("  postgresql://u:p@h/db\n", "postgresql+asyncpg://u:p@h/db"),
    ],
)
def test_database_url_normalisation(given: str, expected: str) -> None:
    assert normalise_database_url(given) == expected


@pytest.mark.parametrize("url", ["sqlite:///x.db", "mysql://u:p@h/db", "not a url"])
def test_non_postgresql_urls_are_rejected(url: str) -> None:
    with pytest.raises(ValueError, match="PostgreSQL"):
        normalise_database_url(url)


def test_settings_normalise_database_url() -> None:
    settings = make_settings("postgres://u:p@h/db?sslmode=require")
    assert settings.database_url == "postgresql+asyncpg://u:p@h/db?ssl=require"
