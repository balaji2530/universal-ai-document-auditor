"""External Verification Agent: GST registry API + grounded AI web search."""

import json
from pathlib import Path

import pytest

from app.services import external_verification as ev
from app.services.documents import extract_pages
from app.services.invoice_audit import Doc, build_invoice_report
from app.services.llm import LLMResult

PDF = Path(__file__).parent / "fixtures" / "sample_invoices.pdf"
REGISTRY = {"provider": "test-registry", "url": "https://registry.test/{gstin}", "key": "", "headers": {}}
RECORDS = {
    "29ABCDE1234F1ZW": {"flag": True, "data": {"gstin": "29ABCDE1234F1ZW", "lgnm": "EXAMPLE MARKETPLACE SERVICES PRIVATE LIMITED", "tradeNam": "EXAMPLE MARKETPLACE SERVICES",
                                               "sts": "Active", "rgdt": "01/07/2017", "pradr": {"addr": {"stcd": "Karnataka"}}}},
    "24ABCDE1234F1Z6": {"flag": True, "data": {"gstin": "24ABCDE1234F1Z6", "lgnm": "SAMPLE RETAIL SERVICES PRIVATE LIMITED", "tradeNam": "SAMPLE RETAIL",
                                               "sts": "Active", "rgdt": "15/03/2021", "pradr": {"addr": {"stcd": "Gujarat"}}}},
}


@pytest.fixture(autouse=True)
def _fresh_cache():
    ev.clear_cache()
    yield
    ev.clear_cache()


def _docs():
    raw = PDF.read_bytes()
    return [Doc("e1", "invoice.pdf", ".pdf", raw, extract_pages(".pdf", raw))]


def _external(registry=None, use_env=False):
    return lambda report, invoices, llm: ev.verify(report, invoices, llm, registry=registry, use_env=use_env)


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        return self.payload


def _registry(monkeypatch, records):
    calls = []

    def fake_get(url, headers=None, timeout=None):
        gstin = url.rsplit("/", 1)[-1]
        calls.append(gstin)
        return FakeResponse(records.get(gstin, {"flag": False, "message": "No records found"}))
    monkeypatch.setattr(ev.httpx, "get", fake_get)
    return calls


class WebLLM:
    supports_web_search = True
    model = "fake-search-model"

    def __init__(self, grounded=True):
        self.grounded = grounded
        self.calls = 0

    def complete_json(self, *, system, user, search_uses=0, max_tokens=2500):
        self.calls += 1
        marketplace = "29ABCDE1234F1ZW" in user
        url = "https://registry.example.test/" + ("marketplace" if marketplace else "retail")
        data = {
            "gstin": {"result": "CONFIRMED", "legalName": "EXAMPLE MARKETPLACE SERVICES PRIVATE LIMITED" if marketplace else "SAMPLE RETAIL SERVICES PRIVATE LIMITED",
                      "status": "Active", "detail": "Listed on a GST search directory.", "sources": [{"url": url, "title": "GST search"}]},
            "sellerIdentity": {"result": "CONFIRMED", "detail": "Example company record found.", "sources": [{"url": url, "title": "Example GST registry"}]},
            "taxRate": {"result": "CONFIRMED", "officialRate": 18 if marketplace else 5, "detail": "Synthetic test rate.",
                        "sources": [{"url": "https://tax.example.test/rates", "title": "Example tax rates"}]},
        }
        retrieved = {url: "Example registry", "https://tax.example.test/rates": "Example rates"} if self.grounded else {}
        return LLMResult(data=data, retrieved=retrieved, searches=3)

    # invoice_agents hooks are not passed in these tests; only the external agent uses the model


def test_without_configuration_external_checks_are_not_performed():
    report = build_invoice_report(_docs(), external=_external())
    assert report["scores"][3]["score"] == 0
    assert not any(c["performed"] for c in report["externalChecks"])
    assert any("GSTINCHECK_API_KEY" in n for n in report["externalVerification"]["notes"])
    assert report["decision"] == "INTERNALLY_CONSISTENT"


def test_registry_confirms_both_sellers(monkeypatch):
    calls = _registry(monkeypatch, RECORDS)
    report = build_invoice_report(_docs(), external=_external(REGISTRY))
    assert sorted(calls) == sorted(RECORDS)
    external = [f for f in report["findings"] if f["stage"] == "external"]
    assert external and all(f["status"] == "PASS" for f in external)
    assert {f["title"] for f in external} >= {"GSTIN registration status", "Seller name vs GSTIN holder", "Registered state vs invoice seller state",
                                              "Invoice date within registration period"}
    levels = {c["key"]: c["level"] for c in report["externalChecks"]}
    assert levels["gstStatus"] == levels["sellerName"] == "registry"
    seller_row = next(r for r in report["summary"] if r["category"] == "Seller information")
    assert seller_row["result"] == "VERIFIED – GST REGISTRY"
    assert report["scores"][3]["score"] == 33  # 2 of 6 external checks at full credit
    assert report["decision"] == "INTERNALLY_CONSISTENT"
    assert "GST registration status of each seller (GST registry)" in report["decisionReason"]


def test_registry_cancelled_gstin_is_high_risk(monkeypatch):
    records = {**RECORDS, "24ABCDE1234F1Z6": {"flag": True, "data": {**RECORDS["24ABCDE1234F1Z6"]["data"], "sts": "Cancelled", "cxdt": "01/01/2026"}}}
    _registry(monkeypatch, records)
    report = build_invoice_report(_docs(), external=_external(REGISTRY))
    assert report["decision"] == "HIGH_RISK"
    failed = {f["title"] for f in report["findings"] if f["stage"] == "external" and f["status"] == "FAIL"}
    assert {"GSTIN registration status", "Invoice date within registration period"} <= failed


def test_registry_name_mismatch_is_flagged(monkeypatch):
    records = {**RECORDS, "29ABCDE1234F1ZW": {"flag": True, "data": {**RECORDS["29ABCDE1234F1ZW"]["data"], "lgnm": "UNRELATED EXAMPLE TRADERS", "tradeNam": "UNRELATED EXAMPLE"}}}
    _registry(monkeypatch, records)
    report = build_invoice_report(_docs(), external=_external(REGISTRY))
    assert report["decision"] == "HIGH_RISK"
    assert any(f["title"] == "Seller name vs GSTIN holder" and f["status"] == "FAIL" for f in report["findings"])


def test_ai_web_verification_with_cited_sources():
    llm = WebLLM()
    report = build_invoice_report(_docs(), llm=llm, external=_external())
    web = [f for f in report["findings"] if f["title"] == "GSTIN registration (AI web search)"]
    assert len(web) == 2 and all(f["status"] == "PASS" and f["sources"] for f in web)
    rates = [f for f in report["findings"] if f["title"] == "HSN/SAC rate vs notified rate (AI web search)"]
    assert [f["status"] for f in rates] == ["PASS", "PASS"]
    levels = {c["key"]: c["level"] for c in report["externalChecks"]}
    assert levels["gstStatus"] == levels["taxRate"] == "ai-web"
    assert report["scores"][3]["score"] == 25  # 3 checks at half credit
    assert next(r for r in report["summary"] if r["category"] == "Seller information")["result"] == "AI WEB-CORROBORATED"
    assert report["externalVerification"]["aiWeb"]["available"]


def test_ai_answers_without_retrieved_sources_are_discarded():
    report = build_invoice_report(_docs(), llm=WebLLM(grounded=False), external=_external())
    web = [f for f in report["findings"] if f["title"] == "GSTIN registration (AI web search)"]
    assert web and all(f["status"] == "NOT_VERIFIED" and not f["sources"] for f in web)
    assert report["scores"][3]["score"] == 0


def test_ai_rate_mismatch_warns():
    class WrongRate(WebLLM):
        def complete_json(self, **kwargs):
            result = super().complete_json(**kwargs)
            result.data["taxRate"]["officialRate"] = 12
            return result
    report = build_invoice_report(_docs(), llm=WrongRate(), external=_external())
    assert report["decision"] == "NEEDS_REVIEW"
    assert all(f["status"] == "WARN" for f in report["findings"] if f["title"].startswith("HSN/SAC rate"))


def test_model_without_web_search_is_reported():
    class TextOnly:
        supports_web_search = False
        model = "nemotron"
    report = build_invoice_report(_docs(), llm=TextOnly(), external=_external())
    assert any("no web-search tool" in n for n in report["externalVerification"]["notes"])


def test_env_config_and_payload_parsing(monkeypatch):
    monkeypatch.setenv("GSTINCHECK_API_KEY", "k")
    assert ev.registry_config()["url"] == "https://sheet.gstincheck.co.in/check/{key}/{gstin}"
    monkeypatch.delenv("GSTINCHECK_API_KEY")
    monkeypatch.setenv("GST_VERIFY_URL", "https://api.example.com/gst/{gstin}")
    assert ev.registry_config()["provider"] == "api.example.com"
    parsed = ev.parse_registry_payload(RECORDS["24ABCDE1234F1Z6"])
    assert parsed["state"] == "GUJARAT" and parsed["status"] == "Active"
    assert ev.parse_registry_payload({"flag": False, "message": "API Key Invalid."})["found"] is False
    assert ev.names_match("Example Marketplace Services Private Limited", "EXAMPLE MARKETPLACE SERVICES PVT. LTD.")
    assert not ev.names_match("Example Marketplace Services", "Sample Retail Services")


def test_parses_sanitized_registry_response():
    """A synthetic registry response verifies the expected payload shape without real business data."""
    payload = json.loads((Path(__file__).parent / "fixtures" / "gstincheck_example.json").read_text())
    parsed = ev.parse_registry_payload(payload)
    assert parsed["found"] and parsed["status"] == "Active" and parsed["state"] == "KARNATAKA"
    assert parsed["legalName"] == "EXAMPLE MARKETPLACE SERVICES PRIVATE LIMITED"
    assert ev.names_match("Example Marketplace Services Private Limited", parsed["legalName"])
