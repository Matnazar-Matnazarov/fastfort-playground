from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import DateTime, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

TITLE_MAX_LENGTH = 200


class Record(Base):
    """A small piece of content, editable from both the REST API and the admin."""

    __tablename__ = "records"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(TITLE_MAX_LENGTH), nullable=False)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Both timestamps come from the database clock (`now()` is the transaction
    # start time in PostgreSQL), so a new row gets identical values and every
    # writer -- API, admin, psql -- is stamped by the same clock.
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    def __str__(self) -> str:  # shown by the admin in titles and breadcrumbs
        return self.title

    def __repr__(self) -> str:
        return f"<Record {self.id} {self.title!r}>"
