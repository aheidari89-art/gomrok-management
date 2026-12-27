"""Shared checks for every uploaded file.

The router never trusts the filename extension or the browser Content-Type. It checks the
real content, enforces the upload size cap, keeps stored files inside the tenant upload
folder and, when CLAMAV_HOST is configured, sends each upload to a ClamAV daemon (clamd).
"""
from __future__ import annotations

import io
import re
import socket
import struct
import warnings
import zipfile
from pathlib import Path

from fastapi import HTTPException, UploadFile
from PIL import Image
from pypdf import PdfReader
from starlette.concurrency import run_in_threadpool

from app.core.config import settings

ALLOWED_ATTACHMENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".pdf": "application/pdf",
}
IMAGE_MAX_PIXELS = 40_000_000
XLSX_MAX_ENTRIES = 5_000
XLSX_MAX_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
MULTIPART_OVERHEAD_BYTES = 1024 * 1024
_UNSAFE_NAME_CHARS = re.compile(r"[\x00-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def sanitize_filename(filename: str | None, fallback: str = "document", max_length: int = 180) -> str:
    """Return a display-only basename with no folder, control characters or extra length."""
    raw = str(filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    raw = _UNSAFE_NAME_CHARS.sub("", raw).strip().strip('"\'').strip(". ")
    if not raw:
        return fallback
    if len(raw) > max_length:
        suffix = Path(raw).suffix[:16]
        raw = raw[:max_length - len(suffix)].rstrip() + suffix
    return raw or fallback


def safe_join(base: Path, *parts: str) -> Path:
    """Join path parts and reject traversal, separators inside a part and symlink escape."""
    root = Path(base).resolve()
    current = root
    for part in parts:
        text = str(part or "")
        if not text or text in {".", ".."} or "/" in text or "\\" in text or "\x00" in text:
            raise ValueError("unsafe path component")
        current = current / text
    resolved = current.resolve()
    if resolved == root or root not in resolved.parents:
        raise ValueError("path escapes the base folder")
    return resolved


def content_kind(content: bytes) -> str | None:
    """Identify the real file family from magic bytes, independent of the filename."""
    if content.startswith(b"%PDF-"):
        return "pdf"
    if content.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    return None


def _verify_image(content: bytes, expected_format: str, message: str) -> None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(content)) as image:
                if image.format != expected_format:
                    raise ValueError("file type mismatch")
                width, height = image.size
                if width <= 0 or height <= 0 or width * height > IMAGE_MAX_PIXELS:
                    raise ValueError("invalid image dimensions")
                image.verify()
    except Exception as exc:  # noqa: BLE001 - every decoder failure is a bad upload
        raise HTTPException(415, message) from exc


def validate_attachment_content(extension: str, content: bytes) -> None:
    """Reject an attachment whose bytes do not match the allowed type for its extension."""
    if extension in {".jpg", ".jpeg"}:
        message = "محتوای فایل با پسوند JPEG مطابقت ندارد"
        if content_kind(content) != "jpeg":
            raise HTTPException(415, message)
        _verify_image(content, "JPEG", message)
    elif extension == ".png":
        message = "محتوای فایل PNG معتبر نیست"
        if content_kind(content) != "png":
            raise HTTPException(415, message)
        _verify_image(content, "PNG", message)
    elif extension == ".pdf":
        message = "محتوای فایل PDF معتبر نیست"
        if content_kind(content) != "pdf" or b"%%EOF" not in content[-2048:]:
            raise HTTPException(415, message)
        try:
            reader = PdfReader(io.BytesIO(content))
            if not reader.is_encrypted and len(reader.pages) == 0:
                raise ValueError("empty pdf")
        except Exception as exc:  # noqa: BLE001 - pypdf raises several parser error types
            raise HTTPException(415, message) from exc
    else:
        raise HTTPException(415, "فقط JPG، JPEG، PNG و PDF مجاز است")


def inspect_xlsx_archive(content: bytes) -> None:
    """Validate the XLSX container and bound its ZIP size before openpyxl opens it.

    Raises zipfile.BadZipFile/ValueError for a wrong type and OverflowError when the
    archive is too large or has too many entries. Callers map these to their own error.
    """
    if not content.startswith(b"PK\x03\x04"):
        raise zipfile.BadZipFile("not a zip archive")
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        infos = archive.infolist()
        names = {info.filename for info in infos}
        if "[Content_Types].xml" not in names or "xl/workbook.xml" not in names:
            raise zipfile.BadZipFile("missing workbook parts")
        if len(infos) > XLSX_MAX_ENTRIES:
            raise OverflowError("too many xlsx entries")
        if sum(max(0, int(info.file_size or 0)) for info in infos) > XLSX_MAX_UNCOMPRESSED_BYTES:
            raise OverflowError("xlsx uncompressed size limit")


def scan_for_malware(data: bytes) -> None:
    """Scan bytes with clamd's INSTREAM command when CLAMAV_HOST is set.

    Without CLAMAV_HOST this is a no-op. With a configured daemon, an unavailable daemon
    or an unknown reply fails closed so an unscanned file is never stored.
    """
    host = (settings.clamav_host or "").strip()
    if not host:
        return
    port = int(settings.clamav_port or 3310)
    timeout = float(settings.clamav_timeout_seconds or 10.0)
    try:
        with socket.create_connection((host, port), timeout=timeout) as connection:
            connection.settimeout(timeout)
            connection.sendall(b"zINSTREAM\0")
            view = memoryview(data)
            for start in range(0, len(view), 65536):
                chunk = view[start:start + 65536]
                connection.sendall(struct.pack("!I", len(chunk)) + chunk)
            connection.sendall(struct.pack("!I", 0))
            response = bytearray()
            while len(response) < 4096:
                part = connection.recv(1024)
                if not part:
                    break
                response.extend(part)
                if b"\0" in part or b"\n" in part:
                    break
    except OSError as exc:
        raise HTTPException(503, "سرویس اسکن بدافزار در دسترس نیست؛ فایل پذیرفته نشد") from exc

    reply = bytes(response).replace(b"\0", b" ").decode("utf-8", "replace").strip()
    if "FOUND" in reply.upper():
        raise HTTPException(422, "فایل آلوده به بدافزار است و پذیرفته نشد")
    if reply.upper().endswith("OK"):
        return
    raise HTTPException(503, "پاسخ سرویس اسکن بدافزار نامعتبر بود؛ فایل پذیرفته نشد")


async def read_upload_limited(
    upload: UploadFile,
    *,
    empty_message: str = "فایل خالی است",
    too_large_message: str = "حجم فایل از حد مجاز بیشتر است",
) -> bytes:
    """Read at most MAX_UPLOAD_BYTES + 1 bytes, then scan and return the file bytes."""
    limit = int(settings.max_upload_bytes)
    data = await upload.read(limit + 1)
    if not data:
        raise HTTPException(422, empty_message)
    if len(data) > limit:
        raise HTTPException(413, too_large_message)
    await run_in_threadpool(scan_for_malware, data)
    return data
