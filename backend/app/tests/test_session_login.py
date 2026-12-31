"""End-to-end login checks on a socket-only, disposable PostgreSQL cluster."""

import asyncio
import base64
import hashlib
import os
import re
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import pytest
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from alembic import command
from app.api.v1 import auth
from app.core import security
from app.db.session import get_db_session
from app.main import create_app
from app.models import AuthSession, RefreshTokenRecord, User
from app.schemas.auth import TokenResponse
from scripts import reset_admin_password
from scripts.verify_migrations import BACKEND, database_url, prepare, private_cluster


@pytest.fixture(scope="module")
def migrated():
    with patch.dict(os.environ), private_cluster() as (root, _):
        asyncio.run(prepare(root))
        url = database_url(root, "migrated")
        os.environ["ALEMBIC_DATABASE_URL"] = url.render_as_string()
        command.upgrade(Config(str(BACKEND / "alembic.ini")), "head")
        yield url


@pytest.fixture(scope="module")
def password_pair():
    password = token_urlsafe(24)
    return password, security.hash_password(password)


@pytest.fixture
async def sessions(migrated, monkeypatch):
    engine = create_async_engine(migrated, hide_parameters=True)
    async def allow_rate_limit(*_args, **_kwargs):
        return None

    monkeypatch.setattr(auth, "enforce_auth_rate_limit", allow_rate_limit)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


@pytest.fixture
async def admin(sessions, password_pair):
    name = uuid4().hex
    user = User(
        username=name,
        email=f"{name}@example.invalid",
        hashed_password=password_pair[1],
        is_active=True,
        is_superuser=True,
        auth_version=7,
    )
    async with sessions.begin() as db:
        db.add(user)
    return user


@pytest.fixture
async def request_db(sessions):
    async with sessions() as session:
        yield session


@pytest.fixture
async def login(request_db, admin, password_pair):
    app = create_app()

    async def database():
        async with request_db:
            yield request_db

    app.dependency_overrides[get_db_session] = database
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:

        async def post(username=None, password=None):
            return await client.post(
                "/api/v1/auth/login",
                json={
                    "username": username or admin.username,
                    "password": password or password_pair[0],
                },
            )

        yield post


@pytest.fixture
async def refresh(sessions):
    app = create_app()

    async def database():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_db_session] = database
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:

        async def post(token):
            return await client.post("/api/v1/auth/refresh", json={"refresh_token": token})

        yield post


@pytest.fixture
async def api_client(sessions):
    app = create_app()

    async def database():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_db_session] = database
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


def access_token(user_id: int, session_id: UUID, auth_version: object = 7, **claims) -> str:
    now = int(datetime.now(UTC).timestamp())
    payload = {
        "sub": str(user_id),
        "type": "access",
        "sid": str(session_id),
        "ver": auth_version,
        "iat": now,
        "exp": now + 120,
        **claims,
    }
    return security.jwt.encode(payload, security.settings.secret_key, algorithm="HS256")


async def add_session(sessions, user: User, *, created_at=None, expires_at=None, revoked_at=None):
    now = datetime.now(UTC).replace(microsecond=0)
    async with sessions.begin() as db:
        auth_session = AuthSession(
            user_id=user.id,
            created_at=created_at or now,
            expires_at=expires_at or now + timedelta(days=1),
            revoked_at=revoked_at,
        )
        db.add(auth_session)
        await db.flush()
        return auth_session.id


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def persisted_counts(sessions, admin):
    # A separate connection must see only committed work.
    async with sessions() as db:
        ids = select(AuthSession.id).where(AuthSession.user_id == admin.id)
        logins = await db.scalar(select(func.count()).select_from(ids.subquery()))
        records = await db.scalar(
            select(func.count())
            .select_from(RefreshTokenRecord)
            .where(RefreshTokenRecord.session_id.in_(ids))
        )
        return logins, records


async def test_valid_access_token_requires_active_session(login, api_client, admin):
    response = await login()
    assert response.status_code == 200
    token = response.json()["access_token"]

    response = await api_client.get("/api/v1/auth/me", headers=bearer(token))
    assert response.status_code == 200
    assert response.json()["id"] == admin.id


@pytest.mark.parametrize(
    "change",
    [
        {"remove": "sid"},
        {"sid": "not-a-uuid"},
        {"sid": str(uuid4()).upper()},
        {"remove": "ver"},
        {"ver": True},
        {"ver": -1},
    ],
)
async def test_access_token_requires_strict_session_claims(change, login, api_client, admin):
    token = (await login()).json()["access_token"]
    claims = security.decode_token(token, "access")
    if "remove" in change:
        claims.pop(change["remove"])
    else:
        claims.update({key: value for key, value in change.items() if key != "remove"})
    token = security.jwt.encode(claims, security.settings.secret_key, algorithm="HS256")

    response = await api_client.get("/api/v1/auth/me", headers=bearer(token))
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid authentication token."}


async def test_access_token_rejects_wrong_version_missing_and_other_users_session(
    login, api_client, sessions, admin
):
    pair = (await login()).json()
    claims = security.decode_token(pair["access_token"], "access")
    wrong_version = access_token(admin.id, UUID(claims["sid"]), admin.auth_version + 1)
    assert (
        await api_client.get("/api/v1/auth/me", headers=bearer(wrong_version))
    ).status_code == 401

    missing_session = access_token(admin.id, uuid4(), admin.auth_version)
    assert (
        await api_client.get("/api/v1/auth/me", headers=bearer(missing_session))
    ).status_code == 401

    other = User(
        username=uuid4().hex,
        email=f"{uuid4().hex}@example.invalid",
        hashed_password="unused",
        is_active=True,
        is_superuser=True,
        auth_version=admin.auth_version,
    )
    async with sessions.begin() as db:
        db.add(other)
        await db.flush()
    other_session = await add_session(sessions, other)
    unrelated = access_token(admin.id, other_session, admin.auth_version)
    response = await api_client.get("/api/v1/auth/me", headers=bearer(unrelated))
    assert response.status_code == 401


@pytest.mark.parametrize("state", ["revoked", "expired"])
async def test_access_token_rejects_revoked_or_expired_session(
    state, login, api_client, sessions, admin
):
    pair = (await login()).json()
    claims = security.decode_token(pair["access_token"], "access")
    now = datetime.now(UTC).replace(microsecond=0)
    if state == "revoked":
        session_id = await add_session(
            sessions, admin, created_at=now - timedelta(minutes=1), revoked_at=now
        )
    else:
        session_id = await add_session(
            sessions,
            admin,
            created_at=now - timedelta(hours=1),
            expires_at=now - timedelta(seconds=1),
        )
    token = access_token(admin.id, session_id, claims["ver"])

    response = await api_client.get("/api/v1/auth/me", headers=bearer(token))
    assert response.status_code == 401


@pytest.mark.parametrize(
    ("active", "superuser", "expected"), [(False, True, 401), (True, False, 403)]
)
async def test_access_token_rechecks_current_user_privileges(
    active, superuser, expected, login, api_client, sessions, admin
):
    pair = (await login()).json()
    async with sessions.begin() as db:
        user = await db.get(User, admin.id)
        user.is_active = active
        user.is_superuser = superuser

    response = await api_client.get("/api/v1/auth/me", headers=bearer(pair["access_token"]))
    assert response.status_code == expected


async def test_replay_revocation_invalidates_previous_access_token(login, refresh, api_client):
    pair = (await login()).json()
    old_access = pair["access_token"]
    assert (await refresh(pair["refresh_token"])).status_code == 200
    assert (await refresh(pair["refresh_token"])).status_code == 401

    response = await api_client.get("/api/v1/auth/me", headers=bearer(old_access))
    assert response.status_code == 401


async def test_logout_revokes_only_current_session_and_is_idempotent(
    login, refresh, api_client, sessions, admin
):
    first = (await login()).json()
    second = (await login()).json()
    first_claims = security.decode_token(first["refresh_token"], "refresh")
    second_claims = security.decode_token(second["refresh_token"], "refresh")

    response = await api_client.post(
        "/api/v1/auth/logout", headers=bearer(first["access_token"])
    )
    assert response.status_code == 204
    repeated = await api_client.post(
        "/api/v1/auth/logout", headers=bearer(first["access_token"])
    )
    assert repeated.status_code == 204
    assert (
        await api_client.get("/api/v1/auth/me", headers=bearer(first["access_token"]))
    ).status_code == 401
    assert (await refresh(first["refresh_token"])).status_code == 401
    assert (
        await api_client.get("/api/v1/auth/me", headers=bearer(second["access_token"]))
    ).status_code == 200
    assert (await refresh(second["refresh_token"])).status_code == 200

    async with sessions() as db:
        first_session = await db.get(AuthSession, UUID(first_claims["sid"]))
        second_session = await db.get(AuthSession, UUID(second_claims["sid"]))
        assert first_session.revoked_at is not None
        assert first_session.revocation_reason == "logout"
        assert second_session.revoked_at is None
        first_records = list(
            await db.scalars(
                select(RefreshTokenRecord).where(
                    RefreshTokenRecord.session_id == first_session.id
                )
            )
        )
        second_records = list(
            await db.scalars(
                select(RefreshTokenRecord).where(
                    RefreshTokenRecord.session_id == second_session.id
                )
            )
        )
        assert first_records and all(record.revoked_at == first_session.revoked_at for record in first_records)
        assert second_records and all(record.revoked_at is None for record in second_records)


async def test_logout_commits_before_waiting_refresh_and_refresh_fails(
    login, refresh, api_client, sessions, admin, monkeypatch
):
    pair = (await login()).json()
    revoke_ready = asyncio.Event()
    allow_logout_commit = asyncio.Event()
    refresh_started = asyncio.Event()
    backend_pids = []
    original_revoke = auth.revoke_auth_session
    original_rotate = auth.rotate_refresh_token

    async def pause_revoke(session, *, user_id, session_id):
        backend_pids.append(await session.scalar(text("SELECT pg_backend_pid()")))
        await original_revoke(session, user_id=user_id, session_id=session_id)
        revoke_ready.set()
        await allow_logout_commit.wait()

    async def observe_refresh(session, raw_token):
        backend_pids.append(await session.scalar(text("SELECT pg_backend_pid()")))
        refresh_started.set()
        return await original_rotate(session, raw_token)

    monkeypatch.setattr(auth, "revoke_auth_session", pause_revoke)
    monkeypatch.setattr(auth, "rotate_refresh_token", observe_refresh)
    logout_task = asyncio.create_task(
        api_client.post("/api/v1/auth/logout", headers=bearer(pair["access_token"]))
    )
    try:
        await revoke_ready.wait()
        refresh_task = asyncio.create_task(refresh(pair["refresh_token"]))
        await refresh_started.wait()
        allow_logout_commit.set()
        logout_response, refresh_response = await asyncio.gather(logout_task, refresh_task)
    finally:
        allow_logout_commit.set()

    assert len(set(backend_pids)) == 2
    assert logout_response.status_code == 204
    assert refresh_response.status_code == 401
    assert await persisted_counts(sessions, admin) == (1, 1)


async def test_refresh_commits_before_logout_and_new_successor_is_revoked(
    login, refresh, api_client, sessions, admin, monkeypatch
):
    pair = (await login()).json()
    refresh_ready = asyncio.Event()
    allow_refresh_commit = asyncio.Event()
    logout_started = asyncio.Event()
    backend_pids = []
    original_revoke = auth.revoke_auth_session
    original_rotate = auth.rotate_refresh_token

    async def pause_refresh(session, raw_token):
        backend_pids.append(await session.scalar(text("SELECT pg_backend_pid()")))
        result = await original_rotate(session, raw_token)
        refresh_ready.set()
        await allow_refresh_commit.wait()
        return result

    async def observe_revoke(session, *, user_id, session_id):
        backend_pids.append(await session.scalar(text("SELECT pg_backend_pid()")))
        logout_started.set()
        return await original_revoke(session, user_id=user_id, session_id=session_id)

    monkeypatch.setattr(auth, "rotate_refresh_token", pause_refresh)
    monkeypatch.setattr(auth, "revoke_auth_session", observe_revoke)
    refresh_task = asyncio.create_task(refresh(pair["refresh_token"]))
    try:
        await refresh_ready.wait()
        logout_task = asyncio.create_task(
            api_client.post("/api/v1/auth/logout", headers=bearer(pair["access_token"]))
        )
        await logout_started.wait()
        allow_refresh_commit.set()
        refresh_response, logout_response = await asyncio.gather(refresh_task, logout_task)
    finally:
        allow_refresh_commit.set()

    assert len(set(backend_pids)) == 2
    assert refresh_response.status_code == 200
    assert logout_response.status_code == 204
    new_pair = refresh_response.json()
    assert (
        await api_client.get("/api/v1/auth/me", headers=bearer(new_pair["access_token"]))
    ).status_code == 401
    assert (await refresh(new_pair["refresh_token"])).status_code == 401
    assert await persisted_counts(sessions, admin) == (1, 2)


async def test_public_health_route_does_not_require_auth_session(api_client):
    response = await api_client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


async def test_login_persists_only_digest(login, sessions, admin, monkeypatch, caplog):
    monkeypatch.setattr(security.settings, "access_token_expire_minutes", 13)
    monkeypatch.setattr(security.settings, "refresh_token_expire_days", 2)
    response = await login(username=admin.email)
    assert response.status_code == 200
    pair = response.json()
    assert set(pair) == {"access_token", "refresh_token", "token_type"}
    assert pair["token_type"] == "bearer"
    access = security.decode_token(pair["access_token"], "access")
    refresh = security.decode_token(pair["refresh_token"], "refresh")
    assert set(access) == {"sub", "type", "sid", "ver", "iat", "exp"}
    assert set(refresh) == set(access) | {"jti"}
    assert access["sub"] == refresh["sub"] == str(admin.id)
    assert access["ver"] == refresh["ver"] == 7
    assert access["sid"] == refresh["sid"] == str(UUID(access["sid"]))
    assert access["iat"] == refresh["iat"]
    assert access["exp"] - access["iat"] == 13 * 60
    assert refresh["exp"] - refresh["iat"] == 2 * 86400

    jti = refresh["jti"]
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", jti)
    identifier = base64.urlsafe_b64decode(jti + "=")
    assert len(identifier) == 32
    assert base64.urlsafe_b64encode(identifier).rstrip(b"=").decode("ascii") == jti
    assert await persisted_counts(sessions, admin) == (1, 1)
    async with sessions() as db:
        stored = await db.get(AuthSession, UUID(access["sid"]))
        record = (
            await db.scalars(
                select(RefreshTokenRecord).where(RefreshTokenRecord.session_id == stored.id)
            )
        ).one()
        assert stored.user_id == admin.id
        assert stored.family_id == record.family_id
        assert stored.created_at == record.issued_at == datetime.fromtimestamp(access["iat"], UTC)
        assert stored.expires_at == record.expires_at == datetime.fromtimestamp(refresh["exp"], UTC)
        assert access["exp"] <= stored.expires_at.timestamp()
        assert record.token_digest == hashlib.sha256(identifier).digest()
        assert record.consumed_at is record.revoked_at is record.replacement_id is None
        rows = await db.scalar(
            text(
                "SELECT row_to_json(s)::text || row_to_json(t)::text FROM auth_sessions s "
                "JOIN refresh_token_records t ON t.session_id = s.id WHERE s.id = :sid"
            ),
            {"sid": stored.id},
        )
        for value in (jti, identifier.hex(), pair["refresh_token"], pair["access_token"]):
            if value in rows or value in caplog.text:
                pytest.fail("Raw credential material persisted or logged")

    another = (await login()).json()
    next_refresh = security.decode_token(another["refresh_token"], "refresh")
    assert next_refresh["sid"] != refresh["sid"]
    assert next_refresh["jti"] != jti
    assert await persisted_counts(sessions, admin) == (2, 2)


def test_access_expiration_clamped_to_short_deadline():
    issued = datetime.now(UTC).replace(microsecond=0)
    deadline = issued + timedelta(seconds=30)
    access, refresh = security.create_login_tokens(
        user_id=1,
        session_id=uuid4(),
        auth_version=0,
        issued_at=issued,
        expires_at=deadline,
        refresh_identifier=os.urandom(32),
    )
    for token, purpose in [(access, "access"), (refresh, "refresh")]:
        assert security.decode_token(token, purpose)["exp"] == int(deadline.timestamp())


@pytest.mark.parametrize(
    "case, expected", [("missing", 401), ("password", 401), ("inactive", 401), ("ordinary", 401)]
)
async def test_denied_login_creates_nothing(case, expected, login, sessions, admin):
    if case in {"inactive", "ordinary"}:
        async with sessions.begin() as db:
            user = await db.get(User, admin.id)
            if case == "inactive":
                user.is_active = False
            else:
                user.is_superuser = False
    response = await login(
        username="missing" if case == "missing" else None,
        password=token_urlsafe(24) if case == "password" else None,
    )
    assert response.status_code == expected
    assert set(response.json()) == {"detail"}
    assert await persisted_counts(sessions, admin) == (0, 0)


@pytest.mark.parametrize(
    "changes, expected",
    [
        ({"hashed_password": "changed"}, 401),
        ({"auth_version": 8}, 401),
        ({"is_active": False}, 401),
        ({"is_superuser": False}, 401),
        ({"username": "renamed"}, 401),
    ],
)
async def test_account_changed_before_lock(changes, expected, login, sessions, admin, monkeypatch):
    # Commit an independent change after bcrypt succeeds but before the locked reload.
    async def verify_then_change(*args):
        result = await asyncio.to_thread(*args)
        assert result
        async with sessions.begin() as other:
            await other.execute(text("SET LOCAL lock_timeout = '2s'"))
            await other.execute(update(User).where(User.id == admin.id).values(**changes))
        return result

    monkeypatch.setattr(auth, "to_thread", verify_then_change)
    response = await login()
    assert response.status_code == expected
    assert await persisted_counts(sessions, admin) == (0, 0)


async def test_user_lock_held_until_commit(login, sessions, request_db, admin):
    commit = request_db.commit
    observed = []

    async def check_then_commit():
        async with sessions.begin() as other:
            try:
                await other.execute(
                    text("SELECT id FROM users WHERE id = :id FOR NO KEY UPDATE NOWAIT"),
                    {"id": admin.id},
                )
            except DBAPIError as error:
                observed.append(error.orig.sqlstate)
                await other.rollback()
        await commit()

    with patch.object(request_db, "commit", side_effect=check_then_commit) as attempt:
        response = await login()
    assert response.status_code == 200
    assert observed == ["55P03"]
    attempt.assert_awaited_once()


async def test_refresh_rotates_atomically_and_persists_only_digest(login, refresh, sessions, admin):
    initial = (await login()).json()
    old = security.decode_token(initial["refresh_token"], "refresh")
    response = await refresh(initial["refresh_token"])
    assert response.status_code == 200
    pair = response.json()
    next_claims = security.decode_token(pair["refresh_token"], "refresh")
    assert next_claims["sid"] == old["sid"]
    assert next_claims["jti"] != old["jti"]
    assert next_claims["ver"] == old["ver"]
    assert security.decode_token(pair["access_token"], "access")["sid"] == old["sid"]

    async with sessions() as db:
        auth_session = await db.get(AuthSession, UUID(old["sid"]))
        rows = list(
            await db.scalars(
                select(RefreshTokenRecord)
                .where(RefreshTokenRecord.session_id == auth_session.id)
                .order_by(RefreshTokenRecord.issued_at, RefreshTokenRecord.id)
            )
        )
        assert len(rows) == 2
        previous = next(row for row in rows if row.consumed_at is not None)
        successor = next(row for row in rows if row.consumed_at is None)
        identifier = base64.urlsafe_b64decode(next_claims["jti"] + "=")
        assert (
            previous.token_digest
            == hashlib.sha256(base64.urlsafe_b64decode(old["jti"] + "=")).digest()
        )
        assert previous.replacement_id == successor.id
        assert successor.token_digest == hashlib.sha256(identifier).digest()
        assert auth_session.last_activity_at == previous.consumed_at
        serialized = str([(row.token_digest.hex(), row.replacement_id) for row in rows])
        assert next_claims["jti"] not in serialized
    assert await persisted_counts(sessions, admin) == (1, 2)


async def test_refresh_replay_revokes_only_its_session(login, refresh, sessions, admin):
    first = (await login()).json()
    second = (await login()).json()
    first_claims = security.decode_token(first["refresh_token"], "refresh")
    second_claims = security.decode_token(second["refresh_token"], "refresh")
    rotated = await refresh(first["refresh_token"])
    assert rotated.status_code == 200

    replay = await refresh(first["refresh_token"])
    assert replay.status_code == 401
    async with sessions() as db:
        first_session = await db.get(AuthSession, UUID(first_claims["sid"]))
        second_session = await db.get(AuthSession, UUID(second_claims["sid"]))
        assert first_session.revoked_at is not None
        assert first_session.revocation_reason == "refresh_token_replay"
        first_rows = list(
            await db.scalars(
                select(RefreshTokenRecord).where(RefreshTokenRecord.session_id == first_session.id)
            )
        )
        assert all(row.revoked_at == first_session.revoked_at for row in first_rows)
        assert second_session.revoked_at is None
        assert all(
            row.revoked_at is None
            for row in await db.scalars(
                select(RefreshTokenRecord).where(RefreshTokenRecord.session_id == second_session.id)
            )
        )


async def test_concurrent_refresh_uses_independent_connections(
    login, refresh, sessions, admin, monkeypatch
):
    initial = (await login()).json()
    token = initial["refresh_token"]
    original_rotate = auth.rotate_refresh_token
    barrier = asyncio.Barrier(2)
    backend_pids = []

    async def start_together(session, raw_token):
        # Keep both transactions active on independent PostgreSQL connections
        # before racing for the same session and refresh-token locks.
        backend_pids.append(await session.scalar(text("SELECT pg_backend_pid()")))
        await barrier.wait()
        return await original_rotate(session, raw_token)

    monkeypatch.setattr(auth, "rotate_refresh_token", start_together)
    responses = await asyncio.gather(refresh(token), refresh(token))
    assert len(backend_pids) == 2
    assert len(set(backend_pids)) == 2
    assert sorted(response.status_code for response in responses) == [200, 401]
    claims = security.decode_token(token, "refresh")
    async with sessions() as db:
        auth_session = await db.get(AuthSession, UUID(claims["sid"]))
        records = list(
            await db.scalars(
                select(RefreshTokenRecord).where(RefreshTokenRecord.session_id == auth_session.id)
            )
        )
        assert auth_session.revocation_reason == "refresh_token_replay"
        assert len(records) == 2
        assert all(record.revoked_at is not None for record in records)


async def test_refresh_lost_commit_ack_never_returns_or_retries(
    login, refresh, sessions, admin, monkeypatch
):
    initial = (await login()).json()
    original_commit = AsyncSession.commit
    calls = 0

    async def commit_then_lose_ack(session):
        nonlocal calls
        calls += 1
        await original_commit(session)
        raise ConnectionError("simulated lost commit acknowledgement")

    monkeypatch.setattr(AsyncSession, "commit", commit_then_lose_ack)
    response = await refresh(initial["refresh_token"])
    monkeypatch.setattr(AsyncSession, "commit", original_commit)
    assert response.status_code == 503
    assert response.json() == {"detail": "Authentication service temporarily unavailable."}
    assert calls == 1
    assert await persisted_counts(sessions, admin) == (1, 2)


async def test_refresh_failure_before_commit_rolls_back_without_consuming_token(
    login, refresh, sessions, admin, monkeypatch
):
    initial = (await login()).json()
    original_rotate = auth.rotate_refresh_token

    async def rotate_then_fail(session, raw_token):
        await original_rotate(session, raw_token)
        raise RuntimeError("simulated response preparation failure")

    monkeypatch.setattr(auth, "rotate_refresh_token", rotate_then_fail)
    response = await refresh(initial["refresh_token"])
    assert response.status_code == 503
    assert await persisted_counts(sessions, admin) == (1, 1)

    monkeypatch.setattr(auth, "rotate_refresh_token", original_rotate)
    recovered = await refresh(initial["refresh_token"])
    assert recovered.status_code == 200
    assert await persisted_counts(sessions, admin) == (1, 2)


async def _run_password_reset(sessions, monkeypatch, username, password):
    monkeypatch.setattr(reset_admin_password, "AsyncSessionLocal", sessions)
    monkeypatch.setattr(
        reset_admin_password, "engine", type("Engine", (), {"dispose": AsyncMock()})()
    )
    monkeypatch.setattr(reset_admin_password, "getpass", lambda _prompt: password)
    monkeypatch.setattr("sys.argv", ["reset_admin_password", "--username", username])
    await reset_admin_password.main()


async def test_password_reset_invalidates_tokens_and_preserves_other_sessions(
    login, api_client, refresh, sessions, admin, monkeypatch
):
    previous_pair = (await login()).json()
    replacement_password = token_urlsafe(24)
    other_password = token_urlsafe(24)
    other_name = uuid4().hex
    other = User(
        username=other_name,
        email=f"{other_name}@example.invalid",
        hashed_password=security.hash_password(other_password),
        is_active=True,
        is_superuser=True,
        auth_version=3,
    )
    async with sessions.begin() as db:
        db.add(other)

    other_login = await api_client.post(
        "/api/v1/auth/login", json={"username": other_name, "password": other_password}
    )
    assert other_login.status_code == 200
    other_pair = other_login.json()

    await _run_password_reset(sessions, monkeypatch, admin.username, replacement_password)

    assert (
        await api_client.get(
            "/api/v1/auth/me", headers=bearer(previous_pair["access_token"])
        )
    ).status_code == 401
    assert (await refresh(previous_pair["refresh_token"])).status_code == 401
    assert (
        await api_client.get("/api/v1/auth/me", headers=bearer(other_pair["access_token"]))
    ).status_code == 200
    assert (await refresh(other_pair["refresh_token"])).status_code == 200

    new_login = await api_client.post(
        "/api/v1/auth/login",
        json={"username": admin.username, "password": replacement_password},
    )
    assert new_login.status_code == 200
    new_pair = new_login.json()
    assert (
        await api_client.get("/api/v1/auth/me", headers=bearer(new_pair["access_token"]))
    ).status_code == 200
    assert (await refresh(new_pair["refresh_token"])).status_code == 200

    async with sessions() as db:
        updated_admin = await db.get(User, admin.id)
        updated_other = await db.get(User, other.id)
        assert security.verify_password(replacement_password, updated_admin.hashed_password)
        assert updated_admin.auth_version == admin.auth_version + 1
        assert updated_other.auth_version == other.auth_version


async def test_password_reset_commit_failure_rolls_back_hash_and_auth_version(
    sessions, admin, monkeypatch
):
    old_hash = admin.hashed_password
    old_version = admin.auth_version
    replacement_password = token_urlsafe(24)

    async def fail_commit(_session):
        raise ConnectionError("simulated password reset commit failure")

    monkeypatch.setattr(reset_admin_password, "AsyncSessionLocal", sessions)
    monkeypatch.setattr(
        reset_admin_password, "engine", type("Engine", (), {"dispose": AsyncMock()})()
    )
    monkeypatch.setattr(reset_admin_password, "getpass", lambda _prompt: replacement_password)
    monkeypatch.setattr("sys.argv", ["reset_admin_password", "--username", admin.username])
    monkeypatch.setattr(AsyncSession, "commit", fail_commit)

    with pytest.raises(ConnectionError, match="simulated password reset commit failure"):
        await reset_admin_password.main()

    async with sessions() as db:
        unchanged = await db.get(User, admin.id)
        assert unchanged.hashed_password == old_hash
        assert unchanged.auth_version == old_version


@pytest.mark.parametrize(
    "stage",
    [
        "session_flush",
        "record_flush",
        "signing",
        "serialization",
        "before_commit",
        "lost_ack",
        "rollback_failure",
    ],
)
async def test_failure_never_returns_credentials(
    stage, login, sessions, request_db, admin, monkeypatch, caplog
):
    marker = token_urlsafe(24)
    flush = request_db.flush
    commit = request_db.commit
    calls = 0

    async def flush_or_fail():
        nonlocal calls
        calls += 1
        await flush()
        if (calls == 1 and stage == "session_flush") or (calls == 2 and stage == "record_flush"):
            raise RuntimeError(marker)

    async def commit_or_fail():
        if stage in {"before_commit", "rollback_failure"}:
            raise ConnectionError(marker)
        await commit()
        if stage == "lost_ack":
            # PostgreSQL committed but the caller never received the acknowledgement.
            raise ConnectionError(marker)

    def fail(*args, **kwargs):
        raise RuntimeError(marker)

    if stage == "signing":
        monkeypatch.setattr(security.jwt, "encode", fail)
    if stage == "serialization":
        monkeypatch.setattr(TokenResponse, "model_dump_json", fail)
    rollback = AsyncMock(wraps=request_db.rollback)
    if stage == "rollback_failure":
        rollback.side_effect = RuntimeError(marker)
    monkeypatch.setattr(request_db, "rollback", rollback)
    monkeypatch.setattr(request_db, "flush", flush_or_fail)
    attempt = AsyncMock(side_effect=commit_or_fail)
    monkeypatch.setattr(request_db, "commit", attempt)
    response = await login()
    assert response.status_code == 503
    assert response.json() == {"detail": "Authentication service temporarily unavailable."}
    assert marker not in caplog.text
    rollback.assert_awaited_once()
    if stage in {"before_commit", "lost_ack", "rollback_failure"}:
        attempt.assert_awaited_once()
    else:
        attempt.assert_not_awaited()
    assert await persisted_counts(sessions, admin) == ((1, 1) if stage == "lost_ack" else (0, 0))
