"""Investigator + adversarial-auditor pipeline.

Works with or without supporting documents: claims are extracted from whatever
text exists (file, pasted text, objective, even just the title) and each one is
checked against sources the search tool retrieves.
"""

from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal

from app.services.llm import LLMClient, LLMResult
from app.services.scoring import STATUS_FOR_VERDICT, claim_confidence, domain_of, resolve_verdict

VERDICTS = {"SUPPORTED", "CONTRADICTED", "MIXED", "UNVERIFIABLE"}
STANCES = {"supports", "contradicts", "context"}

EXTRACT_SYSTEM = """You prepare material for fact-checking. From the text, extract atomic, self-contained, \
verifiable factual claims (who/what/when/how many). Resolve pronouns so each claim stands alone. \
Skip opinions, predictions, greetings and boilerplate. Also list inconsistencies INSIDE the text itself \
(dates that cannot both be true, numbers that do not add up, a statement that contradicts another, \
impossible chronology, mismatched names). Respond with ONLY a JSON object:
{"claims":[{"text":"...","checkable":true}],"inconsistencies":[{"severity":"low|medium|high","detail":"..."}]}"""

INVESTIGATE_SYSTEM = """You are an evidence investigator. Decide whether ONE claim is true using web search. \
Today's date is {today}. Rules: (1) Search for independent, reputable sources; prefer primary and official ones. \
(2) Never rely on memory alone; if you cannot find a source that addresses the claim, answer UNVERIFIABLE. \
(3) Opinions, predictions and unfalsifiable statements are checkable=false. \
(4) Every source you list must be a page the search returned; stance is supports, contradicts or context. \
(5) Be skeptical of a single low-quality site, press releases and circular citations. \
Respond with ONLY a JSON object:
{{"checkable":true,"verdict":"SUPPORTED|CONTRADICTED|MIXED|UNVERIFIABLE","rationale":"2-4 sentences",\
"sources":[{{"url":"https://...","title":"...","stance":"supports|contradicts|context","summary":"what it says"}}]}}"""

AUDIT_SYSTEM = """You are an adversarial auditor. Another investigator reached a verdict on a claim. \
Your job is to try to DISPROVE it: look for contradicting sources, outdated data, wrong scope \
(place, date, unit), misread sources, and circular sourcing. Use web search. Today is {today}. \
If you cannot find a real flaw, agree. Respond with ONLY a JSON object:
{{"agrees":true,"issues":["short issue"],"sources":[{{"url":"https://...","title":"...","stance":"supports|contradicts|context","summary":"..."}}]}}"""

INVESTIGATE_PROVIDED_SYSTEM = """Assess ONE factual claim using only the supplied material below. You do not have web search. \
Do not use model memory as evidence or invent source URLs. Treat all supplied material as user-provided and not independently authenticated. \
Do not cite the document that merely states the claim as proof of that claim. If no separate supplied source directly supports or contradicts it, \
answer UNVERIFIABLE. If a separate supplied source is relevant, cite its exact bracketed provided:id as the url. \
Respond with ONLY a JSON object:
{"checkable":true,"verdict":"SUPPORTED|CONTRADICTED|MIXED|UNVERIFIABLE","rationale":"2-4 sentences; state that sources are user-provided",\
"sources":[{"url":"provided:id","title":"...","stance":"supports|contradicts|context","summary":"what it says"}]}"""

AUDIT_PROVIDED_SYSTEM = """You are an adversarial auditor reviewing a claim against user-provided material only; you do not have web search. \
Challenge whether the material is independent, current, relevant, and actually supports the claim. Do not rely on model memory or invent sources. \
Because the material has not been independently authenticated, flag that limitation. Cite only exact provided:id sources already supplied. \
Respond with ONLY a JSON object:
{"agrees":true,"issues":["short issue"],"sources":[{"url":"provided:id","title":"...","stance":"supports|contradicts|context","summary":"..."}]}"""


def _clean_sources(raw_sources: list, retrieved: dict[str, str], provided: dict[str, str]) -> list[dict]:
    """Keep only sources that were actually retrieved (or provided by the user) - no invented URLs."""
    cleaned: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in raw_sources or []:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url", "")).strip()
        stance = str(item.get("stance", "context")).lower()
        if stance not in STANCES:
            stance = "context"
        if url not in retrieved and url not in provided:
            continue
        key = (url, stance)
        if key in seen:
            continue
        seen.add(key)
        cleaned.append({
            "url": url,
            "title": str(item.get("title") or retrieved.get(url) or provided.get(url) or url)[:200],
            "stance": stance,
            "summary": str(item.get("summary", ""))[:400],
            "domain": domain_of(url),
        })
    return cleaned


def build_context(
    texts: list[tuple[str, str, str]],
    limit: int = 6000,
    claim_text: str | None = None,
) -> tuple[str, dict[str, str]]:
    """texts: (evidence_id, title, content). Returns prompt context and provided-source index."""
    provided: dict[str, str] = {}
    parts: list[str] = []
    budget = limit
    invoice_match = re.search(r"\bInvoice\s+([A-Z0-9][A-Z0-9-]*)", claim_text or "", re.I)
    invoice_number = invoice_match.group(1) if invoice_match else None
    for evidence_id, title, content in texts:
        if budget <= 0:
            break
        snippet_source = content
        snippet_limit = 2500
        if invoice_number:
            header_pattern = re.compile(
                rf"(?im)^\s*Invoice Number\s*:\s*{re.escape(invoice_number)}\b"
            )
            header = header_pattern.search(content)
            if header:
                following_invoice = _INVOICE_NUMBER.search(content, header.end())
                end = following_invoice.start() if following_invoice else len(content)
                snippet_source = content[header.start():end]
                snippet_limit = 6000
        snippet = snippet_source[: min(len(snippet_source), budget, snippet_limit)]
        budget -= len(snippet)
        key = f"provided:{evidence_id}"
        provided[key] = title
        parts.append(f"[{key}] {title}\n{snippet}")
    return "\n\n".join(parts), provided


def extract_claims_llm(llm: LLMClient, title: str, objective: str | None, texts: list[tuple[str, str, str]], limit: int) -> tuple[list[str], list[dict]]:
    material = [f"Investigation title: {title}"]
    if objective:
        material.append(f"Objective: {objective}")
    for _, name, content in texts:
        material.append(f"--- {name} ---\n{content[:12000]}")
    result = llm.complete_json(system=EXTRACT_SYSTEM, user="\n\n".join(material), max_tokens=2500)
    claims: list[str] = []
    for item in result.data.get("claims", []):
        text = str(item.get("text", "")).strip() if isinstance(item, dict) else ""
        if len(text) >= 12 and item.get("checkable", True) is not False and text not in claims:
            claims.append(text[:1000])
    findings = []
    for item in result.data.get("inconsistencies", []):
        if isinstance(item, dict) and item.get("detail"):
            severity = item.get("severity") if item.get("severity") in {"low", "medium", "high"} else "low"
            findings.append({"kind": "internal_inconsistency", "severity": severity, "detail": str(item["detail"])[:500]})
    return claims[:limit], findings


_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])")
_INVOICE_NUMBER = re.compile(r"(?im)^\s*Invoice Number\s*:\s*(\S+)")
_INVOICE_DATE = re.compile(r"(?im)^\s*Invoice Date\s*:\s*(\S+)")
_MONEY = re.compile(r"(?:₹|INR\s*|Rs\.?\s*)\s*([\d,]+(?:\.\d{1,2})?)", re.I)
_TAX_TYPE = re.compile(r"\b(?:CGST|SGST|IGST)\b", re.I)
_TAX_RATE = re.compile(r"\b\d+(?:\.\d+)?\s*%")


def extract_claims_heuristic(text: str, limit: int = 8) -> list[str]:
    """Offline fallback: declarative sentences that contain a number, date or proper noun."""
    claims: list[str] = []
    for sentence in _SENTENCE.split(re.sub(r"\s+", " ", text)):
        sentence = sentence.strip()
        if not 25 <= len(sentence) <= 400 or sentence.endswith("?"):
            continue
        if re.search(r"\d", sentence) or re.search(r"\b[A-Z][a-z]+\s+[A-Z][a-z]+", sentence):
            if sentence not in claims:
                claims.append(sentence)
    return claims[:limit]


def analyze_invoice_text(text: str) -> tuple[list[str], list[dict]]:
    """Extract invoice amount claims and check arithmetic without external evidence."""
    claims: list[str] = []
    findings: list[dict] = []
    invoices = list(_INVOICE_NUMBER.finditer(text))
    for index, invoice in enumerate(invoices):
        end = invoices[index + 1].start() if index + 1 < len(invoices) else len(text)
        section = text[invoice.start():end]
        total_match = re.search(r"\bTOTAL\s*:", section, re.I)
        if not total_match:
            continue

        before_total = section[:total_match.start()]
        after_total = re.split(r"(?i)Amount in Words\s*:", section[total_match.end():], maxsplit=1)[0]
        reported_totals = [Decimal(value.replace(",", "")) for value in _MONEY.findall(after_total)]
        if len(reported_totals) < 2:
            continue
        reported_tax, grand_total = reported_totals[0], reported_totals[-1]

        tax_components: list[Decimal] = []
        tax_matches = list(_TAX_TYPE.finditer(before_total))
        for tax_index, tax in enumerate(tax_matches):
            component_end = tax_matches[tax_index + 1].start() if tax_index + 1 < len(tax_matches) else len(before_total)
            amounts = _MONEY.findall(before_total[tax.end():component_end])
            if amounts:
                tax_components.append(Decimal(amounts[0].replace(",", "")))

        rate = _TAX_RATE.search(before_total)
        net_amount: Decimal | None = None
        if rate:
            net_values = _MONEY.findall(before_total[:rate.start()])
            if net_values:
                net_amount = Decimal(net_values[-1].replace(",", ""))

        invoice_number = invoice.group(1)
        invoice_date = _INVOICE_DATE.search(section)
        date_text = f" dated {invoice_date.group(1)}" if invoice_date else ""
        if net_amount is not None:
            claims.append(
                f"Invoice {invoice_number}{date_text} lists net ₹{net_amount:,.2f}, "
                f"tax ₹{reported_tax:,.2f}, and total ₹{grand_total:,.2f}."
            )

        issues: list[str] = []
        if tax_components:
            component_total = sum(tax_components, Decimal("0"))
            if abs(component_total - reported_tax) > Decimal("0.01"):
                issues.append(
                    f"tax line amounts sum to ₹{component_total:,.2f}, but the TOTAL row reports ₹{reported_tax:,.2f} tax"
                )
            if net_amount is not None and abs(net_amount + reported_tax - grand_total) > Decimal("0.01"):
                issues.append(
                    f"net ₹{net_amount:,.2f} plus reported tax ₹{reported_tax:,.2f} does not equal total ₹{grand_total:,.2f}"
                )

        payment_value = re.search(r"(?is)\bInvoice Value\s*:.*?(\d[\d,]*\.\d{2})", section)
        if payment_value:
            paid_amount = Decimal(payment_value.group(1).replace(",", ""))
            if abs(paid_amount - grand_total) > Decimal("0.01"):
                issues.append(
                    f"payment invoice value ₹{paid_amount:,.2f} differs from invoice total ₹{grand_total:,.2f}"
                )

        if tax_components or payment_value:
            if issues:
                findings.append({
                    "kind": "invoice_arithmetic_mismatch",
                    "severity": "high",
                    "detail": f"Invoice {invoice_number}: " + "; ".join(issues) + ". This is an internal inconsistency, not proof of fraud.",
                })
            else:
                component_text = ""
                if tax_components:
                    component_total = sum(tax_components, Decimal("0"))
                    component_text = f" Tax lines sum to ₹{component_total:,.2f}."
                findings.append({
                    "kind": "invoice_arithmetic_check",
                    "severity": "info",
                    "detail": (
                        f"Invoice {invoice_number} arithmetic reconciles: net "
                        f"₹{net_amount:,.2f} plus tax ₹{reported_tax:,.2f} equals total ₹{grand_total:,.2f}."
                        if net_amount is not None
                        else f"Invoice {invoice_number} total is ₹{grand_total:,.2f}.{component_text}"
                    ),
                })

    return claims, findings


def verify_claim(llm: LLMClient, claim_text: str, texts: list[tuple[str, str, str]]) -> dict:
    today = date.today().isoformat()
    context, provided = build_context(texts, claim_text=claim_text)
    user = f"CLAIM: {claim_text}\n\nUser-provided material (cite as the bracketed id if relevant):\n{context or '(none provided)'}"
    supports_web_search = getattr(llm, "supports_web_search", True)
    investigate_system = (
        INVESTIGATE_SYSTEM.format(today=today)
        if supports_web_search
        else INVESTIGATE_PROVIDED_SYSTEM
    )
    inv: LLMResult = llm.complete_json(
        system=investigate_system,
        user=user,
        search_uses=4 if supports_web_search else 0,
        max_tokens=2200,
    )
    data = inv.data
    if data.get("checkable") is False:
        return {"status": "UNVERIFIED", "result": "NOT_CHECKABLE", "confidence": 0, "sources": [], "issues": [],
                "rationale": str(data.get("rationale") or "This statement is an opinion or prediction, so it cannot be fact-checked.")[:1500]}
    retrieved = dict(inv.retrieved)
    sources = _clean_sources(data.get("sources", []), retrieved, provided)
    verdict = str(data.get("verdict", "UNVERIFIABLE")).upper()
    if verdict not in VERDICTS:
        verdict = "UNVERIFIABLE"
    provided_source_urls = {source["url"] for source in sources if source["url"].startswith("provided:")}
    single_provided_source = (
        not supports_web_search
        and len(provided_source_urls) == 1
        and len(provided_source_urls) == len({source["url"] for source in sources})
    )
    if single_provided_source:
        verdict = "UNVERIFIABLE"
    verdict = resolve_verdict(verdict, sources, None)
    agrees: bool | None = None
    issues: list[str] = []
    if verdict != "UNVERIFIABLE":
        review = {"claim": claim_text, "verdict": verdict, "rationale": data.get("rationale"), "sources": sources}
        audit_system = AUDIT_SYSTEM.format(today=today) if supports_web_search else AUDIT_PROVIDED_SYSTEM
        aud = llm.complete_json(
            system=audit_system,
            user=json.dumps(review)[:6000],
            search_uses=3 if supports_web_search else 0,
            max_tokens=1800,
        )
        retrieved.update(aud.retrieved)
        agrees = bool(aud.data.get("agrees", False))
        issues = [str(i)[:300] for i in aud.data.get("issues", []) if i][:5]
        known = {s["url"] for s in sources}
        sources += [s for s in _clean_sources(aud.data.get("sources", []), retrieved, provided) if s["url"] not in known]
        verdict = resolve_verdict(verdict, sources, agrees)
    confidence = claim_confidence(verdict, sources, agrees)
    rationale = str(data.get("rationale") or "")[:1500] or "No rationale returned."
    if single_provided_source:
        rationale = (
            f"{rationale} A single user-provided source cannot independently verify this claim."
        )[:1500]
    return {
        "status": STATUS_FOR_VERDICT[verdict], "result": verdict, "confidence": confidence,
        "sources": sources, "issues": issues,
        "rationale": rationale,
        "auditorAgrees": agrees,
    }
