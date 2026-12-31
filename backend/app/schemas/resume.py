from datetime import datetime

from pydantic import BaseModel, ConfigDict, model_validator


class ResumeUpdate(BaseModel):
    media_id: int | None
    is_published: bool

    @model_validator(mode="after")
    def published_resume_requires_media(self) -> "ResumeUpdate":
        if self.is_published and self.media_id is None:
            raise ValueError("A PDF must be selected before publishing the resume.")
        return self


class ResumeAdminResponse(BaseModel):
    configured: bool
    max_upload_size_bytes: int
    media_id: int | None
    original_name: str | None
    content_type: str | None
    file_size: int | None
    public_url: str | None
    is_published: bool
    created_at: datetime | None
    updated_at: datetime | None

    model_config = ConfigDict(from_attributes=True)


class ResumePublicResponse(BaseModel):
    configured: bool
    is_published: bool
    file_url: str | None
