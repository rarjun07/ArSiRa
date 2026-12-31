"""PostgreSQL integration tests for the rate-limit storage foundation."""

import asyncio
import hashlib
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from secrets import token_bytes
from unittest.mock import patch
from uuid import uuid4

import asyncpg
import pytest
from alembic.config import Config
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

from alembic import command
from app.models.auth_session import AuthRateLimitBucket, AuthRateLimitCapacity
from app.services.rate_limit_storage import (
    BucketCapacityExhausted,
    BucketSpec,
    RateLimitDecision,
    cleanup_expired_buckets,
    derive_bucket_key,
    increment_buckets,
)
from scripts.verify_migrations import BACKEND, database_url, prepare, private_cluster


@pytest.fixture(scope="module")
def postgres():
    with patch.dict(os.environ), private_cluster() as (root, _binaries):
        asyncio.run(prepare(root))
        url = database_url(root, "migrated")
        config = Config(str(BACKEND / "alembic.ini"))
        with patch.dict(os.environ, ALEMBIC_DATABASE_URL=url.render_as_string()):
            command.upgrade(config, "head")
            command.check(config)
        yield root, url


@pytest.fixture
async def sessions(postgres):
    _, url = postgres
    engine = create_async_engine(url, hide_parameters=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory.begin() as db:
        await db.execute(text("DELETE FROM auth_rate_limit_buckets"))
        await db.execute(
            text("UPDATE auth_rate_limit_capacity SET active_bucket_count = 0 WHERE id = 1")
        )
    try:
        yield factory
    finally:
        async with factory.begin() as db:
            await db.execute(text("DELETE FROM auth_rate_limit_buckets"))
            await db.execute(
                text("UPDATE auth_rate_limit_capacity SET active_bucket_count = 0 WHERE id = 1")
            )
        await engine.dispose()


def spec(value: str, *, category: str = "login_identifier", limit: int = 3) -> BucketSpec:
    return BucketSpec(
        category=category,
        key_digest=derive_bucket_key(category, value, b"test-only-rate-limit-secret"),
        limit=limit,
        window_seconds=60,
    )


def test_duplicate_bucket_specification_is_rejected():
    bucket = spec("same-key")
    duplicate = BucketSpec(bucket.category, bucket.key_digest, limit=10, window_seconds=60)
    with pytest.raises(ValueError, match="Duplicate bucket specification"):
        asyncio.run(increment_buckets([bucket, duplicate], max_active_buckets=10))


async def counts(sessions):
    async with sessions() as db:
        count = await db.scalar(select(func.count()).select_from(AuthRateLimitBucket))
        capacity = await db.scalar(
            select(AuthRateLimitCapacity.active_bucket_count).where(AuthRateLimitCapacity.id == 1)
        )
        return count, capacity


async def test_atomic_increment_commits_counts_and_returns_decision(sessions):
    bucket = spec("atomic-user", limit=2)
    first = await increment_buckets([bucket], session_factory=sessions, max_active_buckets=10)
    second = await increment_buckets([bucket], session_factory=sessions, max_active_buckets=10)
    third = await increment_buckets([bucket], session_factory=sessions, max_active_buckets=10)
    fourth = await increment_buckets([bucket], session_factory=sessions, max_active_buckets=10)

    assert isinstance(first, RateLimitDecision) and first.allowed
    assert isinstance(second, RateLimitDecision) and second.allowed
    assert isinstance(third, RateLimitDecision) and not third.allowed
    assert isinstance(fourth, RateLimitDecision) and fourth.buckets[0].count == 3
    assert await counts(sessions) == (1, 1)


async def test_window_duration_is_part_of_identity_and_updates_are_isolated(
    sessions, monkeypatch
):
    database_now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    async def fixed_database_time(_session):
        return database_now

    monkeypatch.setattr(
        "app.services.rate_limit_storage._database_time", fixed_database_time
    )
    digest = derive_bucket_key("login_identifier", "same-user", b"test-only-rate-limit-secret")
    short = BucketSpec("login_identifier", digest, limit=10, window_seconds=60)
    long = BucketSpec("login_identifier", digest, limit=20, window_seconds=300)

    created = await increment_buckets([short, long], session_factory=sessions, max_active_buckets=10)
    changed = await increment_buckets([short], session_factory=sessions, max_active_buckets=10)
    assert isinstance(created, RateLimitDecision)
    assert isinstance(changed, RateLimitDecision)
    assert [item.window_seconds for item in created.buckets] == [60, 300]

    async with sessions() as db:
        rows = list(
            await db.scalars(
                select(AuthRateLimitBucket).order_by(AuthRateLimitBucket.window_seconds)
            )
        )
    assert [(row.window_seconds, row.request_count) for row in rows] == [(60, 2), (300, 1)]
    assert rows[0].window_start == rows[1].window_start == database_now
    assert rows[0].expires_at == database_now + timedelta(seconds=60)
    assert rows[1].expires_at == database_now + timedelta(seconds=300)


async def test_independent_connections_do_not_lose_bucket_increments(sessions):
    bucket = spec("concurrent-user", limit=100)
    initial = await increment_buckets([bucket], session_factory=sessions, max_active_buckets=10)
    assert isinstance(initial, RateLimitDecision) and initial.allowed

    results = await asyncio.gather(
        *(
            increment_buckets([bucket], session_factory=sessions, max_active_buckets=10)
            for _ in range(24)
        )
    )
    assert all(isinstance(result, RateLimitDecision) and result.allowed for result in results)
    async with sessions() as db:
        row = await db.scalar(select(AuthRateLimitBucket))
        assert row.request_count == 25
    assert await counts(sessions) == (1, 1)


async def test_concurrent_new_buckets_never_exceed_capacity(sessions):
    results = await asyncio.gather(
        *(
            increment_buckets(
                [spec(f"distinct-{index}")],
                session_factory=sessions,
                max_active_buckets=5,
            )
            for index in range(24)
        )
    )
    assert sum(isinstance(result, RateLimitDecision) for result in results) == 5
    exhausted = [result for result in results if isinstance(result, BucketCapacityExhausted)]
    assert len(exhausted) == 19
    assert all(item.maximum_buckets == 5 and item.active_buckets == 5 for item in exhausted)
    assert await counts(sessions) == (5, 5)


async def test_capacity_exhaustion_does_not_partially_increment_other_buckets(sessions):
    existing = spec("first", category="global")
    second = spec("second", category="account")
    first = await increment_buckets([existing], session_factory=sessions, max_active_buckets=1)
    assert isinstance(first, RateLimitDecision)

    result = await increment_buckets(
        [existing, second], session_factory=sessions, max_active_buckets=1
    )
    assert isinstance(result, BucketCapacityExhausted)
    assert result.requested_buckets == 1
    async with sessions() as db:
        row = await db.scalar(select(AuthRateLimitBucket))
        assert row.category == existing.category
        assert row.request_count == 1
    assert await counts(sessions) == (1, 1)


async def test_failed_transaction_rolls_back_bucket_and_capacity_updates(sessions):
    existing = spec("existing", category="account", limit=10)
    first = await increment_buckets([existing], session_factory=sessions, max_active_buckets=10)
    assert isinstance(first, RateLimitDecision)

    async with sessions.begin() as db:
        await db.execute(
            text(
                "CREATE OR REPLACE FUNCTION fail_auth_rate_bucket_test() RETURNS trigger "
                "LANGUAGE plpgsql AS $$ BEGIN IF NEW.category = 'explode' THEN "
                "RAISE EXCEPTION 'forced test failure'; END IF; RETURN NEW; END $$"
            )
        )
        await db.execute(
            text(
                "CREATE TRIGGER fail_auth_rate_bucket_test BEFORE INSERT "
                "ON auth_rate_limit_buckets FOR EACH ROW "
                "EXECUTE FUNCTION fail_auth_rate_bucket_test()"
            )
        )

    try:
        exploding = spec("new", category="explode", limit=10)
        with pytest.raises(SQLAlchemyError):
            await increment_buckets(
                [existing, exploding], session_factory=sessions, max_active_buckets=10
            )
        async with sessions() as db:
            row = await db.scalar(select(AuthRateLimitBucket))
            assert row.category == existing.category
            assert row.request_count == 1
        assert await counts(sessions) == (1, 1)
    finally:
        async with sessions.begin() as db:
            await db.execute(
                text("DROP TRIGGER IF EXISTS fail_auth_rate_bucket_test ON auth_rate_limit_buckets")
            )
            await db.execute(text("DROP FUNCTION IF EXISTS fail_auth_rate_bucket_test()"))


async def test_post_commit_exception_propagates_without_retry(sessions):
    bucket = spec("acknowledgement-test", limit=10)
    seeded = await increment_buckets([bucket], session_factory=sessions, max_active_buckets=10)
    assert isinstance(seeded, RateLimitDecision)

    attempts = 0

    def raise_after_commit(sync_session):
        nonlocal attempts
        if sync_session.info.pop("simulate_lost_acknowledgement", False):
            attempts += 1
            raise RuntimeError("simulated post-commit acknowledgement failure")

    def marked_session_factory():
        db = sessions()
        db.sync_session.info["simulate_lost_acknowledgement"] = True
        return db

    event.listen(Session, "after_commit", raise_after_commit)
    try:
        with pytest.raises(RuntimeError, match="simulated post-commit"):
            await increment_buckets(
                [bucket], session_factory=marked_session_factory, max_active_buckets=10
            )
    finally:
        event.remove(Session, "after_commit", raise_after_commit)

    assert attempts == 1
    # This injects a post-commit exception after a real database commit. It verifies
    # propagation and no retry, but does not simulate a network-level lost ACK.
    async with sessions() as db:
        row = await db.scalar(select(AuthRateLimitBucket))
        assert row.request_count == 2


async def test_cleanup_is_bounded_and_leaves_unexpired_buckets(sessions):
    now = datetime.now(UTC).replace(microsecond=0)
    expired = [
        AuthRateLimitBucket(
            category="cleanup",
            key_digest=hashlib.sha256(f"expired-{index}".encode()).digest(),
            window_seconds=60,
            window_start=now - timedelta(minutes=2),
            expires_at=now - timedelta(minutes=1),
            request_count=1,
        )
        for index in range(5)
    ]
    active = AuthRateLimitBucket(
        category="cleanup",
        key_digest=hashlib.sha256(b"still-active").digest(),
        window_seconds=60,
        window_start=now,
        expires_at=now + timedelta(minutes=1),
        request_count=1,
    )
    async with sessions.begin() as db:
        db.add_all([*expired, active])
        await db.execute(
            text("UPDATE auth_rate_limit_capacity SET active_bucket_count = 6 WHERE id = 1")
        )

    assert await cleanup_expired_buckets(session_factory=sessions, batch_size=2) == 2
    assert await counts(sessions) == (4, 4)
    assert await cleanup_expired_buckets(session_factory=sessions, batch_size=2) == 2
    assert await cleanup_expired_buckets(session_factory=sessions, batch_size=2) == 1
    assert await counts(sessions) == (1, 1)
    async with sessions() as db:
        row = await db.scalar(select(AuthRateLimitBucket))
        assert row.key_digest == active.key_digest


async def test_concurrent_cleanup_workers_do_not_double_delete_or_corrupt_capacity(sessions):
    now = datetime.now(UTC).replace(microsecond=0)
    async with sessions.begin() as db:
        db.add_all(
            [
                AuthRateLimitBucket(
                    category="cleanup-race",
                    key_digest=hashlib.sha256(token_bytes(16)).digest(),
                    window_seconds=60,
                    window_start=now - timedelta(minutes=2),
                    expires_at=now - timedelta(minutes=1),
                    request_count=1,
                )
                for _ in range(8)
            ]
        )
        await db.execute(
            text("UPDATE auth_rate_limit_capacity SET active_bucket_count = 8 WHERE id = 1")
        )

    deleted = await asyncio.gather(
        cleanup_expired_buckets(session_factory=sessions, batch_size=3),
        cleanup_expired_buckets(session_factory=sessions, batch_size=3),
    )
    assert sorted(deleted) == [3, 3]
    assert await counts(sessions) == (2, 2)


async def test_cleanup_removes_short_window_without_removing_active_long_window(sessions):
    async with sessions() as db:
        database_now = await db.scalar(select(func.clock_timestamp()))
    start = database_now - timedelta(seconds=120)
    digest = derive_bucket_key("cleanup-duration", "same-user", b"test-only-rate-limit-secret")
    short = AuthRateLimitBucket(
        category="cleanup-duration",
        key_digest=digest,
        window_seconds=60,
        window_start=start,
        expires_at=start + timedelta(seconds=60),
        request_count=1,
    )
    long = AuthRateLimitBucket(
        category="cleanup-duration",
        key_digest=digest,
        window_seconds=300,
        window_start=start,
        expires_at=start + timedelta(seconds=300),
        request_count=1,
    )
    async with sessions.begin() as db:
        db.add_all([short, long])
        await db.execute(
            text("UPDATE auth_rate_limit_capacity SET active_bucket_count = 2 WHERE id = 1")
        )

    assert await cleanup_expired_buckets(session_factory=sessions, batch_size=10) == 1
    assert await counts(sessions) == (1, 1)
    async with sessions() as db:
        remaining = await db.scalar(select(AuthRateLimitBucket))
        assert remaining.window_seconds == 300
        assert remaining.expires_at == start + timedelta(seconds=300)


async def test_cleanup_skips_locked_row_from_an_independent_connection(sessions, postgres):
    _, url = postgres
    cleanup_engine = create_async_engine(url, hide_parameters=True)
    cleanup_sessions = async_sessionmaker(cleanup_engine, expire_on_commit=False)
    async with sessions() as db:
        database_now = await db.scalar(select(func.clock_timestamp()))
    start = database_now - timedelta(seconds=120)
    digest = derive_bucket_key("cleanup-lock", "locked-user", b"test-only-rate-limit-secret")
    async with sessions.begin() as db:
        db.add(
            AuthRateLimitBucket(
                category="cleanup-lock",
                key_digest=digest,
                window_seconds=60,
                window_start=start,
                expires_at=start + timedelta(seconds=60),
                request_count=1,
            )
        )
        await db.execute(
            text("UPDATE auth_rate_limit_capacity SET active_bucket_count = 1 WHERE id = 1")
        )

    cleanup_backend_pids = []

    class RecordingFactory:
        def begin(self):
            return self._begin()

        @asynccontextmanager
        async def _begin(self):
            async with cleanup_sessions.begin() as db:
                await db.execute(text("SET LOCAL lock_timeout = '1s'"))
                cleanup_backend_pids.append(await db.scalar(select(func.pg_backend_pid())))
                yield db

    try:
        async with sessions() as locker, locker.begin():
            locker_backend_pid = await locker.scalar(select(func.pg_backend_pid()))
            locked = await locker.scalar(
                select(AuthRateLimitBucket)
                .where(AuthRateLimitBucket.category == "cleanup-lock")
                .with_for_update()
            )
            assert locked is not None

            deleted = await asyncio.wait_for(
                cleanup_expired_buckets(session_factory=RecordingFactory(), batch_size=10),
                timeout=3,
            )
            assert deleted == 0
            assert cleanup_backend_pids[0] != locker_backend_pid
            async with sessions() as observer:
                assert await observer.scalar(select(func.count()).select_from(AuthRateLimitBucket)) == 1

        deleted = await asyncio.wait_for(
            cleanup_expired_buckets(session_factory=cleanup_sessions, batch_size=10),
            timeout=3,
        )
        assert deleted == 1
        assert await counts(sessions) == (0, 0)
    finally:
        await cleanup_engine.dispose()


async def test_expired_window_can_be_recreated_and_old_row_cleaned(sessions):
    category = "daily"
    digest = derive_bucket_key(category, "window-reuse", b"test-only-rate-limit-secret")
    bucket = BucketSpec(category, digest, limit=5, window_seconds=86_400)
    async with sessions() as db:
        database_now = await db.scalar(select(func.clock_timestamp()))
    epoch = int(database_now.timestamp())
    current_start = datetime.fromtimestamp(epoch // 86_400 * 86_400, UTC)
    async with sessions.begin() as db:
        db.add(
            AuthRateLimitBucket(
                category=category,
                key_digest=digest,
                window_seconds=86_400,
                window_start=current_start - timedelta(days=1),
                expires_at=current_start,
                request_count=4,
            )
        )
        await db.execute(
            text("UPDATE auth_rate_limit_capacity SET active_bucket_count = 1 WHERE id = 1")
        )

    created = await increment_buckets([bucket], session_factory=sessions, max_active_buckets=10)
    next_count = await increment_buckets([bucket], session_factory=sessions, max_active_buckets=10)
    assert isinstance(created, RateLimitDecision) and created.buckets[0].count == 1
    assert isinstance(next_count, RateLimitDecision) and next_count.buckets[0].count == 2
    assert await counts(sessions) == (2, 2)
    assert await cleanup_expired_buckets(session_factory=sessions, batch_size=10) == 1
    assert await counts(sessions) == (1, 1)


async def test_database_errors_propagate_without_an_allow_decision(postgres):
    root, _ = postgres
    missing_url = database_url(root, f"missing_{uuid4().hex}")
    engine = create_async_engine(missing_url, hide_parameters=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        with pytest.raises((SQLAlchemyError, asyncpg.InvalidCatalogNameError)):
            await increment_buckets(
                [spec("database-error")], session_factory=factory, max_active_buckets=1
            )
    finally:
        await engine.dispose()
