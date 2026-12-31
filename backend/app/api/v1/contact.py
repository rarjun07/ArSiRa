from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies.auth import get_current_admin_user
from app.api.dependencies.pagination import PaginationParams, get_pagination
from app.api.write_operations import write_response
from app.db.session import get_db_session
from app.models.message import Message
from app.models.user import User
from app.repositories.crud import create_record, get_record, list_records, update_record
from app.schemas.contact import ContactCreate, ContactResponse, MessageResponse
from app.schemas.pagination import PageResponse, paginated_response

router = APIRouter(prefix="/contact", tags=["contact"])
SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
AdminDep = Annotated[User, Depends(get_current_admin_user)]
PaginationDep = Annotated[PaginationParams, Depends(get_pagination)]


@router.post("", response_model=ContactResponse, status_code=status.HTTP_201_CREATED)
async def create_contact_message(payload: ContactCreate, session: SessionDep) -> Response:
    return await write_response(
        create_record(session, Message, payload.model_dump()),
        session,
        "Contact message",
        response_value=ContactResponse(detail="Your message has been received. Thank you."),
        status_code=status.HTTP_201_CREATED,
    )


@router.get("", response_model=PageResponse[MessageResponse])
async def list_contact_messages(
    session: SessionDep,
    _current_user: AdminDep,
    pagination: PaginationDep,
    unread_only: bool = False,
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> dict[str, object]:
    filters = []
    if unread_only:
        filters.append(Message.is_read.is_(False))
    search = (q or "").strip()
    if search:
        escaped_search = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped_search}%"
        filters.append(
            or_(
                Message.name.ilike(pattern, escape="\\"),
                Message.email.ilike(pattern, escape="\\"),
                Message.subject.ilike(pattern, escape="\\"),
                Message.message.ilike(pattern, escape="\\"),
            )
        )
    items, total = await list_records(
        session,
        Message,
        order_by=Message.created_at.desc(),
        filters=filters,
        page=pagination.page,
        page_size=pagination.page_size,
    )
    return paginated_response(
        items,
        page=pagination.page,
        page_size=pagination.page_size,
        total=total,
    )


@router.patch("/{message_id}/read", response_model=MessageResponse)
async def mark_contact_message_read(
    message_id: int,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    message = await get_record(session, Message, message_id)
    if message is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message was not found.")
    return await write_response(
        update_record(session, message, {"is_read": True}),
        session,
        "Contact message",
        response_model=MessageResponse,
    )
