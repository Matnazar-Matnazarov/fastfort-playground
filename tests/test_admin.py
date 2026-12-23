"""The FastFort admin: authentication, and CRUD on the same PostgreSQL data as the API."""

from __future__ import annotations

import re

import httpx
import pytest
from fastfort import ValidationError
from fastfort.auth.passwords import verify_password
from sqlalchemy import select

from app.admin import RECORD_ADMIN_KEY, AdminSyncResult, sync_admin_user
from app.core.config import Settings
from app.models import AdminUser
from tests.conftest import ADMIN_PASSWORD, ADMIN_USERNAME, RunningApp, make_settings

RECORDS = f"/admin/{RECORD_ADMIN_KEY}"
API = "/api/v1/records"


def _csrf(html: str) -> str:
    match = re.search(r'name="_csrf"[^>]*value="([^"]+)"', html) or re.search(
        r'value="([^"]+)"[^>]*name="_csrf"', html
    )
    assert match, "no CSRF token in the page"
    return match.group(1)


async def _login(
    client: httpx.AsyncClient, username: str = ADMIN_USERNAME, password: str = ADMIN_PASSWORD
) -> httpx.Response:
    page = await client.get("/admin/login")
    assert page.status_code == 200
    return await client.post(
        "/admin/login",
        data={"identity": username, "password": password, "_csrf": _csrf(page.text)},
    )


@pytest.fixture
async def admin_client(client: httpx.AsyncClient) -> httpx.AsyncClient:
    response = await _login(client)
    assert response.status_code == 303, response.text
    return client


# -- availability and authentication -----------------------------------------


async def test_admin_route_exists_and_requires_sign_in(client: httpx.AsyncClient) -> None:
    bare = await client.get("/admin")
    assert bare.status_code == 307
    assert bare.headers["location"].endswith("/admin/")

    response = await client.get("/admin/")
    assert response.status_code == 303
    assert response.headers["location"].endswith("/admin/login?next=/admin/")

    login = await client.get("/admin/login")
    assert login.status_code == 200
    assert 'name="identity"' in login.text and 'name="password"' in login.text
    # FastFort's security headers apply to the admin...
    assert "default-src 'none'" in login.headers["content-security-policy"]
    # ...and stay off the JSON API.
    assert "content-security-policy" not in (await client.get("/health")).headers


async def test_records_admin_requires_sign_in(client: httpx.AsyncClient) -> None:
    response = await client.get(f"{RECORDS}/")
    assert response.status_code == 303
    assert "/admin/login" in response.headers["location"]


async def test_sign_in_with_environment_credentials(client: httpx.AsyncClient) -> None:
    response = await _login(client)
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/"

    dashboard = await client.get("/admin/")
    assert dashboard.status_code == 200
    assert RECORD_ADMIN_KEY in dashboard.text


@pytest.mark.parametrize(
    ("username", "password"),
    [(ADMIN_USERNAME, "wrong-password-123"), ("someone-else", ADMIN_PASSWORD)],
)
async def test_wrong_credentials_are_refused(
    client: httpx.AsyncClient, username: str, password: str
) -> None:
    response = await _login(client, username, password)
    assert response.status_code != 303
    assert (await client.get("/admin/")).status_code == 303  # still signed out


async def test_login_without_csrf_token_is_refused(client: httpx.AsyncClient) -> None:
    await client.get("/admin/login")
    response = await client.post(
        "/admin/login", data={"identity": ADMIN_USERNAME, "password": ADMIN_PASSWORD}
    )
    # FastFort answers a rejected sign-in with the form again (200, not 401, so
    # the browser does not pop a basic-auth dialog) and sets no session.
    assert response.status_code == 200
    assert 'name="password"' in response.text
    assert "fastfort_session=" not in response.headers.get("set-cookie", "")
    assert (await client.get("/admin/")).status_code == 303


# -- CRUD through the admin, checked through the API --------------------------


async def test_admin_lists_records_created_through_the_api(
    admin_client: httpx.AsyncClient,
) -> None:
    await admin_client.post(API, json={"title": "Made by the API"})
    page = await admin_client.get(f"{RECORDS}/")
    assert page.status_code == 200
    assert "Made by the API" in page.text


async def test_admin_create_edit_delete_round_trip(admin_client: httpx.AsyncClient) -> None:
    # Create
    form = await admin_client.get(f"{RECORDS}/add")
    assert form.status_code == 200
    created = await admin_client.post(
        f"{RECORDS}/add",
        data={"_csrf": _csrf(form.text), "title": "Made in the admin", "content": "via form"},
    )
    assert created.status_code == 303, created.text

    items = (await admin_client.get(API)).json()["items"]
    assert [(r["title"], r["content"]) for r in items] == [("Made in the admin", "via form")]
    record_id = items[0]["id"]

    # View
    detail = await admin_client.get(f"{RECORDS}/{record_id}/")
    assert detail.status_code == 200
    assert "Made in the admin" in detail.text

    # Edit
    edited = await admin_client.post(
        f"{RECORDS}/{record_id}/",
        data={"_csrf": _csrf(detail.text), "title": "Edited in the admin", "content": "changed"},
    )
    assert edited.status_code == 303, edited.text
    record = (await admin_client.get(f"{API}/{record_id}")).json()
    assert record["title"] == "Edited in the admin"
    assert record["content"] == "changed"

    # Delete
    confirm = await admin_client.get(f"{RECORDS}/{record_id}/delete")
    assert confirm.status_code == 200
    deleted = await admin_client.post(
        f"{RECORDS}/{record_id}/delete", data={"_csrf": _csrf(confirm.text)}
    )
    assert deleted.status_code == 303, deleted.text
    assert (await admin_client.get(f"{API}/{record_id}")).status_code == 404


async def test_admin_refuses_a_record_without_title(admin_client: httpx.AsyncClient) -> None:
    form = await admin_client.get(f"{RECORDS}/add")
    response = await admin_client.post(
        f"{RECORDS}/add", data={"_csrf": _csrf(form.text), "title": "", "content": "x"}
    )
    assert response.status_code != 303
    assert (await admin_client.get(API)).json()["total"] == 0


# -- the account kept in sync with ADMIN_USERNAME / ADMIN_PASSWORD ------------


async def _admin_rows(running: RunningApp) -> list[AdminUser]:
    async with running.app.state.session_factory() as session:
        return list(await session.scalars(select(AdminUser)))


async def test_startup_creates_the_admin_account(running: RunningApp) -> None:
    assert running.app.state.admin_sync is AdminSyncResult.CREATED
    [user] = await _admin_rows(running)
    assert user.username == ADMIN_USERNAME
    assert user.is_active and user.is_staff and user.is_superuser
    assert user.hashed_password.startswith("$argon2id$")  # FastFort's hasher
    assert ADMIN_PASSWORD not in user.hashed_password
    assert verify_password(ADMIN_PASSWORD, user.hashed_password)


async def test_sync_is_idempotent_and_rotates_the_password(
    running: RunningApp, settings: Settings
) -> None:
    state = running.app.state
    assert await sync_admin_user(settings, state.session_factory, state.fort) == (
        AdminSyncResult.UNCHANGED
    )

    rotated = settings.model_copy(update={"admin_password": "a-brand-new-password-42"})
    rotated = Settings.model_validate(rotated.model_dump())
    assert await sync_admin_user(rotated, state.session_factory, state.fort) == (
        AdminSyncResult.UPDATED
    )
    [user] = await _admin_rows(running)
    assert verify_password("a-brand-new-password-42", user.hashed_password)
    assert not verify_password(ADMIN_PASSWORD, user.hashed_password)


async def test_sync_reactivates_a_disabled_admin(running: RunningApp, settings: Settings) -> None:
    state = running.app.state
    async with state.session_factory() as session:
        user = await session.scalar(select(AdminUser))
        user.is_active = False
        await session.commit()
    assert await sync_admin_user(settings, state.session_factory, state.fort) == (
        AdminSyncResult.UPDATED
    )
    [user] = await _admin_rows(running)
    assert user.is_active


async def test_sync_is_skipped_without_credentials(running: RunningApp, clean_db: str) -> None:
    state = running.app.state
    settings = make_settings(clean_db, admin_username=None, admin_password=None)
    assert await sync_admin_user(settings, state.session_factory, state.fort) == (
        AdminSyncResult.SKIPPED
    )


@pytest.mark.parametrize("password", ["short", "password123", "aaaaaaaaaaaa"])
async def test_weak_admin_password_is_refused(
    running: RunningApp, clean_db: str, password: str
) -> None:
    state = running.app.state
    settings = make_settings(clean_db, admin_username="weak-admin", admin_password=password)
    with pytest.raises(ValidationError):
        await sync_admin_user(settings, state.session_factory, state.fort)
