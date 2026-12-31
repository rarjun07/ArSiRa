from collections.abc import Sequence
from typing import Any, TypeVar

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Base

ModelType = TypeVar("ModelType", bound=Base)


async def list_records(
    session: AsyncSession,
    model: type[ModelType],
    *,
    order_by: Any | None = None,
    filters: Sequence[Any] = (),
    page: int,
    page_size: int,
) -> tuple[list[ModelType], int]:
    count_query = select(func.count()).select_from(model)
    query: Select[tuple[ModelType]] = select(model)
    if filters:
        count_query = count_query.where(*filters)
        query = query.where(*filters)
    total = await session.scalar(count_query)
    if order_by is None:
        query = query.order_by(model.id)
    else:
        query = query.order_by(order_by, model.id)
    result = await session.execute(query.limit(page_size).offset((page - 1) * page_size))
    return list(result.scalars().all()), int(total or 0)


async def get_record(
    session: AsyncSession,
    model: type[ModelType],
    record_id: int,
) -> ModelType | None:
    return await session.get(model, record_id)


async def create_record(
    session: AsyncSession,
    model: type[ModelType],
    data: dict[str, Any],
) -> ModelType:
    """Add, flush, and refresh a record without committing the caller's transaction."""
    record = model(**data)
    session.add(record)
    await session.flush()
    await session.refresh(record)
    return record


async def update_record(
    session: AsyncSession,
    record: ModelType,
    data: dict[str, Any],
) -> ModelType:
    """Apply, flush, and refresh an update without committing the caller's transaction."""
    for field, value in data.items():
        setattr(record, field, value)
    await session.flush()
    await session.refresh(record)
    return record


async def delete_record(session: AsyncSession, record: ModelType) -> None:
    """Flush a deletion without committing the caller's transaction."""
    await session.delete(record)
    await session.flush()
