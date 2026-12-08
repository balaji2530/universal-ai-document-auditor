"""External Verification Agent: checks invoice facts against sources outside the document.

Two layers, reported separately because they carry different weight:
  1. GST registry lookup (authoritative): a GSTIN verification API returning the
     registered legal name, status, state and dates. Configure GSTINCHECK_API_KEY
     (gstincheck.co.in) or a generic GST_VERIFY_URL template containing {gstin}.
  2. AI web verification (corroborative): an LLM with a web-search tool looks up
     the GSTIN, seller identity and HSN/SAC rate. A result counts only when it
     cites pages the search tool actually returned; otherwise it is downgraded to
     inconclusive. Comparisons against the invoice are done in code.
"""

from __future__ import annotations

import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from urllib.parse import urlparse

import httpx

from app.services.invoice_audit import gstin_checksum_ok, parse_date
from app.services.invoice_parser import normalize_state

CACHE_TTL = 24 * 3600
_cache: dict[tuple, tuple[float, object]] = {}
REGISTRY_CREDIT, AI_CREDIT = 1.0, 0.5
CORPORATE_WORDS = {"PRIVATE", "PVT", "LIMITED", "LTD", "LLP", "THE", "AND", "CO", "COMPANY", "M/S", "MS", "INDIA", "PROPRIETOR"}

WEB_SYSTEM = """You are the External Verification Agent of an Indian GST invoice audit. Use web search to check the facts below against
public sources (GST taxpayer-search mirrors, MCA / company registries, CBIC GST rate notifications and rate finders, official seller pages).
Never answer from memory: every non-INCONCLUSIVE result must cite the URLs of pages you actually found. If sources disagree or nothing is
found, answer INCONCLUSIVE. Return JSON only:
{"gstin": {"result": "CONFIRMED|MISMATCH|NOT_FOUND|INCONCLUSIVE", "legalName": str|null, "tradeName": str|null, "status": str|null,
           "state": str|null, "registrationDate": str|null, "detail": str, "sources": [{"url": str, "title": str}]},
 "sellerIdentity": {"result": "CONFIRMED|MISMATCH|NOT_FOUND|INCONCLUSIVE", "detail": str, "sources": [{"url": str, "title": str}]},
 "taxRate": {"result": "CONFIRMED|MISMATCH|INCONCLUSIVE", "officialRate": number|null, "detail": str, "sources": [{"url": str, "title": str}]}}
"gstin.result" = CONFIRMED when a source shows this GSTIN registered to the named seller; MISMATCH when it is registered to someone else
or is cancelled/suspended. "taxRate.officialRate" is the total GST rate in percent notified for the HSN/SAC code (IGST, or CGST+SGST combined)."""


def _cached(key: tuple, fn):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    value = fn()
    _cache[key] = (time.time(), value)
    return value


def clear_cache() -> None:
    _cache.clear()


# ---- layer 1: GST registry -------------------------------------------------------

def registry_config() -> dict | None:
    key = os.getenv("GSTINCHECK_API_KEY", "").strip()
    if key:
        return {"provider": "gstincheck.co.in", "url": "https://sheet.gstincheck.co.in/check/{key}/{gstin}", "key": key, "headers": {}}
    url = os.getenv("GST_VERIFY_URL", "").strip()
    if url and "{gstin}" in url:
        try:
            headers = json.loads(os.getenv("GST_VERIFY_HEADERS", "") or "{}")
        except ValueError:
            headers = {}
        return {"provider": os.getenv("GST_VERIFY_PROVIDER", urlparse(url).hostname or "GST API"), "url": url,
                "key": os.getenv("GST_VERIFY_API_KEY", "").strip(), "headers": headers}
    return None


def _find(data, *names):
    """First value under any of the given keys, searching nested dicts/lists."""
    wanted = {n.lower() for n in names}
    stack = [data]
    while stack:
        node = stack.pop(0)
        if isinstance(node, dict):
            for k, v in node.items():
                if k.lower() in wanted and v not in (None, "", [], {}):
                    return v
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return None


def _address_text(value) -> str:
    if isinstance(value, dict):
        return " ".join(_address_text(v) for v in value.values())
    if isinstance(value, list):
        return " ".join(_address_text(v) for v in value)
    return str(value or "")


def parse_registry_payload(payload: dict) -> dict:
    """Normalise GST taxpayer JSON (portal field names lgnm/tradeNam/sts/rgdt/cxdt/pradr and common aliases)."""
    if payload.get("flag") is False or payload.get("error") is True or payload.get("success") is False:
        return {"found": False, "error": str(payload.get("message") or payload.get("errorCode") or "lookup failed")[:200]}
    legal = _find(payload, "lgnm", "legalName", "legal_name", "legal_name_of_business", "legalNameOfBusiness")
    if not legal and not _find(payload, "sts", "status", "gstin_status", "gstinStatus"):
        return {"found": False, "error": "No taxpayer record in the response"}
    address = _find(payload, "pradr", "principalAddress", "address", "adr")
    state = _find(payload, "stcd", "state", "stateName", "state_name")
    return {
        "found": True,
        "legalName": str(legal) if legal else None,
        "tradeName": str(_find(payload, "tradeNam", "tradeName", "trade_name") or "") or None,
        "status": str(_find(payload, "sts", "status", "gstin_status", "gstinStatus") or "") or None,
        "registrationDate": str(_find(payload, "rgdt", "registrationDate", "registration_date", "dateOfRegistration") or "") or None,
        "cancellationDate": str(_find(payload, "cxdt", "cancellationDate", "cancellation_date") or "") or None,
        "taxpayerType": str(_find(payload, "dty", "taxpayerType", "taxpayer_type") or "") or None,
        "state": normalize_state(str(state)) if state else normalize_state(_address_text(address)),
    }


def lookup_registry(gstin: str, config: dict) -> dict:
    def call():
        url = config["url"].replace("{gstin}", gstin).replace("{key}", config.get("key", ""))
        try:
            response = httpx.get(url, headers=config.get("headers") or {}, timeout=20)
        except httpx.HTTPError as exc:
            return {"found": False, "error": f"Could not reach {config['provider']}: {exc}"[:200]}
        if response.status_code >= 400:
            return {"found": False, "error": f"{config['provider']} returned HTTP {response.status_code}"}
        try:
            return parse_registry_payload(response.json())
        except ValueError:
            return {"found": False, "error": f"{config['provider']} returned a non-JSON response"}
    result = _cached(("registry", config["provider"], gstin), call)
    if result.get("error"):  # don't keep transient failures
        _cache.pop(("registry", config["provider"], gstin), None)
    return result


# ---- helpers ------------------------------------------------------------------

def _tokens(name: str) -> set[str]:
    return {t for t in re.sub(r"[^A-Z0-9 ]", " ", (name or "").upper()).split() if t not in CORPORATE_WORDS and len(t) > 1}


def names_match(a: str | None, b: str | None) -> bool:
    ta, tb = _tokens(a or ""), _tokens(b or "")
    if not ta or not tb:
        return False
    return len(ta & tb) / min(len(ta), len(tb)) >= 0.75


def _registry_date(value: str | None):
    if not value:
        return None
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(value.strip()[:10], fmt)
        except ValueError:
            continue
    return None


def _host(url: str) -> str:
    host = (urlparse(url).hostname or url or "").lower()
    return host[4:] if host.startswith("www.") else host


def grounded_sources(claimed: list, retrieved: dict[str, str]) -> list[dict]:
    """Keep only cited sources that the search tool actually returned (exact URL or same site)."""
    seen_urls = {u.rstrip("/") for u in retrieved}
    seen_hosts = {_host(u) for u in retrieved} | {_host(t) for t in retrieved.values() if t and "." in t and " " not in t.strip()}
    kept = []
    for source in claimed or []:
        if not isinstance(source, dict) or not source.get("url"):
            continue
        url = str(source["url"])
        if url.rstrip("/") in seen_urls or _host(url) in seen_hosts:
            kept.append({"url": url, "title": str(source.get("title") or _host(url))[:160]})
    return kept[:5]


def _charged_rate(inv) -> Decimal | None:
    for item in inv.parsed.items:
        rates = [Decimal(str(t["rate"])) for t in item.get("taxes", []) if t.get("rate") is not None and t.get("type") != "CESS"]
        if rates:
            return sum(rates, Decimal("0")).normalize()
    return None


def _code(inv) -> str | None:
    return inv.value("hsn") or inv.value("sac") or next((i.get("hsn") for i in inv.parsed.items if i.get("hsn")), None)


# ---- layer 2: AI web verification ---------------------------------------------------

def web_verify(llm, inv) -> dict:
    facts = {
        "gstin": inv.value("sellerGstin"), "sellerName": inv.value("sellerName"), "sellerState": inv.value("sellerState"),
        "sellerPan": inv.value("sellerPan"), "sellerCin": inv.value("sellerCin"), "sellerAddress": inv.value("sellerAddress"),
        "hsnOrSac": _code(inv), "kind": "SAC (service)" if inv.value("sac") else "HSN (goods)",
        "description": "; ".join(i.get("description", "")[:120] for i in inv.parsed.items)[:300],
        "chargedTotalGstRate": float(_charged_rate(inv)) if _charged_rate(inv) is not None else None,
    }

    def call():
        result = llm.complete_json(system=WEB_SYSTEM, user="Facts printed on the invoice:\n" + json.dumps(facts, default=str), search_uses=6, max_tokens=2500)
        return {"data": result.data, "retrieved": result.retrieved, "searches": result.searches}
    return _cached(("web", getattr(llm, "model", ""), json.dumps(facts, sort_keys=True, default=str)), call)


# ---- orchestration ------------------------------------------------------------

def verify(report, invoices, llm=None, registry: dict | None = None, use_env: bool = True) -> dict:
    """Run both layers, add 'external' findings to the report and return the external-check summary."""
    registry = registry if registry is not None else (registry_config() if use_env else None)
    web_ok = bool(llm is not None and getattr(llm, "supports_web_search", False))
    sellers: dict[str, list] = {}
    for inv in invoices:
        if inv.value("sellerGstin") and gstin_checksum_ok(inv.value("sellerGstin")):
            sellers.setdefault(inv.value("sellerGstin"), []).append(inv)

    registry_results = {}
    web_results: dict[str, dict] = {}
    errors = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        reg_futures = {g: pool.submit(lookup_registry, g, registry) for g in sellers} if registry else {}
        web_futures = {inv.id: pool.submit(web_verify, llm, inv) for inv in invoices} if web_ok else {}
        for gstin, future in reg_futures.items():
            registry_results[gstin] = future.result()
        for inv_id, future in web_futures.items():
            try:
                web_results[inv_id] = future.result()
            except Exception as exc:  # noqa: BLE001 - one failed lookup must not sink the audit
                errors.append(f"AI web verification failed for {inv_id}: {str(exc)[:200]}")

    status_credit: dict[str, float] = {}
    name_credit: dict[str, float] = {}
    rate_credit: dict[str, float] = {}
    sources_used = 0

    for gstin, members in sellers.items():
        inv = members[0]
        ref = inv.ref("sellerGstin", "Seller GSTIN")
        reg = registry_results.get(gstin)
        if reg and reg.get("found"):
            method = f"GST registry API ({registry['provider']})"
            status = (reg.get("status") or "").strip()
            active = status.lower().startswith("active")
            f = report.add("external", "GSTIN registration status", "PASS" if active else "FAIL",
                           f"{gstin}: registry status “{status or 'unknown'}”" + (f", registered {reg['registrationDate']}" if reg.get("registrationDate") else "")
                           + (f", cancelled {reg['cancellationDate']}" if reg.get("cancellationDate") else "")
                           + (". The registration is active." if active else ". Invoices from an inactive/cancelled GSTIN cannot carry valid input tax credit."),
                           refs=[ref], method=method, invoice=inv.id)
            f["external"] = {"source": registry["provider"], "level": "registry", "record": reg}
            status_credit[gstin] = REGISTRY_CREDIT
            match = names_match(inv.value("sellerName"), reg.get("legalName")) or names_match(inv.value("sellerName"), reg.get("tradeName"))
            report.add("external", "Seller name vs GSTIN holder", "PASS" if match else "FAIL",
                       f"Invoice names the seller “{inv.value('sellerName')}”; the registry lists legal name “{reg.get('legalName') or '—'}”"
                       + (f", trade name “{reg['tradeName']}”" if reg.get("tradeName") else "")
                       + (". They match." if match else ". They do not match — the GSTIN may belong to a different business."),
                       refs=[inv.ref("sellerName", "Seller name"), ref], method=method, invoice=inv.id)
            name_credit[gstin] = REGISTRY_CREDIT
            if reg.get("state") and inv.value("sellerState"):
                same = reg["state"] == inv.value("sellerState")
                report.add("external", "Registered state vs invoice seller state", "PASS" if same else "FAIL",
                           f"Registry principal place of business: {reg['state']}; invoice seller state: {inv.value('sellerState')}.",
                           refs=[inv.ref("sellerState", "Seller state"), ref], method=method, invoice=inv.id)
            for member in members:
                invoice_date = parse_date(member.value("invoiceDate"))
                registered, cancelled = _registry_date(reg.get("registrationDate")), _registry_date(reg.get("cancellationDate"))
                if invoice_date and (registered or cancelled):
                    bad = (registered and invoice_date < registered) or (cancelled and invoice_date > cancelled)
                    report.add("external", "Invoice date within registration period", "FAIL" if bad else "PASS",
                               f"{member.label}: invoice dated {member.value('invoiceDate')}; registration {reg.get('registrationDate') or '—'}"
                               + (f" to {reg['cancellationDate']}" if reg.get("cancellationDate") else " onwards") + ".",
                               refs=[member.ref("invoiceDate", "Invoice date")], method=method, invoice=member.id)
            continue
        if reg and not reg.get("found"):
            report.add("external", "GSTIN registration status", "WARN" if "No taxpayer" in (reg.get("error") or "") else "NOT_VERIFIED",
                       f"{gstin}: registry lookup via {registry['provider']} did not return a record ({reg.get('error')}).",
                       refs=[ref], method=f"GST registry API ({registry['provider']})", invoice=inv.id)

        web = web_results.get(inv.id)
        if web:
            g = web["data"].get("gstin") or {}
            sources = grounded_sources(g.get("sources"), web["retrieved"])
            result = str(g.get("result") or "INCONCLUSIVE").upper()
            if result != "INCONCLUSIVE" and not sources:
                result = "INCONCLUSIVE"
                g["detail"] = "The model gave an answer without citing a page its search returned, so it was discarded. " + str(g.get("detail") or "")
            name_ok = names_match(inv.value("sellerName"), g.get("legalName")) or names_match(inv.value("sellerName"), g.get("tradeName"))
            if result == "CONFIRMED" and (g.get("legalName") or g.get("tradeName")) and not name_ok:
                result = "MISMATCH"
            web_status = (g.get("status") or "").lower()
            if result == "CONFIRMED" and web_status and not web_status.startswith("active"):
                result = "MISMATCH"
            status = {"CONFIRMED": "PASS", "MISMATCH": "WARN", "NOT_FOUND": "WARN"}.get(result, "NOT_VERIFIED")
            f = report.add("external", "GSTIN registration (AI web search)", status,
                           f"{gstin}: {result.replace('_', ' ').lower()} — " + str(g.get("detail") or "")[:500]
                           + (f" Public sources list legal name “{g.get('legalName')}”, status “{g.get('status') or '—'}”." if g.get("legalName") else "")
                           + " Web sources are corroboration, not the GST registry itself.",
                           refs=[ref], method=f"AI web search ({getattr(llm, 'model', 'LLM')})", confidence="medium", invoice=inv.id)
            f["sources"] = sources
            sources_used += len(sources)
            if result in {"CONFIRMED", "MISMATCH"}:
                status_credit[gstin] = AI_CREDIT
                name_credit[gstin] = AI_CREDIT
            ident = web["data"].get("sellerIdentity") or {}
            id_sources = grounded_sources(ident.get("sources"), web["retrieved"])
            id_result = str(ident.get("result") or "INCONCLUSIVE").upper() if id_sources else "INCONCLUSIVE"
            if ident:
                f = report.add("external", "Seller identity (AI web search)", {"CONFIRMED": "PASS", "MISMATCH": "WARN", "NOT_FOUND": "WARN"}.get(id_result, "NOT_VERIFIED"),
                               f"{inv.value('sellerName')}: {id_result.replace('_', ' ').lower()} — {str(ident.get('detail') or '')[:400]}",
                               refs=[inv.ref("sellerName", "Seller name")], method=f"AI web search ({getattr(llm, 'model', 'LLM')})", confidence="medium", invoice=inv.id)
                f["sources"] = id_sources
                sources_used += len(id_sources)

    if web_ok:
        for inv in invoices:
            web = web_results.get(inv.id)
            charged, code = _charged_rate(inv), _code(inv)
            if not web or charged is None or not code:
                continue
            rate = web["data"].get("taxRate") or {}
            sources = grounded_sources(rate.get("sources"), web["retrieved"])
            official = rate.get("officialRate")
            try:
                official = Decimal(str(official)).normalize() if official is not None else None
            except Exception:  # noqa: BLE001
                official = None
            if official is None or not sources:
                f = report.add("external", "HSN/SAC rate vs notified rate (AI web search)", "NOT_VERIFIED",
                               f"{inv.label}: could not establish the notified GST rate for {code} from retrieved sources. {str(rate.get('detail') or '')[:300]}",
                               refs=[inv.ref("hsn", "HSN") or inv.ref("sac", "SAC")], method=f"AI web search ({getattr(llm, 'model', 'LLM')})", confidence="low", invoice=inv.id)
            else:
                same = official == charged
                f = report.add("external", "HSN/SAC rate vs notified rate (AI web search)", "PASS" if same else "WARN",
                               f"{inv.label}: {code} charged at {charged:f}%; sources give {official:f}%." + ("" if same else " Rates can depend on price band or notification date; confirm on the CBIC rate schedule.")
                               + f" {str(rate.get('detail') or '')[:300]}",
                               refs=[inv.ref("hsn", "HSN") or inv.ref("sac", "SAC")], method=f"AI web search ({getattr(llm, 'model', 'LLM')})", confidence="medium", invoice=inv.id,
                               calculation=f"charged {charged:f}% vs notified {official:f}% (compared in code)")
                rate_credit[inv.id] = AI_CREDIT
            f["sources"] = sources
            sources_used += len(sources)

    for message in errors:
        report.add("external", "AI web verification error", "NOT_VERIFIED", message, method="AI web search", confidence="low")

    def level(credits: dict, keys) -> tuple[float, str]:
        keys = list(keys)
        if not keys:
            return 0.0, "none"
        values = [credits.get(k, 0.0) for k in keys]
        lvl = "registry" if all(v >= REGISTRY_CREDIT for v in values) else "ai-web" if any(v > 0 for v in values) else "none"
        return sum(values) / len(values), lvl

    status_c, status_lvl = level(status_credit, sellers)
    name_c, name_lvl = level(name_credit, sellers)
    rate_c, rate_lvl = level(rate_credit, [i.id for i in invoices if _charged_rate(i) is not None and _code(i)])
    how = {"registry": "GST registry API", "ai-web": "AI web search (corroboration)", "none": "not performed"}
    checks = [
        {"key": "gstStatus", "check": "GST registration status of each seller", "credit": status_c, "level": status_lvl, "detail": how[status_lvl]},
        {"key": "sellerName", "check": "Seller legal name matches GSTIN holder", "credit": name_c, "level": name_lvl, "detail": how[name_lvl]},
        {"key": "taxRate", "check": "HSN/SAC rate vs notified GST rate", "credit": rate_c, "level": rate_lvl, "detail": how[rate_lvl]},
        {"key": "payment", "check": "Payment settlement (bank / UPI record)", "credit": 0.0, "level": "none", "detail": "needs the bank or UPI statement"},
        {"key": "signature", "check": "Signer certificate / cryptographic signature", "credit": 0.0, "level": "none", "detail": "no embedded signature to validate"},
        {"key": "issuer", "check": "Issuer confirmation of the invoice (e-invoice IRN / GSTR-2B)", "credit": 0.0, "level": "none", "detail": "needs the buyer's GSTR-2B or issuer"},
    ]
    for check in checks:
        check["performed"] = check["credit"] > 0
    notes = []
    if not registry:
        notes.append("GST registry API not configured (set GSTINCHECK_API_KEY or GST_VERIFY_URL).")
    if llm is None:
        notes.append("AI model not configured, so AI web verification did not run.")
    elif not web_ok:
        notes.append(f"The configured model ({getattr(llm, 'model', 'LLM')}) has no web-search tool; choose Anthropic, Gemini or DeepSeek for AI web verification.")
    return {
        "checks": checks,
        "registry": {"configured": bool(registry), "provider": registry["provider"] if registry else None, "results": registry_results},
        "aiWeb": {"available": web_ok, "model": getattr(llm, "model", None) if web_ok else None,
                  "searches": sum(w.get("searches", 0) for w in web_results.values()), "sources": sources_used},
        "notes": notes + errors,
    }
