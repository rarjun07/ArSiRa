from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from secrets import token_bytes, token_urlsafe
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID
from zlib import crc32

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_login_tokens
from app.db.session import get_db_session
from app.main import create_app
from app.models.media import Media
from app.models.user import User
from app.services import uploads

URL = "/api/v1/upload/image"
FORMATS = [
    ("JPEG", "photo.jpg", "image/jpeg", ".jpg"),
    ("PNG", "photo.png", "image/png", ".png"),
    ("WEBP", "photo.webp", "image/webp", ".webp"),
    ("GIF", "photo.gif", "image/gif", ".gif"),
]


def image_bytes(fmt: str, size: tuple[int, int] = (16, 12), animated: bool = False) -> bytes:
    buffer = BytesIO()
    image = Image.new("RGB", size, "blue")
    if animated:
        image.save(
            buffer,
            fmt,
            save_all=True,
            append_images=[Image.new("RGB", size, "red")],
            duration=100,
            loop=0,
        )
    else:
        image.save(buffer, fmt)
    return buffer.getvalue()


@pytest.fixture
def session() -> Mock:
    def refresh(media: Media) -> None:
        media.id = 42
        media.created_at = datetime.now(UTC)

    db = Mock(spec=AsyncSession)
    db.get.return_value = User(id=1, is_active=True, is_superuser=True, auth_version=0)
    db.refresh.side_effect = refresh
    return db


@pytest.fixture
def client(tmp_path: Path, session: Mock, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    monkeypatch.setattr(settings, "public_upload_base_url", "/uploads")
    monkeypatch.setattr(settings, "secret_key", token_urlsafe(48))
    app = create_app()
    app.dependency_overrides[get_db_session] = lambda: session
    issued_at = datetime.now(UTC).replace(microsecond=0)
    session_id = UUID(int=1)
    expires_at = issued_at + timedelta(days=1)
    access, _ = create_login_tokens(
        user_id=1,
        session_id=session_id,
        auth_version=0,
        issued_at=issued_at,
        expires_at=expires_at,
        refresh_identifier=token_bytes(32),
    )
    session.scalar.return_value = SimpleNamespace(
        id=session_id, user_id=1, expires_at=expires_at, revoked_at=None
    )
    with TestClient(app) as test_client:
        test_client.headers["Authorization"] = f"Bearer {access}"
        yield test_client


def post(
    client: TestClient, data: bytes, name: str = "photo.jpg", mime: str = "image/jpeg"
) -> Response:
    return client.post(URL, files={"file": (name, data, mime)})


def assert_rejected(response: Response, code: int, folder: Path, session: Mock) -> None:
    assert response.status_code == code
    assert set(response.json()) == {"detail"}
    assert str(folder) not in response.text
    assert not list(folder.iterdir())
    session.add.assert_not_called()


@pytest.mark.parametrize(
    ("fmt", "name", "mime", "suffix"), [*FORMATS, ("JPEG", "Portrait.JPEG", "image/jpeg", ".jpg")]
)
def test_upload_response_and_storage(
    client: TestClient, tmp_path: Path, session: Mock, fmt: str, name: str, mime: str, suffix: str
) -> None:
    data = image_bytes(fmt)
    response = post(client, data, name, mime)
    assert response.status_code == 201
    body = response.json()
    stored = body["file_name"]
    assert UUID(Path(stored).stem).version == 4
    assert stored.endswith(suffix)
    assert (tmp_path / stored).read_bytes() == data
    assert body == {
        "id": 42,
        "file_name": stored,
        "original_name": name,
        "content_type": mime,
        "file_size": len(data),
        "public_url": f"/uploads/{stored}",
        "created_at": session.add.call_args.args[0].created_at.isoformat().replace("+00:00", "Z"),
    }
    session.commit.assert_awaited_once()
    session.rollback.assert_not_awaited()


@pytest.mark.parametrize(("fmt", "name", "mime", "suffix"), FORMATS[1:])
def test_valid_animation(
    client: TestClient, tmp_path: Path, fmt: str, name: str, mime: str, suffix: str
) -> None:
    data = image_bytes(fmt, animated=True)
    response = post(client, data, name, mime)
    assert response.status_code == 201
    stored = response.json()["file_name"]
    assert stored.endswith(suffix)
    assert (tmp_path / stored).read_bytes() == data


@pytest.mark.parametrize(
    ("name", "mime", "data", "code"),
    [
        ("photo.jpg", "image/png", image_bytes("JPEG"), 415),
        ("photo.jpg", "image/jpeg", image_bytes("PNG"), 415),
        ("photo.jpg", "application/octet-stream", image_bytes("JPEG"), 415),
        ("photo.jpg", "image/jpeg", b"MZ-not-an-image", 415),
        ("photo.jpg", "image/jpeg", b"", 400),
        ("photo.jpg", "image/jpeg", image_bytes("BMP"), 415),
        ("photo.svg", "image/svg+xml", b"<svg/>", 415),
        ("photo.png", "image/png", b"<svg/>", 415),
        ("photo.svg", "image/jpeg", image_bytes("JPEG"), 415),
        ("photo.jpg.exe", "image/jpeg", image_bytes("JPEG"), 415),
        ("photo", "image/jpeg", image_bytes("JPEG"), 415),
        ("../photo.jpg", "image/jpeg", image_bytes("JPEG"), 400),
        (r"..\photo.jpg", "image/jpeg", image_bytes("JPEG"), 400),
        ("/photo.jpg", "image/jpeg", image_bytes("JPEG"), 400),
        ("a" * 252 + ".jpg", "image/jpeg", image_bytes("JPEG"), 400),
    ],
)
def test_invalid_upload(
    client: TestClient, session: Mock, tmp_path: Path, name: str, mime: str, data: bytes, code: int
) -> None:
    assert_rejected(post(client, data, name, mime), code, tmp_path, session)


@pytest.mark.parametrize(("fmt", "name", "mime", "suffix"), FORMATS)
def test_truncated_file(
    client: TestClient, tmp_path: Path, session: Mock, fmt: str, name: str, mime: str, suffix: str
) -> None:
    data = image_bytes(fmt)[:-1]
    response = post(client, data, name, mime)
    assert response.status_code in (400, 415)
    assert not list(tmp_path.iterdir())
    session.add.assert_not_called()


def test_png_with_valid_checksums_but_undecodable_pixels(
    client: TestClient, tmp_path: Path, session: Mock
) -> None:
    # Damage the compressed stream but repair the chunk CRC so verify() alone passes.
    data = bytearray(image_bytes("PNG"))
    start = data.index(b"IDAT")
    end = start + 4 + int.from_bytes(data[start - 4 : start], "big")
    data[start + 4] = 0
    data[end : end + 4] = crc32(data[start:end]).to_bytes(4, "big")
    with Image.open(BytesIO(data)) as image:
        image.verify()
    response = post(client, bytes(data), "damaged.png", "image/png")
    assert_rejected(response, 400, tmp_path, session)


def test_damaged_pixel_data(client: TestClient, tmp_path: Path, session: Mock) -> None:
    # Keep the JPEG header and end marker but truncate the scan data.
    data = image_bytes("JPEG", (256, 256))
    damaged = data[: data.index(b"\xff\xda") + 16] + data[-2:]
    assert_rejected(post(client, damaged), 400, tmp_path, session)


@pytest.mark.parametrize("progressive", [False, True])
def test_optimized_jpeg(client: TestClient, progressive: bool) -> None:
    buffer = BytesIO()
    Image.new("RGB", (256, 256)).save(buffer, "JPEG", optimize=True, progressive=progressive)
    assert post(client, buffer.getvalue()).status_code == 201


def test_exact_size_limit(client: TestClient, tmp_path: Path) -> None:
    # A valid private ancillary PNG chunk fills the file to exactly 5 MiB.
    info = PngInfo()
    info.add(b"prIv", bytes(uploads.MAX_IMAGE_SIZE - len(image_bytes("PNG")) - 12))
    buffer = BytesIO()
    Image.new("RGB", (16, 12), "blue").save(buffer, "PNG", pnginfo=info)
    data = buffer.getvalue()
    assert len(data) == uploads.MAX_IMAGE_SIZE
    response = post(client, data, "limit.png", "image/png")
    assert response.status_code == 201
    assert (tmp_path / response.json()["file_name"]).stat().st_size == len(data)


def test_size_limit(client: TestClient, tmp_path: Path, session: Mock) -> None:
    data = image_bytes("JPEG")
    assert uploads.MAX_IMAGE_SIZE == 5 * 1024 * 1024
    oversized = data + bytes(uploads.MAX_IMAGE_SIZE + 1 - len(data))
    assert_rejected(post(client, oversized), 413, tmp_path, session)


@pytest.mark.parametrize("size", [(8193, 1), (1, 8193), (5000, 5000)])
def test_dimension_limits(
    client: TestClient, session: Mock, tmp_path: Path, size: tuple[int, int]
) -> None:
    buffer = BytesIO()
    Image.new("1", size).save(buffer, "PNG")
    response = post(client, buffer.getvalue(), "wide.png", "image/png")
    assert_rejected(response, 413, tmp_path, session)


@pytest.mark.parametrize(("setting", "limit"), [("MAX_FRAMES", 1), ("MAX_TOTAL_PIXELS", 200)])
def test_animation_limits(
    client: TestClient,
    session: Mock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    setting: str,
    limit: int,
) -> None:
    monkeypatch.setattr(uploads, setting, limit)
    response = post(client, image_bytes("GIF", animated=True), "two.gif", "image/gif")
    assert_rejected(response, 413, tmp_path, session)


@pytest.mark.parametrize(
    ("role", "status"), [("anonymous", 401), ("ordinary", 403), ("inactive", 401)]
)
def test_requires_active_admin(
    client: TestClient, session: Mock, tmp_path: Path, role: str, status: int
) -> None:
    if role == "anonymous":
        del client.headers["Authorization"]
    elif role == "ordinary":
        session.get.return_value.is_superuser = False
    else:
        session.get.return_value.is_active = False
    assert_rejected(
        post(client, image_bytes("PNG"), "valid.png", "image/png"), status, tmp_path, session
    )


@pytest.mark.parametrize("operation", ["flush", "refresh"])
@pytest.mark.parametrize("rollback_fails", [False, True])
def test_metadata_failure_rolls_back_and_removes_only_new_file(
    client: TestClient, session: Mock, tmp_path: Path, operation: str, rollback_fails: bool
) -> None:
    existing = tmp_path / "photo.jpg"
    existing.write_bytes(b"original")
    getattr(session, operation).side_effect = RuntimeError(f"private: {tmp_path}")
    if rollback_fails:
        session.rollback.side_effect = RuntimeError("private rollback details")

    response = post(client, image_bytes("JPEG"))

    assert response.status_code == 500
    assert response.json() == {"detail": "Unable to save image metadata."}
    session.rollback.assert_awaited_once_with()
    session.commit.assert_not_awaited()
    assert list(tmp_path.iterdir()) == [existing]
    assert existing.read_bytes() == b"original"


def test_commit_acknowledgement_failure_keeps_file_that_may_be_referenced(
    client: TestClient, session: Mock, tmp_path: Path
) -> None:
    persisted: list[Media] = []

    async def commit_then_lose_acknowledgement() -> None:
        # Simulate the database commit taking effect before the client sees an error.
        persisted.append(session.add.call_args.args[0])
        raise RuntimeError("commit acknowledgement lost")

    session.commit.side_effect = commit_then_lose_acknowledgement
    response = post(client, image_bytes("JPEG"))

    assert response.status_code == 503
    assert response.json() == {"detail": "Unable to confirm image metadata save."}
    session.rollback.assert_awaited_once_with()
    assert len(persisted) == 1
    media = persisted[0]
    stored_file = tmp_path / media.file_name
    assert media.storage_path == str(stored_file)
    assert stored_file.is_file()
    assert stored_file.stat().st_size == media.file_size


@pytest.mark.parametrize("rollback_fails", [False, True])
def test_cleanup_failure_preserves_metadata_error(
    client: TestClient,
    session: Mock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    rollback_fails: bool,
) -> None:
    session.flush.side_effect = RuntimeError("private database details")
    if rollback_fails:
        session.rollback.side_effect = RuntimeError("private rollback details")
    cleanup = Mock(side_effect=OSError(f"cannot delete {tmp_path}"))
    monkeypatch.setattr("app.api.v1.uploads.remove_upload", cleanup)

    response = post(client, image_bytes("JPEG"))

    assert response.status_code == 500
    assert response.json() == {"detail": "Unable to save image metadata."}
    session.rollback.assert_awaited_once_with()
    session.commit.assert_not_awaited()
    cleanup.assert_called_once_with(tmp_path / session.add.call_args.args[0].file_name)


@pytest.mark.parametrize("short_write", [False, True])
def test_failed_write_removes_partial_file(
    short_write: bool,
    client: TestClient,
    session: Mock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_open = Path.open

    def failing_open(path: Path, mode: str, *args, **kwargs):
        output = original_open(path, mode, *args, **kwargs)
        if mode == "xb" and path.parent == tmp_path:
            output.write(b"partial")
            write = Mock(return_value=7) if short_write else Mock(side_effect=OSError(str(path)))
            monkeypatch.setattr(output, "write", write)
        return output

    monkeypatch.setattr(Path, "open", failing_open)
    assert_rejected(post(client, image_bytes("JPEG")), 500, tmp_path, session)


def test_collision_preserves_existing_file(
    client: TestClient, session: Mock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    identifier = UUID(int=1)
    existing = tmp_path / f"{identifier.hex}.jpg"
    existing.write_bytes(b"original")
    monkeypatch.setattr(uploads, "uuid4", lambda: identifier)
    response = post(client, image_bytes("JPEG"))
    assert response.status_code == 500
    assert str(tmp_path) not in response.text
    assert existing.read_bytes() == b"original"
    session.add.assert_not_called()
