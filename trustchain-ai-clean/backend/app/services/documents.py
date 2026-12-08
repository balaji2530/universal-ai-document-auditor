"""Stored uploads: per-page text, evidence locating, page rendering and page-level forensics."""

from __future__ import annotations

import io
import os
import re
from functools import lru_cache
from pathlib import Path


def upload_dir() -> Path:
    path = Path(os.getenv("TRUSTCHAIN_UPLOAD_DIR", "uploads"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_upload(evidence_id: str, extension: str, raw: bytes) -> str:
    path = upload_dir() / f"{evidence_id}{extension}"
    path.write_bytes(raw)
    return str(path)


def read_upload(path: str | None) -> bytes | None:
    if not path:
        return None
    try:
        return Path(path).read_bytes()
    except OSError:
        return None


@lru_cache(maxsize=1)
def _ocr_engine():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR()


def _ocr_image(image) -> dict:
    """OCR a PIL image -> {text, width, height, lines:[{text, box:[x0,y0,x1,y1] normalized]}]}."""
    import numpy as np

    width, height = image.size
    result, _ = _ocr_engine()(np.asarray(image.convert("RGB")))
    lines = []
    for box, text, _score in result or []:
        xs = [point[0] for point in box]
        ys = [point[1] for point in box]
        lines.append({"text": text, "box": [min(xs) / width, min(ys) / height, max(xs) / width, max(ys) / height]})
    return {"text": "\n".join(line["text"] for line in lines), "ocr": lines, "width": width, "height": height}


def extract_pages(extension: str, raw: bytes) -> list[dict]:
    """Return one dict per page: {text, ocr (lines or None), width, height}."""
    if extension == ".pdf":
        import pymupdf

        pages = []
        with pymupdf.open(stream=raw, filetype="pdf") as document:
            for page in document:
                text = page.get_text()
                if len(text.strip()) < 20:
                    from PIL import Image

                    pixmap = page.get_pixmap(dpi=200)
                    image = Image.open(io.BytesIO(pixmap.tobytes("png")))
                    pages.append(_ocr_image(image))
                else:
                    pages.append({"text": text, "ocr": None, "width": page.rect.width, "height": page.rect.height})
        return pages
    if extension in {".png", ".jpg", ".jpeg"}:
        from PIL import Image

        return [_ocr_image(Image.open(io.BytesIO(raw)))]
    if extension == ".docx":
        from docx import Document

        document = Document(io.BytesIO(raw))
        parts = [p.text for p in document.paragraphs]
        for table in document.tables:
            parts += [" | ".join(cell.text.strip() for cell in row.cells) for row in table.rows]
        return [{"text": "\n".join(parts), "ocr": None, "width": None, "height": None}]
    return [{"text": raw.decode("utf-8-sig", errors="replace"), "ocr": None, "width": None, "height": None}]


def locate(extension: str | None, raw: bytes | None, pages: list[dict], page_number: int, needle: str | None) -> list[list[float]]:
    """Normalized highlight boxes for ``needle`` on a 1-based page; [] when it cannot be located."""
    if not needle or not raw or page_number < 1 or page_number > len(pages):
        return []
    needle = needle.strip()
    page_info = pages[page_number - 1]
    if page_info.get("ocr"):
        lowered = needle.lower()
        return [line["box"] for line in page_info["ocr"] if lowered in line["text"].lower()][:6]
    if extension != ".pdf":
        return []
    import pymupdf

    with pymupdf.open(stream=raw, filetype="pdf") as document:
        page = document[page_number - 1]
        width, height = page.rect.width, page.rect.height
        rects = page.search_for(needle)
        if not rects and "\n" not in needle and len(needle) > 40:
            rects = page.search_for(needle[:40])
        return [[r.x0 / width, r.y0 / height, r.x1 / width, r.y1 / height] for r in rects[:6]]


def render_page(extension: str, raw: bytes, page_number: int, zoom: float = 2.0) -> bytes:
    if extension == ".pdf":
        import pymupdf

        with pymupdf.open(stream=raw, filetype="pdf") as document:
            if not 1 <= page_number <= document.page_count:
                raise IndexError(page_number)
            return document[page_number - 1].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png")
    if extension in {".png", ".jpg", ".jpeg"} and page_number == 1:
        from PIL import Image

        buffer = io.BytesIO()
        Image.open(io.BytesIO(raw)).convert("RGB").save(buffer, format="PNG")
        return buffer.getvalue()
    raise IndexError(page_number)


def pdf_document_info(raw: bytes) -> dict:
    """Metadata and embedded-signature facts for the authenticity auditor."""
    import pymupdf

    with pymupdf.open(stream=raw, filetype="pdf") as document:
        signature_fields = []
        for page in document:
            for widget in page.widgets() or []:
                if widget.field_type == pymupdf.PDF_WIDGET_TYPE_SIGNATURE:
                    signature_fields.append({"page": page.number + 1, "name": widget.field_name})
        return {
            "metadata": document.metadata or {},
            "pageCount": document.page_count,
            "sigFlags": document.get_sigflags(),
            "signatureFields": signature_fields,
            "hasByteRange": b"/ByteRange" in raw,
            "eofMarkers": raw.count(b"%%EOF"),
            "encrypted": bool(document.is_encrypted),
        }


def _overlap(a, b) -> float:
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])) or 1.0
    return (x1 - x0) * (y1 - y0) / smaller


def pdf_page_forensics(raw: bytes, page_number: int, key_values: list[str]) -> dict:
    """Font consistency of key amounts, overlapping text and hidden text on one PDF page."""
    import pymupdf

    with pymupdf.open(stream=raw, filetype="pdf") as document:
        page = document[page_number - 1]
        width, height = page.rect.width, page.rect.height
        spans = []
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    if span["text"].strip():
                        spans.append(span)
    family = lambda span: re.sub(r"^[A-Z]{6}\+", "", span["font"]).split("-")[0]  # noqa: E731
    money_spans = [s for s in spans if re.search(r"₹\s*[\d,]+\.\d{2}", s["text"])]
    money_fonts: dict[str, int] = {}
    for span in money_spans:
        money_fonts[family(span)] = money_fonts.get(family(span), 0) + 1
    dominant = max(money_fonts, key=money_fonts.get) if money_fonts else None
    font_anomalies = []
    for value in key_values:
        if not value:
            continue
        for span in spans:
            if value in span["text"] and dominant and family(span) != dominant and money_fonts.get(family(span), 0) <= 1:
                font_anomalies.append({"value": value, "font": family(span), "expected": dominant,
                                       "box": [span["bbox"][0] / width, span["bbox"][1] / height, span["bbox"][2] / width, span["bbox"][3] / height]})
    overlaps = []
    for i, a in enumerate(spans):
        for b in spans[i + 1:]:
            if a["text"].strip() != b["text"].strip() and _overlap(a["bbox"], b["bbox"]) > 0.6:
                overlaps.append({"texts": [a["text"].strip()[:60], b["text"].strip()[:60]],
                                 "box": [a["bbox"][0] / width, a["bbox"][1] / height, a["bbox"][2] / width, a["bbox"][3] / height]})
    hidden = [s["text"].strip()[:60] for s in spans if s.get("color") == 0xFFFFFF and re.search(r"\d", s["text"])]
    families = sorted({family(s) for s in spans})
    return {"fontFamilies": families, "dominantAmountFont": dominant, "fontAnomalies": font_anomalies[:5],
            "overlaps": overlaps[:5], "hiddenText": hidden[:5], "spanCount": len(spans)}
