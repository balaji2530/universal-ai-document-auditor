"""Acceptance tests for the multi-agent invoice audit, using synthetic invoice data."""

from pathlib import Path

import pytest

from app.services.documents import extract_pages
from app.services.invoice_audit import Doc, build_invoice_report, docs_from_texts, gstin_checksum_ok

PDF = Path(__file__).parent / "fixtures" / "sample_invoices.pdf"


@pytest.fixture(scope="module")
def report():
    raw = PDF.read_bytes()
    return build_invoice_report([Doc("e1", "invoice.pdf", ".pdf", raw, extract_pages(".pdf", raw))])


def _find(report, stage, title, invoice=None):
    return [f for f in report["findings"] if f["stage"] == stage and f["title"] == title and (invoice is None or f["invoice"] == invoice)]


def test_identifies_two_invoices_and_combined_value(report):
    assert report["documentsIdentified"] == 2
    assert report["combinedValue"] == 104.0
    numbers = [inv["fields"]["invoiceNumber"]["value"] for inv in report["invoices"]]
    assert numbers == ["TEST-FEE-001", "TEST-PRODUCT-001"]
    assert [inv["page"] for inv in report["invoices"]] == [1, 2]
    assert [inv["classification"] for inv in report["invoices"]] == ["Marketplace / service fee invoice", "Product invoice"]


def test_extracted_fields_carry_page_references(report):
    fee, product = report["invoices"]
    assert fee["fields"]["sellerGstin"]["value"] == "29ABCDE1234F1ZW"
    assert product["fields"]["sellerState"]["value"] == "GUJARAT"
    assert product["fields"]["placeOfSupply"]["value"] == "KARNATAKA"
    assert product["fields"]["grandTotal"]["page"] == 2
    assert fee["fields"]["orderNumber"]["value"] == product["fields"]["orderNumber"]["value"] == "900-TEST-ORDER-001"


def test_financial_checks_are_deterministic_and_pass(report):
    assert all(f["status"] == "PASS" for f in report["findings"] if f["stage"] == "financial")
    fee_total = _find(report, "financial", "Line 1: net + tax = line total", "INV-1")[0]
    assert fee_total["calculation"] == "₹4.24 + ₹0.38 + ₹0.38 = ₹5.00"
    igst = _find(report, "financial", "Line 1: IGST at 5%", "INV-2")[0]
    assert "₹94.29 × 5 / 100 = ₹4.7145 → rounded ₹4.71" == igst["calculation"]


def test_gst_classification(report):
    supply = {inv["id"]: inv["gst"]["supply"] for inv in report["invoices"]}
    assert supply == {"INV-1": "intrastate", "INV-2": "interstate"}
    assert all(f["status"] == "PASS" for f in _find(report, "gst", "Tax type vs supply type"))
    seller = next(r for r in report["summary"] if r["category"] == "Seller information")
    assert seller["result"] == "PARTIALLY VERIFIED"  # never "valid" without the GST portal


def test_signature_is_not_claimed_as_verified(report):
    row = next(r for r in report["summary"] if r["category"] == "Digital signature")
    assert row["result"] == "NOT CRYPTOGRAPHICALLY VERIFIED"
    embedded = _find(report, "authenticity", "Embedded digital signature")[0]
    assert embedded["status"] == "NOT_VERIFIED"
    assert _find(report, "authenticity", "Signature information present", "INV-1")[0]["status"] == "PASS"


def test_related_not_duplicate(report):
    cross = report["crossDocument"]
    assert cross["related"] and not cross["duplicates"]
    group = next(g for g in cross["groups"] if len(g["invoices"]) == 2)
    assert group["transactionId"] == "SYNTHETICTXN0001"
    assert group["combinedValue"] == 104.0
    row = next(r for r in report["summary"] if r["category"] == "Cross-document consistency")
    assert row["result"] == "PASS – RELATIONSHIP IDENTIFIED"


def test_scores_decision_and_traceability(report):
    scores = {s["key"]: s["score"] for s in report["scores"]}
    assert scores["financial"] == 100 and scores["completeness"] == 100 and scores["external"] == 0
    assert scores["integrity"] <= 85  # capped: no cryptographic signature
    assert report["decision"] == "INTERNALLY_CONSISTENT"
    trace = {t["finding"]: t for t in report["traceability"]}
    assert trace["Invoice total is ₹99.00"]["source"] == "Page 2, invoice table"
    assert trace["Invoice total is ₹99.00"]["evidence"][0]["boxes"]  # highlightable on the page image
    assert trace["Same transaction ID"]["source"] == "Pages 1 and 2"
    assert any(c["outcome"] == "OPEN" for c in report["adversarial"])


def _pages():
    return [p["text"] for p in extract_pages(".pdf", PDF.read_bytes())]


def test_tampered_total_fails_financial_checks():
    fee, product = _pages()
    tampered = product.replace("INR 99.00", "INR 199.00")
    report = build_invoice_report(docs_from_texts([("e1", "fee", fee), ("e2", "product", tampered)]))
    failed = [f for f in report["findings"] if f["status"] == "FAIL" and f["stage"] == "financial"]
    assert failed and report["decision"] == "HIGH_RISK"
    assert any(f["title"] == "Amount in words = numeric total" for f in failed)


def test_resubmitted_invoice_is_flagged_as_duplicate():
    _, product = _pages()
    report = build_invoice_report(docs_from_texts([("e1", "a", product), ("e2", "b", product)]))
    assert report["crossDocument"]["duplicates"] == [["INV-1", "INV-2"]]
    assert report["decision"] == "HIGH_RISK"


def test_wrong_tax_type_fails_gst():
    _, product = _pages()
    report = build_invoice_report(docs_from_texts([("e1", "p", product.replace("Place of supply: Karnataka", "Place of supply: Gujarat"))]))
    assert _find(report, "gst", "Tax type vs supply type")[0]["status"] == "FAIL"


def test_gstin_checksum():
    assert gstin_checksum_ok("29ABCDE1234F1ZW")
    assert gstin_checksum_ok("24ABCDE1234F1Z6")
    assert not gstin_checksum_ok("24ABCDE1234F1Z0")


def test_upload_audit_report_and_page_image(client):
    inv = client.post("/api/investigations", json={"title": "Example order 900-TEST-ORDER-001"}).json()
    with PDF.open("rb") as handle:
        evidence = client.post(f"/api/investigations/{inv['id']}/documents", files={"file": ("invoice.pdf", handle, "application/pdf")}).json()
    assert evidence["pageCount"] == 2 and evidence["renderable"]
    result = client.post(f"/api/investigations/{inv['id']}/evaluate").json()
    assert result["decision"] == "INTERNALLY_CONSISTENT"
    report = client.get(f"/api/investigations/{inv['id']}/invoice-report").json()
    assert report["combinedValue"] == 104.0
    claims = client.get(f"/api/investigations/{inv['id']}/claims").json()
    assert claims and all(c["status"] == "VERIFIED" for c in claims)
    image = client.get(f"/api/investigations/{inv['id']}/evidence/{evidence['id']}/pages/2.png")
    assert image.status_code == 200 and image.content[:4] == b"\x89PNG"
    assert client.get(f"/api/investigations/{inv['id']}/evidence/{evidence['id']}/pages/3.png").status_code == 404
    pdf = client.get(f"/api/investigations/{inv['id']}/passport.pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    import fitz
    passport_text = "".join(page.get_text() for page in fitz.open(stream=pdf.content, filetype="pdf"))
    assert "Invoice audit" in passport_text and ("₹104.00" in passport_text or "Rs. 104.00" in passport_text)
    detail = client.get(f"/api/investigations/{inv['id']}").json()
    assert detail["hasInvoiceReport"] and detail["decision"] == "INTERNALLY_CONSISTENT"


def test_non_invoice_has_no_report(client):
    inv = client.post("/api/investigations", json={"title": "Essay"}).json()
    client.post(f"/api/investigations/{inv['id']}/evidence", json={"title": "note", "content": "The Eiffel Tower is in Paris.", "sourceType": "TEXT"})
    assert client.get(f"/api/investigations/{inv['id']}/invoice-report").status_code == 404


def test_passport_rupee_font_fallback(monkeypatch):
    import fitz
    from app.services import pdf as pdf_service

    def render():
        raw = pdf_service.build_passport_pdf(title="Invoice ₹99", objective=None, verdict="NEEDS_REVIEW", score=50, reason="Total ₹99.00",
                                             claims=[], findings=[], issued="now", ledger_hash=None, mode="offline")
        return "".join(page.get_text() for page in fitz.open(stream=raw, filetype="pdf"))

    if pdf_service.unicode_font():
        assert "Total ₹99.00" in render()
    monkeypatch.setattr(pdf_service, "unicode_font", lambda: None)
    assert "Total Rs. 99.00" in render()
