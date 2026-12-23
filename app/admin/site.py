"""The FastFort installation for this application.

Every call used here is part of FastFort's public API (verified against
fastfort 1.3.5): `FastFort`, `FastFortSettings`, `SQLAlchemyBackend`,
`FastFort.set_user_model`, `FastFort.register` and `admin.ModelAdmin`.

`fort.register(...)` is used instead of the `@admin.register` decorator on
purpose. The decorator queues registrations globally and the first `FastFort`
instance to mount drains the queue, so an application factory called twice in
one process (the test suite does exactly that) would leave the second admin
empty. Explicit registration has no global state.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastfort import FastFort, FastFortSettings, admin
from fastfort.orm.sqlalchemy import SQLAlchemyBackend

from app.core.database import Base
from app.models import AdminUser, Record

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.core.config import Settings

__all__ = ["RECORD_ADMIN_KEY", "RecordAdmin", "build_fort"]

#: URL segment of the Record admin: /admin/records.record/
RECORD_ADMIN_KEY = "records.record"


class RecordAdmin(admin.ModelAdmin):
    list_display = ("title", "created_at", "updated_at")
    search_fields = ("title", "content")
    ordering = ("-created_at",)
    readonly_fields = ("id", "created_at", "updated_at")
    date_hierarchy = "created_at"
    icon = "file"


def build_fort(settings: Settings, session_factory: async_sessionmaker[AsyncSession]) -> FastFort:
    """Configure FastFort against the application's own session factory."""
    fort_settings = FastFortSettings(
        secret_key=settings.secret_key,
        project_name=settings.app_name,
        debug=False,
        admin={"url": "/admin"},
        security={
            # Browsers only send a `Secure` cookie over HTTPS. Production sits
            # behind TLS; local development and the test client use plain HTTP.
            "cookie_secure": settings.is_production,
        },
    )
    fort = FastFort(
        settings=fort_settings,
        backend=SQLAlchemyBackend(session_factory=session_factory, base=Base),
    )
    fort.set_user_model(AdminUser, identity_field="username")
    fort.register(Record, RecordAdmin, key=RECORD_ADMIN_KEY)
    return fort
