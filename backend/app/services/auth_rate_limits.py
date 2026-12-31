"""Fail-closed request limits for authentication endpoints."""

from datetime import UTC, datetime
from ipaddress import ip_address
from math import ceil
from typing import Literal

from fastapi import HTTPException, Request, status

from app.core.config import settings
from app.services.rate_limit_storage import (
    BucketCapacityExhausted,
    BucketSpec,
    RateLimitDecision,
    cleanup_expired_buckets,
    derive_bucket_key,
    increment_buckets,
)

AuthEndpoint = Literal["login", "refresh", "logout"]


def _client_key(request: Request) -> str:
    """Use only the immediate ASGI peer; forwarded headers are not trusted here."""
    host = request.client.host if request.client is not None else "unknown"
    try:
        return ip_address(host).compressed
    except ValueError:
        return "unknown"


def _bucket_specs(
    endpoint: AuthEndpoint, request: Request, identity: str | None
) -> tuple[BucketSpec, ...]:
    client = _client_key(request)
    if endpoint == "login":
        normalized = (identity or "").strip().casefold()
        return (
            BucketSpec(
                "auth_login_client",
                derive_bucket_key("auth_login_client", client, settings.secret_key),
                settings.auth_login_client_limit,
                settings.auth_login_client_window_seconds,
            ),
            BucketSpec(
                "auth_login_identifier",
                derive_bucket_key("auth_login_identifier", normalized, settings.secret_key),
                settings.auth_login_identifier_limit,
                settings.auth_login_identifier_window_seconds,
            ),
        )

    client_category = f"auth_{endpoint}_client"
    session_category = f"auth_{endpoint}_session"
    if endpoint == "refresh":
        client_limit = settings.auth_refresh_client_limit
        client_window = settings.auth_refresh_client_window_seconds
        session_limit = settings.auth_refresh_session_limit
        session_window = settings.auth_refresh_session_window_seconds
    else:
        client_limit = settings.auth_logout_client_limit
        client_window = settings.auth_logout_client_window_seconds
        session_limit = settings.auth_logout_session_limit
        session_window = settings.auth_logout_session_window_seconds

    specs = [
        BucketSpec(
            client_category,
            derive_bucket_key(client_category, client, settings.secret_key),
            client_limit,
            client_window,
        )
    ]
    if identity:
        specs.append(
            BucketSpec(
                session_category,
                derive_bucket_key(session_category, identity, settings.secret_key),
                session_limit,
                session_window,
            )
        )
    return tuple(specs)


def _unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Authentication service temporarily unavailable.",
    )


async def enforce_auth_rate_limit(
    endpoint: AuthEndpoint, request: Request, identity: str | None = None
) -> None:
    """Consume the client bucket before creating any request-identity bucket.

    This caps arbitrary identifiers submitted by an already limited client. A definite
    capacity rejection permits one bounded cleanup and one retry. Database errors,
    including uncertain commit acknowledgements, are never retried here.
    """
    specs = _bucket_specs(endpoint, request, identity)
    for spec in specs:
        try:
            result = await increment_buckets((spec,))
            if isinstance(result, BucketCapacityExhausted):
                await cleanup_expired_buckets(
                    batch_size=settings.auth_rate_limit_cleanup_batch_size
                )
                result = await increment_buckets((spec,))
        except Exception:  # noqa: BLE001 - storage failures must fail closed.
            # Storage details and raw identifiers must not reach the response. Exceptions
            # can mean a commit acknowledgement was lost, so they are never retried.
            raise _unavailable() from None

        if isinstance(result, BucketCapacityExhausted):
            raise _unavailable()
        if not isinstance(result, RateLimitDecision):
            raise _unavailable()
        if not result.allowed:
            blocked = [bucket for bucket in result.buckets if bucket.count > bucket.limit]
            next_expiry = max((bucket.expires_at for bucket in blocked), default=datetime.now(UTC))
            retry_after = max(1, ceil((next_expiry - datetime.now(UTC)).total_seconds()))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many authentication requests. Try again later.",
                headers={"Retry-After": str(retry_after)},
            )
