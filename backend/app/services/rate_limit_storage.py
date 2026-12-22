"""Atomic PostgreSQL storage for future authentication rate limits."""

from __future__ import annotations

import hashlib
import hmac
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TypeAlias

from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.models.auth_session import AuthRateLimitBucket, AuthRateLimitCapacity

SessionFactory: TypeAlias = async_sessionmaker[AsyncSession]


@dataclass(frozen=True)
class BucketSpec:
    category: str
    key_digest: bytes
    limit: int
    window_seconds: int


@dataclass(frozen=True)
class BucketIncrement:
    category: str
    key_digest: bytes
    window_seconds: int
    window_start: datetime
    expires_at: datetime
    count: int
    limit: int


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    buckets: tuple[BucketIncrement, ...]


@dataclass(frozen=True)
class BucketCapacityExhausted:
    requested_buckets: int
    active_buckets: int
    maximum_buckets: int


BucketDecision: TypeAlias = RateLimitDecision | BucketCapacityExhausted


@dataclass(frozen=True)
class _WindowBucket:
    spec: BucketSpec
    window_start: datetime
    expires_at: datetime

    @property
    def identity(self) -> tuple[str, bytes, int, datetime]:
        return self.spec.category, self.spec.key_digest, self.spec.window_seconds, self.window_start


def derive_bucket_key(category: str, value: str, secret: str | bytes) -> bytes:
    """Return a domain-separated HMAC digest; raw identifiers are never persisted."""
    _validate_category(category)
    secret_bytes = secret.encode("utf-8") if isinstance(secret, str) else secret
    if not isinstance(secret_bytes, bytes) or not secret_bytes:
        raise ValueError("A non-empty bucket-key secret is required.")
    if not isinstance(value, str):
        raise TypeError("Bucket-key values must be strings.")
    message = b"arsira-auth-rate-limit-v1\0" + category.encode() + b"\0" + value.encode("utf-8")
    return hmac.new(secret_bytes, message, hashlib.sha256).digest()


def _validate_category(category: str) -> None:
    if not isinstance(category, str) or not 1 <= len(category) <= 32 or "\0" in category:
        raise ValueError("Bucket category must contain between 1 and 32 non-NUL characters.")


def _validate_specs(specs: tuple[BucketSpec, ...]) -> None:
    if not specs:
        raise ValueError("At least one bucket is required.")
    identities: set[tuple[str, bytes, int]] = set()
    for spec in specs:
        _validate_category(spec.category)
        if not isinstance(spec.key_digest, bytes) or len(spec.key_digest) != 32:
            raise ValueError("Bucket keys must be 32-byte derived digests.")
        if type(spec.limit) is not int or spec.limit < 1:
            raise ValueError("Bucket limits must be positive integers.")
        if type(spec.window_seconds) is not int or spec.window_seconds < 1:
            raise ValueError("Bucket windows must be positive integer seconds.")
        identity = spec.category, spec.key_digest, spec.window_seconds
        if identity in identities:
            raise ValueError("Duplicate bucket specification.")
        identities.add(identity)


def _validate_maximum(maximum: int | None) -> None:
    if type(maximum) is not int or maximum < 1:
        raise ValueError("The maximum active bucket count must be a positive integer.")


async def _database_time(session: AsyncSession) -> datetime:
    now = await session.scalar(select(func.clock_timestamp()))
    if not isinstance(now, datetime):
        raise TypeError("PostgreSQL did not return a database timestamp.")
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    return now.astimezone(UTC)


def _resolve_windows(specs: tuple[BucketSpec, ...], now: datetime) -> tuple[_WindowBucket, ...]:
    resolved = []
    for spec in specs:
        start_epoch = math.floor(now.timestamp() / spec.window_seconds) * spec.window_seconds
        start = datetime.fromtimestamp(start_epoch, UTC)
        resolved.append(_WindowBucket(spec, start, start + timedelta(seconds=spec.window_seconds)))
    return tuple(sorted(resolved, key=lambda item: item.identity))


def _bucket_predicate(buckets: tuple[_WindowBucket, ...]):
    return or_(
        *(
            (AuthRateLimitBucket.category == item.spec.category)
            & (AuthRateLimitBucket.key_digest == item.spec.key_digest)
            & (AuthRateLimitBucket.window_seconds == item.spec.window_seconds)
            & (AuthRateLimitBucket.window_start == item.window_start)
            for item in buckets
        )
    )


async def _locked_buckets(
    session: AsyncSession, buckets: tuple[_WindowBucket, ...]
) -> dict[tuple[str, bytes, int, datetime], AuthRateLimitBucket]:
    rows = await session.scalars(
        select(AuthRateLimitBucket)
        .where(_bucket_predicate(buckets))
        .order_by(
            AuthRateLimitBucket.category,
            AuthRateLimitBucket.key_digest,
            AuthRateLimitBucket.window_seconds,
            AuthRateLimitBucket.window_start,
        )
        .with_for_update()
    )
    return {
        (row.category, row.key_digest, row.window_seconds, row.window_start): row
        for row in rows
    }


def _increment(
    bucket: _WindowBucket,
    row: AuthRateLimitBucket | None,
) -> BucketIncrement:
    if row is None:
        count = 1
    else:
        if (
            row.expires_at != bucket.expires_at
            or row.window_seconds != bucket.spec.window_seconds
        ):
            raise RuntimeError("Rate-limit bucket expiry does not match its window identity.")
        row.request_count = min(row.request_count + 1, bucket.spec.limit + 1)
        count = row.request_count
    return BucketIncrement(
        category=bucket.spec.category,
        key_digest=bucket.spec.key_digest,
        window_seconds=bucket.spec.window_seconds,
        window_start=bucket.window_start,
        expires_at=bucket.expires_at,
        count=count,
        limit=bucket.spec.limit,
    )


def _decision(increments: list[BucketIncrement]) -> RateLimitDecision:
    return RateLimitDecision(
        allowed=all(item.count <= item.limit for item in increments),
        buckets=tuple(increments),
    )


async def increment_buckets(
    specs: tuple[BucketSpec, ...] | list[BucketSpec],
    *,
    session_factory: SessionFactory = AsyncSessionLocal,
    max_active_buckets: int | None = settings.auth_rate_limit_max_active_buckets,
) -> BucketDecision:
    """Increment every requested bucket atomically in its own committed transaction.

    Commit errors propagate without retry. Since an acknowledgement can be lost after
    PostgreSQL commits, callers must treat such errors as uncertain and must not retry
    the same request automatically.
    """
    specs = tuple(specs)
    _validate_specs(specs)
    _validate_maximum(max_active_buckets)

    async with session_factory() as session:
        # The common path locks and updates only the sorted bucket rows. This read-only
        # transaction is committed without writes if a new bucket must be reserved.
        async with session.begin():
            windows = _resolve_windows(specs, await _database_time(session))
            rows = await _locked_buckets(session, windows)
            if len(rows) == len(windows):
                increments = []
                for window in windows:
                    row = rows[window.identity]
                    increments.append(_increment(window, row))
                result = _decision(increments)
            else:
                result = None

        if result is not None:
            return result

        # New bucket reservations and cleanup both lock capacity before bucket rows.
        # Therefore a transaction never holds a bucket while waiting on capacity.
        async with session.begin():
            windows = _resolve_windows(specs, await _database_time(session))
            await session.execute(
                insert(AuthRateLimitCapacity)
                .values(id=1, active_bucket_count=0)
                .on_conflict_do_nothing(index_elements=[AuthRateLimitCapacity.id])
            )
            capacity = await session.scalar(
                select(AuthRateLimitCapacity)
                .where(AuthRateLimitCapacity.id == 1)
                .with_for_update()
            )
            if capacity is None:
                raise RuntimeError("Rate-limit capacity accounting row is unavailable.")

            rows = await _locked_buckets(session, windows)
            missing = [window for window in windows if window.identity not in rows]
            if capacity.active_bucket_count + len(missing) > max_active_buckets:
                return BucketCapacityExhausted(
                    requested_buckets=len(missing),
                    active_buckets=capacity.active_bucket_count,
                    maximum_buckets=max_active_buckets,
                )

            capacity.active_bucket_count += len(missing)
            increments = []
            for window in windows:
                row = rows.get(window.identity)
                increment = _increment(window, row)
                increments.append(increment)
                if row is None:
                    session.add(
                        AuthRateLimitBucket(
                            category=increment.category,
                            key_digest=increment.key_digest,
                            window_seconds=increment.window_seconds,
                            window_start=increment.window_start,
                            expires_at=increment.expires_at,
                            request_count=increment.count,
                        )
                    )
            await session.flush()
            return _decision(increments)


async def cleanup_expired_buckets(
    *,
    session_factory: SessionFactory = AsyncSessionLocal,
    batch_size: int = settings.auth_rate_limit_cleanup_batch_size,
) -> int:
    """Delete at most one expired batch and decrement capacity in the same transaction."""
    if type(batch_size) is not int or not 1 <= batch_size <= 10_000:
        raise ValueError("Cleanup batch size must be between 1 and 10,000.")

    async with session_factory.begin() as session:
        await session.execute(
            insert(AuthRateLimitCapacity)
            .values(id=1, active_bucket_count=0)
            .on_conflict_do_nothing(index_elements=[AuthRateLimitCapacity.id])
        )
        capacity = await session.scalar(
            select(AuthRateLimitCapacity)
            .where(AuthRateLimitCapacity.id == 1)
            .with_for_update()
        )
        if capacity is None:
            raise RuntimeError("Rate-limit capacity accounting row is unavailable.")

        expired_ids = (
            select(AuthRateLimitBucket.id)
            .where(AuthRateLimitBucket.expires_at <= func.clock_timestamp())
            .order_by(
                AuthRateLimitBucket.category,
                AuthRateLimitBucket.key_digest,
                AuthRateLimitBucket.window_seconds,
                AuthRateLimitBucket.window_start,
                AuthRateLimitBucket.id,
            )
            .limit(batch_size)
            .with_for_update(skip_locked=True)
            .cte("expired_auth_rate_limit_bucket_ids")
        )
        deleted = list(
            await session.scalars(
                delete(AuthRateLimitBucket)
                .where(AuthRateLimitBucket.id.in_(select(expired_ids.c.id)))
                .returning(AuthRateLimitBucket.id)
            )
        )
        if len(deleted) > capacity.active_bucket_count:
            raise RuntimeError("Rate-limit capacity accounting is inconsistent.")
        capacity.active_bucket_count -= len(deleted)
        return len(deleted)
