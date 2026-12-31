import logging
from typing import Any

from fastapi import HTTPException, Response, status
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


async def _rollback_known_failure(session: AsyncSession) -> None:
    try:
        await session.rollback()
    except Exception as exc:  # noqa: BLE001 - preserve the original known-failure response.
        logger.error("Rollback after a known database failure failed (%s).", type(exc).__name__)


def _conflict(resource: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=f"{resource} conflicts with existing data.",
    )


async def write_response(
    operation: Any,
    session: AsyncSession,
    resource: str,
    *,
    response_model: type[BaseModel] | None = None,
    response_value: BaseModel | None = None,
    status_code: int = status.HTTP_200_OK,
) -> Response:
    """Prepare and serialize a response before the one commit attempt.

    Integrity and pre-commit database failures are known failures and are rolled back.
    Any other exception from commit has an uncertain outcome and is never retried or
    described as rolled back.
    """
    try:
        value = await operation
        if response_value is not None:
            body = response_value.model_dump_json()
        elif response_model is not None:
            body = response_model.model_validate(value).model_dump_json()
        else:
            body = ""
    except IntegrityError:
        await _rollback_known_failure(session)
        raise _conflict(resource) from None
    except SQLAlchemyError as exc:
        await _rollback_known_failure(session)
        logger.error("Database write failed before commit (%s).", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The database operation could not be completed.",
        ) from None
    except Exception:
        await _rollback_known_failure(session)
        raise

    try:
        await session.commit()
    except IntegrityError:
        await _rollback_known_failure(session)
        raise _conflict(resource) from None
    except Exception:  # noqa: BLE001 - every commit exception has an uncertain outcome.
        # A rollback cannot establish whether the server committed before the error.
        logger.error("Database write commit outcome is unknown for %s; no retry attempted.", resource)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "The write outcome could not be confirmed. Check the resource before retrying."
            ),
        ) from None

    return Response(
        content=body or None,
        media_type="application/json" if body else None,
        status_code=status_code,
    )
