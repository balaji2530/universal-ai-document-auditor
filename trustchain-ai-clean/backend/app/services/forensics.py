"""File-integrity signals read from the file itself (no supporting document needed).

These are signals, not proof of tampering. Each one is labelled with a severity
and worded so a reviewer can follow it up.
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime, timedelta


def _finding(kind: str, severity: str, detail: str) -> dict:
    return {"kind": kind, "severity": severity, "detail": detail}


def _parse_pdf_date(value: str | None) -> datetime | None:
    match = re.match(r"D:(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?", value or "")
    if not match:
        return None
    parts = [int(p) if p else d for p, d in zip(match.groups(), (0, 1, 1, 0, 0, 0))]
    try:
        return datetime(*parts)
    except ValueError:
        return None


def pdf_signals(raw: bytes) -> list[dict]:
    import fitz

    out: list[dict] = []
    with fitz.open(stream=raw, filetype="pdf") as doc:
        meta = doc.metadata or {}
        created, modified = _parse_pdf_date(meta.get("creationDate")), _parse_pdf_date(meta.get("modDate"))
        producer = " / ".join(x for x in (meta.get("creator"), meta.get("producer")) if x)
        if producer:
            out.append(_finding("pdf_producer", "info", f"Created with: {producer}"))
        if created and modified and modified - created > timedelta(days=1):
            out.append(_finding("pdf_modified_after_creation", "medium",
                                f"Modified {modified:%Y-%m-%d} after creation on {created:%Y-%m-%d}; confirm the edits were intended."))
        if created and created > datetime.now() + timedelta(days=1):
            out.append(_finding("pdf_future_date", "high", f"Creation date {created:%Y-%m-%d} is in the future."))
        if raw.count(b"%%EOF") > 1:
            out.append(_finding("pdf_incremental_update", "low", "The PDF was saved with incremental updates, so earlier content may have been revised."))
        text_chars = sum(len(page.get_text()) for page in doc)
        if doc.page_count and text_chars < 20 * doc.page_count:
            out.append(_finding("pdf_no_text_layer", "low", "Pages have almost no selectable text (scanned or image-only); text came from OCR or is missing."))
    return out


def docx_signals(raw: bytes) -> list[dict]:
    from docx import Document

    out: list[dict] = []
    props = Document(io.BytesIO(raw)).core_properties
    if props.author or props.last_modified_by:
        out.append(_finding("docx_authors", "info", f"Author: {props.author or 'unknown'}; last modified by: {props.last_modified_by or 'unknown'}"))
    if props.created and props.modified and props.modified - props.created > timedelta(days=1):
        out.append(_finding("docx_modified_after_creation", "low",
                            f"Edited {props.modified:%Y-%m-%d}, created {props.created:%Y-%m-%d} (revision {props.revision or '?'})."))
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        xml = archive.read("word/document.xml").decode("utf-8", errors="ignore") if "word/document.xml" in archive.namelist() else ""
    revisions = len(re.findall(r"<w:(?:ins|del)\s", xml))
    if revisions:
        out.append(_finding("docx_tracked_changes", "medium", f"Contains {revisions} tracked insertions/deletions; the visible text may differ from earlier drafts."))
    return out


def image_signals(raw: bytes) -> list[dict]:
    from PIL import Image
    from PIL.ExifTags import TAGS

    out: list[dict] = []
    image = Image.open(io.BytesIO(raw))
    exif = {TAGS.get(k, k): v for k, v in (image.getexif() or {}).items()}
    software = str(exif.get("Software", "")).strip()
    if software:
        severity = "medium" if re.search(r"photoshop|gimp|canva|lightroom|snapseed|picsart", software, re.I) else "info"
        out.append(_finding("image_software", severity, f"Image software tag: {software}"))
    if not exif and image.format in {"JPEG", "JPG"}:
        out.append(_finding("image_no_exif", "low", "JPEG has no camera metadata (stripped, screenshot, or re-exported)."))
    taken = exif.get("DateTimeOriginal") or exif.get("DateTime")
    if taken:
        out.append(_finding("image_timestamp", "info", f"Embedded timestamp: {taken}"))
    return out


def file_signals(extension: str, raw: bytes) -> list[dict]:
    try:
        if extension == ".pdf":
            return pdf_signals(raw)
        if extension == ".docx":
            return docx_signals(raw)
        if extension in {".png", ".jpg", ".jpeg"}:
            return image_signals(raw)
    except Exception:  # signals are best-effort and must never block an upload
        return []
    return []
