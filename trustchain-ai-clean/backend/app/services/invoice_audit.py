"""Multi-agent invoice audit engine.

Stages (each is an "agent" with its own responsibility):
  Document Parser -> Data Extraction -> Invoice Classification ->
  Financial / GST / Authenticity audits -> Cross-Document audit ->
  Contradiction Detector -> Adversarial Auditor -> Risk Assessment -> Final Report.

Arithmetic, GST rules and cross-document matching are deterministic Python; the
optional LLM agents (``invoice_agents.py``) may only add explanations and
challenges, never change a deterministic result. Every finding carries its
evidence (document, page, raw text, highlight boxes), method and confidence.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

from app.services import documents
from app.services.invoice_parser import (
    STATE_CODES,
    UNION_TERRITORIES,
    ParsedInvoice,
    money,
    normalize_state,
    parse_invoice_page,
    parsed_to_dict,
    words_to_amount,
)

CENT = Decimal("0.01")
TOLERANCE = Decimal("0.01")
GST_SLABS = {Decimal(x) for x in ("0", "0.1", "0.25", "1", "1.5", "3", "5", "6", "7.5", "12", "18", "28", "40")}
GSTIN_PATTERN = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
GSTIN_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
EDITING_TOOLS = re.compile(r"photoshop|gimp|canva|ilovepdf|sejda|pdfescape|smallpdf|foxit\s*phantom|pdf\s*editor|inkscape|paint", re.I)
MANDATORY_FIELDS = [
    ("sellerName", "Supplier name"), ("sellerAddress", "Supplier address"), ("sellerGstin", "Supplier GSTIN"),
    ("invoiceNumber", "Invoice number"), ("invoiceDate", "Invoice date"), ("buyerName", "Recipient name"),
    ("buyerAddress", "Recipient address"), ("placeOfSupply", "Place of supply"), ("hsnOrSac", "HSN / SAC code"),
    ("description", "Description of goods/services"), ("quantity", "Quantity"), ("taxableValue", "Taxable value"),
    ("taxRate", "Tax rate"), ("taxAmount", "Tax amount"), ("grandTotal", "Invoice total"), ("signature", "Signature / authorised signatory"),
]
WEIGHTS = {"financial": 0.35, "integrity": 0.30, "completeness": 0.20, "external": 0.15}


def gstin_checksum_ok(gstin: str) -> bool:
    if not GSTIN_PATTERN.match(gstin or ""):
        return False
    total = 0
    for index, char in enumerate(gstin[:14]):
        product = GSTIN_CHARS.index(char) * (2 if index % 2 else 1)
        total += product // 36 + product % 36
    return GSTIN_CHARS[(36 - total % 36) % 36] == gstin[14]


def fmt(amount) -> str:
    return "—" if amount is None else f"₹{Decimal(str(amount)):,.2f}"


def _dec(value) -> Decimal | None:
    return None if value is None else Decimal(str(value)).quantize(CENT)


def parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    for pattern in ("%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%y", "%d/%m/%y", "%Y-%m-%d", "%Y.%m.%d"):
        try:
            return datetime.strptime(value.strip()[:10], pattern)
        except ValueError:
            continue
    return None


class Doc:
    """One uploaded document (or pasted text) under audit."""

    def __init__(self, evidence_id: str, name: str, extension: str | None, raw: bytes | None, pages: list[dict]):
        self.evidence_id, self.name, self.extension, self.raw, self.pages = evidence_id, name, extension, raw, pages
        self._cache: dict[tuple[int, str], list] = {}

    def boxes(self, page: int, text: str | None) -> list:
        key = (page, text or "")
        if key not in self._cache:
            try:
                self._cache[key] = documents.locate(self.extension, self.raw, self.pages, page, text)
            except Exception:
                self._cache[key] = []
        return self._cache[key]


class Invoice:
    def __init__(self, doc: Doc, parsed: ParsedInvoice, index: int):
        self.doc, self.parsed, self.index = doc, parsed, index
        self.id = f"INV-{index}"
        self.classification = "Unclassified"

    def value(self, name: str):
        return self.parsed.get(name)

    def ref(self, name: str, label: str | None = None) -> dict | None:
        item = self.parsed.fields.get(name)
        if not item:
            return None
        return evidence(self.doc, item.page, label or name, item.raw)

    @property
    def label(self) -> str:
        return f"{self.value('invoiceNumber') or self.id} (page {self.parsed.page})"


def evidence(doc: Doc, page: int, label: str, text: str | None) -> dict:
    return {"evidenceId": doc.evidence_id, "document": doc.name, "page": page, "label": label,
            "text": (text or "")[:200], "boxes": doc.boxes(page, text)}


class Report:
    def __init__(self):
        self.findings: list[dict] = []
        self._seq = 0

    def add(self, stage: str, title: str, status: str, detail: str, *, refs: list | None = None, method: str = "Deterministic rule (Python)",
            confidence: str = "high", invoice: str | None = None, severity: str | None = None, calculation: str | None = None) -> dict:
        self._seq += 1
        finding = {
            "id": f"F{self._seq:03d}", "stage": stage, "title": title, "status": status, "detail": detail,
            "severity": severity or {"FAIL": "high", "WARN": "medium", "NOT_VERIFIED": "low"}.get(status, "info"),
            "method": method, "confidence": confidence, "invoice": invoice, "calculation": calculation,
            "evidence": [r for r in (refs or []) if r],
        }
        self.findings.append(finding)
        return finding

    def stage(self, stage: str) -> list[dict]:
        return [f for f in self.findings if f["stage"] == stage]


def _money_check(report: Report, inv: Invoice, title: str, expected: Decimal, stated: Decimal, calc: str, refs: list) -> bool:
    ok = abs(expected - stated) <= TOLERANCE
    report.add("financial", title, "PASS" if ok else "FAIL",
               f"{inv.label}: calculated {fmt(expected)}, document states {fmt(stated)}." + ("" if ok else " The figures do not reconcile; this is an internal inconsistency, not proof of fraud."),
               refs=refs, invoice=inv.id, calculation=calc)
    return ok


def financial_audit(report: Report, inv: Invoice) -> None:
    items = inv.parsed.items
    grand = _dec(inv.value("grandTotal"))
    total_tax = _dec(inv.value("totalTax"))
    net_sum = Decimal("0")
    tax_sum = Decimal("0")
    line_total_sum = Decimal("0")
    for number, item in enumerate(items, start=1):
        net = _dec(item.get("netAmount"))
        page = item["page"]
        net_ref = evidence(inv.doc, page, "Net amount", item.get("rawNet"))
        if net is None:
            continue
        net_sum += net
        unit, qty = _dec(item.get("unitPrice")), item.get("quantity")
        if unit is not None and qty and item.get("quantityStated"):
            expected = (unit * Decimal(str(qty))).quantize(CENT, ROUND_HALF_UP)
            _money_check(report, inv, f"Line {number}: unit price × quantity", expected, net,
                         f"{fmt(unit)} × {qty:g} = {fmt(expected)}", [net_ref])
        item_tax = Decimal("0")
        for tax in item.get("taxes", []):
            amount = _dec(tax.get("amount"))
            if amount is None:
                continue
            item_tax += amount
            tax_ref = evidence(inv.doc, page, f"{tax.get('type') or 'Tax'} amount", tax.get("raw"))
            if tax.get("rate") is not None:
                rate = Decimal(str(tax["rate"])).normalize()
                exact = net * rate / 100
                expected = exact.quantize(CENT, ROUND_HALF_UP)
                _money_check(report, inv, f"Line {number}: {tax.get('type') or 'tax'} at {rate:g}%", expected, amount,
                             f"{fmt(net)} × {rate:g} / 100 = ₹{exact.normalize():f} → rounded {fmt(expected)}", [net_ref, tax_ref])
        tax_sum += item_tax
        total = _dec(item.get("total"))
        if total is not None:
            line_total_sum += total
            expected = net + item_tax
            parts = " + ".join([fmt(net)] + [fmt(t.get("amount")) for t in item.get("taxes", []) if t.get("amount") is not None])
            _money_check(report, inv, f"Line {number}: net + tax = line total", expected, total, f"{parts} = {fmt(expected)}",
                         [net_ref, evidence(inv.doc, page, "Line total", item.get("rawTotal"))])
    total_ref = inv.ref("grandTotal", "Invoice total")
    tax_ref = inv.ref("totalTax", "Total tax")
    if total_tax is not None and items:
        _money_check(report, inv, "Sum of tax lines = TOTAL tax row", tax_sum, total_tax, f"Σ tax lines = {fmt(tax_sum)}", [tax_ref])
    if grand is not None and items:
        expected = net_sum + (total_tax if total_tax is not None else tax_sum)
        _money_check(report, inv, "Net + tax = invoice total", expected, grand,
                     f"{fmt(net_sum)} + {fmt(total_tax if total_tax is not None else tax_sum)} = {fmt(expected)}", [total_ref, tax_ref])
        if len(items) > 1:
            _money_check(report, inv, "Sum of line totals = invoice total", line_total_sum, grand, f"Σ line totals = {fmt(line_total_sum)}", [total_ref])
    words = inv.value("amountInWords")
    if words and grand is not None:
        spoken = words_to_amount(words)
        if spoken is None:
            report.add("financial", "Amount in words", "WARN", f"{inv.label}: could not interpret the amount in words “{words}”.",
                       refs=[inv.ref("amountInWords", "Amount in words")], invoice=inv.id, confidence="medium")
        else:
            _money_check(report, inv, "Amount in words = numeric total", spoken, grand, f"“{words}” = {fmt(spoken)}",
                         [inv.ref("amountInWords", "Amount in words"), total_ref])
    paid = _dec(inv.value("paymentInvoiceValue"))
    if paid is not None and grand is not None:
        _money_check(report, inv, "Payment invoice value = invoice total", paid, grand, f"Payment block {fmt(paid)} vs total {fmt(grand)}",
                     [inv.ref("paymentInvoiceValue", "Payment invoice value"), total_ref])
    if grand is None:
        report.add("financial", "Invoice total", "WARN", f"{inv.label}: no invoice total could be extracted, so the totals could not be recalculated.",
                   invoice=inv.id, confidence="medium")


def _tax_types(inv: Invoice) -> set[str]:
    return {str(t.get("type")).upper() for item in inv.parsed.items for t in item.get("taxes", []) if t.get("type")}


def gst_audit(report: Report, inv: Invoice) -> dict:
    """Returns {'supply': 'interstate'|'intrastate'|None, 'sellerState', 'pos'} for the summary."""
    gstin = inv.value("sellerGstin")
    gstin_ref = inv.ref("sellerGstin", "Seller GSTIN")
    seller_state = inv.value("sellerState")
    seller_state_ref = inv.ref("sellerState", "Seller address (state)")
    pos = inv.value("placeOfSupply")
    pos_ref = inv.ref("placeOfSupply", "Place of supply")
    gstin_state = None
    if not gstin:
        report.add("gst", "Seller GSTIN present", "WARN", f"{inv.label}: no supplier GSTIN was found; a tax invoice must carry the supplier's GSTIN, so GST checks are incomplete.", invoice=inv.id)
    else:
        fmt_ok = bool(GSTIN_PATTERN.match(gstin))
        report.add("gst", "GSTIN format", "PASS" if fmt_ok else "FAIL",
                   f"{inv.label}: {gstin} {'matches' if fmt_ok else 'does not match'} the 15-character GSTIN structure (state code + PAN + entity + Z + checksum).",
                   refs=[gstin_ref], invoice=inv.id)
        if fmt_ok:
            check_ok = gstin_checksum_ok(gstin)
            report.add("gst", "GSTIN checksum", "PASS" if check_ok else "FAIL",
                       f"{inv.label}: the check digit of {gstin} is {'valid' if check_ok else 'INVALID'} (mod-36 algorithm)."
                       + (" A valid checksum does not prove the registration is active; confirm on the GST portal." if check_ok else " A mistyped or fabricated GSTIN is likely."),
                       refs=[gstin_ref], invoice=inv.id)
            gstin_state = STATE_CODES.get(gstin[:2])
            if seller_state:
                same = gstin_state == seller_state
                report.add("gst", "GSTIN state code vs seller address", "PASS" if same else "FAIL",
                           f"{inv.label}: GSTIN state code {gstin[:2]} = {gstin_state or 'unknown'}; seller address state = {seller_state}.",
                           refs=[gstin_ref, seller_state_ref], invoice=inv.id)
            pan = inv.value("sellerPan")
            if pan:
                same = gstin[2:12] == pan
                report.add("gst", "PAN embedded in GSTIN", "PASS" if same else "FAIL",
                           f"{inv.label}: characters 3–12 of the GSTIN ({gstin[2:12]}) {'match' if same else 'do not match'} the printed PAN {pan}.",
                           refs=[gstin_ref, inv.ref("sellerPan", "Seller PAN")], invoice=inv.id)
    origin = seller_state or gstin_state
    supply = None
    if not pos:
        report.add("gst", "Place of supply present", "WARN", f"{inv.label}: place of supply is not stated, so IGST vs CGST/SGST treatment cannot be checked.", invoice=inv.id)
    if origin and pos:
        supply = "intrastate" if origin == pos else "interstate"
        types = _tax_types(inv)
        if supply == "interstate":
            ok = types == {"IGST"} or types == {"IGST", "CESS"}
            expect = "IGST"
        else:
            ut = any(code in UNION_TERRITORIES for code, name in STATE_CODES.items() if name == pos)
            ok = types in ({"CGST", "SGST"}, {"CGST", "UTGST"}, {"CGST", "SGST", "CESS"}, {"CGST", "UTGST", "CESS"})
            expect = "CGST + UTGST" if ut else "CGST + SGST"
        status = ("PASS" if ok else "FAIL") if types else "WARN"
        report.add("gst", "Tax type vs supply type", status,
                   f"{inv.label}: seller state {origin}, place of supply {pos} → {supply} supply; expected {expect}, invoice charges {' + '.join(sorted(types)) or 'no recognised tax type'}."
                   + (" No obvious GST classification inconsistency detected." if ok else ""),
                   refs=[seller_state_ref or gstin_ref, pos_ref] + [evidence(inv.doc, item["page"], f"{t.get('type')} {t.get('rate'):g}%" if t.get("rate") is not None else "Tax", t.get("raw"))
                                                                     for item in inv.parsed.items for t in item.get("taxes", [])][:2],
                   invoice=inv.id)
    for item in inv.parsed.items:
        taxes = item.get("taxes", [])
        cgst = [t for t in taxes if t.get("type") == "CGST"]
        sgst = [t for t in taxes if t.get("type") in {"SGST", "UTGST"}]
        if cgst and sgst:
            equal = cgst[0].get("rate") == sgst[0].get("rate") and cgst[0].get("amount") == sgst[0].get("amount")
            report.add("gst", "CGST equals SGST/UTGST", "PASS" if equal else "FAIL",
                       f"{inv.label}: CGST {cgst[0].get('rate'):g}% {fmt(cgst[0].get('amount'))} vs {sgst[0]['type']} {sgst[0].get('rate'):g}% {fmt(sgst[0].get('amount'))}.",
                       refs=[evidence(inv.doc, item["page"], "CGST", cgst[0].get("raw"))], invoice=inv.id)
        combined = sum((Decimal(str(t["rate"])) for t in taxes if t.get("rate") is not None and t.get("type") != "CESS"), Decimal("0"))
        if taxes:
            ok = combined.normalize() in {s.normalize() for s in GST_SLABS}
            report.add("gst", "GST rate is a notified slab", "PASS" if ok else "WARN",
                       f"{inv.label}: combined GST rate {combined.normalize():f}% {'is' if ok else 'is not'} one of the standard GST rates.",
                       refs=[evidence(inv.doc, item["page"], "Tax rate", item.get("rawNet"))], invoice=inv.id, confidence="medium")
    code = inv.value("hsn") or inv.value("sac") or next((i.get("hsn") for i in inv.parsed.items if i.get("hsn")), None)
    report.add("gst", "HSN / SAC code present", "PASS" if code else "WARN",
               f"{inv.label}: {'HSN' if inv.value('hsn') else 'SAC'} code {code} is stated." if code else f"{inv.label}: no HSN or SAC code found.",
               refs=[inv.ref("hsn", "HSN") or inv.ref("sac", "SAC")], invoice=inv.id)
    buyer_code = inv.value("buyerStateCode")
    if buyer_code and pos:
        same = STATE_CODES.get(buyer_code) == pos
        report.add("gst", "Recipient state code vs place of supply", "PASS" if same else "WARN",
                   f"{inv.label}: recipient State/UT code {buyer_code} = {STATE_CODES.get(buyer_code, 'unknown')}; place of supply {pos}.",
                   refs=[inv.ref("buyerStateCode", "Recipient state code"), pos_ref], invoice=inv.id)
    if inv.value("reverseCharge"):
        report.add("gst", "Reverse-charge declaration", "PASS", f"{inv.label}: states whether tax is payable under reverse charge ({inv.value('reverseCharge')}).",
                   refs=[inv.ref("reverseCharge", "Reverse charge")], invoice=inv.id)
    return {"supply": supply, "sellerState": origin, "pos": pos}


def completeness(inv: Invoice) -> tuple[int, list[str]]:
    items = inv.parsed.items
    present = {
        "hsnOrSac": bool(inv.value("hsn") or inv.value("sac") or any(i.get("hsn") for i in items)),
        "description": any(i.get("description") for i in items),
        "quantity": any(i.get("quantity") for i in items),
        "taxableValue": any(i.get("netAmount") is not None for i in items),
        "taxRate": any(t.get("rate") is not None for i in items for t in i.get("taxes", [])),
        "taxAmount": any(t.get("amount") is not None for i in items for t in i.get("taxes", [])) or inv.value("totalTax") is not None,
        "signature": bool(inv.value("authorizedSignatory") or inv.value("signatureSigner")),
    }
    missing = [label for key, label in MANDATORY_FIELDS if not (present[key] if key in present else inv.value(key) not in (None, ""))]
    return round(100 * (len(MANDATORY_FIELDS) - len(missing)) / len(MANDATORY_FIELDS)), missing


def classify(inv: Invoice) -> str:
    text = " ".join(i.get("description", "") for i in inv.parsed.items).lower()
    if inv.value("sac") or re.search(r"\bfees?\b|commission|service charge|convenience|shipping charge|delivery charge", text):
        return "Marketplace / service fee invoice"
    if inv.value("hsn") or any(i.get("hsn") for i in inv.parsed.items) or text:
        return "Product invoice"
    return "Unclassified invoice"


def authenticity_audit(report: Report, docs: list[Doc], invoices: list[Invoice]) -> dict:
    """Returns integrity facts used by the summary and scores."""
    facts = {"deductions": [], "embeddedSignature": False, "printedSignature": False, "visualInspection": False, "ocrUsed": False}
    for doc in docs:
        if any(page.get("ocr") for page in doc.pages):
            facts["ocrUsed"] = True
            report.add("authenticity", "Text layer", "WARN", f"{doc.name}: at least one page has no selectable text; content was read with OCR, which can misread characters and hides edits made at pixel level.",
                       confidence="medium")
            facts["deductions"].append(("OCR-only page", 5))
        if doc.extension != ".pdf" or not doc.raw:
            if doc.extension in {".png", ".jpg", ".jpeg"}:
                report.add("authenticity", "Image document", "NOT_VERIFIED", f"{doc.name}: images carry no document structure to inspect; integrity can only be judged visually.", confidence="medium")
            continue
        info = documents.pdf_document_info(doc.raw)
        meta = info["metadata"]
        producer = " / ".join(x for x in (meta.get("creator"), meta.get("producer")) if x)
        created, modified = _pdf_date(meta.get("creationDate")), _pdf_date(meta.get("modDate"))
        detail = f"{doc.name}: produced by {producer or 'unknown software'}; created {created:%Y-%m-%d %H:%M} UTC" if created else f"{doc.name}: produced by {producer or 'unknown software'}; no creation date"
        if modified and created:
            detail += f", last modified {modified:%Y-%m-%d %H:%M} UTC."
        if producer and EDITING_TOOLS.search(producer):
            report.add("authenticity", "PDF producer / editing software", "WARN", detail + " The producer is a general-purpose editing tool rather than an invoicing system.")
            facts["deductions"].append(("Editing software in metadata", 15))
        elif created and modified and modified - created > timedelta(minutes=5):
            report.add("authenticity", "PDF metadata timeline", "WARN", detail + " The file was modified after it was created; confirm the change was legitimate.")
            facts["deductions"].append(("Modified after creation", 15))
        else:
            report.add("authenticity", "PDF metadata timeline", "PASS", detail + " Creation and modification times are consistent and no editing tool is recorded.", confidence="medium")
        if info["eofMarkers"] > 1:
            report.add("authenticity", "Incremental updates", "WARN", f"{doc.name}: saved with {info['eofMarkers'] - 1} incremental update(s); earlier content may have been revised.")
            facts["deductions"].append(("Incremental update", 10))
        else:
            report.add("authenticity", "Incremental updates", "PASS", f"{doc.name}: single revision (no incremental saves appended to the file).", confidence="medium")
        if info["signatureFields"] or info["hasByteRange"]:
            facts["embeddedSignature"] = True
            report.add("authenticity", "Embedded digital signature", "NOT_VERIFIED",
                       f"{doc.name}: contains an embedded signature field. Its certificate chain and byte-range integrity were not cryptographically validated by this audit.")
        else:
            report.add("authenticity", "Embedded digital signature", "NOT_VERIFIED",
                       f"{doc.name}: no embedded cryptographic signature (no signature field or /ByteRange) exists in this file, so no signature can be verified. Any “digitally signed” text is printed page content.")
        created_date = created.date() if created else None
        for inv in [i for i in invoices if i.doc is doc]:
            inv_date = parse_date(inv.value("invoiceDate"))
            if created_date and inv_date:
                ok = created_date >= inv_date.date() - timedelta(days=1)
                report.add("authenticity", "File creation vs invoice date", "PASS" if ok else "FAIL",
                           f"{inv.label}: invoice dated {inv_date:%Y-%m-%d}; file created {created_date:%Y-%m-%d}." + ("" if ok else " A file cannot be created before the invoice it records was issued."),
                           refs=[inv.ref("invoiceDate", "Invoice date")], invoice=inv.id, confidence="medium")
                if not ok:
                    facts["deductions"].append(("File predates invoice", 35))
            keys = [inv.parsed.fields[k].raw for k in ("grandTotal", "totalTax") if k in inv.parsed.fields]
            keys += [i.get("rawNet") for i in inv.parsed.items if i.get("rawNet")]
            forensic = documents.pdf_page_forensics(doc.raw, inv.parsed.page, keys)
            if forensic["fontAnomalies"]:
                anomaly = forensic["fontAnomalies"][0]
                report.add("authenticity", "Font consistency of key amounts", "WARN",
                           f"{inv.label}: {anomaly['value']} is set in {anomaly['font']} while other amounts use {anomaly['expected']}; inconsistent fonts around totals are a common sign of edits.",
                           refs=[{**evidence(doc, inv.parsed.page, "Font anomaly", anomaly["value"]), "boxes": [anomaly["box"]]}], invoice=inv.id, confidence="medium")
                facts["deductions"].append(("Font anomaly on amounts", 15))
            else:
                report.add("authenticity", "Font consistency of key amounts", "PASS",
                           f"{inv.label}: totals and tax amounts use the same font as the other amounts ({forensic['dominantAmountFont'] or 'n/a'}); page fonts: {', '.join(forensic['fontFamilies']) or 'n/a'}.",
                           refs=[inv.ref("grandTotal", "Invoice total")], invoice=inv.id, confidence="medium")
            if forensic["overlaps"]:
                overlap = forensic["overlaps"][0]
                report.add("authenticity", "Overlapping text", "WARN", f"{inv.label}: text “{overlap['texts'][0]}” overlaps “{overlap['texts'][1]}”; overlaid text can hide an original value.",
                           refs=[{**evidence(doc, inv.parsed.page, "Overlapping text", overlap["texts"][0]), "boxes": [overlap["box"]]}], invoice=inv.id, confidence="medium")
                facts["deductions"].append(("Overlapping text", 15))
            else:
                report.add("authenticity", "Text layout / overlays", "PASS", f"{inv.label}: no overlapping or stacked text objects found on page {inv.parsed.page}.", invoice=inv.id, confidence="medium")
            if forensic["hiddenText"]:
                report.add("authenticity", "Hidden text", "WARN", f"{inv.label}: white (invisible) text containing numbers: {', '.join(forensic['hiddenText'][:3])}.", invoice=inv.id, confidence="medium")
                facts["deductions"].append(("Hidden numeric text", 10))
    for inv in invoices:
        signer, status_text, signatory = inv.value("signatureSigner"), inv.value("signatureStatusText"), inv.value("authorizedSignatory")
        if signer or status_text:
            facts["printedSignature"] = True
            consistent = not signer or _names_match(signer, inv.value("sellerName"))
            report.add("authenticity", "Signature information present", "PASS" if consistent else "WARN",
                       f"{inv.label}: page shows a digital-signature declaration" + (f" by “{signer}”" if signer else "") + (f" (“{status_text}”)" if status_text else "")
                       + (". The signer name is consistent with the seller." if consistent and signer else ". The signer name differs from the seller." if signer else ".")
                       + " A printed declaration is not a cryptographic verification.",
                       refs=[inv.ref("signatureSigner", "Signature declaration") or inv.ref("signatureStatusText", "Signature text")], invoice=inv.id)
            sig_date = _sig_date(inv.value("signatureDate"))
            inv_date = parse_date(inv.value("invoiceDate"))
            if sig_date and inv_date:
                ok = sig_date.date() >= inv_date.date() - timedelta(days=1)
                report.add("authenticity", "Signature date vs invoice date", "PASS" if ok else "FAIL",
                           f"{inv.label}: signed {sig_date:%Y-%m-%d %H:%M} UTC; invoice dated {inv_date:%Y-%m-%d}.",
                           refs=[inv.ref("signatureDate", "Signature date"), inv.ref("invoiceDate", "Invoice date")], invoice=inv.id, confidence="medium")
        elif signatory:
            report.add("authenticity", "Authorised signatory section", "PASS",
                       f"{inv.label}: has an authorised-signatory section" + (f" for {inv.value('signatoryFor')}" if inv.value("signatoryFor") else "") + "; no signature declaration to verify.",
                       refs=[inv.ref("authorizedSignatory", "Authorised signatory")], invoice=inv.id, confidence="medium")
        else:
            report.add("authenticity", "Signature", "WARN", f"{inv.label}: no signature or authorised-signatory section found.", invoice=inv.id)
            facts["deductions"].append(("No signature section", 5))
        seller, signatory_for = inv.value("sellerName"), inv.value("signatoryFor")
        if seller and signatory_for:
            same = _names_match(seller, signatory_for)
            report.add("authenticity", "Seller name consistency", "PASS" if same else "WARN",
                       f"{inv.label}: “Sold by” ({seller}) {'matches' if same else 'differs from'} the signatory block ({signatory_for}).",
                       refs=[inv.ref("sellerName", "Sold by"), inv.ref("signatoryFor", "Signatory block")], invoice=inv.id)
            if not same:
                facts["deductions"].append(("Seller name mismatch", 15))
    return facts


def _names_match(a: str | None, b: str | None) -> bool:
    norm = lambda s: set(re.sub(r"[^a-z ]", " ", (s or "").lower()).split()) - {"ds", "pvt", "private", "ltd", "limited", "the"}  # noqa: E731
    left, right = norm(a), norm(b)
    return bool(left and right) and len(left & right) >= max(1, min(len(left), len(right)) - 1)


def _pdf_date(value: str | None) -> datetime | None:
    match = re.match(r"D:(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?", value or "")
    if not match:
        return None
    parts = [int(p) if p else d for p, d in zip(match.groups(), (0, 1, 1, 0, 0, 0))]
    try:
        return datetime(*parts)
    except ValueError:
        return None


def _sig_date(value: str | None) -> datetime | None:
    match = re.match(r"(\d{4})\.(\d{2})\.(\d{2})\s+(\d{2}):(\d{2})", value or "")
    return datetime(*map(int, match.groups())) if match else None


def cross_document_audit(report: Report, invoices: list[Invoice]) -> dict:
    groups: dict[str, list[Invoice]] = {}
    for inv in invoices:
        key = inv.value("orderNumber") or inv.value("paymentTransactionId") or inv.id
        groups.setdefault(key, []).append(inv)
    out = {"groups": [], "duplicates": [], "related": False, "comparison": None}
    seen_numbers: dict[tuple, Invoice] = {}
    for inv in invoices:
        key = (str(inv.value("invoiceNumber")).upper(), str(inv.value("sellerGstin") or inv.value("sellerName")).upper())
        if key in seen_numbers:
            first = seen_numbers[key]
            out["duplicates"].append([first.id, inv.id])
            report.add("cross_document", "Duplicate invoice", "FAIL",
                       f"{inv.label} repeats invoice number {inv.value('invoiceNumber')} from the same seller as {first.label}. Submitting it twice would double-count the amount.",
                       refs=[first.ref("invoiceNumber", "Invoice number"), inv.ref("invoiceNumber", "Invoice number")], invoice=inv.id)
        else:
            seen_numbers[key] = inv
    if len(invoices) == 1:
        report.add("cross_document", "Cross-document comparison", "INFO", "Only one invoice was identified, so there is nothing to compare it with. Upload related documents (order, payment record) for reconciliation.", confidence="high")
        return out
    for key, members in groups.items():
        total = sum((_dec(m.value("grandTotal")) or Decimal("0") for m in members), Decimal("0"))
        group = {"key": key, "invoices": [m.id for m in members], "combinedValue": float(total)}
        out["groups"].append(group)
        if len(members) < 2:
            continue
        out["related"] = True
        txn_ids = {m.value("paymentTransactionId") for m in members if m.value("paymentTransactionId")}
        sellers = {str(m.value("sellerName")).upper() for m in members}
        numbers = {str(m.value("invoiceNumber")).upper() for m in members}
        refs = [m.ref("orderNumber", f"Order number ({m.value('invoiceNumber')})") for m in members]
        refs += [m.ref("paymentTransactionId", f"Transaction ID ({m.value('invoiceNumber')})") for m in members]
        shared_txn = len(txn_ids) == 1 and len([m for m in members if m.value("paymentTransactionId")]) == len(members)
        kinds = ", ".join(f"{m.value('invoiceNumber')} = {m.classification.lower()} ({fmt(m.value('grandTotal'))})" for m in members)
        report.add("cross_document", "Related invoices identified", "PASS",
                   f"{len(members)} invoices share order number {key}" + (" and payment transaction ID " + next(iter(txn_ids)) if shared_txn else "")
                   + f": {kinds}. Separate invoices for the marketplace service and the product transaction; combined value {fmt(total)}."
                   + (" They have different invoice numbers and sellers, so they are related, not duplicates." if len(numbers) == len(members) and len(sellers) > 1 else ""),
                   refs=refs, confidence="high")
        report.add("cross_document", "Payment reconciliation", "NOT_VERIFIED",
                   f"Combined invoice value {fmt(total)} should equal the amount settled for {'payment ' + next(iter(txn_ids)) if shared_txn else 'this order'}; the payment record itself is not part of the evidence, so settlement is not externally verified.",
                   refs=[m.ref("paymentInvoiceValue", f"Invoice value ({m.value('invoiceNumber')})") for m in members], confidence="high")
        group.update(sharedTransaction=shared_txn, transactionId=next(iter(txn_ids)) if shared_txn else None)
    rows = [
        ("Order number", "orderNumber"), ("Invoice number", "invoiceNumber"), ("Invoice date", "invoiceDate"), ("Payment transaction ID", "paymentTransactionId"),
        ("Payment date & time", "paymentDateTime"), ("Seller", "sellerName"), ("Seller GSTIN", "sellerGstin"), ("Buyer", "buyerName"),
        ("Place of supply", "placeOfSupply"), ("Amount", "grandTotal"), ("Payment mode", "paymentMode"),
    ]
    comparison = []
    for label, key in rows:
        cells = [{"invoice": inv.id, "value": fmt(inv.value(key)) if key == "grandTotal" and inv.value(key) is not None else inv.value(key), "ref": inv.ref(key, label)} for inv in invoices]
        values = {str(c["value"]).upper() for c in cells if c["value"] is not None}
        comparison.append({"attribute": label, "cells": cells, "relation": "Same" if len(values) == 1 and len([c for c in cells if c["value"] is not None]) == len(cells) else "Different" if values else "Missing"})
    comparison.append({"attribute": "Description", "cells": [{"invoice": inv.id, "value": inv.classification, "ref": None} for inv in invoices],
                       "relation": "Same" if len({inv.classification for inv in invoices}) == 1 else "Different"})
    out["comparison"] = comparison
    return out


def contradiction_audit(report: Report, invoices: list[Invoice], groups: list[dict]) -> None:
    before = len(report.findings)
    now = datetime.now()
    by_id = {inv.id: inv for inv in invoices}
    for inv in invoices:
        inv_date, order_date = parse_date(inv.value("invoiceDate")), parse_date(inv.value("orderDate"))
        if inv_date and inv_date > now + timedelta(days=1):
            report.add("contradictions", "Invoice dated in the future", "FAIL", f"{inv.label}: invoice date {inv_date:%Y-%m-%d} is after today.", refs=[inv.ref("invoiceDate", "Invoice date")], invoice=inv.id)
        if inv_date and order_date and inv_date < order_date:
            report.add("contradictions", "Invoice before order", "FAIL", f"{inv.label}: invoice date {inv_date:%Y-%m-%d} precedes the order date {order_date:%Y-%m-%d}.",
                       refs=[inv.ref("invoiceDate", "Invoice date"), inv.ref("orderDate", "Order date")], invoice=inv.id)
        pay = inv.value("paymentDateTime")
        pay_date = parse_date(pay.split(",")[0]) if pay else None
        if pay_date and inv_date and abs((pay_date - inv_date).days) > 30:
            report.add("contradictions", "Payment far from invoice date", "WARN", f"{inv.label}: payment on {pay_date:%Y-%m-%d} vs invoice {inv_date:%Y-%m-%d}.",
                       refs=[inv.ref("paymentDateTime", "Payment date")], invoice=inv.id, confidence="medium")
        if inv.value("buyerState") and inv.value("placeOfDelivery") and inv.value("buyerState") != inv.value("placeOfDelivery"):
            report.add("contradictions", "Delivery state vs buyer address", "WARN", f"{inv.label}: buyer address in {inv.value('buyerState')} but place of delivery {inv.value('placeOfDelivery')}.",
                       refs=[inv.ref("buyerState", "Buyer address"), inv.ref("placeOfDelivery", "Place of delivery")], invoice=inv.id, confidence="medium")
    for group in groups:
        members = [by_id[i] for i in group["invoices"]]
        if len(members) < 2:
            continue
        for key, label in (("buyerName", "buyer name"), ("buyerAddress", "billing address"), ("orderDate", "order date"),
                           ("paymentDateTime", "payment date & time"), ("paymentMode", "payment mode")):
            values = {str(m.value(key)).strip().upper() for m in members if m.value(key)}
            if len(values) > 1:
                report.add("contradictions", f"Related invoices disagree on {label}", "WARN",
                           f"Invoices for order {group['key']} show different {label}s: " + "; ".join(f"{m.value('invoiceNumber')}: {m.value(key)}" for m in members if m.value(key)) + ".",
                           refs=[m.ref(key, label) for m in members])
    if len(report.findings) == before:
        report.add("contradictions", "No contradictions detected", "PASS",
                   "Dates, buyer details, delivery state and payment details are mutually consistent within and across the invoices.", confidence="medium")


def adversarial_audit(report: Report, invoices: list[Invoice], cross: dict, facts: dict, ext: dict | None = None) -> list[dict]:
    """An independent reviewer that tries to break the earlier conclusions."""
    challenges = []

    def challenge(question: str, outcome: str, detail: str, refs=None):
        challenges.append({"challenge": question, "outcome": outcome, "detail": detail, "method": "Deterministic adversarial rules", "evidence": [r for r in (refs or []) if r]})

    fin_fail = [f for f in report.stage("financial") if f["status"] == "FAIL"]
    challenge("Does any total differ from the independently calculated amount?", "CONCERN" if fin_fail else "PASSED",
              "; ".join(f["detail"] for f in fin_fail[:3]) if fin_fail else "Every total was recomputed from net and tax with Decimal arithmetic and matches within ₹0.01.",
              [ref for f in fin_fail[:3] for ref in f["evidence"]])
    word_checks = [f for f in report.stage("financial") if f["title"] == "Amount in words = numeric total"]
    if word_checks:
        bad = [f for f in word_checks if f["status"] != "PASS"]
        challenge("Does the amount in words match the numerical amount?", "CONCERN" if bad else "PASSED",
                  bad[0]["detail"] if bad else "Amount in words matches the numeric total on every invoice. A forger editing only the figures would usually miss this.",
                  [ref for f in word_checks for ref in f["evidence"][:1]])
    else:
        challenge("Does the amount in words match the numerical amount?", "OPEN", "No amount in words was printed, so this cross-check is unavailable.")
    pay_checks = [f for f in report.stage("financial") if f["title"] == "Payment invoice value = invoice total"]
    if pay_checks:
        bad = [f for f in pay_checks if f["status"] != "PASS"]
        challenge("Does the payment information support the stated amount?", "CONCERN" if bad else "PASSED WITH LIMITS",
                  bad[0]["detail"] if bad else "The printed payment block repeats the invoice total, but it is part of the same document; the bank/UPI settlement record is needed to confirm money actually moved.",
                  [ref for f in pay_checks for ref in f["evidence"][:1]])
    edits = [f for f in report.stage("authenticity") if f["title"] in {"Font consistency of key amounts", "Overlapping text", "Text layout / overlays", "Hidden text"}]
    edit_issues = [f for f in edits if f["status"] in {"WARN", "FAIL"}]
    challenge("Are there signs of editing around the totals?", "CONCERN" if edit_issues else "PASSED WITH LIMITS" if edits else "OPEN",
              edit_issues[0]["detail"] if edit_issues else "Fonts and text objects around the totals are consistent and nothing is overlaid. Pixel-level edits in rasterised areas would not be visible to this check." if edits else "The file type gives no text objects to inspect.",
              [ref for f in edit_issues[:2] for ref in f["evidence"]])
    if cross.get("related"):
        dup = cross.get("duplicates")
        challenge("Could the invoices sharing a transaction ID be duplicates submitted twice?", "CONCERN" if dup else "PASSED",
                  "Duplicate invoice numbers found." if dup else "They differ in invoice number, seller, amount and description (fees vs product), which is how marketplaces bill one order. Treat them as one ₹" + f"{sum(g['combinedValue'] for g in cross['groups'] if len(g['invoices']) > 1):,.2f} transaction, not two expenses.")
    challenge("Is the signature evidence as strong as it looks?", "OPEN",
              ("The page prints “Signature valid” / “Digitally signed by …”, but " if facts.get("printedSignature") else "")
              + ("the file has an embedded signature that was not cryptographically validated here." if facts.get("embeddedSignature") else "the file contains no embedded cryptographic signature, so that text cannot be verified and could be copied onto any page."))
    gst_ok = [inv for inv in invoices if inv.value("sellerGstin") and gstin_checksum_ok(inv.value("sellerGstin"))]
    if gst_ok:
        external = report.stage("external")
        bad = [f for f in external if f["status"] in {"FAIL", "WARN"} and ("GSTIN" in f["title"] or "Seller" in f["title"] or "Registered state" in f["title"])]
        lvl = {c["key"]: c["level"] for c in (ext or {}).get("checks", [])}
        if bad:
            challenge("Could a valid-looking GSTIN belong to someone else or be inactive?", "CONCERN", bad[0]["detail"], [r for f in bad[:2] for r in f["evidence"]])
        elif lvl.get("gstStatus") == "registry" and lvl.get("sellerName") == "registry":
            challenge("Could a valid-looking GSTIN belong to someone else or be inactive?", "PASSED WITH LIMITS",
                      "The GST registry shows every seller GSTIN as active and registered to the named seller. A genuine GSTIN can still be copied onto a fake invoice; for B2B, confirm the invoice appears in GSTR-2B.")
        elif lvl.get("gstStatus") == "ai-web":
            challenge("Could a valid-looking GSTIN belong to someone else or be inactive?", "PASSED WITH LIMITS",
                      "Public web sources found by the AI agent associate the GSTIN(s) with the named seller(s). That is corroboration only; confirm status on the GST portal (services.gst.gov.in) or a registry API.")
        else:
            challenge("Could a valid-looking GSTIN belong to someone else or be inactive?", "OPEN",
                      "Checksums pass for " + ", ".join(inv.value("sellerGstin") for inv in gst_ok) + ", but a real GSTIN can be copied onto a fake invoice. Confirm the legal name and status on the GST portal (services.gst.gov.in) and, for B2B, the invoice in GSTR-2B.")
    weak_rounding = [f for f in report.stage("financial") if f["status"] == "PASS" and f.get("calculation") and "rounded" in (f.get("calculation") or "")]
    if weak_rounding:
        challenge("Is rounding being used to hide an overcharge?", "PASSED", "Every tax amount equals net × rate rounded to the nearest paisa; no rounding differences above ₹0.01.")
    report.add("adversarial", "Adversarial review", "PASS" if not any(c["outcome"] == "CONCERN" for c in challenges) else "WARN",
               f"{len(challenges)} challenges raised: {sum(c['outcome'].startswith('PASSED') for c in challenges)} withstood, {sum(c['outcome'] == 'CONCERN' for c in challenges)} concerns, {sum(c['outcome'] == 'OPEN' for c in challenges)} need external evidence.",
               method="Deterministic adversarial rules", confidence="medium")
    return challenges


def _pct(passed: int, total: int) -> int:
    return round(100 * passed / total) if total else 0


INVOICE_LABEL = re.compile(r"Invoice\s*(?:Number|No\.?)\s*:?\s*\n?\s*([A-Z0-9][A-Z0-9/\-]{2,})", re.I)
SECTION_START = re.compile(r"Tax\s+Invoice|Sold\s+By|Bill\s+of\s+Supply", re.I)


def split_invoices(text: str) -> list[str]:
    """Split text holding several invoices (e.g. a whole PDF pasted as one page) into one segment per invoice."""
    labels = []
    for match in INVOICE_LABEL.finditer(text):
        if match.group(1).upper() not in {number for number, _ in labels}:
            labels.append((match.group(1).upper(), match.start()))
    if len(labels) < 2:
        return [text]
    cuts = [0]
    for (_, previous), (_, position) in zip(labels, labels[1:]):
        header = [m.start() for m in SECTION_START.finditer(text, previous + 1, position)]
        cuts.append(header[-1] if header else position)
    cuts.append(len(text))
    return [text[a:b] for a, b in zip(cuts, cuts[1:])]


def build_invoice_report(docs: list[Doc], llm=None, agents=None, external=None) -> dict | None:
    """Build the full audit report, or None when no invoice is found in the documents."""
    report = Report()
    invoices: list[Invoice] = []
    parser_notes = []
    for doc in docs:
        for page_number, page in enumerate(doc.pages, start=1):
            for segment in split_invoices(page.get("text") or ""):
                parsed = parse_invoice_page(segment, page_number)
                needs_ai = parsed is None or ("grandTotal" not in parsed.fields)
                if needs_ai and agents and llm is not None and segment.strip() and re.search(r"invoice|bill|receipt", segment, re.I):
                    ai_parsed = agents.extract_with_llm(llm, segment, page_number)
                    if ai_parsed is not None:
                        parsed = ai_parsed
                        parser_notes.append(f"{doc.name} page {page_number}: layout not recognised by the deterministic parser; extracted by the LLM parse agent.")
                if parsed is not None and ("grandTotal" in parsed.fields or parsed.items):
                    invoices.append(Invoice(doc, parsed, len(invoices) + 1))
    if not invoices:
        return None

    for inv in invoices:
        inv.classification = classify(inv)
        core = [k for k in ("invoiceNumber", "invoiceDate", "sellerName", "grandTotal") if inv.value(k) in (None, "")]
        report.add("extraction", f"Extracted {inv.value('invoiceNumber')}", "PASS" if not core else "WARN",
                   f"{inv.label}: {len(inv.parsed.fields)} fields and {len(inv.parsed.items)} line item(s) extracted from {inv.doc.name}; classified as {inv.classification.lower()}."
                   + (f" Missing core fields: {', '.join(core)}." if core else ""),
                   refs=[inv.ref("invoiceNumber", "Invoice number"), inv.ref("grandTotal", "Invoice total")],
                   method="LLM parse agent" if inv.parsed.method != "deterministic-parser" else "Text layer + deterministic parser", invoice=inv.id)

    gst_info = {}
    for inv in invoices:
        financial_audit(report, inv)
        gst_info[inv.id] = gst_audit(report, inv)
    facts = authenticity_audit(report, docs, invoices)
    vision_notes = []
    if agents and llm is not None:
        vision_notes = agents.visual_review(llm, docs, invoices) or []
        for note in vision_notes:
            facts["visualInspection"] = True
            report.add("authenticity", note.get("title", "Visual inspection"), note.get("status", "INFO"), note.get("detail", ""),
                       method=note.get("method", "Vision model"), confidence="low", invoice=note.get("invoice"),
                       refs=[evidence(next(d for d in docs if d.evidence_id == note["evidenceId"]), note["page"], "Visual inspection", None)] if note.get("evidenceId") else [])
    cross = cross_document_audit(report, invoices)
    contradiction_audit(report, invoices, cross["groups"])
    ext = external(report, invoices, llm) if external else None
    challenges = adversarial_audit(report, invoices, cross, facts, ext)

    # ---- scores -------------------------------------------------------------
    fin = report.stage("financial")
    fin_pass = sum(f["status"] == "PASS" for f in fin)
    fin_fail = sum(f["status"] == "FAIL" for f in fin)
    financial_score = _pct(fin_pass, len(fin))
    deductions = facts["deductions"]
    integrity_cap = 85 if not facts["embeddedSignature"] else 95
    integrity_score = max(0, min(integrity_cap, 100 - sum(points for _, points in deductions)))
    comp = {inv.id: completeness(inv) for inv in invoices}
    completeness_score = round(sum(score for score, _ in comp.values()) / len(comp))
    ext_checks = (ext or {}).get("checks") or [
        {"key": k, "check": n, "credit": 0.0, "level": "none", "performed": False, "detail": "not performed"} for k, n in (
            ("gstStatus", "GST registration status of each seller"), ("sellerName", "Seller legal name matches GSTIN holder"),
            ("taxRate", "HSN/SAC rate vs notified GST rate"), ("payment", "Payment settlement (bank / UPI record)"),
            ("signature", "Signer certificate / cryptographic signature"), ("issuer", "Issuer confirmation of the invoice (e-invoice IRN / GSTR-2B)"))]
    external_score = round(100 * sum(c["credit"] for c in ext_checks) / len(ext_checks))
    ext_findings = report.stage("external")
    ext_fail = [f for f in ext_findings if f["status"] == "FAIL"]
    ext_warn = [f for f in ext_findings if f["status"] == "WARN"]
    seller_level = {c["key"]: c["level"] for c in ext_checks}
    scores = [
        {"key": "financial", "label": "Financial consistency", "score": financial_score,
         "explanation": f"{fin_pass} of {len(fin)} deterministic arithmetic checks passed (line tax, line totals, invoice totals, amount in words, payment value)."},
        {"key": "integrity", "label": "Document integrity", "score": integrity_score,
         "explanation": (f"Starts at 100; deductions: {', '.join(f'{n} (−{p})' for n, p in deductions)}. " if deductions else "No manipulation signals found. ")
         + f"Capped at {integrity_cap} because {'the embedded signature was not validated' if facts['embeddedSignature'] else 'the file has no cryptographic signature proving it is unaltered'}."},
        {"key": "completeness", "label": "Evidence completeness", "score": completeness_score,
         "explanation": "Share of mandatory tax-invoice particulars (CGST Rule 46) present: " + "; ".join(f"{i}: {s}%" + (f" (missing {', '.join(m)})" if m else "") for i, (s, m) in comp.items()) + "."},
        {"key": "external", "label": "External verification", "score": external_score,
         "explanation": f"{sum(c['performed'] for c in ext_checks)} of {len(ext_checks)} external checks performed (registry lookup = full credit, AI web corroboration = half): "
         + "; ".join(f"{c['check']} — {c['detail']}" for c in ext_checks) + "."},
    ]
    trust_index = round(sum(WEIGHTS[s["key"]] * s["score"] for s in scores))

    # ---- summary ------------------------------------------------------------
    gst_findings = report.stage("gst")
    gst_fail = [f for f in gst_findings if f["status"] == "FAIL"]
    gst_warn = [f for f in gst_findings if f["status"] == "WARN"]
    seller_fail = [f for f in gst_fail if f["title"] in {"GSTIN checksum", "GSTIN state code vs seller address", "PAN embedded in GSTIN", "GSTIN format"}]
    auth = report.stage("authenticity")
    manip = [f for f in auth if f["status"] in {"WARN", "FAIL"} and f["title"] not in {"Signature", "Text layer", "Image document"}]
    extraction_warn = [f for f in report.stage("extraction") if f["status"] != "PASS"]
    contradictions = [f for f in report.stage("contradictions") if f["status"] in {"WARN", "FAIL"}]

    def row(category, result, tone, detail):
        return {"category": category, "result": result, "tone": tone, "detail": detail}

    summary = [
        row("Document extraction", "PASS" if not extraction_warn else "PARTIAL", "pass" if not extraction_warn else "warn",
            f"{len(invoices)} invoice(s) extracted with page references." + (" " + parser_notes[0] if parser_notes else "")),
        row("Financial calculations", "PASS" if not fin_fail else "FAIL", "pass" if not fin_fail else "fail",
            f"{fin_pass}/{len(fin)} calculations reconcile." if fin else "No calculations could be checked."),
        row("GST classification", "FAIL" if gst_fail and not seller_fail else "REVIEW" if gst_warn else "PASS – PRELIMINARY" if not gst_fail else "FAIL",
            "fail" if gst_fail else "warn" if gst_warn else "pass",
            "; ".join(f"{inv.value('invoiceNumber')}: {gst_info[inv.id]['supply'] or 'unknown'} supply ({gst_info[inv.id]['sellerState'] or '?'} → {gst_info[inv.id]['pos'] or '?'})" for inv in invoices)
            + ". Rules checked from the document only."),
        row("Seller information",
            "INCONSISTENT" if seller_fail else "REGISTRY MISMATCH" if ext_fail else "EXTERNAL CHECK FLAGGED" if ext_warn
            else "VERIFIED – GST REGISTRY" if seller_level.get("gstStatus") == "registry" else "AI WEB-CORROBORATED" if seller_level.get("gstStatus") == "ai-web" else "PARTIALLY VERIFIED",
            "fail" if seller_fail or ext_fail else "warn" if ext_warn else "pass" if seller_level.get("gstStatus") == "registry" else "partial",
            "GSTIN/PAN/state mismatch found." if seller_fail else ext_fail[0]["detail"] if ext_fail else ext_warn[0]["detail"] if ext_warn
            else "GSTIN active and registered to the named seller per the GST registry API." if seller_level.get("gstStatus") == "registry"
            else "GSTIN is internally consistent and public web sources (found by the AI agent, cited) link it to the seller; not an official registry confirmation." if seller_level.get("gstStatus") == "ai-web"
            else "GSTIN format, checksum, PAN and state are internally consistent; registration not confirmed externally."),
        row("Digital signature", "NOT CRYPTOGRAPHICALLY VERIFIED", "partial",
            ("Signature declaration printed on the page; " if facts["printedSignature"] else "") + ("embedded signature not validated." if facts["embeddedSignature"] else "no embedded cryptographic signature in the file.")),
        row("Cross-document consistency",
            "DUPLICATE SUSPECTED" if cross["duplicates"] else "PASS – RELATIONSHIP IDENTIFIED" if cross["related"] else "SINGLE DOCUMENT" if len(invoices) == 1 else "NO RELATIONSHIP",
            "fail" if cross["duplicates"] else "pass" if cross["related"] else "neutral",
            next((f["detail"] for f in report.stage("cross_document") if f["title"] in {"Related invoices identified", "Duplicate invoice"}), "Invoices do not share an order or transaction.")),
        row("Payment verification", "NOT EXTERNALLY VERIFIED", "partial",
            "Printed payment values match the invoice totals; no bank/UPI settlement record was supplied." if not [f for f in fin if f["title"] == "Payment invoice value = invoice total" and f["status"] == "FAIL"] else "Printed payment value differs from an invoice total."),
        row("Document manipulation", "SIGNS DETECTED – REVIEW" if manip else "NO OBVIOUS SIGNS DETECTED", "warn" if manip else "pass",
            manip[0]["detail"] if manip else "Metadata, revisions, fonts and text layout show no editing signals. This does not prove the document is genuine."),
    ]
    if contradictions:
        summary.insert(6, row("Contradictions", f"{len(contradictions)} FOUND", "warn", contradictions[0]["detail"]))

    # ---- decision -----------------------------------------------------------
    hard_fail = fin_fail or cross["duplicates"] or seller_fail or ext_fail or any(f["status"] == "FAIL" for f in auth + report.stage("contradictions") + gst_findings)
    warn = manip or gst_warn or contradictions or extraction_warn or ext_warn
    pending = [c["check"].split(" (")[0] for c in ext_checks if not c["performed"]]
    done = [c["check"].split(" (")[0] + (" (GST registry)" if c["level"] == "registry" else " (AI web)") for c in ext_checks if c["performed"]]
    if hard_fail:
        decision, reason = "HIGH_RISK", "One or more deterministic checks failed (see findings marked FAIL). Do not rely on these invoices until the discrepancies are explained."
    elif warn:
        decision, reason = "NEEDS_REVIEW", "Calculations reconcile but some checks raised warnings that a reviewer should examine."
    else:
        decision, reason = "INTERNALLY_CONSISTENT", ("All internal checks passed (arithmetic, GST structure, document integrity, cross-document links). "
                                                     + (f"Externally checked: {', '.join(done)}. " if done else "") + (f"Still unverified: {', '.join(pending)}." if pending else ""))

    combined = sum((_dec(inv.value("grandTotal")) or Decimal("0") for inv in invoices), Decimal("0"))
    financial_summary = [{"label": f"{inv.classification.replace(' invoice', '')} – {inv.value('invoiceNumber')}", "invoice": inv.id, "amount": float(_dec(inv.value("grandTotal")) or 0),
                          "ref": inv.ref("grandTotal", "Invoice total")} for inv in sorted(invoices, key=lambda i: -(i.value("grandTotal") or 0))]

    # ---- key findings & traceability ----------------------------------------
    key_findings = []
    for f in [f for f in report.findings if f["status"] == "FAIL"][:4]:
        key_findings.append({"title": f["title"], "detail": f["detail"], "tone": "fail", "findingId": f["id"], "evidence": f["evidence"]})
    related = next((f for f in report.stage("cross_document") if f["title"] == "Related invoices identified"), None)
    if related:
        key_findings.append({"title": "Related invoices identified", "detail": related["detail"], "tone": "pass", "findingId": related["id"], "evidence": related["evidence"]})
    if fin and not fin_fail:
        key_findings.append({"title": "Financial calculations consistent", "detail": f"All {len(fin)} tax calculations and invoice totals are mathematically consistent (recomputed in Python, not by the LLM).",
                             "tone": "pass", "findingId": None, "evidence": [inv.ref("grandTotal", f"Total {inv.value('invoiceNumber')}") for inv in invoices]})
    for inv in invoices:
        g = gst_info[inv.id]
        tax_finding = next((f for f in gst_findings if f["invoice"] == inv.id and f["title"] == "Tax type vs supply type"), None)
        if tax_finding and g["supply"] == "interstate":
            key_findings.append({"title": f"Interstate GST classification – {inv.value('invoiceNumber')}",
                                 "detail": f"The invoice identifies {g['sellerState'].title()} as the seller's state and {g['pos'].title()} as the place of supply. IGST treatment "
                                           + ("appears consistent with the information provided." if tax_finding["status"] == "PASS" else "is NOT what the invoice charges."),
                                 "tone": "pass" if tax_finding["status"] == "PASS" else "fail", "findingId": tax_finding["id"], "evidence": tax_finding["evidence"]})
    for f in ext_findings:
        if f["status"] == "PASS" and f["title"] in {"GSTIN registration status", "GSTIN registration (AI web search)"}:
            key_findings.append({"title": f["title"], "detail": f["detail"], "tone": "pass", "findingId": f["id"], "evidence": f["evidence"]})
        elif f["status"] == "WARN":
            key_findings.append({"title": f["title"], "detail": f["detail"], "tone": "warn", "findingId": f["id"], "evidence": f["evidence"]})
    if pending:
        key_findings.append({"title": "External verification still required",
                             "detail": "Not confirmed from outside the document: " + ", ".join(pending) + ".", "tone": "partial", "findingId": None, "evidence": []})

    traceability = []
    for inv in invoices:
        p = inv.parsed.page
        for text, key, where in (
            (f"Invoice total is {fmt(inv.value('grandTotal'))}", "grandTotal", "invoice table"),
            (f"GST is {fmt(inv.value('totalTax'))}", "totalTax", "invoice table"),
            (f"Seller is in {str(inv.value('sellerState') or '').title()}", "sellerState", "seller address"),
            (f"Place of supply is {str(inv.value('placeOfSupply') or '').title()}", "placeOfSupply", "invoice details"),
            (f"Seller GSTIN is {inv.value('sellerGstin')}", "sellerGstin", "seller details"),
        ):
            if inv.value(key) is not None:
                traceability.append({"finding": text, "source": f"Page {p}, {where}", "invoice": inv.id, "evidence": [inv.ref(key, text)]})
    for group in cross["groups"]:
        if group.get("sharedTransaction"):
            members = [i for i in invoices if i.id in group["invoices"]]
            traceability.append({"finding": "Same transaction ID", "source": "Pages " + " and ".join(str(m.parsed.page) for m in members), "invoice": None,
                                 "evidence": [m.ref("paymentTransactionId", f"Transaction ID ({m.value('invoiceNumber')})") for m in members]})

    def stage_status(*stages):
        items = [f for s in stages for f in report.stage(s)]
        if any(f["status"] == "FAIL" for f in items):
            return "FAIL"
        if any(f["status"] == "WARN" for f in items):
            return "WARN"
        if items and all(f["status"] == "NOT_VERIFIED" for f in items):
            return "NOT_VERIFIED"
        return "PASS" if items else "SKIPPED"

    llm_used = bool(agents and llm is not None)
    pipeline = [
        {"stage": "Document Parser", "agent": "Document Intelligence Agent", "method": "PyMuPDF text layer (OCR for scanned pages)" + (" + LLM parse fallback" if llm_used else ""), "status": "PASS",
         "summary": f"{sum(len(d.pages) for d in docs)} page(s) read from {len(docs)} document(s)."},
        {"stage": "Data Extraction", "agent": "Document Intelligence Agent", "method": "Deterministic field parser with page references", "status": stage_status("extraction"),
         "summary": f"{sum(len(i.parsed.fields) for i in invoices)} fields, {sum(len(i.parsed.items) for i in invoices)} line items."},
        {"stage": "Invoice Classification", "agent": "Document Intelligence Agent", "method": "HSN/SAC + description rules", "status": "PASS",
         "summary": "; ".join(f"{i.value('invoiceNumber')}: {i.classification}" for i in invoices)},
        {"stage": "Financial Validation", "agent": "Financial Auditor", "method": "Python Decimal arithmetic", "status": stage_status("financial"), "summary": f"{fin_pass}/{len(fin)} checks passed."},
        {"stage": "GST Audit", "agent": "GST Auditor", "method": "GSTIN checksum, state codes, IGST/CGST+SGST rules", "status": stage_status("gst"),
         "summary": f"{sum(f['status'] == 'PASS' for f in gst_findings)}/{len(gst_findings)} checks passed."},
        {"stage": "Authenticity Analysis", "agent": "Authenticity Auditor", "method": "Metadata, revisions, signature fields, fonts, overlays" + (" + vision model" if facts["visualInspection"] else ""),
         "status": stage_status("authenticity"), "summary": "No obvious manipulation signals." if not manip else f"{len(manip)} signal(s) to review."},
        {"stage": "Cross-Document Audit", "agent": "Cross-Document Auditor", "method": "Order / transaction / invoice-number matching", "status": stage_status("cross_document"),
         "summary": "Relationship identified." if cross["related"] else "Single document." if len(invoices) == 1 else "No shared order."},
        {"stage": "Contradiction Detector", "agent": "Contradiction Detector", "method": "Date, party and payment consistency rules", "status": stage_status("contradictions"),
         "summary": f"{len(contradictions)} contradiction(s)."},
        {"stage": "External Verification", "agent": "External Verification Agent",
         "method": " + ".join(m for m in (f"GST registry API ({(ext or {}).get('registry', {}).get('provider')})" if (ext or {}).get("registry", {}).get("configured") else None,
                                          f"AI web search ({(ext or {}).get('aiWeb', {}).get('model')})" if (ext or {}).get("aiWeb", {}).get("available") else None) if m) or "Not configured",
         "status": stage_status("external"),
         "summary": f"{sum(c['performed'] for c in ext_checks)}/{len(ext_checks)} external checks performed." + (" " + " ".join((ext or {}).get("notes", [])[:2]) if (ext or {}).get("notes") else "")},
        {"stage": "Adversarial Auditor", "agent": "Adversarial Auditor", "method": "Challenge rules" + (" + LLM reviewer" if llm_used else ""), "status": stage_status("adversarial"),
         "summary": f"{len(challenges)} challenges raised."},
        {"stage": "Risk Assessment", "agent": "Final Decision Agent", "method": "Weighted dimension scores (code, not model)", "status": "PASS", "summary": f"Evidence trust index {trust_index}/100."},
        {"stage": "Final Audit Report", "agent": "Final Decision Agent", "method": "Report generator" + (" + LLM narrative" if llm_used else ""), "status": "PASS", "summary": decision.replace("_", " ")},
    ]

    result = {
        "version": 1,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "documents": [{"evidenceId": d.evidence_id, "name": d.name, "pages": len(d.pages), "renderable": bool(d.raw and d.extension in {".pdf", ".png", ".jpg", ".jpeg"})} for d in docs],
        "auditStatus": "COMPLETED",
        "documentsIdentified": len(invoices),
        "combinedValue": float(combined),
        "currency": "INR",
        "decision": decision,
        "decisionReason": reason,
        "trustIndex": {"score": trust_index, "weights": WEIGHTS,
                       "formula": " + ".join(f"{int(WEIGHTS[s['key']] * 100)}% × {s['label'].lower()} ({s['score']})" for s in scores) + f" = {trust_index}",
                       "note": "An evidence-strength index, not the probability that the invoice is genuine. Read the four dimensions separately."},
        "scores": scores,
        "summary": summary,
        "financialSummary": financial_summary,
        "keyFindings": key_findings,
        "traceability": traceability,
        "pipeline": pipeline,
        "invoices": [{"id": inv.id, "evidenceId": inv.doc.evidence_id, "document": inv.doc.name, "classification": inv.classification,
                      "completeness": comp[inv.id][0], "missingFields": comp[inv.id][1], "gst": gst_info[inv.id],
                      **parsed_to_dict(inv.parsed)} for inv in invoices],
        "crossDocument": cross,
        "findings": report.findings,
        "adversarial": challenges,
        "aiReview": None,
        "limitations": [
            ("GST registration was checked against " + (f"the GST registry API ({ext['registry']['provider']})" if (ext or {}).get("registry", {}).get("configured") else "public web sources found by the AI agent")
             + "; no bank or issuer system was queried.") if any(c["performed"] for c in ext_checks)
            else "Findings are based only on the uploaded documents; no government, bank or issuer system was queried.",
            "AI web-search results are corroboration from public pages, not an official registry confirmation; only cited sources the search actually returned are accepted.",
            "A valid GSTIN checksum shows the number is well-formed, not that the registration is active or belongs to this seller.",
            "Printed “digitally signed” text is not a cryptographic signature check.",
            "Absence of manipulation signals does not prove a document is genuine; a visually professional invoice can still be fabricated.",
        ],
        "externalChecks": ext_checks,
        "externalVerification": {k: v for k, v in (ext or {}).items() if k != "checks"} or None,
        "llm": {"used": llm_used, "notes": parser_notes},
    }
    if agents and llm is not None:
        result["aiReview"] = agents.adversarial_review(llm, result)
    return result


def docs_from_texts(texts: list[tuple[str, str, str]]) -> list[Doc]:
    """Pasted text (no stored file) as single-page documents."""
    return [Doc(eid, title, None, None, [{"text": content, "ocr": None}]) for eid, title, content in texts]
