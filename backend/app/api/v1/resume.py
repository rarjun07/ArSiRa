from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies.auth import get_current_admin_user
from app.api.write_operations import write_response
from app.core.config import settings
from app.db.session import get_db_session
from app.models.media import Media
from app.models.resume import ResumeDocument
from app.models.user import User
from app.schemas.resume import ResumeAdminResponse, ResumePublicResponse, ResumeUpdate

router = APIRouter(prefix="/resume", tags=["resume"])
SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
AdminDep = Annotated[User, Depends(get_current_admin_user)]


async def _current_document(session: AsyncSession) -> ResumeDocument | None:
    result = await session.execute(
        select(ResumeDocument).where(ResumeDocument.singleton_key == 1)
    )
    return result.scalar_one_or_none()


def _stored_file(media: Media) -> Path:
    root = Path(settings.upload_dir).resolve()
    path = Path(media.storage_path).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Resume PDF is unavailable.")
    return path


async def _admin_response(
    session: AsyncSession, document: ResumeDocument | None
) -> dict[str, object]:
    media = await session.get(Media, document.media_id) if document and document.media_id else None
    return {
        "configured": document is not None,
        "max_upload_size_bytes": settings.resume_max_upload_size_bytes,
        "media_id": media.id if media else None,
        "original_name": media.original_name if media else None,
        "content_type": media.content_type if media else None,
        "file_size": media.file_size if media else None,
        "public_url": media.public_url if media else None,
        "is_published": bool(document and document.is_published and media),
        "created_at": document.created_at if document else None,
        "updated_at": document.updated_at if document else None,
    }


@router.get("/admin", response_model=ResumeAdminResponse)
async def get_admin_resume(session: SessionDep, _admin: AdminDep) -> dict[str, object]:
    document = await _current_document(session)
    return await _admin_response(session, document)


async def _save_resume(
    session: AsyncSession, payload: ResumeUpdate
) -> dict[str, object]:
    media = None
    if payload.media_id is not None:
        media = await session.get(Media, payload.media_id)
        if media is None or media.content_type != "application/pdf":
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Select an uploaded PDF document.")
        _stored_file(media)

    document = await _current_document(session)
    if document is None:
        document = ResumeDocument(singleton_key=1, media_id=payload.media_id, is_published=payload.is_published)
        session.add(document)
    else:
        document.media_id = payload.media_id
        document.is_published = payload.is_published
    await session.flush()
    await session.refresh(document)
    return {
        "configured": True,
        "max_upload_size_bytes": settings.resume_max_upload_size_bytes,
        "media_id": media.id if media else None,
        "original_name": media.original_name if media else None,
        "content_type": media.content_type if media else None,
        "file_size": media.file_size if media else None,
        "public_url": media.public_url if media else None,
        "is_published": document.is_published,
        "created_at": document.created_at,
        "updated_at": document.updated_at,
    }


@router.put("/admin", response_model=ResumeAdminResponse)
async def save_admin_resume(
    payload: ResumeUpdate, session: SessionDep, _admin: AdminDep
) -> Response:
    return await write_response(
        _save_resume(session, payload),
        session,
        "Resume",
        response_model=ResumeAdminResponse,
    )


@router.delete("/admin", response_model=ResumeAdminResponse)
async def remove_admin_resume(session: SessionDep, _admin: AdminDep) -> Response:
    return await write_response(
        _save_resume(session, ResumeUpdate(media_id=None, is_published=False)),
        session,
        "Resume",
        response_model=ResumeAdminResponse,
    )


@router.get("/active", response_model=ResumePublicResponse)
async def get_active_resume(session: SessionDep) -> ResumePublicResponse:
    document = await _current_document(session)
    if document is None:
        # No dedicated configuration: the frontend may use the legacy About URL.
        return ResumePublicResponse(configured=False, is_published=False, file_url=None)
    if not document.is_published or document.media_id is None:
        return ResumePublicResponse(configured=True, is_published=False, file_url=None)
    media = await session.get(Media, document.media_id)
    if media is None or media.content_type != "application/pdf":
        return ResumePublicResponse(configured=True, is_published=False, file_url=None)
    return ResumePublicResponse(
        configured=True,
        is_published=True,
        file_url=f"{settings.api_v1_prefix}/resume/active.pdf",
    )


@router.get("/active.pdf", response_class=FileResponse)
async def download_active_resume(
    session: SessionDep, download: bool = Query(default=False)
) -> FileResponse:
    document = await _current_document(session)
    if document is None or not document.is_published or document.media_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No published resume is available.")
    media = await session.get(Media, document.media_id)
    if media is None or media.content_type != "application/pdf":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No published resume is available.")
    return FileResponse(
        _stored_file(media),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'{"attachment" if download else "inline"}; filename="resume.pdf"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
