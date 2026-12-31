from contextlib import suppress
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies.auth import get_current_admin_user
from app.api.dependencies.pagination import PaginationParams, get_pagination
from app.core.config import settings
from app.db.session import get_db_session
from app.models.media import Media
from app.models.user import User
from app.schemas.media import MediaResponse
from app.schemas.pagination import PageResponse, paginated_response
from app.services.uploads import remove_upload, save_image, save_pdf

router = APIRouter(tags=["media"])

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
AdminDep = Annotated[User, Depends(get_current_admin_user)]
PaginationDep = Annotated[PaginationParams, Depends(get_pagination)]


@router.get("/media", response_model=PageResponse[MediaResponse])
async def list_media(
    session: SessionDep,
    _current_user: AdminDep,
    pagination: PaginationDep,
    media_type: Literal["image", "pdf"] = Query(default="image"),
) -> PageResponse[MediaResponse]:
    media_filter = Media.content_type.like("image/%") if media_type == "image" else Media.content_type == "application/pdf"
    total = int(
        await session.scalar(select(func.count()).select_from(Media).where(media_filter)) or 0
    )
    result = await session.execute(
        select(Media)
        .where(media_filter)
        .order_by(Media.created_at.desc(), Media.id.desc())
        .limit(pagination.page_size)
        .offset((pagination.page - 1) * pagination.page_size)
    )
    items = list(result.scalars().all())
    return paginated_response(
        items,
        page=pagination.page,
        page_size=pagination.page_size,
        total=total,
    )


@router.post("/upload/image", response_model=MediaResponse, status_code=status.HTTP_201_CREATED)
async def upload_image(
    file: Annotated[UploadFile, File(...)],
    session: SessionDep,
    _current_user: AdminDep,
) -> Media:
    stored_name, storage_path, file_size = await save_image(file)
    commit_started = False
    committed = False
    try:
        media = Media(
            file_name=stored_name,
            original_name=file.filename,
            content_type=file.content_type,
            file_size=file_size,
            storage_path=storage_path,
            public_url=f"{settings.public_upload_base_url.rstrip('/')}/{stored_name}",
        )
        session.add(media)
        # Fetch generated response fields before committing so refresh failures can roll back.
        await session.flush()
        await session.refresh(media)
        # A raised commit call may mean PostgreSQL committed but its acknowledgement was lost.
        commit_started = True
        await session.commit()
        committed = True
        return media
    except Exception as exc:
        # Neither recovery step should mask the persistence error.
        with suppress(Exception):
            await session.rollback()
        if commit_started:
            # The file may already be referenced by a committed Media row. Keep it.
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "Unable to confirm image metadata save.",
            ) from None
        raise HTTPException(500, "Unable to save image metadata.") from exc
    finally:
        # Cleanup is safe only when commit was never attempted. A rollback cannot prove
        # that a commit whose acknowledgement was lost did not reach the database.
        if not committed and not commit_started:
            with suppress(Exception):
                remove_upload(Path(storage_path))


@router.post("/upload/pdf", response_model=MediaResponse, status_code=status.HTTP_201_CREATED)
async def upload_pdf(
    file: Annotated[UploadFile, File(...)],
    session: SessionDep,
    _current_user: AdminDep,
) -> Media:
    stored_name, storage_path, file_size = await save_pdf(file)
    commit_started = False
    committed = False
    try:
        media = Media(
            file_name=stored_name,
            original_name=file.filename,
            content_type="application/pdf",
            file_size=file_size,
            storage_path=storage_path,
            public_url=f"{settings.public_upload_base_url.rstrip('/')}/{stored_name}",
        )
        session.add(media)
        await session.flush()
        await session.refresh(media)
        commit_started = True
        await session.commit()
        committed = True
        return media
    except Exception as exc:
        with suppress(Exception):
            await session.rollback()
        if commit_started:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "Unable to confirm PDF metadata save.",
            ) from None
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Unable to save PDF metadata.") from exc
    finally:
        if not committed and not commit_started:
            with suppress(Exception):
                remove_upload(Path(storage_path))
