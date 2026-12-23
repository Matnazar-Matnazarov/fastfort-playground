"""The REST API for records, against PostgreSQL."""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid

import httpx
import pytest

from app.core.config import Settings
from tests.conftest import start_app, stop_app

API = "/api/v1/records"


async def _create(client: httpx.AsyncClient, **body: object) -> dict:
    response = await client.post(API, json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def test_create_record(client: httpx.AsyncClient) -> None:
    response = await client.post(API, json={"title": "  First  ", "content": "Hello"})
    assert response.status_code == 201
    body = response.json()
    assert uuid.UUID(body["id"]).version == 4
    assert body["title"] == "First"  # surrounding whitespace is stripped
    assert body["content"] == "Hello"
    assert response.headers["location"] == f"{API}/{body['id']}"

    created = dt.datetime.fromisoformat(body["created_at"])
    updated = dt.datetime.fromisoformat(body["updated_at"])
    assert created.tzinfo is not None and created.utcoffset() == dt.timedelta(0)
    assert created == updated


async def test_create_record_content_is_optional(client: httpx.AsyncClient) -> None:
    body = await _create(client, title="No content")
    assert body["content"] is None


async def test_list_records_newest_first_with_pagination(client: httpx.AsyncClient) -> None:
    assert (await client.get(API)).json() == {"items": [], "total": 0, "limit": 20, "offset": 0}

    for i in range(3):
        await _create(client, title=f"Record {i}")

    page = (await client.get(API)).json()
    assert page["total"] == 3
    assert [r["title"] for r in page["items"]] == ["Record 2", "Record 1", "Record 0"]

    second = (await client.get(API, params={"limit": 2, "offset": 2})).json()
    assert second["total"] == 3
    assert second["limit"] == 2 and second["offset"] == 2
    assert [r["title"] for r in second["items"]] == ["Record 0"]


async def test_get_record(client: httpx.AsyncClient) -> None:
    created = await _create(client, title="Fetch me", content="body")
    response = await client.get(f"{API}/{created['id']}")
    assert response.status_code == 200
    assert response.json() == created


async def test_update_record_partially(client: httpx.AsyncClient) -> None:
    created = await _create(client, title="Before", content="keep me")
    await asyncio.sleep(0.01)  # timestamps are the transaction time; make them differ

    response = await client.patch(f"{API}/{created['id']}", json={"title": "After"})
    assert response.status_code == 200
    updated = response.json()
    assert updated["title"] == "After"
    assert updated["content"] == "keep me"  # untouched field kept
    assert updated["created_at"] == created["created_at"]
    assert dt.datetime.fromisoformat(updated["updated_at"]) > dt.datetime.fromisoformat(
        created["updated_at"]
    )

    cleared = await client.patch(f"{API}/{created['id']}", json={"content": None})
    assert cleared.status_code == 200
    assert cleared.json()["content"] is None
    assert (await client.get(f"{API}/{created['id']}")).json()["content"] is None


async def test_empty_patch_changes_nothing(client: httpx.AsyncClient) -> None:
    created = await _create(client, title="Same")
    response = await client.patch(f"{API}/{created['id']}", json={})
    assert response.status_code == 200
    assert response.json() == created


async def test_delete_record(client: httpx.AsyncClient) -> None:
    created = await _create(client, title="Delete me")
    response = await client.delete(f"{API}/{created['id']}")
    assert response.status_code == 204
    assert response.content == b""
    assert (await client.get(f"{API}/{created['id']}")).status_code == 404
    assert (await client.delete(f"{API}/{created['id']}")).status_code == 404


@pytest.mark.parametrize("method", ["get", "patch", "delete"])
async def test_unknown_record_is_404(client: httpx.AsyncClient, method: str) -> None:
    kwargs = {"json": {"title": "x"}} if method == "patch" else {}
    response = await client.request(method.upper(), f"{API}/{uuid.uuid4()}", **kwargs)
    assert response.status_code == 404
    assert response.json() == {"detail": "Record not found"}


async def test_malformed_record_id_is_422(client: httpx.AsyncClient) -> None:
    response = await client.get(f"{API}/not-a-uuid")
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["path", "record_id"]


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({}, "title"),  # missing
        ({"title": ""}, "title"),  # empty
        ({"title": "   "}, "title"),  # whitespace only
        ({"title": "x" * 201}, "title"),  # too long
        ({"title": 123}, "title"),  # wrong type
        ({"title": "ok", "content": 5}, "content"),
        ({"title": "ok", "unknown": True}, "unknown"),  # extra fields refused
    ],
)
async def test_create_validation_errors(client: httpx.AsyncClient, body: dict, field: str) -> None:
    response = await client.post(API, json=body)
    assert response.status_code == 422
    locations = [error["loc"][-1] for error in response.json()["detail"]]
    assert field in locations
    assert (await client.get(API)).json()["total"] == 0  # nothing was written


@pytest.mark.parametrize(
    "body", [{"title": None}, {"title": ""}, {"id": str(uuid.uuid4())}, {"created_at": "2020"}]
)
async def test_update_validation_errors(client: httpx.AsyncClient, body: dict) -> None:
    created = await _create(client, title="Valid")
    response = await client.patch(f"{API}/{created['id']}", json=body)
    assert response.status_code == 422
    assert (await client.get(f"{API}/{created['id']}")).json() == created


async def test_list_pagination_bounds_are_validated(client: httpx.AsyncClient) -> None:
    for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}):
        assert (await client.get(API, params=params)).status_code == 422


async def test_invalid_json_is_422(client: httpx.AsyncClient) -> None:
    response = await client.post(
        API, content=b"{not json", headers={"content-type": "application/json"}
    )
    assert response.status_code == 422


async def test_records_persist_across_application_restart(settings: Settings) -> None:
    """Data lives in PostgreSQL, not in the process: a new app instance sees it."""
    _app, client, lifespan = await start_app(settings)
    try:
        created = await _create(client, title="Survives restart", content="persisted")
    finally:
        await stop_app(client, lifespan)  # disposes the engine and its pool

    _app, client, lifespan = await start_app(settings)  # a brand-new engine
    try:
        response = await client.get(f"{API}/{created['id']}")
        assert response.status_code == 200
        assert response.json() == created
        assert (await client.get(API)).json()["total"] == 1
    finally:
        await stop_app(client, lifespan)
