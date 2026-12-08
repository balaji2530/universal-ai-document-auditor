from app.services.scoring import claim_confidence, investigation_outcome, resolve_verdict, source_tier

def src(url, stance):
    from app.services.scoring import domain_of
    return {"url": url, "stance": stance, "domain": domain_of(url)}

def test_memory_alone_never_yields_verdict():
    assert resolve_verdict("SUPPORTED", [], None) == "UNVERIFIABLE"
    assert resolve_verdict("CONTRADICTED", [src("https://a.com/x", "supports")], True) == "UNVERIFIABLE"

def test_opposing_quality_source_makes_claim_mixed():
    sources = [src("https://who.int/a", "supports"), src("https://reuters.com/b", "contradicts")]
    assert resolve_verdict("SUPPORTED", sources, True) == "MIXED"

def test_auditor_disagreement_downgrades():
    assert resolve_verdict("SUPPORTED", [src("https://who.int/a", "supports")], False) == "MIXED"
    assert claim_confidence("SUPPORTED", [src("https://who.int/a", "supports")], False) <= 60

def test_confidence_scales_with_independent_quality_sources():
    one = claim_confidence("SUPPORTED", [src("https://blog.example.com/a", "supports")], True)
    two = claim_confidence("SUPPORTED", [src("https://who.int/a", "supports"), src("https://nih.gov/b", "supports")], True)
    same_domain = claim_confidence("SUPPORTED", [src("https://who.int/a", "supports"), src("https://who.int/b", "supports")], True)
    assert one < same_domain < two <= 88

def test_provided_only_evidence_is_capped():
    assert claim_confidence("SUPPORTED", [src("provided:abc", "supports")], True) <= 40

def test_tiers():
    assert source_tier("data.gov.in") == 1 and source_tier("reuters.com") == 2 and source_tier("random.blog") == 3

def test_outcomes():
    c = lambda i, s, conf, r=None: {"id": i, "status": s, "confidence": conf, "result": r}
    assert investigation_outcome([])["decision"] == "INSUFFICIENT_EVIDENCE"
    assert investigation_outcome([c("1", "UNVERIFIED", 0)])["decision"] == "INSUFFICIENT_EVIDENCE"
    assert investigation_outcome([c("1", "VERIFIED", 80), c("2", "VERIFIED", 70)])["decision"] == "SUPPORTED"
    assert investigation_outcome([c("1", "VERIFIED", 80), c("2", "CONTRADICTED", 85)])["decision"] == "HIGH_RISK"
    assert investigation_outcome([c("1", "VERIFIED", 80), c("2", "UNVERIFIED", 0)])["decision"] == "NEEDS_REVIEW"
    skipped = investigation_outcome([c("1", "VERIFIED", 80), c("2", "UNVERIFIED", 0, "NOT_CHECKABLE")])
    assert skipped["decision"] == "SUPPORTED" and skipped["skipped"] == 1
    assert investigation_outcome([c("1", "VERIFIED", 80)], [{"severity": "high"}])["decision"] == "NEEDS_REVIEW"
