"""Keep the admin account in step with ADMIN_USERNAME and ADMIN_PASSWORD.

FastFort stores admin accounts in the project's own user table and offers
`fastfort createsuperuser` to make one. A deployment platform, though, configures
an application through environment variables and has no shell to answer prompts.
So at start-up the application:

* creates the account named by ADMIN_USERNAME if it does not exist;
* re-hashes its password if ADMIN_PASSWORD no longer matches the stored hash
  (changing the variable and restarting is how the password is rotated);
* makes sure that account is active, staff and superuser.

Hashing and the strength check are FastFort's own
(`fastfort.auth.passwords.hash_password`, `verify_password`,
`validate_password`), so an account made here is indistinguishable from one
made with `fastfort createsuperuser`.
"""

from __future__ import annotations

import enum
import logging
from typing import TYPE_CHECKING

from fastfort.auth.passwords import hash_password, verify_password
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import AdminUser

if TYPE_CHECKING:
    from fastfort import FastFort
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.core.config import Settings

__all__ = ["AdminSyncResult", "sync_admin_user"]

logger = logging.getLogger(__name__)


class AdminSyncResult(enum.StrEnum):
    SKIPPED = "skipped"  # ADMIN_USERNAME / ADMIN_PASSWORD not set
    CREATED = "created"
    UPDATED = "updated"
    UNCHANGED = "unchanged"


def validate_admin_password(fort: FastFort, username: str, password: str) -> None:
    """Raise `fastfort.ValidationError` for a password FastFort would refuse."""
    from fastfort.auth.passwords import validate_password

    validate_password(password, fort.settings.auth, identity=username)


async def sync_admin_user(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    fort: FastFort,
) -> AdminSyncResult:
    if not settings.admin_credentials_configured:
        logger.warning(
            "ADMIN_USERNAME / ADMIN_PASSWORD are not set: no admin account was "
            "created, so nobody can sign in to /admin."
        )
        return AdminSyncResult.SKIPPED

    assert settings.admin_username is not None
    assert settings.admin_password is not None
    username = settings.admin_username
    password = settings.admin_password.get_secret_value()
    validate_admin_password(fort, username, password)

    async with session_factory() as session:
        user = await session.scalar(select(AdminUser).where(AdminUser.username == username))

        if user is None:
            session.add(
                AdminUser(
                    username=username,
                    hashed_password=hash_password(password),
                    is_active=True,
                    is_staff=True,
                    is_superuser=True,
                )
            )
            try:
                await session.commit()
            except IntegrityError:
                # Another worker created it between our SELECT and INSERT.
                await session.rollback()
                return AdminSyncResult.UNCHANGED
            logger.info("Created admin account %r.", username)
            return AdminSyncResult.CREATED

        changed = False
        if not verify_password(password, user.hashed_password):
            # A new hash also signs out existing admin sessions: FastFort derives
            # the session stamp from the stored hash.
            user.hashed_password = hash_password(password)
            changed = True
        for flag in ("is_active", "is_staff", "is_superuser"):
            if not getattr(user, flag):
                setattr(user, flag, True)
                changed = True

        if not changed:
            return AdminSyncResult.UNCHANGED
        await session.commit()
        logger.info("Updated admin account %r from the environment.", username)
        return AdminSyncResult.UPDATED
