"""ORM models. Importing this package registers every table on `Base.metadata`."""

from app.models.admin_user import AdminUser
from app.models.record import Record

__all__ = ["AdminUser", "Record"]
