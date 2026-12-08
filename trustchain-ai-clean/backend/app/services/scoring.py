"""Deterministic verdict, confidence and trust-score rules.

The language model only proposes a verdict and cites sources. Whether that
verdict is accepted, and how confident the platform is, is decided here from
the retrieved sources, so the numbers are explainable and testable.
"""

from __future__ import annotations

from urllib.parse import urlsplit

TIER1_SUFFIXES = (".gov", ".edu", ".mil", ".int", ".gov.in", ".nic.in", ".ac.in", ".gov.uk", ".ac.uk", ".gov.au", ".edu.au")
TIER1_DOMAINS = {
    "who.int", "un.org", "worldbank.org", "imf.org", "oecd.org", "europa.eu", "nature.com", "science.org",
    "unesco.org", "unicef.org", "wto.org", "thelancet.com", "nejm.org", "nih.gov", "cdc.gov", "pubmed.ncbi.nlm.nih.gov", "arxiv.org", "sec.gov",
}
TIER2_DOMAINS = {
    "reuters.com", "apnews.com", "bbc.com", "bbc.co.uk", "nytimes.com", "theguardian.com", "wsj.com", "ft.com",
    "economist.com", "bloomberg.com", "npr.org", "thehindu.com", "indianexpress.com", "britannica.com",
    "wikipedia.org", "snopes.com", "factcheck.org", "politifact.com", "aljazeera.com", "washingtonpost.com",
}
WEIGHT = {1: 1.0, 2: 0.7, 3: 0.4}
PROVIDED_WEIGHT = 0.4  # user-supplied evidence is not independent corroboration
MAX_CONFIDENCE = 88


def domain_of(url: str) -> str:
    if url.startswith("provided:"):
        return url
    host = (urlsplit(url).hostname or url).lower()
    return host[4:] if host.startswith("www.") else host


def source_tier(domain: str) -> int:
    if any(domain == d or domain.endswith("." + d) for d in TIER1_DOMAINS) or domain.endswith(TIER1_SUFFIXES):
        return 1
    if any(domain == d or domain.endswith("." + d) for d in TIER2_DOMAINS):
        return 2
    return 3


def source_weight(domain: str) -> float:
    return PROVIDED_WEIGHT if domain.startswith("provided:") else WEIGHT[source_tier(domain)]


def _aligned(sources: list[dict], stance: str) -> dict[str, float]:
    weights: dict[str, float] = {}
    for source in sources:
        if source.get("stance") == stance:
            domain = source.get("domain") or domain_of(source["url"])
            weights[domain] = max(weights.get(domain, 0.0), source_weight(domain))
    return weights


def resolve_verdict(model_verdict: str, sources: list[dict], auditor_agrees: bool | None) -> str:
    """Return SUPPORTED / CONTRADICTED / MIXED / UNVERIFIABLE.

    Model memory alone never yields a verdict: SUPPORTED needs a retrieved
    supporting source, CONTRADICTED needs a retrieved contradicting source.
    """
    supports = _aligned(sources, "supports")
    contradicts = _aligned(sources, "contradicts")
    verdict = model_verdict
    if verdict == "SUPPORTED" and not supports:
        verdict = "UNVERIFIABLE"
    if verdict == "CONTRADICTED" and not contradicts:
        verdict = "UNVERIFIABLE"
    if verdict in {"SUPPORTED", "CONTRADICTED"}:
        # Independent evidence pointing the other way (e.g. found by the auditor) makes it contested.
        opposing = contradicts if verdict == "SUPPORTED" else supports
        if opposing and max(opposing.values()) >= WEIGHT[2]:
            verdict = "MIXED"
        elif auditor_agrees is False:
            verdict = "MIXED"
    if verdict == "MIXED" and not (supports and contradicts) and auditor_agrees is not False:
        verdict = "SUPPORTED" if supports else "CONTRADICTED" if contradicts else "UNVERIFIABLE"
    return verdict


def claim_confidence(verdict: str, sources: list[dict], auditor_agrees: bool | None) -> int:
    if verdict not in {"SUPPORTED", "CONTRADICTED", "MIXED"}:
        return 0
    if verdict == "MIXED":
        total = max(sum(_aligned(sources, "supports").values()), sum(_aligned(sources, "contradicts").values()))
        return min(45, round(min(1.0, total / 2.0) * MAX_CONFIDENCE))
    weights = _aligned(sources, "supports" if verdict == "SUPPORTED" else "contradicts")
    confidence = round(min(1.0, sum(weights.values()) / 2.0) * MAX_CONFIDENCE)
    if weights and all(domain.startswith("provided:") for domain in weights):
        confidence = min(confidence, 40)
    if auditor_agrees is None:
        confidence = min(confidence, 60)
    return confidence


STATUS_FOR_VERDICT = {
    "SUPPORTED": "VERIFIED",
    "CONTRADICTED": "CONTRADICTED",
    "MIXED": "MIXED",
    "UNVERIFIABLE": "UNVERIFIED",
    "NOT_CHECKABLE": "UNVERIFIED",
}


def claim_points(status: str, confidence: int) -> int:
    return {"VERIFIED": confidence, "CONTRADICTED": 100 - confidence, "MIXED": 50}.get(status, 35)


def investigation_outcome(claims: list[dict], findings: list[dict] | None = None) -> dict:
    """claims: dicts with id, status, confidence, result. Returns score, decision, reason, per-claim points."""
    scored = [c for c in claims if c.get("result") != "NOT_CHECKABLE"]
    counts = {s: sum(1 for c in scored if c["status"] == s) for s in ("VERIFIED", "CONTRADICTED", "MIXED", "UNVERIFIED")}
    rows = [{"id": c["id"], "points": claim_points(c["status"], c["confidence"])} for c in scored]
    score = round(sum(r["points"] for r in rows) / len(rows)) if rows else 0
    high_findings = [f for f in (findings or []) if f.get("severity") == "high"]
    strong_contradiction = any(c["status"] == "CONTRADICTED" and c["confidence"] >= 50 for c in scored)
    if not scored or counts["UNVERIFIED"] == len(scored):
        decision, reason = "INSUFFICIENT_EVIDENCE", "No checkable claim could be confirmed or refuted from retrievable sources."
    elif strong_contradiction:
        decision, reason = "HIGH_RISK", "At least one claim is contradicted by independent sources with meaningful confidence."
    elif counts["VERIFIED"] / len(scored) >= 0.7 and not counts["MIXED"] and not counts["CONTRADICTED"] and not high_findings:
        decision, reason = "SUPPORTED", "At least 70% of checkable claims are supported by retrieved sources and none are contested."
    else:
        decision, reason = "NEEDS_REVIEW", "Claims are mixed, partly unverified, contested, or the file raised integrity findings."
    return {"score": score, "decision": decision, "reason": reason, "counts": counts, "claims": rows,
            "checkable": len(scored), "skipped": len(claims) - len(scored)}
