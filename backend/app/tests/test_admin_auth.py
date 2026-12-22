from datetime import UTC, datetime, timedelta
from secrets import token_bytes, token_urlsafe
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import auth
from app.core.config import settings
from app.core.security import (
    create_login_tokens,
    create_refresh_token,
    create_token,
    decode_token,
    hash_password,
)
from app.db.session import get_db_session
from app.main import create_app
from app.models.user import User


@pytest.fixture
def user() -> User:
    now = datetime.now(UTC)
    return User(
        id=1,
        username="test-user",
        email="user@example.com",
        is_active=True,
        is_superuser=True,
        auth_version=0,
        created_at=now,
        updated_at=now,
    )


@pytest.fixture
def session(user: User) -> Mock:
    session = Mock(spec=AsyncSession)
    session.get.return_value = user
    session.execute.return_value = Mock()
    session.execute.return_value.scalar_one_or_none.return_value = user
    return session


@pytest.fixture
def client(session: Mock, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(settings, "secret_key", token_urlsafe(48))
    app = create_app()
    app.dependency_overrides[get_db_session] = lambda: session
    return TestClient(app)


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def session_tokens(user: User, session_id: UUID | None = None) -> tuple[str, str, UUID, datetime]:
    issued_at = datetime.now(UTC).replace(microsecond=0)
    expires_at = issued_at + timedelta(days=1)
    session_id = session_id or uuid4()
    access, refresh = create_login_tokens(
        user_id=user.id,
        session_id=session_id,
        auth_version=user.auth_version,
        issued_at=issued_at,
        expires_at=expires_at,
        refresh_identifier=token_bytes(32),
    )
    return access, refresh, session_id, expires_at


def allow_session(session: Mock, user: User, session_id: UUID, expires_at: datetime) -> None:
    session.scalar.return_value = SimpleNamespace(
        id=session_id, user_id=user.id, expires_at=expires_at, revoked_at=None
    )


def login(client: TestClient, user: User) -> Response:
    password = token_urlsafe(24)
    user.hashed_password = hash_password(password)
    return client.post("/api/v1/auth/login", json={"username": user.username, "password": password})


def test_admin_login_refresh_and_current_user(
    client: TestClient, user: User, session: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    response = login(client, user)
    assert response.status_code == 200
    tokens = response.json()
    assert set(tokens) == {"access_token", "refresh_token", "token_type"}
    assert tokens["token_type"] == "bearer"

    claims = decode_token(tokens["refresh_token"], "refresh")
    session_id = UUID(claims["sid"])
    expires_at = datetime.fromtimestamp(claims["exp"], UTC)
    allow_session(session, user, session_id, expires_at)

    async def rotate(_session, _token):
        access, refresh, _, _ = session_tokens(user, session_id)
        return auth_sessions.RefreshResult(
            auth_sessions.TokenResponse(
                access_token=access,
                refresh_token=refresh,
            )
        )

    from app.services import auth_sessions

    monkeypatch.setattr(auth, "rotate_refresh_token", rotate)
    response = client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert response.status_code == 200
    refreshed = response.json()
    assert set(refreshed) == set(tokens)

    for pair in (tokens, refreshed):
        response = client.get("/api/v1/auth/me", headers=bearer(pair["access_token"]))
        assert response.status_code == 200
        assert response.json()["id"] == user.id
        assert response.json()["is_superuser"] is True
        assert "hashed_password" not in response.json()


def test_admin_can_read_contact_messages(client: TestClient, user: User, session: Mock) -> None:
    session.execute.return_value.scalars.return_value.all.return_value = []
    access, _, session_id, expires_at = session_tokens(user)
    allow_session(session, user, session_id, expires_at)
    response = client.get("/api/v1/contact", headers=bearer(access))
    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.parametrize(("active", "superuser"), [(True, False), (False, True)])
def test_login_requires_active_superuser(
    client: TestClient, user: User, active: bool, superuser: bool
) -> None:
    user.is_active = active
    user.is_superuser = superuser
    response = login(client, user)
    assert response.status_code == 403
    assert set(response.json()) == {"detail"}


def test_demotion_blocks_existing_tokens(
    client: TestClient, user: User, session: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    response = login(client, user)
    assert response.status_code == 200
    tokens = response.json()
    claims = decode_token(tokens["access_token"], "access")
    allow_session(
        session,
        user,
        UUID(claims["sid"]),
        datetime.fromtimestamp(claims["exp"], UTC) + timedelta(days=1),
    )
    user.is_superuser = False

    headers = bearer(tokens["access_token"])
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 403
    assert client.get("/api/v1/contact", headers=headers).status_code == 403
    assert client.delete("/api/v1/projects/1", headers=headers).status_code == 403

    async def reject_demotion(_session, _token):
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail="Administrator access required.")

    monkeypatch.setattr(auth, "rotate_refresh_token", reject_demotion)
    response = client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert response.status_code == 403
    assert set(response.json()) == {"detail"}


@pytest.mark.parametrize("deleted", [False, True])
def test_inactive_or_missing_account(
    client: TestClient, user: User, session: Mock, deleted: bool
) -> None:
    access, _, session_id, expires_at = session_tokens(user)
    refresh = create_refresh_token(str(user.id))
    allow_session(session, user, session_id, expires_at)
    if deleted:
        session.get.return_value = None
    else:
        user.is_active = False

    assert client.get("/api/v1/auth/me", headers=bearer(access)).status_code == 401
    response = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh})
    assert response.status_code == 401


def test_anonymous_request(client: TestClient) -> None:
    assert client.get("/api/v1/contact").status_code == 401


@pytest.mark.parametrize("kind", ["invalid", "expired", "refresh"])
def test_invalid_access_token(client: TestClient, user: User, kind: str) -> None:
    subject = str(user.id)
    if kind == "expired":
        token = create_token(subject, "access", timedelta(minutes=-1))
    elif kind == "refresh":
        token = create_refresh_token(subject)
    else:
        token = "not-a-jwt"
    assert client.get("/api/v1/contact", headers=bearer(token)).status_code == 401
