"""Optional LLM agents for the invoice audit (used only when a provider key is configured).

They may extract fields from layouts the deterministic parser does not recognise and
add an independent adversarial narrative. They never perform arithmetic that decides
a result and never override a deterministic finding.
"""

from __future__ import annotations

import json
from decimal import Decimal

from app.services.invoice_parser import Field, ParsedInvoice, money, normalize_state

EXTRACT_SYSTEM = """You extract data from ONE page of an Indian GST invoice. Return JSON only:
{"isInvoice": bool, "fields": {"invoiceNumber","invoiceDate","orderNumber","orderDate","sellerName","sellerAddress","sellerState",
"sellerGstin","sellerPan","buyerName","buyerAddress","buyerState","placeOfSupply","paymentTransactionId","paymentMode","paymentDateTime",
"amountInWords","grandTotal","totalTax","hsn","sac","authorizedSignatory","signatoryFor"},
"items": [{"description","quantity","unitPrice","netAmount","total","taxes":[{"type":"CGST|SGST|UTGST|IGST|CESS","rate":number,"amount":number}]}]}
Copy values exactly as printed (strings). Use null when a value is absent. Never compute or correct numbers."""

REVIEW_SYSTEM = """You are an adversarial invoice auditor reviewing another system's findings. The arithmetic was computed in code and is correct as
reported; do not redo it. Look for what the findings may have missed or over-stated: logical gaps, suspicious patterns, weak evidence,
claims of verification that are not justified. Return JSON only:
{"narrative": "3-5 sentence plain-language audit summary", "challenges": [{"challenge": str, "concern": str, "severity": "low|medium|high"}]}
"externalChecks" lists what other agents verified outside the document (GST registry API or cited AI web search); do not claim any
other external verification. At most 5 challenges."""


def extract_with_llm(llm, text: str, page: int) -> ParsedInvoice | None:
    data = llm.complete_json(system=EXTRACT_SYSTEM, user=text[:12000], max_tokens=2000).data
    if not data.get("isInvoice"):
        return None
    out = ParsedInvoice(page=page, text=text, method="llm-extraction")
    for name, raw in (data.get("fields") or {}).items():
        if raw in (None, ""):
            continue
        raw = str(raw)
        value: object = raw
        if name in {"grandTotal", "totalTax"}:
            value = money(raw)
            if value is None:
                continue
        elif name in {"sellerState", "buyerState", "placeOfSupply"}:
            value = normalize_state(raw) or raw.upper()
        out.fields[name] = Field(value, raw, page)
    for item in data.get("items") or []:
        net = money(str(item.get("netAmount"))) if item.get("netAmount") is not None else None
        out.items.append({
            "page": page, "description": item.get("description") or "", "quantity": float(item.get("quantity") or 1),
            "quantityStated": item.get("quantity") is not None,
            "unitPrice": float(money(str(item["unitPrice"]))) if item.get("unitPrice") is not None and money(str(item["unitPrice"])) is not None else None,
            "netAmount": float(net) if net is not None else None, "rawNet": str(item.get("netAmount") or ""),
            "total": float(money(str(item["total"]))) if item.get("total") is not None and money(str(item["total"])) is not None else None,
            "rawTotal": str(item.get("total") or ""),
            "taxes": [{"type": str(t.get("type") or "").upper(), "rate": float(Decimal(str(t["rate"]))) if t.get("rate") is not None else None,
                       "amount": float(Decimal(str(t["amount"]))) if t.get("amount") is not None else None, "raw": str(t.get("amount") or "")}
                      for t in item.get("taxes") or []],
        })
    return out if ("grandTotal" in out.fields or out.items) and "invoiceNumber" in out.fields else None


def visual_review(llm, docs, invoices) -> list[dict]:
    """Vision inspection hook. The configured clients are text-only, so no visual claims are made."""
    if not getattr(llm, "supports_vision", False):
        return []
    return []


def adversarial_review(llm, report: dict) -> dict | None:
    digest = {
        "decision": report["decision"], "combinedValue": report["combinedValue"],
        "invoices": [{"id": i["id"], "classification": i["classification"], "page": i["page"],
                      "fields": {k: v["value"] for k, v in i["fields"].items()}, "items": i["items"]} for i in report["invoices"]],
        "findings": [{"stage": f["stage"], "title": f["title"], "status": f["status"], "detail": f["detail"]} for f in report["findings"]],
        "challenges": report["adversarial"],
        "externalChecks": [{"check": c["check"], "level": c["level"]} for c in report.get("externalChecks", [])],
    }
    try:
        data = llm.complete_json(system=REVIEW_SYSTEM, user=json.dumps(digest, default=str)[:24000], max_tokens=1500).data
    except Exception as exc:  # advisory only; the deterministic report stands on its own
        return {"available": False, "error": str(exc)[:300]}
    challenges = [c for c in data.get("challenges") or [] if isinstance(c, dict) and c.get("challenge")][:5]
    return {"available": True, "model": getattr(llm, "model", "LLM"), "narrative": str(data.get("narrative") or "")[:1500],
            "challenges": challenges, "note": "Advisory model review. It cannot change deterministic results; external lookups are reported separately by the External Verification Agent."}
