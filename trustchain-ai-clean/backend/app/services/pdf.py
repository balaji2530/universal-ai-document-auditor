"""Trust Passport PDF."""

from __future__ import annotations

import io
import json
import os
from functools import lru_cache
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

FONT_CANDIDATES = [  # TrueType fonts with the Indian rupee sign; Helvetica has no ₹ glyph
    ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf"),
    ("NotoSans-Regular.ttf", "NotoSans-Bold.ttf"),
    ("arial.ttf", "arialbd.ttf"),
    ("Arial.ttf", "Arial Bold.ttf"),
]
FONT_DIRS = ["/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu", "/usr/share/fonts/TTF", "/usr/share/fonts/truetype/noto",
             "/usr/share/fonts/noto", "/Library/Fonts", "/System/Library/Fonts/Supplemental", "C:/Windows/Fonts"]

STATUS_COLOR = {"VERIFIED": "#1f8a5b", "CONTRADICTED": "#c0392b", "MIXED": "#b9770e", "UNVERIFIED": "#5d6d7e"}


@lru_cache(maxsize=1)
def unicode_font() -> tuple[str, str] | None:
    """Register a rupee-capable font as ('TrustSans', 'TrustSans-Bold'); None when no such font is installed."""
    dirs = [os.environ["TRUSTCHAIN_PDF_FONT_DIR"]] if os.environ.get("TRUSTCHAIN_PDF_FONT_DIR") else []
    for regular, bold in FONT_CANDIDATES:
        for folder in dirs + FONT_DIRS:
            regular_path, bold_path = os.path.join(folder, regular), os.path.join(folder, bold)
            if not os.path.isfile(regular_path):
                continue
            try:
                pdfmetrics.registerFont(TTFont("TrustSans", regular_path))
                pdfmetrics.registerFont(TTFont("TrustSans-Bold", bold_path if os.path.isfile(bold_path) else regular_path))
            except Exception:  # noqa: BLE001 - unreadable font file, try the next one
                continue
            pdfmetrics.registerFontFamily("TrustSans", normal="TrustSans", bold="TrustSans-Bold", italic="TrustSans", boldItalic="TrustSans-Bold")
            return "TrustSans", "TrustSans-Bold"
    return None


def _without_rupee(value):
    return json.loads(json.dumps(value, ensure_ascii=False).replace("₹", "Rs. "))


def build_passport_pdf(*, title: str, objective: str | None, verdict: str, score: int, reason: str,
                       claims: list[dict], findings: list[dict], issued: str, ledger_hash: str | None, mode: str | None,
                       invoice_report: dict | None = None) -> bytes:
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
                            title=f"Trust Passport - {title}")
    font = unicode_font()
    if not font:
        title, objective, reason, claims, findings, invoice_report = _without_rupee([title, objective, reason, claims, findings, invoice_report])
    styles = getSampleStyleSheet()
    if font:
        for name in ("BodyText", "Title", "Heading2", "Heading3", "Heading4"):
            styles[name].fontName = font[0] if name == "BodyText" else font[1]
    body = ParagraphStyle("body", parent=styles["BodyText"], fontSize=9.5, leading=13)
    small = ParagraphStyle("small", parent=body, fontSize=8, leading=10.5, textColor=colors.HexColor("#566573"))
    story = [
        Paragraph("TrustChain AI - Trust Passport", styles["Title"]),
        Paragraph(escape(title), styles["Heading2"]),
    ]
    if objective:
        story.append(Paragraph(escape(objective), body))
    story += [Spacer(1, 6), Table(
        [[f"Verdict: {verdict.replace('_', ' ')}", f"Trust score: {score}/100", f"Issued: {issued}"]],
        style=TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#eef3f8")), ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#9fb3c8")),
                          ("FONTSIZE", (0, 0), (-1, -1), 10), ("FONTNAME", (0, 0), (-1, -1), font[0] if font else "Helvetica"), ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7)]),
    ), Spacer(1, 6), Paragraph(escape(reason), body), Spacer(1, 10)]
    if invoice_report:
        story += _invoice_section(invoice_report, styles, body, small, "₹" if font else "Rs. ")
    story.append(Paragraph("Claims", styles["Heading3"]))
    for claim in claims:
        colour = STATUS_COLOR.get(claim["status"], "#5d6d7e")
        story.append(Paragraph(f'<font color="{colour}"><b>{escape(claim["status"])} · {claim["confidence"]}%</b></font> &nbsp; {escape(claim["text"])}', body))
        if claim.get("rationale"):
            story.append(Paragraph(escape(claim["rationale"]), small))
        for source in claim.get("sources", [])[:5]:
            story.append(Paragraph(f'{escape(str(source.get("stance", "")))}: {escape(str(source.get("title", ""))[:90])} - {escape(str(source.get("url") or "")[:110])}', small))
        for issue in claim.get("issues", []):
            story.append(Paragraph(f"Auditor note: {escape(issue)}", small))
        story.append(Spacer(1, 5))
    if findings:
        story.append(Paragraph("File and consistency findings", styles["Heading3"]))
        for finding in findings:
            story.append(Paragraph(f'[{escape(finding["severity"])}] {escape(finding["detail"])}', body))
    story += [Spacer(1, 12), Paragraph(
        f"Audit mode: {escape(mode or 'n/a')}. Latest ledger hash: {escape(ledger_hash or 'n/a')}. Verdicts reflect sources retrievable at the time of the audit; "
        "they are decision support, not a guarantee of truth. Confidence is derived from source count, source quality and auditor agreement.", small)]
    doc.build(story)
    return buffer.getvalue()


def _invoice_section(report: dict, styles, body, small, rupee: str) -> list:
    grid = TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c5d1dc")), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef3f8")),
                       ("FONTSIZE", (0, 0), (-1, -1), 8.5), ("VALIGN", (0, 0), (-1, -1), "TOP")])
    cell = lambda text: Paragraph(escape(str(text)), small)  # noqa: E731
    story = [Paragraph("Invoice audit", styles["Heading3"]),
             Paragraph(f"Documents identified: {report['documentsIdentified']} &nbsp; Combined invoice value: {rupee}{report['combinedValue']:,.2f} &nbsp; "
                       f"Decision: {escape(report['decision'].replace('_', ' '))}", body), Spacer(1, 4)]
    story.append(Table([["Category", "Result", "Detail"]] + [[cell(r["category"]), cell(r["result"]), cell(r["detail"])] for r in report["summary"]],
                       colWidths=[38 * mm, 42 * mm, 94 * mm], style=grid))
    story.append(Spacer(1, 4))
    story.append(Table([["Dimension", "Score", "Basis"]] + [[cell(s["label"]), f"{s['score']}/100", cell(s["explanation"])] for s in report["scores"]],
                       colWidths=[38 * mm, 18 * mm, 118 * mm], style=grid))
    story.append(Paragraph(escape(f"Evidence trust index: {report['trustIndex']['formula']}. {report['trustIndex']['note']}"), small))
    story.append(Spacer(1, 4))
    story.append(Table([["Finding", "Source"]] + [[cell(t["finding"]), cell(t["source"])] for t in report["traceability"]],
                       colWidths=[100 * mm, 74 * mm], style=grid))
    story.append(Spacer(1, 4))
    story.append(Paragraph("Adversarial review", styles["Heading4"]))
    for c in report["adversarial"]:
        story.append(Paragraph(f"<b>{escape(c['outcome'])}</b> – {escape(c['challenge'])} {escape(c['detail'])}", small))
    story.append(Paragraph("Limitations: " + escape(" ".join(report["limitations"])), small))
    story.append(Spacer(1, 10))
    return story


def loads(value: str | None) -> list:
    try:
        return json.loads(value or "[]")
    except ValueError:
        return []
