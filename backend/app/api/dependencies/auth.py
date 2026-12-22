from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_token
from app.db.session import get_db_session
from app.models.auth_session import AuthSession
from app.models.user import User
from app.repositories.users import get_user_by_id

bearer_scheme = HTTPBearer(auto_error=False)


def require_superuser(user: User) -> None:
    if not user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator access required.",
        )


async def get_current_admin_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> User:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials were not provided.",
        )

    payload = decode_token(credentials.credentials, expected_token_type="access")
    try:
        session_claim = payload["sid"]
        if not isinstance(session_claim, str):
            raise TypeError
        session_id = UUID(session_claim)
        if str(session_id) != session_claim:
            raise ValueError
        auth_version = payload["ver"]
        if type(auth_version) is not int or auth_version < 0:
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
        ) from None

    try:
        user = await get_user_by_id(session, int(payload["sub"]))
        if user is None or not user.is_active or user.auth_version != auth_version:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid authentication token.",
            )

        require_superuser(user)

        auth_session = await session.scalar(select(AuthSession).where(AuthSession.id == session_id))
        session_expires_at = auth_session.expires_at if auth_session is not None else None
        if session_expires_at is not None and session_expires_at.tzinfo is None:
            session_expires_at = session_expires_at.replace(tzinfo=UTC)
        if (
            auth_session is None
            or auth_session.user_id != user.id
            or auth_session.revoked_at is not None
            or session_expires_at is None
            or datetime.now(UTC) >= session_expires_at
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid authentication token.",
            )
        return user
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001 - fail closed without exposing persistence details
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service temporarily unavailable.",
        ) from None
