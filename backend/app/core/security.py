from base64 import urlsafe_b64encode
from datetime import UTC, datetime, timedelta
from time import time
from typing import Any, Literal
from uuid import UUID

import bcrypt
import jwt
from fastapi import HTTPException, status
from jwt import InvalidTokenError

from app.core.config import settings

TokenType = Literal["access", "refresh"]
MAX_USER_ID = 2_147_483_647  # PostgreSQL INTEGER primary key
ISSUED_AT_SKEW_SECONDS = 30


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return bcrypt.checkpw(
        plain_password.encode("utf-8"),
        hashed_password.encode("utf-8"),
    )


def create_token(subject: str, token_type: str, expires_delta: timedelta) -> str:
    issued_at = datetime.now(UTC)
    payload = {
        "sub": subject,
        "type": token_type,
        "exp": issued_at + expires_delta,
        "iat": issued_at,
    }
    return jwt.encode(payload, settings.secret_key, algorithm=settings.jwt_algorithm)


def token_lifetime(token_type: TokenType) -> timedelta:
    if token_type == "access":
        return timedelta(minutes=settings.access_token_expire_minutes)
    if token_type == "refresh":
        return timedelta(days=settings.refresh_token_expire_days)
    raise ValueError("Unsupported token type.")


def create_access_token(subject: str) -> str:
    return create_token(subject, "access", token_lifetime("access"))


def create_refresh_token(subject: str) -> str:
    return create_token(subject, "refresh", token_lifetime("refresh"))


def create_login_tokens(
    *,
    user_id: int,
    session_id: UUID,
    auth_version: int,
    issued_at: datetime,
    expires_at: datetime,
    refresh_identifier: bytes,
) -> tuple[str, str]:
    """Sign the initial access and refresh pair against one absolute session deadline."""
    if type(auth_version) is not int or not 0 <= auth_version <= MAX_USER_ID:
        raise ValueError("Invalid authentication version.")
    if len(refresh_identifier) != 32 or expires_at <= issued_at:
        raise ValueError("Invalid session parameters.")

    common = {
        "sub": str(user_id),
        "sid": str(session_id),
        "ver": auth_version,
        "iat": issued_at,
    }
    access = jwt.encode(
        {**common, "type": "access", "exp": min(issued_at + token_lifetime("access"), expires_at)},
        settings.secret_key,
        algorithm=settings.jwt_algorithm,
    )
    refresh = jwt.encode(
        {
            **common,
            "type": "refresh",
            "exp": expires_at,
            "jti": urlsafe_b64encode(refresh_identifier).rstrip(b"=").decode("ascii"),
        },
        settings.secret_key,
        algorithm=settings.jwt_algorithm,
    )
    return access, refresh


def decode_token(token: str, expected_token_type: TokenType) -> dict[str, Any]:
    try:
        payload = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[settings.jwt_algorithm],
            options={
                "require": ["sub", "type", "exp", "iat"],
                # Check iat below so clock skew never extends expiration or relaxes nbf.
                "verify_iat": False,
            },
        )
        subject = payload["sub"]
        if (
            not isinstance(subject, str)
            or not 1 <= len(subject) <= 10
            or not subject.isascii()
            or not subject.isdecimal()
            or subject.startswith("0")
            or int(subject) > MAX_USER_ID
        ):
            raise InvalidTokenError()

        issued, expires = payload["iat"], payload["exp"]
        if (
            payload["type"] != expected_token_type
            or type(issued) is not int
            or type(expires) is not int
            or issued > time() + ISSUED_AT_SKEW_SECONDS
            or not 0 < expires - issued <= token_lifetime(expected_token_type).total_seconds()
        ):
            raise InvalidTokenError()
    except (InvalidTokenError, TypeError, ValueError, OverflowError, RecursionError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token.",
        ) from None
    return payload


def token_user_id(token: str, expected_token_type: TokenType) -> int:
    return int(decode_token(token, expected_token_type)["sub"])
