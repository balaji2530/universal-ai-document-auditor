"""Runs a full audit of one investigation (extract -> investigate -> audit -> score)."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit_ledger import record_event
from app.config import get_settings
from app.database import SessionLocal
from app.models import Claim, Evidence, Investigation, TrustPassport
from app.services import external_verification, invoice_agents
from app.services.auditor import analyze_invoice_text, extract_claims_heuristic, extract_claims_llm, verify_claim
from app.services.documents import read_upload
from app.services.invoice_audit import Doc, build_invoice_report
from app.services.llm import LLMClient, LLMError
from app.services.scoring import investigation_outcome


def load_findings(investigation: Investigation) -> list[dict]:
    try:
        return json.loads(investigation.findings or "[]")
    except ValueError:
        return []


def claim_rows(claims: list[Claim]) -> list[dict]:
    return [{"id": c.id, "status": c.status, "confidence": c.confidence, "result": c.result} for c in claims]


def _texts(db: Session, investigation_id: str) -> list[tuple[str, str, str]]:
    rows = db.scalars(select(Evidence).where(Evidence.investigation_id == investigation_id).order_by(Evidence.created_at)).all()
    return [(e.id, e.title, e.content) for e in rows]


def _add_findings(investigation: Investigation, new: list[dict]) -> None:
    current = load_findings(investigation)
    known = {(f["kind"], f["detail"]) for f in current}
    current += [f for f in new if (f["kind"], f["detail"]) not in known]
    investigation.findings = json.dumps(current)


def _docs(db: Session, investigation_id: str) -> list[Doc]:
    rows = db.scalars(select(Evidence).where(Evidence.investigation_id == investigation_id).order_by(Evidence.created_at)).all()
    docs = []
    for item in rows:
        try:
            pages = json.loads(item.pages_json) if item.pages_json else None
        except ValueError:
            pages = None
        docs.append(Doc(item.id, item.title, item.file_ext, read_upload(item.file_path), pages or [{"text": item.content, "ocr": None}]))
    return docs


def refresh_invoice_report(db: Session, investigation: Investigation, llm: LLMClient | None) -> dict | None:
    """Run the multi-agent invoice audit over all evidence and store the report on the investigation."""
    report = build_invoice_report(_docs(db, investigation.id), llm, invoice_agents if llm is not None else None, external=external_verification.verify)
    investigation.invoice_report = json.dumps(report or {"auditStatus": "NO_INVOICE"})
    return report


def _apply_invoice_checks(claims: list[Claim], report: dict) -> None:
    """Claims that restate an invoice's figures are settled by the deterministic recalculation, not the model."""
    by_number = {str(inv["fields"].get("invoiceNumber", {}).get("value")): inv for inv in report["invoices"]}
    for claim in claims:
        number = claim.text.split(" ")[1] if claim.text.startswith("Invoice ") else None
        inv = by_number.get(number or "")
        if not inv:
            continue
        checks = [f for f in report["findings"] if f["stage"] == "financial" and f["invoice"] == inv["id"]]
        if not checks:
            continue
        failed = [f for f in checks if f["status"] == "FAIL"]
        claim.status = "CONTRADICTED" if failed else "VERIFIED"
        claim.result = "ARITHMETIC_MISMATCH" if failed else "ARITHMETIC_CONSISTENT"
        claim.confidence = 95
        claim.rationale = (f"Recomputed in Python from page {inv['page']} of {inv['document']}: "
                           + "; ".join(f"{f['title']}: {f['calculation'] or f['detail']} ({f['status']})" for f in checks[:6])
                           + ". This confirms the document's internal arithmetic only, not that the invoice was genuinely issued.")[:1500]
        claim.sources = json.dumps([{"title": f"{inv['document']} – page {inv['page']}", "url": f"provided:{inv['evidenceId']}#page={inv['page']}", "stance": "supports" if not failed else "refutes",
                                     "tier": "provided", "excerpt": f"Invoice {number} total {inv['fields'].get('grandTotal', {}).get('raw', '')}"}])
        claim.issues = json.dumps([f["detail"] for f in failed])
        claim.checked_at = datetime.now(timezone.utc)


def extract_for_investigation(db: Session, investigation: Investigation, llm: LLMClient | None) -> int:
    """Create claims from whatever text exists. Returns the number added."""
    limit = get_settings().max_claims_per_audit
    texts = _texts(db, investigation.id)
    existing = {c.text for c in db.scalars(select(Claim).where(Claim.investigation_id == investigation.id))}
    invoice_claims, invoice_findings = analyze_invoice_text("\n".join(text for _, _, text in texts))
    _add_findings(investigation, invoice_findings)
    if llm is not None:
        candidates, findings = extract_claims_llm(llm, investigation.title, investigation.summary, texts, limit)
        candidates = list(dict.fromkeys([*invoice_claims, *candidates]))[:limit]
        _add_findings(investigation, findings)
    else:
        blob = "\n".join([investigation.title, investigation.summary or "", *[t[2] for t in texts]])
        candidates = invoice_claims or extract_claims_heuristic(blob, limit)
    added = 0
    for text in candidates:
        if text not in existing and len(existing) + added < limit * 2:
            db.add(Claim(investigation_id=investigation.id, text=text, status="UNVERIFIED", confidence=0))
            added += 1
    return added


def run_audit(investigation_id: str, llm: LLMClient | None) -> dict:
    """Execute an audit with its own DB session; safe to run in a background thread."""
    with SessionLocal() as db:
        investigation = db.get(Investigation, investigation_id)
        if investigation is None:
            raise ValueError("Investigation not found")
        mode = "ai" if llm is not None else "offline"
        investigation.status = "auditing"
        investigation.audit_mode = mode
        db.commit()
        record_event(db, investigation_id, "AUDIT_STARTED", f"Audit started in {mode} mode")
        report = None
        try:
            if not db.scalars(select(Claim).where(Claim.investigation_id == investigation_id)).first():
                added = extract_for_investigation(db, investigation, llm)
                db.commit()
                record_event(db, investigation_id, "CLAIMS_EXTRACTED", f"Extracted {added} checkable claims from the available material")
            claims = db.scalars(select(Claim).where(Claim.investigation_id == investigation_id).order_by(Claim.id)).all()
            texts = _texts(db, investigation_id)
            todo = claims[: get_settings().max_claims_per_audit]

            if llm is not None and todo:
                def work(claim: Claim) -> tuple[str, dict | None, str | None]:
                    try:
                        return claim.id, verify_claim(llm, claim.text, texts), None
                    except LLMError as exc:
                        return claim.id, None, str(exc)

                with ThreadPoolExecutor(max_workers=get_settings().audit_workers) as pool:
                    for claim_id, result, error in pool.map(work, todo):
                        claim = db.get(Claim, claim_id)
                        if result is None:
                            claim.rationale = f"Model check failed: {error}"[:1500]
                            db.commit()
                            record_event(db, investigation_id, "CLAIM_CHECK_FAILED", f"{claim.text[:120]}: {error}"[:1900])
                            continue
                        claim.status, claim.result, claim.confidence = result["status"], result["result"], result["confidence"]
                        claim.rationale = result["rationale"]
                        claim.sources = json.dumps(result["sources"])
                        claim.issues = json.dumps(result["issues"])
                        claim.checked_at = datetime.now(timezone.utc)
                        db.commit()
                        record_event(db, investigation_id, "CLAIM_CHECKED",
                                     f"{result['result']} ({result['confidence']}%) with {len(result['sources'])} sources: {claim.text[:140]}")
                db.expire_all()
                claims = db.scalars(select(Claim).where(Claim.investigation_id == investigation_id)).all()
                investigation = db.get(Investigation, investigation_id)
            else:
                for claim in claims:  # offline: abstain, never invent a verdict
                    claim.status, claim.result, claim.confidence = "UNVERIFIED", "UNVERIFIABLE", 0
                    claim.rationale = f"AI auditing is not configured (no {get_settings().api_key_env_var}), so this claim was not checked."

            record_event(db, investigation_id, "INVOICE_AUDIT_STARTED", "Document intelligence, financial, GST, authenticity, cross-document and adversarial agents")
            try:
                report = refresh_invoice_report(db, investigation, llm)
            except LLMError as exc:
                record_event(db, investigation_id, "INVOICE_AI_REVIEW_FAILED", f"LLM agents unavailable, deterministic audit only: {exc}"[:1900])
                report = refresh_invoice_report(db, investigation, None)
            if report:
                _apply_invoice_checks(claims, report)
                db.commit()
                record_event(db, investigation_id, "INVOICE_AUDIT_COMPLETED",
                             f"{report['documentsIdentified']} invoice(s), combined value ₹{report['combinedValue']:,.2f}; "
                             f"{report['decision']}; {sum(f['status'] == 'FAIL' for f in report['findings'])} failed checks, "
                             f"{sum(f['status'] == 'WARN' for f in report['findings'])} warnings")

            outcome = investigation_outcome(claim_rows(claims), load_findings(investigation))
            if llm is not None and not any(c.checked_at for c in claims) and claims:
                outcome["decision"], outcome["reason"] = "INSUFFICIENT_EVIDENCE", "Every claim check failed; see the audit trail."
            if report:
                outcome.update(score=report["trustIndex"]["score"], decision=report["decision"], reason=report["decisionReason"],
                               dimensions={s["key"]: s["score"] for s in report["scores"]}, invoiceAudit=True)
            investigation.decision = outcome["decision"]
            investigation.status = "completed" if outcome["decision"] in {"SUPPORTED", "INTERNALLY_CONSISTENT"} else "needs_review"
            db.add(TrustPassport(investigation_id=investigation_id, score=outcome["score"], verdict=outcome["decision"],
                                 breakdown=json.dumps(outcome)))
            db.commit()
            record_event(db, investigation_id, "INVESTIGATION_EVALUATED",
                         f"Verdict {outcome['decision']}, trust score {outcome['score']}. {outcome['reason']}")
            return outcome
        except Exception as exc:
            db.rollback()
            investigation = db.get(Investigation, investigation_id)
            investigation.status = "failed"
            db.commit()
            record_event(db, investigation_id, "AUDIT_FAILED", str(exc)[:1900])
            raise
