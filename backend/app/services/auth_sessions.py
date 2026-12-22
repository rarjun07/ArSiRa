"""Prepare the initial authentication session inside the caller's transaction."""

from base64 import urlsafe_b64decode, urlsafe_b64encode
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from secrets import token_bytes
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_login_tokens, decode_token, token_lifetime
from app.models import AuthSession, RefreshTokenRecord, User
from app.schemas.auth import TokenResponse


@dataclass(frozen=True)
class RefreshResult:
    tokens: TokenResponse | None
    replay_detected: bool = False


def _invalid_refresh() -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token.")


def _refresh_identifier(payload: dict) -> bytes:
    value = payload.get("jti")
    if not isinstance(value, str) or len(value) != 43:
        raise _invalid_refresh()
    try:
        identifier = urlsafe_b64decode(value + "=")
    except (ValueError, TypeError):
        raise _invalid_refresh() from None
    if len(identifier) != 32 or urlsafe_b64encode(identifier).rstrip(b"=").decode() != value:
        raise _invalid_refresh()
    return identifier


async def rotate_refresh_token(session: AsyncSession, raw_token: str) -> RefreshResult:
    """Rotate one refresh token while holding locks in user/session/token order."""
    payload = decode_token(raw_token, "refresh")
    identifier = _refresh_identifier(payload)
    try:
        session_id = UUID(payload["sid"])
        auth_version = payload["ver"]
        if type(auth_version) is not int or auth_version < 0:
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError):
        raise _invalid_refresh() from None

    digest = sha256(identifier).digest()
    # The user is always the first lock; metadata lookup and later locks follow it.
    user = await session.scalar(
        select(User).where(User.id == int(payload["sub"])).with_for_update(read=True)
    )
    if user is None or not user.is_active:
        raise _invalid_refresh()
    if not user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Administrator access required."
        )
    if user.auth_version != auth_version:
        raise _invalid_refresh()

    # This non-locking lookup discovers the next lock key while the user lock is held.
    candidate = await session.scalar(
        select(RefreshTokenRecord).where(RefreshTokenRecord.token_digest == digest)
    )
    if candidate is None or candidate.session_id != session_id:
        raise _invalid_refresh()

    auth_session = await session.scalar(
        select(AuthSession)
        .where(AuthSession.id == session_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if auth_session is None or auth_session.user_id != user.id:
        raise _invalid_refresh()

    record = await session.scalar(
        select(RefreshTokenRecord)
        .where(RefreshTokenRecord.id == candidate.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        record is None
        or record.session_id != auth_session.id
        or record.family_id != auth_session.family_id
    ):
        raise _invalid_refresh()

    now = datetime.now(UTC).replace(microsecond=0)
    if record.consumed_at is not None:
        if auth_session.revoked_at is None:
            auth_session.revoked_at = now
            auth_session.revocation_reason = "refresh_token_replay"
            await session.execute(
                update(RefreshTokenRecord)
                .where(
                    RefreshTokenRecord.session_id == auth_session.id,
                    RefreshTokenRecord.revoked_at.is_(None),
                )
                .values(revoked_at=now)
                .execution_options(synchronize_session=False)
            )
            await session.flush()
        return RefreshResult(tokens=None, replay_detected=True)

    issued = datetime.fromtimestamp(payload["iat"], UTC)
    expires = datetime.fromtimestamp(payload["exp"], UTC)
    if (
        auth_session.revoked_at is not None
        or record.revoked_at is not None
        or now >= auth_session.expires_at
        or record.expires_at != auth_session.expires_at
        or record.issued_at != issued
        or record.expires_at != expires
        or record.token_digest != digest
    ):
        raise _invalid_refresh()

    next_identifier = token_bytes(32)
    successor = RefreshTokenRecord(
        session_id=auth_session.id,
        family_id=auth_session.family_id,
        token_digest=sha256(next_identifier).digest(),
        issued_at=now,
        expires_at=auth_session.expires_at,
    )
    session.add(successor)
    record.consumed_at = now
    auth_session.last_activity_at = now
    await session.flush()
    record.replacement_id = successor.id
    await session.flush()
    access, refresh = create_login_tokens(
        user_id=user.id,
        session_id=auth_session.id,
        auth_version=user.auth_version,
        issued_at=now,
        expires_at=auth_session.expires_at,
        refresh_identifier=next_identifier,
    )
    return RefreshResult(TokenResponse(access_token=access, refresh_token=refresh))


async def revoke_auth_session(
    session: AsyncSession, *, user_id: int, session_id: UUID
) -> None:
    """Revoke one session using the same user-then-session lock order as refresh."""
    user = await session.scalar(
        select(User).where(User.id == user_id).with_for_update(read=True)
    )
    if user is None:
        return

    auth_session = await session.scalar(
        select(AuthSession)
        .where(AuthSession.id == session_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if auth_session is None or auth_session.user_id != user.id:
        return

    if auth_session.revoked_at is None:
        auth_session.revoked_at = datetime.now(UTC).replace(microsecond=0)
        auth_session.revocation_reason = "logout"

    await session.execute(
        update(RefreshTokenRecord)
        .where(
            RefreshTokenRecord.session_id == auth_session.id,
            RefreshTokenRecord.revoked_at.is_(None),
        )
        .values(revoked_at=auth_session.revoked_at)
        .execution_options(synchronize_session=False)
    )
    await session.flush()


async def prepare_login(session: AsyncSession, user: User) -> TokenResponse:
    # Align persisted timestamps with the whole-second JWT NumericDates.
    issued_at = datetime.now(UTC).replace(microsecond=0)
    expires_at = issued_at + token_lifetime("refresh")
    login = AuthSession(
        id=uuid4(),
        family_id=uuid4(),
        user_id=user.id,
        created_at=issued_at,
        expires_at=expires_at,
    )
    session.add(login)
    await session.flush()

    identifier = token_bytes(32)
    session.add(
        RefreshTokenRecord(
            session_id=login.id,
            family_id=login.family_id,
            token_digest=sha256(identifier).digest(),
            issued_at=issued_at,
            expires_at=expires_at,
        )
    )
    await session.flush()

    access, refresh = create_login_tokens(
        user_id=user.id,
        session_id=login.id,
        auth_version=user.auth_version,
        issued_at=issued_at,
        expires_at=expires_at,
        refresh_identifier=identifier,
    )
    return TokenResponse(access_token=access, refresh_token=refresh)
