from typing import Any, TypeVar

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.content import Blog, Certificate, Project, Service, Testimonial

Content = TypeVar("Content", Blog, Certificate, Project, Service, Testimonial)


def _visible_content(model: type[Content], *, include_drafts: bool) -> Select[tuple[Content]]:
    query = select(model)
    if not include_drafts:
        query = query.where(model.is_published.is_(True))
    return query


async def list_visible_records(
    session: AsyncSession,
    model: type[Content],
    *,
    order_by: Any,
    include_drafts: bool = False,
) -> list[Content]:
    query = _visible_content(model, include_drafts=include_drafts).order_by(order_by)
    result = await session.execute(query)
    return list(result.scalars().all())


async def get_visible_record(
    session: AsyncSession,
    model: type[Content],
    record_id: int,
    *,
    include_drafts: bool = False,
) -> Content | None:
    query = _visible_content(model, include_drafts=include_drafts).where(model.id == record_id)
    result = await session.execute(query)
    return result.scalar_one_or_none()
