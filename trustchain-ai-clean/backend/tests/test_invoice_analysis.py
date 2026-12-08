from app.services.auditor import analyze_invoice_text, build_context


INVOICE_TEXT = """Tax Invoice
Invoice Number : TEST-FEE-001
Invoice Date : 11.10.2026
Description Unit Price Qty Net Amount Tax Rate Tax Type Tax Amount Total Amount
1 Marketplace Fees ₹4.24 ₹4.24 9% CGST ₹0.38 ₹5.00
9% SGST ₹0.38
TOTAL:
₹0.76
₹5.00
Amount in Words:
Five only
Payment Transaction ID: Date & Time: 11/10/2026, 20:44:47 hrs Invoice Value: Mode of Payment:
SYNTHETICTXN0001 5.00 UPI
Invoice Number : TEST-PRODUCT-001
Invoice Date : 11.10.2026
No Description Unit Price Qty Net Amount Tax Rate Tax Type Tax Amount Total Amount
1 Tote Bag ₹94.29 1 ₹94.29 5% IGST ₹4.71 ₹99.00
TOTAL:
₹4.71
₹99.00
Amount in Words:
Ninety-nine only
Payment Transaction ID: Date & Time: 11/10/2026, 20:44:47 hrs Invoice Value: Mode of Payment:
SYNTHETICTXN0001 99.00 UPI
"""


def test_extracts_invoice_claims_and_reconciles_amounts():
    claims, findings = analyze_invoice_text(INVOICE_TEXT)

    assert len(claims) == 2
    assert "TEST-FEE-001" in claims[0] and "₹4.24" in claims[0] and "₹5.00" in claims[0]
    assert "TEST-PRODUCT-001" in claims[1] and "₹94.29" in claims[1] and "₹99.00" in claims[1]
    assert [finding["kind"] for finding in findings] == ["invoice_arithmetic_check"] * 2
    assert all(finding["severity"] == "info" for finding in findings)


def test_invoice_claim_context_selects_matching_invoice_section():
    context, _ = build_context(
        [("invoice", "invoice.pdf", INVOICE_TEXT)],
        claim_text="Invoice TEST-PRODUCT-001 dated 11.10.2026 lists net ₹94.29, tax ₹4.71, and total ₹99.00.",
    )

    assert "Invoice Number : TEST-PRODUCT-001" in context
    assert "₹94.29" in context and "₹99.00" in context
    assert "TEST-FEE-001" not in context


def test_flags_invoice_tax_total_mismatch_without_claiming_fraud():
    inconsistent = INVOICE_TEXT.replace("₹0.76\n₹5.00", "₹0.80\n₹5.04", 1).replace("5.00 UPI", "5.04 UPI", 1)

    _, findings = analyze_invoice_text(inconsistent)

    mismatch = next(finding for finding in findings if finding["kind"] == "invoice_arithmetic_mismatch")
    assert mismatch["severity"] == "high"
    assert "tax line amounts sum to ₹0.76" in mismatch["detail"]
    assert "not proof of fraud" in mismatch["detail"]


def test_non_invoice_text_does_not_create_invoice_findings():
    assert analyze_invoice_text("The report total is ₹5.00.") == ([], [])


def test_invoice_pdf_upload_and_offline_audit_preserve_uncertainty(client):
    import fitz

    document = fitz.open()
    page = document.new_page()
    page.insert_text((36, 36), INVOICE_TEXT.replace("₹", "INR "), fontsize=8)
    pdf_bytes = document.tobytes()
    document.close()

    investigation = client.post(
        "/api/investigations",
        json={"title": "Invoice consistency test", "summary": "Check amounts and retain uncertainty."},
    ).json()
    investigation_id = investigation["id"]
    uploaded = client.post(
        f"/api/investigations/{investigation_id}/documents",
        files={"file": ("sample-invoice.pdf", pdf_bytes, "application/pdf")},
    )
    assert uploaded.status_code == 201

    extraction = client.post(f"/api/investigations/{investigation_id}/extract")
    claims = client.get(f"/api/investigations/{investigation_id}/claims").json()
    detail = client.get(f"/api/investigations/{investigation_id}").json()
    assert extraction.json()["mode"] == "offline"
    assert len(claims) == 2
    assert all(claim["status"] == "UNVERIFIED" and claim["confidence"] == 0 for claim in claims)
    assert [finding["kind"] for finding in detail["findings"] if finding["kind"].startswith("invoice_")] == [
        "invoice_arithmetic_check",
        "invoice_arithmetic_check",
    ]

    evaluation = client.post(f"/api/investigations/{investigation_id}/evaluate")
    final_detail = client.get(f"/api/investigations/{investigation_id}").json()
    passport = client.get(f"/api/investigations/{investigation_id}/passport.pdf")
    assert evaluation.status_code == 202
    # The deterministic invoice audit settles the arithmetic; missing GSTIN/place of supply keep it under review.
    assert final_detail["decision"] == "NEEDS_REVIEW"
    report = client.get(f"/api/investigations/{investigation_id}/invoice-report").json()
    assert report["documentsIdentified"] == 2 and report["combinedValue"] == 104.0
    assert all(f["status"] == "PASS" for f in report["findings"] if f["stage"] == "financial")
    assert passport.status_code == 200 and passport.content.startswith(b"%PDF")
