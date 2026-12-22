from contextlib import suppress
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies.auth import get_current_admin_user
from app.core.config import settings
from app.db.session import get_db_session
from app.models.media import Media
from app.models.user import User
from app.schemas.media import MediaResponse
from app.services.uploads import remove_upload, save_image

router = APIRouter(tags=["media"])

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
AdminDep = Annotated[User, Depends(get_current_admin_user)]


@router.post("/upload/image", response_model=MediaResponse, status_code=status.HTTP_201_CREATED)
async def upload_image(
    file: Annotated[UploadFile, File(...)],
    session: SessionDep,
    _current_user: AdminDep,
) -> Media:
    stored_name, storage_path, file_size = await save_image(file)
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
        await session.commit()
        committed = True
        return media
    except Exception as exc:
        # Neither recovery step should mask the persistence error.
        with suppress(Exception):
            await session.rollback()
        raise HTTPException(500, "Unable to save image metadata.") from exc
    finally:
        if not committed:
            with suppress(Exception):
                remove_upload(Path(storage_path))
