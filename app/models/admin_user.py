from __future__ import annotations

import datetime as dt

from sqlalchemy import Boolean, DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class AdminUser(Base):
    """Accounts that may sign in to the FastFort admin.

    FastFort has no built-in user table: a project points it at its own model
    with `fort.set_user_model(...)`. The column names below are the ones FastFort
    detects on its own (`username`, `hashed_password`, `is_active`, `is_staff`,
    `is_superuser`), so no field mapping is needed.

    The account named by ADMIN_USERNAME / ADMIN_PASSWORD is created or updated
    from the environment at start-up; see `app.admin.bootstrap`.
    """

    __tablename__ = "admin_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(150), unique=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_staff: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_superuser: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    date_joined: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: dt.datetime.now(dt.UTC),
        server_default=func.now(),
    )

    def __str__(self) -> str:
        return self.username
