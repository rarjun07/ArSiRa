"""Fetch a public Google Drive resume as validated PDF bytes."""

from __future__ import annotations

import re
from urllib.error import URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

MAX_RESUME_BYTES = 20 * 1024 * 1024
_DRIVE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,200}$")


def google_drive_file_id(value: str) -> str | None:
    """Return a validated file ID only for ordinary HTTPS Drive share URLs."""
    try:
        parsed = urlsplit(value)
        if parsed.scheme != "https" or parsed.hostname != "drive.google.com":
            return None
        if parsed.username is not None or parsed.password is not None or parsed.port is not None:
            return None
        parts = parsed.path.split("/")
        file_id = parts[3] if len(parts) >= 4 and parts[1:3] == ["file", "d"] else None
        if file_id is None:
            file_id = parse_qs(parsed.query).get("id", [None])[0]
        return file_id if file_id and _DRIVE_ID_PATTERN.fullmatch(file_id) else None
    except ValueError:
        return None


class _GoogleRedirectsOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlsplit(newurl)
        host = (parsed.hostname or "").lower()
        allowed = host == "drive.google.com" or host.endswith(".googleusercontent.com")
        if parsed.scheme != "https" or not allowed:
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_google_drive_pdf(file_id: str) -> bytes:
    """Fetch bounded PDF bytes; reject Drive HTML viewer/download interstitials."""
    if not _DRIVE_ID_PATTERN.fullmatch(file_id):
        raise ValueError("Invalid Google Drive file ID.")
    url = "https://drive.google.com/uc?" + urlencode({"export": "download", "id": file_id})
    opener = build_opener(_GoogleRedirectsOnly())
    request = Request(url, headers={"Accept": "application/pdf, application/octet-stream;q=0.9"})
    try:
        with opener.open(request, timeout=15) as response:
            if response.status != 200:
                raise ValueError("Resume source did not return a complete PDF.")
            content_type = response.headers.get_content_type().lower()
            if content_type not in {"application/pdf", "application/octet-stream"}:
                raise ValueError("Resume source did not return PDF content.")
            content_length = response.headers.get("Content-Length")
            if content_length and int(content_length) > MAX_RESUME_BYTES:
                raise ValueError("Resume PDF exceeds the permitted size.")
            data = response.read(MAX_RESUME_BYTES + 1)
    except (URLError, TimeoutError, OSError) as exc:
        raise ValueError("Resume source is unavailable.") from exc
    if len(data) > MAX_RESUME_BYTES or not data.startswith(b"%PDF-"):
        raise ValueError("Resume source did not return a valid PDF.")
    return data
