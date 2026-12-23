"""Application settings, read from the environment (and an optional `.env` file).

Every value a deployment platform needs to set is a plain environment variable:

    DATABASE_URL    PostgreSQL connection string
    SECRET_KEY      signs FastFort sessions, CSRF tokens and JWTs (>= 32 chars)
    ADMIN_USERNAME  the admin account kept in sync at start-up
    ADMIN_PASSWORD  its password
    APP_ENV         development | test | production
    PORT            only read by the start command, not by the application
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

__all__ = ["Settings", "get_settings", "normalise_database_url"]

_ASYNC_DRIVER = "postgresql+asyncpg"
_PLAIN_SCHEMES = {"postgres", "postgresql", "postgresql+psycopg", "postgresql+psycopg2"}

#: libpq's `sslmode` values mapped onto what asyncpg's `ssl` argument accepts.
_SSLMODE_TO_ASYNCPG = {
    "disable": "disable",
    "allow": "allow",
    "prefer": "prefer",
    "require": "require",
    "verify-ca": "verify-ca",
    "verify-full": "verify-full",
}


def normalise_database_url(url: str) -> str:
    """Turn any common PostgreSQL URL into one SQLAlchemy's asyncpg driver accepts.

    Hosting platforms hand out `postgres://` or `postgresql://` URLs, often with a
    libpq-style `?sslmode=require`. asyncpg needs the `postgresql+asyncpg` scheme
    and spells the TLS option `ssl`, so both are rewritten here rather than
    asking whoever deploys the app to edit the URL by hand.
    """
    url = url.strip()
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme in _PLAIN_SCHEMES:
        scheme = _ASYNC_DRIVER
    elif scheme != _ASYNC_DRIVER:
        raise ValueError(
            f"DATABASE_URL must be a PostgreSQL URL (postgresql://...), got scheme {parts.scheme!r}"
        )

    query = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key == "sslmode":
            query.append(("ssl", _SSLMODE_TO_ASYNCPG.get(value, value)))
        else:
            query.append((key, value))

    return urlunsplit((scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


class Settings(BaseSettings):
    """Runtime configuration. Nothing secret has a default."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "FastFort Playground"
    app_env: Literal["development", "test", "production"] = "development"

    database_url: str = Field(
        description="PostgreSQL URL; postgres://, postgresql:// and postgresql+asyncpg:// work."
    )
    secret_key: SecretStr
    admin_username: str | None = None
    admin_password: SecretStr | None = None

    #: Connection pool sizing. Small defaults suit a single small instance.
    db_pool_size: int = Field(default=5, ge=1, le=100)
    db_max_overflow: int = Field(default=5, ge=0, le=100)
    db_echo: bool = False
    #: Safe behind PgBouncer (transaction pooling), which Rivtor puts in front
    #: of PostgreSQL. See `app.core.database.pgbouncer_connect_args`.
    db_pgbouncer_compatible: bool = True

    @field_validator("database_url")
    @classmethod
    def _normalise_database_url(cls, value: str) -> str:
        return normalise_database_url(value)

    @field_validator("admin_username")
    @classmethod
    def _strip_username(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def admin_credentials_configured(self) -> bool:
        return bool(
            self.admin_username
            and self.admin_password is not None
            and self.admin_password.get_secret_value()
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """The process-wide settings, read once."""
    return Settings()  # type: ignore[call-arg]  # values come from the environment
