import asyncio
from datetime import UTC, datetime
from email.message import Message
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Self
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import Headers, UploadFile

from app.api.dependencies.auth import get_current_admin_user
from app.api.v1 import content
from app.core.config import settings
from app.db.session import get_db_session
from app.main import create_app
from app.models.media import Media
from app.models.user import User
from app.services import resume_pdf
from app.services.uploads import save_pdf


def make_pdf(page_count: int = 1) -> bytes:
    writer = PdfWriter()
    for _ in range(page_count):
        writer.add_blank_page(width=612, height=792)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def upload_file(data: bytes, *, filename: str = "resume.pdf", content_type: str = "application/pdf") -> UploadFile:
    return UploadFile(
        file=BytesIO(data),
        filename=filename,
        headers=Headers({"content-type": content_type}),
    )


class FakeResponse:
    status = 200

    def __init__(self, data: bytes, content_type: str = "application/pdf") -> None:
        self.data = data
        self.headers = Message()
        self.headers["Content-Type"] = content_type
        self.headers["Content-Length"] = str(len(data))

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self, size: int) -> bytes:
        return BytesIO(self.data).read(size)


class FakeOpener:
    def __init__(self, response: FakeResponse) -> None:
        self.response = response
        self.request_url = ""

    def open(self, request, timeout: int) -> FakeResponse:
        self.request_url = request.full_url
        assert timeout == 15
        return self.response


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://drive.google.com/file/d/abc_123/view?usp=sharing", "abc_123"),
        ("https://drive.google.com/open?id=abc_123", "abc_123"),
        ("http://drive.google.com/file/d/abc/view", None),
        ("https://drive.google.com.evil.example/file/d/abc/view", None),
        ("https://user@drive.google.com/file/d/abc/view", None),
        ("https://drive.google.com/file/d/../view", None),
    ],
)
def test_google_drive_file_id_only_accepts_safe_https_share_urls(url: str, expected: str | None) -> None:
    assert resume_pdf.google_drive_file_id(url) == expected


def test_fetch_google_drive_pdf_returns_pdf_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    opener = FakeOpener(FakeResponse(b"%PDF-1.7\nresume"))
    monkeypatch.setattr(resume_pdf, "build_opener", lambda *_handlers: opener)

    data = resume_pdf.fetch_google_drive_pdf("abc_123")

    assert data.startswith(b"%PDF-")
    assert "drive.google.com/uc?export=download&id=abc_123" in opener.request_url


@pytest.mark.parametrize(
    ("data", "content_type"),
    [
        (b"<html>Drive viewer</html>", "text/html"),
        (b"not a pdf", "application/pdf"),
    ],
)
def test_fetch_google_drive_pdf_rejects_viewer_html_and_non_pdf_bytes(
    monkeypatch: pytest.MonkeyPatch, data: bytes, content_type: str
) -> None:
    monkeypatch.setattr(
        resume_pdf,
        "build_opener",
        lambda *_handlers: FakeOpener(FakeResponse(data, content_type)),
    )

    with pytest.raises(ValueError):
        resume_pdf.fetch_google_drive_pdf("abc_123")


def test_pdf_upload_validates_and_persists_original_pdf_bytes(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    monkeypatch.setattr(settings, "resume_max_upload_size_bytes", 10 * 1024 * 1024)
    pdf = make_pdf(page_count=2)

    stored_name, storage_path, file_size = asyncio.run(save_pdf(upload_file(pdf)))

    assert stored_name.endswith(".pdf")
    assert file_size == len(pdf)
    assert Path(storage_path).read_bytes() == pdf


@pytest.mark.parametrize(
    ("data", "filename", "content_type", "status_code"),
    [
        (b"", "resume.pdf", "application/pdf", 400),
        (b"not a pdf", "resume.pdf", "application/pdf", 415),
        (make_pdf(), "resume.jpg", "application/pdf", 415),
        (make_pdf(), "resume.pdf", "image/jpeg", 415),
    ],
)
def test_pdf_upload_rejects_empty_invalid_and_mismatched_files(
    data: bytes,
    filename: str,
    content_type: str,
    status_code: int,
) -> None:
    with pytest.raises(HTTPException) as error:
        asyncio.run(save_pdf(upload_file(data, filename=filename, content_type=content_type)))
    assert error.value.status_code == status_code


def test_pdf_upload_enforces_configured_size_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    data = make_pdf()
    monkeypatch.setattr(settings, "resume_max_upload_size_bytes", len(data) - 1)

    with pytest.raises(HTTPException) as error:
        asyncio.run(save_pdf(upload_file(data)))

    assert error.value.status_code == 413


def test_pdf_upload_endpoint_is_admin_only_and_returns_media_metadata(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    session = AsyncMock(spec=AsyncSession)
    user = User(
        id=7,
        username="resume-admin",
        email="resume-admin@example.test",
        is_active=True,
        is_superuser=True,
        auth_version=0,
    )
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    monkeypatch.setattr(settings, "public_upload_base_url", "/uploads")
    app = create_app()

    async def database_dependency() -> object:
        yield session

    app.dependency_overrides[get_db_session] = database_dependency
    with TestClient(app) as client:
        assert client.get("/api/v1/resume/admin").status_code == 401
        denied = client.post(
            "/api/v1/upload/pdf",
            files={"file": ("resume.pdf", make_pdf(), "application/pdf")},
        )
        assert denied.status_code == 401
        app.dependency_overrides[get_current_admin_user] = lambda: user

        def refresh(media: Media) -> None:
            media.id = 12
            media.created_at = datetime.now(UTC)

        session.refresh.side_effect = refresh
        response = client.post(
            "/api/v1/upload/pdf",
            files={"file": ("resume.pdf", make_pdf(page_count=2), "application/pdf")},
        )

    assert response.status_code == 201
    assert response.json()["content_type"] == "application/pdf"
    assert response.json()["public_url"].startswith("/uploads/")
    assert response.json()["file_name"].endswith(".pdf")
    assert session.commit.await_count == 1


def test_admin_can_publish_and_remove_a_selected_pdf_without_deleting_media(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    file_path = tmp_path / "resume.pdf"
    pdf_bytes = make_pdf(page_count=2)
    file_path.write_bytes(pdf_bytes)
    media = Media(
        id=12,
        file_name="resume.pdf",
        original_name="resume.pdf",
        content_type="application/pdf",
        file_size=len(pdf_bytes),
        storage_path=str(file_path),
        public_url="/uploads/resume.pdf",
    )
    session = AsyncMock(spec=AsyncSession)
    session.get.return_value = media
    session.refresh.side_effect = lambda document: None
    documents: list[object] = []

    def find_document() -> object | None:
        return documents[-1] if documents else None

    session.execute.return_value = SimpleNamespace(scalar_one_or_none=find_document)
    admin = User(
        id=7,
        username="resume-admin",
        email="resume-admin@example.test",
        is_active=True,
        is_superuser=True,
        auth_version=0,
    )

    def add(document: object) -> None:
        documents.append(document)

    session.add.side_effect = add
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    app = create_app()

    async def database_dependency() -> object:
        yield session

    app.dependency_overrides[get_db_session] = database_dependency
    app.dependency_overrides[get_current_admin_user] = lambda: admin
    expected_paths = {
        "/api/v1/resume/admin": {"get", "put", "delete"},
        "/api/v1/resume/active": {"get"},
        "/api/v1/resume/active.pdf": {"get"},
        "/api/v1/upload/pdf": {"post"},
        "/api/v1/media": {"get"},
    }
    schema = app.openapi()["paths"]
    assert all(set(schema[path]) >= methods for path, methods in expected_paths.items())
    with TestClient(app) as client:
        loaded = client.get("/api/v1/resume/admin")
        published = client.put(
            "/api/v1/resume/admin",
            json={"media_id": 12, "is_published": True},
        )
        public = client.get("/api/v1/resume/active")
        removed = client.delete("/api/v1/resume/admin")

    assert loaded.status_code == 200
    assert loaded.json()["configured"] is False
    assert published.status_code == 200
    assert published.json()["is_published"] is True
    assert published.json()["media_id"] == 12
    assert public.json() == {
        "configured": True,
        "is_published": True,
        "file_url": "/api/v1/resume/active.pdf",
    }
    assert removed.status_code == 200
    assert removed.json()["is_published"] is False
    assert removed.json()["media_id"] is None
    assert file_path.read_bytes() == pdf_bytes
    assert session.commit.await_count == 2


def test_published_resume_file_has_inline_and_download_responses(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    file_path = tmp_path / "resume.pdf"
    file_path.write_bytes(make_pdf(page_count=2))
    document = SimpleNamespace(singleton_key=1, media_id=25, is_published=True)
    media = Media(
        id=25,
        file_name="resume.pdf",
        original_name="resume.pdf",
        content_type="application/pdf",
        file_size=file_path.stat().st_size,
        storage_path=str(file_path),
        public_url="/uploads/resume.pdf",
    )
    session = AsyncMock(spec=AsyncSession)
    session.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: document)
    session.get.return_value = media
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    app = create_app()

    async def database_dependency() -> object:
        yield session

    app.dependency_overrides[get_db_session] = database_dependency
    with TestClient(app) as client:
        inline = client.get("/api/v1/resume/active.pdf")
        download = client.get("/api/v1/resume/active.pdf?download=true")

    assert inline.status_code == 200
    assert inline.headers["content-type"] == "application/pdf"
    assert inline.headers["content-disposition"].startswith("inline;")
    assert inline.content.startswith(b"%PDF-")
    assert download.headers["content-disposition"].startswith("attachment;")


def test_unpublished_resume_is_not_returned_publicly(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    document = SimpleNamespace(singleton_key=1, media_id=25, is_published=False)
    session = AsyncMock(spec=AsyncSession)
    session.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: document)
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    app = create_app()

    async def database_dependency() -> object:
        yield session

    app.dependency_overrides[get_db_session] = database_dependency
    with TestClient(app) as client:
        response = client.get("/api/v1/resume/active")
        file_response = client.get("/api/v1/resume/active.pdf")

    assert response.status_code == 200
    assert response.json()["configured"] is True
    assert response.json()["is_published"] is False
    assert response.json()["file_url"] is None
    assert file_response.status_code == 404


def test_public_resume_endpoint_returns_inline_pdf_without_changing_about(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = SimpleNamespace(resume_url="https://drive.google.com/file/d/abc_123/view")
    get_record = AsyncMock(return_value=record)

    def fetch(_file_id: str) -> bytes:
        return b"%PDF-1.7\nresume"

    monkeypatch.setattr(content, "get_about_record", get_record)
    monkeypatch.setattr(content, "fetch_google_drive_pdf", fetch)

    response = asyncio.run(content.get_about_resume_pdf(AsyncMock(), download=False))

    assert response.media_type == "application/pdf"
    assert response.body.startswith(b"%PDF-")
    assert response.headers["content-disposition"] == 'inline; filename="resume.pdf"'
    assert response.headers["cache-control"] == "no-store"
    get_record.assert_awaited_once()
    assert record.resume_url == "https://drive.google.com/file/d/abc_123/view"


def test_public_resume_endpoint_rejects_non_drive_source_without_fetching(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(content, "get_about_record", AsyncMock(return_value=SimpleNamespace(resume_url="https://example.test/resume.pdf")))
    fetch = AsyncMock()
    monkeypatch.setattr(content, "fetch_google_drive_pdf", fetch)

    with pytest.raises(HTTPException) as error:
        asyncio.run(content.get_about_resume_pdf(AsyncMock()))

    assert error.value.status_code == 404
    fetch.assert_not_awaited()


def test_public_resume_endpoint_marks_download_as_attachment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        content,
        "get_about_record",
        AsyncMock(return_value=SimpleNamespace(resume_url="https://drive.google.com/file/d/abc_123/view")),
    )
    monkeypatch.setattr(content, "fetch_google_drive_pdf", lambda _file_id: b"%PDF-1.7\nresume")

    response = asyncio.run(content.get_about_resume_pdf(AsyncMock(), download=True))

    assert response.headers["content-disposition"] == 'attachment; filename="resume.pdf"'
