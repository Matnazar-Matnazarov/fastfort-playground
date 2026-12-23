"""SQLAlchemy engine, session factory and the declarative base.

One async engine per application instance. The same `async_sessionmaker` is
handed to the REST API (through `get_session`) and to FastFort's
`SQLAlchemyBackend`, so the admin and the API read and write the very same
PostgreSQL database through the same connection pool.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import Settings

__all__ = [
    "Base",
    "create_engine",
    "create_session_factory",
    "get_session",
    "ping",
    "schema_revision",
]

#: Deterministic constraint names, so Alembic migrations stay reproducible.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def pgbouncer_connect_args() -> dict[str, object]:
    """asyncpg options that keep working behind PgBouncer in transaction mode.

    PgBouncer may hand each transaction a different server connection, so a
    statement prepared on one is missing on the next ("prepared statement
    ... does not exist"). Disabling asyncpg's statement cache and giving every
    prepared statement a unique name is SQLAlchemy's documented remedy. It costs
    little and is harmless on a direct connection, so it is on by default.
    """
    return {
        "statement_cache_size": 0,
        "prepared_statement_name_func": lambda: f"__asyncpg_{uuid.uuid4()}__",
    }


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        settings.database_url,
        connect_args=pgbouncer_connect_args() if settings.db_pgbouncer_compatible else {},
        echo=settings.db_echo,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        # A connection dropped by the platform (idle timeout, failover) is
        # replaced transparently instead of failing the next request.
        pool_pre_ping=True,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # expire_on_commit=False is what FastFort's SQLAlchemyBackend expects, and it
    # lets the API serialise an object after committing it.
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request, always closed."""
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async with factory() as session:
        yield session


async def ping(engine: AsyncEngine) -> None:
    """Raise if the database cannot answer a trivial query."""
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def schema_revision(engine: AsyncEngine) -> str | None:
    """The Alembic revision the database is at, or None if never migrated."""
    async with engine.connect() as connection:
        exists = await connection.scalar(text("SELECT to_regclass('alembic_version') IS NOT NULL"))
        if not exists:
            return None
        return await connection.scalar(text("SELECT version_num FROM alembic_version LIMIT 1"))
