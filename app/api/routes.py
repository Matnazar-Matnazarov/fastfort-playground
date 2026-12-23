"""The REST API: health checks and CRUD for records."""

from __future__ import annotations

import logging
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import __version__
from app.core.database import get_session, ping, schema_revision
from app.models import Record
from app.schemas import RecordCreate, RecordList, RecordRead, RecordUpdate

__all__ = ["health_router", "records_router"]

logger = logging.getLogger(__name__)

SessionDep = Annotated[AsyncSession, Depends(get_session)]

health_router = APIRouter(tags=["health"])
records_router = APIRouter(prefix="/api/v1/records", tags=["records"])

_NOT_FOUND = {"description": "Record not found", "content": {"application/json": {}}}


@health_router.get("/health", summary="Liveness: the process is up")
async def health(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    return {
        "status": "ok",
        "service": settings.app_name,
        "version": __version__,
        "environment": settings.app_env,
    }


@health_router.get(
    "/health/ready",
    summary="Readiness: the database answers",
    responses={503: {"description": "Database unavailable"}},
)
async def readiness(request: Request) -> JSONResponse:
    engine = request.app.state.engine
    try:
        await ping(engine)
    except Exception as exc:  # any driver/network error means "not ready"
        logger.warning("Readiness check failed: %s", type(exc).__name__)
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "status": "unavailable",
                "checks": {"database": {"status": "error", "error": type(exc).__name__}},
            },
        )

    revision = await schema_revision(engine)
    if revision is None:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "status": "unavailable",
                "checks": {
                    "database": {"status": "ok"},
                    "migrations": {
                        "status": "error",
                        "error": "Schema not migrated; run `uv run alembic upgrade head`.",
                    },
                },
            },
        )
    return JSONResponse(
        content={
            "status": "ready",
            "checks": {
                "database": {"status": "ok"},
                "migrations": {"status": "ok", "revision": revision},
            },
        },
    )


async def _get_or_404(session: AsyncSession, record_id: uuid.UUID) -> Record:
    record = await session.get(Record, record_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Record not found")
    return record


@records_router.post("", status_code=status.HTTP_201_CREATED, response_model=RecordRead)
async def create_record(payload: RecordCreate, session: SessionDep, response: Response) -> Record:
    record = Record(title=payload.title, content=payload.content)
    session.add(record)
    await session.commit()
    await session.refresh(record)
    response.headers["Location"] = f"{records_router.prefix}/{record.id}"
    return record


@records_router.get("", response_model=RecordList)
async def list_records(
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RecordList:
    total = await session.scalar(select(func.count()).select_from(Record)) or 0
    rows = await session.scalars(
        select(Record)
        .order_by(Record.created_at.desc(), Record.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return RecordList(
        items=[RecordRead.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@records_router.get("/{record_id}", response_model=RecordRead, responses={404: _NOT_FOUND})
async def get_record(record_id: uuid.UUID, session: SessionDep) -> Record:
    return await _get_or_404(session, record_id)


@records_router.patch("/{record_id}", response_model=RecordRead, responses={404: _NOT_FOUND})
async def update_record(record_id: uuid.UUID, payload: RecordUpdate, session: SessionDep) -> Record:
    record = await _get_or_404(session, record_id)
    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(record, field, value)
    if changes:
        await session.commit()
        await session.refresh(record)
    return record


@records_router.delete(
    "/{record_id}", status_code=status.HTTP_204_NO_CONTENT, responses={404: _NOT_FOUND}
)
async def delete_record(record_id: uuid.UUID, session: SessionDep) -> Response:
    record = await _get_or_404(session, record_id)
    await session.delete(record)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
