from asyncio import to_thread
from contextlib import suppress
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies.auth import bearer_scheme, get_current_admin_user
from app.core.security import (
    decode_token,
    token_user_id,
    verify_password,
)
from app.db.session import get_db_session
from app.models.user import User
from app.repositories.users import get_user_by_username_or_email
from app.schemas.auth import LoginRequest, RefreshTokenRequest, TokenResponse
from app.schemas.user import UserPublic
from app.services.auth_rate_limits import enforce_auth_rate_limit
from app.services.auth_sessions import prepare_login, revoke_auth_session, rotate_refresh_token

router = APIRouter(prefix="/auth", tags=["auth"])

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
CurrentAdminDep = Annotated[User, Depends(get_current_admin_user)]
BearerDep = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)]


def _rate_limit_session_id(raw_token: str, token_type: str) -> str | None:
    """Use a stable signed session identity when available, without changing auth errors."""
    try:
        payload = decode_token(raw_token, expected_token_type=token_type)
        claim = payload.get("sid")
        if not isinstance(claim, str):
            return None
        session_id = UUID(claim)
        return claim if str(session_id) == claim else None
    except Exception:  # noqa: BLE001 - invalid tokens follow the authentication rejection path.
        return None


async def _authenticate_admin(credentials: LoginRequest, session: AsyncSession) -> User:
    user = await get_user_by_username_or_email(session, credentials.username)
    invalid = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Incorrect username or password.",
    )
    if user is None:
        raise invalid

    # Keep a snapshot: populate_existing can refresh the same ORM object in place.
    verified_hash = user.hashed_password
    version = user.auth_version
    if not await to_thread(verify_password, credentials.password, verified_hash):
        raise invalid
    _require_active_admin(user, invalid)

    # Hold FOR SHARE until commit so account updates cannot race session issuance.
    current = await session.get(
        User, user.id, with_for_update={"read": True}, populate_existing=True
    )
    if (
        current is None
        or current.hashed_password != verified_hash
        or credentials.username not in (current.username, current.email)
    ):
        raise invalid
    _require_active_admin(current, invalid)
    if current.auth_version != version:
        raise invalid
    return current


def _require_active_admin(user: User, invalid_credentials: HTTPException) -> None:
    # Login must not reveal whether an existing account is inactive or non-admin.
    if not user.is_active or not user.is_superuser:
        raise invalid_credentials


@router.post("/login", response_model=TokenResponse)
async def login(
    credentials: LoginRequest,
    session: SessionDep,
    request: Request,
) -> Response:
    await enforce_auth_rate_limit("login", request, credentials.username)
    # The first lookup starts the request's transaction. No helper commits.
    try:
        user = await _authenticate_admin(credentials, session)
        tokens = await prepare_login(session, user)
        response = Response(content=tokens.model_dump_json(), media_type="application/json")
        await session.commit()
    except HTTPException:
        with suppress(Exception):
            await session.rollback()
        raise
    except Exception:  # noqa: BLE001 - redact all persistence and signing failures
        # Cleanup cannot establish the outcome of a lost commit acknowledgement.
        # Never retry issuance or release the prepared credentials on this path.
        with suppress(Exception):
            await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service temporarily unavailable.",
        ) from None
    return response


@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(
    token_request: RefreshTokenRequest,
    session: SessionDep,
    request: Request,
) -> Response:
    # Keep the signed identity and digest-based record in the same transaction.
    await enforce_auth_rate_limit(
        "refresh",
        request,
        _rate_limit_session_id(token_request.refresh_token, "refresh"),
    )
    token_user_id(token_request.refresh_token, expected_token_type="refresh")
    try:
        result = await rotate_refresh_token(session, token_request.refresh_token)
        if result.replay_detected:
            await session.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token."
            )
        if result.tokens is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token."
            )
        response = Response(content=result.tokens.model_dump_json(), media_type="application/json")
        await session.commit()
    except HTTPException:
        # Replay is already committed above. A rollback after that commit is harmless.
        with suppress(Exception):
            await session.rollback()
        raise
    except Exception:  # noqa: BLE001 - never reveal tokens after an ambiguous commit
        with suppress(Exception):
            await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service temporarily unavailable.",
        ) from None
    return response


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(credentials: BearerDep, session: SessionDep, request: Request) -> Response:
    await enforce_auth_rate_limit(
        "logout",
        request,
        _rate_limit_session_id(credentials.credentials, "access")
        if credentials is not None
        else None,
    )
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
        user_id = int(payload["sub"])
    except (KeyError, TypeError, ValueError, AttributeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
        ) from None

    try:
        await revoke_auth_session(session, user_id=user_id, session_id=session_id)
        await session.commit()
    except Exception:  # noqa: BLE001 - redact database and transaction errors
        with suppress(Exception):
            await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service temporarily unavailable.",
        ) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=UserPublic)
async def read_current_user(
    current_user: CurrentAdminDep,
) -> User:
    return current_user
