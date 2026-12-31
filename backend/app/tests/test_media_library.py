from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from secrets import token_bytes, token_urlsafe
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_login_tokens
from app.db.session import get_db_session
from app.main import create_app
from app.models.media import Media
from app.models.user import User

URL = "/api/v1/media"


@pytest.fixture
def user() -> User:
    return User(
        id=1,
        username="media-admin",
        email="media-admin@example.com",
        is_active=True,
        is_superuser=True,
        auth_version=0,
    )


@pytest.fixture
def session() -> AsyncMock:
    return AsyncMock(spec=AsyncSession)


@pytest.fixture
def client(
    session: AsyncMock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[TestClient]:
    monkeypatch.setattr(settings, "secret_key", token_urlsafe(48))
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    monkeypatch.setattr(settings, "public_upload_base_url", "/uploads")
    app = create_app()

    async def database_dependency():
        yield session

    app.dependency_overrides[get_db_session] = database_dependency
    with TestClient(app) as test_client:
        yield test_client


def admin_headers(session: AsyncMock, user: User) -> dict[str, str]:
    issued_at = datetime.now(UTC).replace(microsecond=0)
    expires_at = issued_at + timedelta(days=1)
    session_id = uuid4()
    access, _ = create_login_tokens(
        user_id=user.id,
        session_id=session_id,
        auth_version=user.auth_version,
        issued_at=issued_at,
        expires_at=expires_at,
        refresh_identifier=token_bytes(32),
    )
    session.get.return_value = user
    session.scalar.return_value = SimpleNamespace(
        id=session_id,
        user_id=user.id,
        expires_at=expires_at,
        revoked_at=None,
    )
    return {"Authorization": f"Bearer {access}"}


def media_item(media_id: int, name: str, created_at: datetime) -> Media:
    return Media(
        id=media_id,
        file_name=f"stored-{media_id}.webp",
        original_name=name,
        content_type="image/webp",
        file_size=2048,
        storage_path=f"/private/storage/stored-{media_id}.webp",
        public_url=f"/uploads/stored-{media_id}.webp",
        created_at=created_at,
    )


def test_media_listing_requires_authenticated_admin(
    client: TestClient, session: AsyncMock, user: User
) -> None:
    anonymous = client.get(URL)
    assert anonymous.status_code == 401

    user.is_superuser = False
    denied = client.get(URL, headers=admin_headers(session, user))
    assert denied.status_code == 403


def test_media_listing_is_paginated_ordered_and_excludes_storage_paths(
    client: TestClient, session: AsyncMock, user: User
) -> None:
    first = media_item(9, "newer photo.png", datetime(2025, 2, 1, tzinfo=UTC))
    session.scalar.side_effect = [
        SimpleNamespace(id=uuid4(), user_id=user.id, expires_at=datetime.now(UTC) + timedelta(days=1), revoked_at=None),
        2,
    ]
    result = Mock()
    result.scalars.return_value.all.return_value = [first]
    session.execute.return_value = result

    response = client.get(URL, params={"page": 1, "page_size": 1}, headers=admin_headers(session, user))

    assert response.status_code == 200
    assert response.json() == {
        "items": [{
            "id": 9,
            "file_name": "stored-9.webp",
            "original_name": "newer photo.png",
            "content_type": "image/webp",
            "file_size": 2048,
            "public_url": "/uploads/stored-9.webp",
            "created_at": first.created_at.isoformat().replace("+00:00", "Z"),
        }],
        "page": 1,
        "page_size": 1,
        "total": 2,
        "total_pages": 2,
        "has_next": True,
        "has_previous": False,
    }
    assert "storage_path" not in response.text
    statement = str(session.execute.await_args.args[0])
    assert "ORDER BY media.created_at DESC, media.id DESC" in statement
    assert "LIMIT" in statement and "OFFSET" in statement


def test_empty_media_library_returns_empty_page(client: TestClient, session: AsyncMock, user: User) -> None:
    session.scalar.side_effect = [
        SimpleNamespace(id=uuid4(), user_id=user.id, expires_at=datetime.now(UTC) + timedelta(days=1), revoked_at=None),
        0,
    ]
    result = Mock()
    result.scalars.return_value.all.return_value = []
    session.execute.return_value = result

    response = client.get(URL, headers=admin_headers(session, user))

    assert response.status_code == 200
    assert response.json() == {
        "items": [], "page": 1, "page_size": 25, "total": 0,
        "total_pages": 0, "has_next": False, "has_previous": False,
    }


def test_media_type_filter_keeps_pdf_selection_separate_from_image_library(
    client: TestClient, session: AsyncMock, user: User
) -> None:
    valid_session = SimpleNamespace(
        id=uuid4(), user_id=user.id, expires_at=datetime.now(UTC) + timedelta(days=1), revoked_at=None
    )
    session.scalar.side_effect = [valid_session, 0, valid_session, 0]
    result = Mock()
    result.scalars.return_value.all.return_value = []
    session.execute.return_value = result
    headers = admin_headers(session, user)

    pdfs = client.get(URL, params={"media_type": "pdf"}, headers=headers)
    images = client.get(URL, headers=headers)

    assert pdfs.status_code == images.status_code == 200
    assert pdfs.json()["items"] == images.json()["items"] == []
    count_statements = [call.args[0] for call in session.scalar.await_args_list if len(call.args) == 1]
    pdf_filter = count_statements[1].compile().params
    image_filter = count_statements[3].compile().params
    assert "application/pdf" in pdf_filter.values()
    assert "image/%" in image_filter.values()
