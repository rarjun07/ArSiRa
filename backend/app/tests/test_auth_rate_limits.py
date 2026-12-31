import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.services import auth_rate_limits
from app.services.rate_limit_storage import (
    BucketCapacityExhausted,
    BucketIncrement,
    RateLimitDecision,
)


def request_from(peer: str, forwarded_for: str | None = None) -> Request:
    headers = []
    if forwarded_for is not None:
        headers.append((b"x-forwarded-for", forwarded_for.encode("ascii")))
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/auth/login",
            "headers": headers,
            "client": (peer, 4321),
            "server": ("testserver", 80),
            "scheme": "http",
        }
    )


def test_login_buckets_cover_normalized_identifier_and_separate_clients(monkeypatch):
    observed = []

    async def allow(specs):
        observed.append(tuple(specs))
        now = datetime.now(UTC)
        return RateLimitDecision(
            True,
            tuple(
                BucketIncrement(
                    spec.category,
                    spec.key_digest,
                    spec.window_seconds,
                    now,
                    now + timedelta(seconds=spec.window_seconds),
                    1,
                    spec.limit,
                )
                for spec in specs
            ),
        )

    monkeypatch.setattr(auth_rate_limits, "increment_buckets", allow)
    async def exercise():
        await auth_rate_limits.enforce_auth_rate_limit(
            "login", request_from("192.0.2.1"), "Admin"
        )
        await auth_rate_limits.enforce_auth_rate_limit(
            "login", request_from("192.0.2.2"), " admin "
        )

    asyncio.run(exercise())

    assert [call[0].category for call in observed] == [
        "auth_login_client",
        "auth_login_identifier",
        "auth_login_client",
        "auth_login_identifier",
    ]
    assert observed[1][0].key_digest == observed[3][0].key_digest
    assert observed[0][0].key_digest != observed[2][0].key_digest
    assert observed[1][0].limit == auth_rate_limits.settings.auth_login_identifier_limit


def test_forwarded_ip_is_ignored_and_refresh_session_id_is_stable():
    first = auth_rate_limits._bucket_specs(
        "refresh", request_from("192.0.2.1", "203.0.113.10"), "session-a"
    )
    second = auth_rate_limits._bucket_specs(
        "refresh", request_from("192.0.2.1", "203.0.113.99"), "session-b"
    )
    assert first[0].key_digest == second[0].key_digest
    assert first[1].key_digest != second[1].key_digest


def test_exceeded_auth_bucket_returns_generic_429_and_retry_after(monkeypatch):
    now = datetime.now(UTC)
    seen = []

    async def deny(specs):
        seen.append(specs[0].category)
        return RateLimitDecision(
            False,
            (
                BucketIncrement(
                    specs[0].category,
                    specs[0].key_digest,
                    specs[0].window_seconds,
                    now,
                    now + timedelta(seconds=23),
                    specs[0].limit + 1,
                    specs[0].limit,
                ),
            ),
        )

    monkeypatch.setattr(auth_rate_limits, "increment_buckets", deny)
    async def exercise():
        with pytest.raises(HTTPException) as raised:
            await auth_rate_limits.enforce_auth_rate_limit(
                "login", request_from("192.0.2.1"), "unknown"
            )
        return raised.value

    raised = asyncio.run(exercise())
    assert raised.status_code == 429
    assert raised.detail == "Too many authentication requests. Try again later."
    assert int(raised.headers["Retry-After"]) >= 1
    assert seen == ["auth_login_client"]


def test_capacity_exhaustion_runs_one_bounded_cleanup_then_retries(monkeypatch):
    increment = AsyncMock(
        side_effect=[
            BucketCapacityExhausted(2, 10, 10),
            RateLimitDecision(True, ()),
            RateLimitDecision(True, ()),
        ]
    )
    cleanup = AsyncMock(return_value=4)
    monkeypatch.setattr(auth_rate_limits, "increment_buckets", increment)
    monkeypatch.setattr(auth_rate_limits, "cleanup_expired_buckets", cleanup)

    asyncio.run(
        auth_rate_limits.enforce_auth_rate_limit("refresh", request_from("192.0.2.1"), "sid")
    )
    assert increment.await_count == 3
    cleanup.assert_awaited_once_with(
        batch_size=auth_rate_limits.settings.auth_rate_limit_cleanup_batch_size
    )


def test_storage_failure_fails_closed_without_retry_or_cleanup(monkeypatch):
    increment = AsyncMock(side_effect=RuntimeError("private database details"))
    cleanup = AsyncMock()
    monkeypatch.setattr(auth_rate_limits, "increment_buckets", increment)
    monkeypatch.setattr(auth_rate_limits, "cleanup_expired_buckets", cleanup)

    async def exercise():
        with pytest.raises(HTTPException) as raised:
            await auth_rate_limits.enforce_auth_rate_limit(
                "logout", request_from("192.0.2.1"), "sid"
            )
        return raised.value

    raised = asyncio.run(exercise())
    assert raised.status_code == 503
    assert raised.detail == "Authentication service temporarily unavailable."
    increment.assert_awaited_once()
    cleanup.assert_not_awaited()


def test_service_allows_request_after_storage_window_rollover(monkeypatch):
    calls = 0

    async def change_after_expiry(specs):
        nonlocal calls
        calls += 1
        now = datetime.now(UTC)
        allowed = calls > 1
        first = specs[0]
        return RateLimitDecision(
            allowed,
            (
                BucketIncrement(
                    first.category,
                    first.key_digest,
                    first.window_seconds,
                    now,
                    now + timedelta(seconds=first.window_seconds),
                    first.limit if allowed else first.limit + 1,
                    first.limit,
                ),
            ),
        )

    monkeypatch.setattr(auth_rate_limits, "increment_buckets", change_after_expiry)
    async def exercise():
        with pytest.raises(HTTPException) as raised:
            await auth_rate_limits.enforce_auth_rate_limit(
                "refresh", request_from("192.0.2.1"), "sid"
            )
        await auth_rate_limits.enforce_auth_rate_limit(
            "refresh", request_from("192.0.2.1"), "sid"
        )
        return raised.value

    raised = asyncio.run(exercise())
    assert raised.status_code == 429
    # The mock supplies the storage service's decision after rollover. The separate
    # PostgreSQL storage test is the evidence for actual fixed-window recreation.
    assert calls == 3
