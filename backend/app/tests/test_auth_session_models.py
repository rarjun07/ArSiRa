"""Model and migration checks on the private PostgreSQL cluster from Task 4B.1."""

import asyncio
import hashlib
import os
import secrets
from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import delete, inspect, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import joinedload

from alembic import command
from app.models import AuthSession, RefreshTokenRecord, User
from scripts.verify_migrations import (
    BACKEND,
    connect,
    database_url,
    prepare,
    private_cluster,
    schema_dump,
)

BASELINE = "0001_initial_schema"
AUTH_REVISION = "0003_auth_rate_limit_buckets"
WINDOW_REVISION = "0004_rate_limit_window_identity"
ABOUT_REVISION = "0005_about_singleton"
REVISION = "0006_resume_documents"
DAY = timedelta(days=1)


@pytest.fixture(scope="module")
def postgres():
    # The standalone verifier clears its environment. Restore pytest's on teardown.
    with patch.dict(os.environ), private_cluster() as (root, binaries):
        asyncio.run(prepare(root))
        yield root, binaries


@pytest.fixture(scope="module")
def migrated(postgres):
    root, _ = postgres
    url = database_url(root, "migrated")
    with patch.dict(os.environ, ALEMBIC_DATABASE_URL=url.render_as_string()):
        config = Config(str(BACKEND / "alembic.ini"))
        command.upgrade(config, "head")
        command.check(config)
    return url


@pytest.fixture
async def db(migrated):
    engine = create_async_engine(migrated)
    try:
        async with engine.connect() as conn:
            await conn.begin()  # rolled back on close, including any committed savepoints
            async with AsyncSession(
                conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
            ) as session:
                yield session
    finally:
        await engine.dispose()


@pytest.fixture
async def login_session(db):
    user = User(email="user@example.invalid", username="fixture", hashed_password="unused")
    expires = datetime.now(timezone(timedelta(hours=5, minutes=30))) + 2 * DAY
    session = AuthSession(user=user, expires_at=expires)
    db.add(session)
    await db.flush()
    return session


def record(session):
    return RefreshTokenRecord(
        session_id=session.id,
        family_id=session.family_id,
        token_digest=hashlib.sha256(secrets.token_bytes(32)).digest(),
        expires_at=session.expires_at - DAY,
    )


async def rejected(db, statement, sqlstate):
    with pytest.raises(IntegrityError) as exc:
        async with db.begin_nested():
            await db.execute(statement.execution_options(synchronize_session=False))
    assert exc.value.orig.sqlstate == sqlstate


async def test_default_version_and_relationships(db, login_session):
    token = record(login_session)
    db.add(token)
    await db.commit()
    assert login_session.user.auth_version == 0
    assert isinstance(login_session.family_id, UUID)
    assert isinstance(login_session.id, UUID) and isinstance(token.id, UUID)
    db.expunge_all()
    loaded = await db.scalar(
        select(RefreshTokenRecord)
        .where(RefreshTokenRecord.token_digest == token.token_digest)
        .options(joinedload(RefreshTokenRecord.auth_session).joinedload(AuthSession.user))
    )
    session = loaded.auth_session
    assert loaded.id == token.id and len(loaded.token_digest) == 32
    assert session.id == login_session.id and session.family_id == loaded.family_id
    assert session.user.id == login_session.user_id and session.user.auth_version == 0
    assert session.expires_at == login_session.expires_at
    assert session.revoked_at is session.revocation_reason is session.last_activity_at is None
    assert loaded.revoked_at is loaded.consumed_at is loaded.replacement_id is None
    for value in (session.created_at, session.expires_at, loaded.issued_at, loaded.expires_at):
        assert value.utcoffset() is not None

    session.user.auth_version = 3
    session.last_activity_at = session.created_at
    session.revoked_at = session.created_at
    session.revocation_reason = "fixture"
    loaded.revoked_at = loaded.issued_at
    await db.commit()
    db.expunge_all()
    assert (await db.get(User, login_session.user_id)).auth_version == 3
    saved = await db.get(AuthSession, session.id)
    assert saved.last_activity_at == saved.revoked_at == session.created_at
    assert saved.revocation_reason == "fixture"
    assert (await db.get(RefreshTokenRecord, token.id)).revoked_at == loaded.issued_at


async def test_digest_constraints(db, login_session):
    first, second = record(login_session), record(login_session)
    db.add_all([first, second])
    await db.flush()
    target = update(RefreshTokenRecord).where(RefreshTokenRecord.id == second.id)
    await rejected(db, target.values(token_digest=first.token_digest), "23505")
    for length in (31, 33):
        await rejected(db, target.values(token_digest=bytes(length)), "23514")
    await rejected(db, target.values(token_digest=None), "23502")


async def test_session_constraints(db, login_session):
    target = update(AuthSession).where(AuthSession.id == login_session.id)
    created = login_session.created_at
    await rejected(db, target.values(user_id=-1), "23503")
    for values in [
        {"expires_at": created},
        {"revocation_reason": "missing timestamp"},
        {"revoked_at": created - DAY},
        {"last_activity_at": login_session.expires_at},
        {"last_activity_at": created + DAY, "revoked_at": created},
    ]:
        await rejected(db, target.values(**values), "23514")


async def test_family_and_replacement_constraints(db, login_session):
    other = AuthSession(user_id=login_session.user_id, expires_at=login_session.expires_at)
    db.add(other)
    await db.flush()
    await rejected(
        db,
        update(AuthSession)
        .where(AuthSession.id == other.id)
        .values(family_id=login_session.family_id),
        "23505",
    )
    first, successor, unrelated = record(login_session), record(login_session), record(other)
    db.add_all([first, successor, unrelated])
    await db.flush()
    target = update(RefreshTokenRecord).where(RefreshTokenRecord.id == first.id)
    await rejected(db, target.values(family_id=other.family_id), "23503")
    await rejected(db, target.values(session_id=uuid4()), "23503")
    for values in [
        {"expires_at": first.issued_at},
        {"consumed_at": first.expires_at},
        {"revoked_at": first.issued_at - DAY},
        {"replacement_id": successor.id},
        {"replacement_id": first.id, "consumed_at": first.issued_at},
    ]:
        await rejected(db, target.values(**values), "23514")
    await rejected(
        db, target.values(consumed_at=first.issued_at, replacement_id=unrelated.id), "23503"
    )


@pytest.mark.parametrize("parent", [AuthSession, User])
async def test_replacement_and_deletion_policy(db, login_session, parent):
    first, successor, third = (record(login_session) for _ in range(3))
    db.add_all([first, successor, third])
    await db.flush()
    first.consumed_at = first.issued_at
    first.replacement_id = successor.id
    await db.commit()
    db.expunge_all()
    loaded = await db.get(
        RefreshTokenRecord, first.id, options=[joinedload(RefreshTokenRecord.replacement)]
    )
    assert loaded.replacement.id == successor.id
    assert loaded.consumed_at == first.issued_at
    await rejected(
        db, delete(RefreshTokenRecord).where(RefreshTokenRecord.id == successor.id), "23503"
    )
    await rejected(
        db,
        update(RefreshTokenRecord)
        .where(RefreshTokenRecord.id == third.id)
        .values(consumed_at=third.issued_at, replacement_id=successor.id),
        "23505",
    )
    key = login_session.id if parent is AuthSession else login_session.user_id
    await db.execute(delete(parent).where(parent.id == key))
    db.expunge_all()
    assert await db.get(AuthSession, login_session.id) is None
    assert await db.scalar(select(RefreshTokenRecord.id)) is None
    assert (await db.get(User, login_session.user_id) is None) == (parent is User)


async def test_postgres_indexes_and_timestamp_types(db):
    def verify(connection):
        schema = inspect(connection)
        for table, required in {
            "auth_sessions": {"user_id": False, "family_id": True, "expires_at": False},
            "refresh_token_records": {
                "family_id": False,
                "expires_at": False,
                "token_digest": True,
                "replacement_id": True,
            },
            "auth_rate_limit_buckets": {("expires_at",): False},
        }.items():
            if table != "auth_rate_limit_buckets":
                assert schema.get_pk_constraint(table)["constrained_columns"] == ["id"]
            indexes = {tuple(i["column_names"]): i["unique"] for i in schema.get_indexes(table)}
            for name, unique in required.items():
                columns = name if isinstance(name, tuple) else (name,)
                assert indexes[columns] == unique
            for col in schema.get_columns(table):
                if col["name"].endswith("_at"):
                    assert col["type"].timezone
            if table == "auth_rate_limit_buckets":
                assert "window_seconds" in {col["name"] for col in schema.get_columns(table)}
                assert (
                    "category",
                    "key_digest",
                    "window_seconds",
                    "window_start",
                ) in {
                    tuple(item["column_names"])
                    for item in schema.get_unique_constraints(table)
                }
                checks = {item["name"] for item in schema.get_check_constraints(table)}
                assert "ck_auth_rate_limit_window_positive" in checks
                assert "ck_auth_rate_limit_window_expiry" in checks
            if table == "refresh_token_records":
                assert indexes[("session_id", "id")]

    await (await db.connection()).run_sync(verify)


async def existing_user(root, *, seed=False):
    conn = await connect(root, "initialized")
    try:
        if seed:
            await conn.execute(
                "INSERT INTO users (username,email,hashed_password,is_active,is_superuser) "
                "VALUES ('existing','existing@example.invalid','unused',false,true)"
            )
        return dict(await conn.fetchrow("SELECT tableoid, ctid, * FROM users"))
    finally:
        await conn.close()


def test_upgrade_downgrade_reupgrade_preserves_users(postgres, migrated):
    root, binaries = postgres
    config = Config(str(BACKEND / "alembic.ini"))
    scripts = ScriptDirectory.from_config(config)
    assert scripts.get_heads() == [REVISION]
    assert scripts.get_revision(REVISION).down_revision == ABOUT_REVISION
    assert scripts.get_revision(ABOUT_REVISION).down_revision == WINDOW_REVISION
    assert scripts.get_revision(WINDOW_REVISION).down_revision == AUTH_REVISION
    url = database_url(root, "initialized")
    with patch.dict(os.environ, ALEMBIC_DATABASE_URL=url.render_as_string()):
        command.upgrade(config, BASELINE)
        original = asyncio.run(existing_user(root, seed=True))

        command.upgrade(config, REVISION)
        command.check(config)
        upgraded = schema_dump(binaries, root, "initialized")
        assert upgraded == schema_dump(binaries, root, "migrated")
        assert asyncio.run(existing_user(root)) == {**original, "auth_version": 0}

        with pytest.raises(
            NotImplementedError,
            match="Removing the About singleton invariant requires separate review",
        ):
            command.downgrade(config, BASELINE)
        assert schema_dump(binaries, root, "initialized") == upgraded
        assert asyncio.run(existing_user(root)) == {**original, "auth_version": 0}

        command.upgrade(config, REVISION)
        command.check(config)
        assert schema_dump(binaries, root, "initialized") == upgraded
        assert asyncio.run(existing_user(root)) == {**original, "auth_version": 0}


def test_window_identity_migration_backfills_existing_buckets(postgres):
    root, _ = postgres

    async def create_database():
        conn = await connect(root, "postgres")
        try:
            await conn.execute("CREATE DATABASE rate_window_backfill")
        finally:
            await conn.close()

    asyncio.run(create_database())

    config = Config(str(BACKEND / "alembic.ini"))
    url = database_url(root, "rate_window_backfill")
    start = datetime(2026, 1, 1, tzinfo=UTC)
    with patch.dict(os.environ, ALEMBIC_DATABASE_URL=url.render_as_string()):
        command.upgrade(config, "0003_auth_rate_limit_buckets")

        async def insert_legacy_bucket():
            conn = await connect(root, "rate_window_backfill")
            try:
                await conn.execute(
                    "INSERT INTO auth_rate_limit_buckets "
                    "(category,key_digest,window_start,expires_at,request_count) "
                    "VALUES ($1,$2,$3,$4,1)",
                    "migration-test",
                    bytes.fromhex("11" * 32),
                    start,
                    start + timedelta(seconds=60),
                )
            finally:
                await conn.close()

        asyncio.run(insert_legacy_bucket())

        command.upgrade(config, WINDOW_REVISION)

    async def fetch_backfilled_bucket():
        conn = await connect(root, "rate_window_backfill")
        try:
            return await conn.fetchrow(
                "SELECT window_seconds FROM auth_rate_limit_buckets "
                "WHERE category = 'migration-test'"
            )
        finally:
            await conn.close()

    row = asyncio.run(fetch_backfilled_bucket())
    assert row["window_seconds"] == 60

    with patch.dict(os.environ, ALEMBIC_DATABASE_URL=url.render_as_string()):
        command.upgrade(config, REVISION)
        command.check(config)

    row_after_head = asyncio.run(fetch_backfilled_bucket())
    assert row_after_head["window_seconds"] == 60
