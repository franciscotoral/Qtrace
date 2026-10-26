"""Bounded uploads and transactional evidence storage."""

import hashlib
import io
import uuid
import warnings
from pathlib import Path

from fastapi import HTTPException
from PIL import Image, UnidentifiedImageError

from .audit import now_iso

MAX_FILE_BYTES = 8 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = 20_000_000


def read_bounded(file, limit=MAX_FILE_BYTES):
    data = file.file.read(limit + 1)
    if not data or len(data) > limit:
        raise HTTPException(400, "File is empty or exceeds the upload limit")
    return data


def validate_file(data, name, photo_only=False):
    if not photo_only and data.startswith(b"%PDF-") and b"%%EOF" in data[-2048:]:
        # PDFs are downloaded as attachments, never rendered on the application origin.
        return data, "application/pdf", Path(name).stem[:100] + ".pdf"
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as img:
                if img.format not in {"JPEG", "PNG", "WEBP"}:
                    raise ValueError("Unsupported image")
                img.load()
                output = io.BytesIO()
                img.convert("RGB").save(output, format="JPEG", quality=90)
                normalized = output.getvalue()
                if len(normalized) > MAX_FILE_BYTES:
                    raise ValueError("Normalized image too large")
                return normalized, "image/jpeg", Path(name).stem[:100] + ".jpg"
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        raise HTTPException(
            400, "Upload a valid JPEG, PNG, WebP image or PDF document"
        ) from None


def store_evidence(con, data, mime, name, user, element_id, item_id=None, ncr_id=None):
    identifier = uuid.uuid4().hex
    con.execute(
        "INSERT INTO evidence VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            identifier,
            element_id,
            item_id,
            ncr_id,
            name,
            mime,
            hashlib.sha256(data).hexdigest(),
            data,
            user["username"],
            now_iso(),
        ),
    )
    return identifier


def require_evidence(con, evidence_id, element_id, item_id=None, ncr_id=None):
    record = con.execute(
        "SELECT * FROM evidence WHERE id=? AND element_id IS ?",
        (evidence_id, element_id),
    ).fetchone()
    if (
        not record
        or (item_id is not None and record["itp_item_id"] != item_id)
        or (ncr_id is not None and record["ncr_id"] != ncr_id)
    ):
        raise HTTPException(400, "Attach evidence linked to this activity or NCR")
    return record
