from io import BytesIO
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, UploadFile, status
from PIL import Image, ImageSequence, UnidentifiedImageError
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from starlette.concurrency import run_in_threadpool

from app.core.config import settings

# Pillow format and accepted suffixes. The first suffix is used for storage.
ALLOWED_IMAGE_TYPES = {
    "image/jpeg": ("JPEG", (".jpg", ".jpeg")),
    "image/png": ("PNG", (".png",)),
    "image/webp": ("WEBP", (".webp",)),
    "image/gif": ("GIF", (".gif",)),
}
MAX_IMAGE_SIZE = 5 * 1024 * 1024
MAX_DIMENSION = 8192
MAX_PIXELS = 24_000_000
MAX_FRAMES = 300
MAX_TOTAL_PIXELS = 100_000_000


def upload_directory() -> Path:
    directory = Path(settings.upload_dir)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def validate_metadata(file: UploadFile) -> tuple[str, str]:
    name = file.filename or ""
    if (
        not name
        or len(name) > 255
        or not name.isprintable()
        or any(char in name for char in "/\\:")
    ):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid image filename.")

    allowed = ALLOWED_IMAGE_TYPES.get(file.content_type or "")
    if allowed is None or Path(name).suffix.lower() not in allowed[1]:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "Expected a matching JPEG, PNG, WebP, or GIF filename and content type.",
        )
    image_format, extensions = allowed
    return image_format, extensions[0]


def check_dimensions(image: Image.Image) -> int:
    pixels = image.width * image.height
    if max(image.size) > MAX_DIMENSION or pixels > MAX_PIXELS:
        raise HTTPException(413, "Image dimensions exceed the allowed limits.")
    return pixels


def validate_image(data: bytes, expected_format: str) -> None:
    if not data:
        raise HTTPException(400, "Image is empty.")

    try:
        # Only invoke the decoder matching the approved extension and MIME type.
        stream = BytesIO(data)
        with Image.open(stream, formats=[expected_format]) as image:
            if image.format != expected_format:
                raise HTTPException(415, "Image format does not match the declared type.")
            pixels = check_dimensions(image)
            if expected_format == "JPEG":
                # Pillow stops at the first scan header. libjpeg can fill missing blocks
                # silently. A Huffman-coded JPEG needs at least one DC bit per 8x8 block.
                scan_start = stream.tell()
                scan_bits = (len(data) - scan_start - 2) * 8  # exclude the end marker
                if b"\xff\xc4" in data[:scan_start] and scan_bits * 64 < pixels:
                    raise ValueError("Incomplete JPEG scan")
            image.verify()

        # Some decoders tolerate missing end markers, even when all pixels are readable.
        if (
            (expected_format == "JPEG" and not data.endswith(b"\xff\xd9"))
            or (expected_format == "GIF" and not data.endswith(b";"))
            or (
                expected_format == "PNG" and not data.endswith(b"\x00\x00\x00\x00IEND\xaeB\x60\x82")
            )
            or (expected_format == "WEBP" and int.from_bytes(data[4:8], "little") + 8 != len(data))
        ):
            raise ValueError("Incomplete image container")

        # verify() does not decode pixels. Reopen and bound the work across all frames.
        with Image.open(BytesIO(data), formats=[expected_format]) as image:
            total_pixels = 0
            number = 0
            for frame in ImageSequence.Iterator(image):
                number += 1
                total_pixels += check_dimensions(frame)
                if number > MAX_FRAMES or total_pixels > MAX_TOTAL_PIXELS:
                    raise HTTPException(413, "Image animation exceeds the allowed limits.")
                frame.load()
            # GIF frame counts require a separate unbounded scan. PNG and WebP
            # declare their frame counts, so a premature end is detectable.
            if number == 0 or (expected_format in {"PNG", "WEBP"} and number != image.n_frames):
                raise ValueError("Incomplete animation")
    except HTTPException:
        raise
    except Image.DecompressionBombError:
        raise HTTPException(413, "Image dimensions exceed the allowed limits.") from None
    except UnidentifiedImageError:
        raise HTTPException(415, "Image data does not match the declared type.") from None
    except Exception as exc:
        # Decoder errors vary by format and may include untrusted image metadata.
        raise HTTPException(400, "Invalid or corrupted image.") from exc


def remove_upload(destination: Path) -> None:
    try:
        destination.unlink(missing_ok=True)
    except OSError:
        raise HTTPException(500, "Unable to clean up image.") from None


def store_image(data: bytes, extension: str) -> tuple[str, str, int]:
    name = f"{uuid4().hex}{extension}"
    destination = upload_directory() / name
    # Open exclusively before entering the cleanup scope so collisions never remove old files.
    output = destination.open("xb")
    try:
        with output:
            if output.write(data) != len(data):
                raise OSError("Incomplete image write")
    except BaseException:
        remove_upload(destination)
        raise
    return name, str(destination), len(data)


async def save_image(file: UploadFile) -> tuple[str, str, int]:
    try:
        try:
            image_format, extension = validate_metadata(file)
            data = await file.read(MAX_IMAGE_SIZE + 1)
        finally:
            await file.close()

        if len(data) > MAX_IMAGE_SIZE:
            raise HTTPException(413, "Image size must not exceed 5 MB.")

        await run_in_threadpool(validate_image, data, image_format)
        return await run_in_threadpool(store_image, data, extension)
    except OSError:
        raise HTTPException(500, "Unable to store image.") from None


def validate_pdf_metadata(file: UploadFile) -> None:
    name = file.filename or ""
    if (
        not name
        or len(name) > 255
        or not name.isprintable()
        or any(char in name for char in "/\\:")
    ):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid PDF filename.")
    if file.content_type != "application/pdf" or Path(name).suffix.lower() != ".pdf":
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "Expected a .pdf file with application/pdf content type.",
        )


def validate_pdf(data: bytes) -> None:
    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "PDF is empty.")
    if b"%PDF-" not in data[:1024] or b"%%EOF" not in data[-1024:]:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "File content is not a complete PDF.")
    try:
        document = PdfReader(BytesIO(data), strict=True)
        if document.is_encrypted or len(document.pages) < 1:
            raise ValueError("PDF must be readable, unencrypted, and contain at least one page.")
    except (PdfReadError, ValueError, OSError, IndexError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "PDF is malformed or cannot be opened.") from exc
    except Exception as exc:
        # Parser exceptions vary for corrupt untrusted input; do not expose their contents.
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "PDF is malformed or cannot be opened.") from exc


def store_pdf(data: bytes) -> tuple[str, str, int]:
    name = f"{uuid4().hex}.pdf"
    destination = upload_directory() / name
    output = destination.open("xb")
    try:
        with output:
            if output.write(data) != len(data):
                raise OSError("Incomplete PDF write")
    except BaseException:
        remove_upload(destination)
        raise
    return name, str(destination), len(data)


async def save_pdf(file: UploadFile) -> tuple[str, str, int]:
    try:
        try:
            validate_pdf_metadata(file)
            data = await file.read(settings.resume_max_upload_size_bytes + 1)
        finally:
            await file.close()
        if len(data) > settings.resume_max_upload_size_bytes:
            raise HTTPException(
                status.HTTP_413_CONTENT_TOO_LARGE,
                "PDF exceeds the configured upload size limit.",
            )
        await run_in_threadpool(validate_pdf, data)
        return await run_in_threadpool(store_pdf, data)
    except OSError:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Unable to store PDF.") from None
