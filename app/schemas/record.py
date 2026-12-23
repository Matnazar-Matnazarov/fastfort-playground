from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models.record import TITLE_MAX_LENGTH

Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=TITLE_MAX_LENGTH)
]


class RecordCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Title
    content: str | None = None


class RecordUpdate(BaseModel):
    """Partial update: only the fields present in the request body change."""

    model_config = ConfigDict(extra="forbid")

    title: Title | None = None
    content: str | None = None

    @model_validator(mode="after")
    def _title_cannot_be_null(self) -> RecordUpdate:
        if "title" in self.model_fields_set and self.title is None:
            raise ValueError("title cannot be null")
        return self


class RecordRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    content: str | None
    created_at: dt.datetime
    updated_at: dt.datetime


class RecordList(BaseModel):
    items: list[RecordRead]
    total: int = Field(ge=0)
    limit: int
    offset: int
