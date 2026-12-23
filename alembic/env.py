"""Alembic environment, async (asyncpg).

The URL comes from DATABASE_URL via `app.core.config`, normalised exactly as the
application normalises it, so `postgres://...?sslmode=require` works here too.
A test or script may override it with `config.attributes["database_url"]`.
"""

from __future__ import annotations

import asyncio

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

import app.models  # noqa: F401  -- registers every table on Base.metadata
from app.core.config import normalise_database_url
from app.core.database import Base, pgbouncer_connect_args

config = context.config
target_metadata = Base.metadata


def _database_url() -> str:
    override = config.attributes.get("database_url")
    if override:
        return normalise_database_url(override)
    # Imported lazily: only DATABASE_URL is needed to migrate, so a missing
    # SECRET_KEY must not stop `alembic upgrade head`.
    import os

    from dotenv import dotenv_values

    url = os.environ.get("DATABASE_URL") or dotenv_values(".env").get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set; export it or put it in .env")
    return normalise_database_url(url)


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = create_async_engine(
        _database_url(), poolclass=pool.NullPool, connect_args=pgbouncer_connect_args()
    )
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
