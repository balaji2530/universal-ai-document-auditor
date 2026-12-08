import json
from pathlib import PurePath

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Response, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit_ledger import append_event, record_event
from app.config import get_settings
from app.database import get_db
from app.models import AuditEvent, AuditLedgerEntry, Claim, Evidence, Investigation, TrustPassport
from app.schemas import (
    AuditResponse,
    ClaimCreate,
    ClaimResponse,
    EvidenceCreate,
    EvidenceResponse,
    InvestigationCreate,
    InvestigationResponse,
    PassportResponse,
    SimulationRequest,
)
from app.services.documents import extract_pages, read_upload, render_page, save_upload
from app.services.forensics import file_signals
from app.services.llm import LLMError, get_llm
from app.services.pdf import build_passport_pdf, loads
from app.services.runner import _add_findings, claim_rows, extract_for_investigation, load_findings, refresh_invoice_report, run_audit
from app.services.scoring import investigation_outcome

router = APIRouter(prefix="/api/investigations", tags=["investigations"])
MAX_UPLOAD_BYTES = 12 * 1024 * 1024
MAX_EXTRACTED_CHARS = 60000
ALLOWED_TYPES = {".pdf", ".docx", ".txt", ".png", ".jpg", ".jpeg"}
RENDERABLE = {".pdf", ".png", ".jpg", ".jpeg"}


def get_investigation(db: Session, investigation_id: str) -> Investigation:
    investigation = db.get(Investigation, investigation_id)
    if not investigation:
        raise HTTPException(status_code=404, detail="Investigation not found")
    return investigation


def investigation_out(investigation: Investigation, claim_count: int) -> InvestigationResponse:
    return InvestigationResponse(
        id=investigation.id, title=investigation.title, status=investigation.status, decision=investigation.decision,
        createdAt=investigation.created_at, claimCount=claim_count, summary=investigation.summary,
        findings=load_findings(investigation), auditMode=investigation.audit_mode,
        hasInvoiceReport=bool(investigation.invoice_report),
    )


def claim_out(claim: Claim) -> ClaimResponse:
    return ClaimResponse(
        id=claim.id, text=claim.text, status=claim.status, result=claim.result, confidence=claim.confidence,
        rationale=claim.rationale, sources=loads(claim.sources), issues=loads(claim.issues), checkedAt=claim.checked_at,
    )


def evidence_out(item: Evidence) -> EvidenceResponse:
    pages = loads(item.pages_json)
    return EvidenceResponse(id=item.id, title=item.title, sourceType=item.source_type, content=item.content,
                            url=item.url, reliability=item.reliability, createdAt=item.created_at, pageCount=len(pages),
                            renderable=bool(item.file_path and item.file_ext in RENDERABLE))


def _claim_count(db: Session, investigation_id: str) -> int:
    return int(db.scalar(select(func.count()).select_from(Claim).where(Claim.investigation_id == investigation_id)) or 0)


@router.post("", response_model=InvestigationResponse, status_code=status.HTTP_201_CREATED)
def create_investigation(payload: InvestigationCreate, db: Session = Depends(get_db)) -> InvestigationResponse:
    title = payload.title.strip()
    if not title:
        raise HTTPException(status_code=422, detail="Investigation title is required")
    investigation = Investigation(title=title, summary=payload.summary.strip() if payload.summary else None, status="pending")
    db.add(investigation)
    db.flush()
    append_event(db, investigation.id, "INVESTIGATION_CREATED", f"Created investigation: {title}")
    db.commit()
    db.refresh(investigation)
    return investigation_out(investigation, 0)


@router.get("", response_model=list[InvestigationResponse])
def list_investigations(db: Session = Depends(get_db)) -> list[InvestigationResponse]:
    counts = dict(db.execute(select(Claim.investigation_id, func.count()).group_by(Claim.investigation_id)).all())
    rows = db.scalars(select(Investigation).where(Investigation.status != "archived").order_by(Investigation.created_at.desc())).all()
    return [investigation_out(row, counts.get(row.id, 0)) for row in rows]


@router.get("/{investigation_id}", response_model=InvestigationResponse)
def read_investigation(investigation_id: str, db: Session = Depends(get_db)) -> InvestigationResponse:
    investigation = get_investigation(db, investigation_id)
    return investigation_out(investigation, _claim_count(db, investigation_id))


@router.post("/{investigation_id}/archive", status_code=status.HTTP_204_NO_CONTENT)
@router.delete("/{investigation_id}", status_code=status.HTTP_204_NO_CONTENT)
def archive_investigation(investigation_id: str, db: Session = Depends(get_db)) -> Response:
    """Archive instead of hard-deleting: audit events are hashed into the ledger and must stay intact."""
    investigation = get_investigation(db, investigation_id)
    if investigation.status == "auditing":
        raise HTTPException(status_code=409, detail="Wait for the running audit to finish before archiving")
    investigation.status = "archived"
    append_event(db, investigation.id, "INVESTIGATION_ARCHIVED", f"Archived investigation: {investigation.title[:200]}")
    db.commit()
    return Response(status_code=204)


@router.get("/{investigation_id}/claims", response_model=list[ClaimResponse])
def list_claims(investigation_id: str, db: Session = Depends(get_db)) -> list[ClaimResponse]:
    get_investigation(db, investigation_id)
    claims = db.scalars(select(Claim).where(Claim.investigation_id == investigation_id).order_by(Claim.id)).all()
    return [claim_out(claim) for claim in claims]


@router.post("/{investigation_id}/claims", response_model=ClaimResponse, status_code=status.HTTP_201_CREATED)
def create_claim(investigation_id: str, payload: ClaimCreate, db: Session = Depends(get_db)) -> ClaimResponse:
    investigation = get_investigation(db, investigation_id)
    text = payload.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="Claim text is required")
    claim = Claim(investigation_id=investigation.id, text=text)
    db.add(claim)
    append_event(db, investigation.id, "CLAIM_ADDED", text[:2000])
    db.commit()
    return claim_out(claim)


@router.delete("/{investigation_id}/claims/{claim_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_claim(investigation_id: str, claim_id: str, db: Session = Depends(get_db)) -> Response:
    get_investigation(db, investigation_id)
    claim = db.get(Claim, claim_id)
    if not claim or claim.investigation_id != investigation_id:
        raise HTTPException(status_code=404, detail="Claim not found")
    db.delete(claim)
    append_event(db, investigation_id, "CLAIM_REMOVED", claim.text[:2000])
    db.commit()
    return Response(status_code=204)


@router.get("/{investigation_id}/evidence", response_model=list[EvidenceResponse])
def list_evidence(investigation_id: str, db: Session = Depends(get_db)) -> list[EvidenceResponse]:
    get_investigation(db, investigation_id)
    rows = db.scalars(select(Evidence).where(Evidence.investigation_id == investigation_id).order_by(Evidence.created_at.desc())).all()
    return [evidence_out(item) for item in rows]


@router.post("/{investigation_id}/evidence", response_model=EvidenceResponse, status_code=status.HTTP_201_CREATED)
def add_evidence(investigation_id: str, payload: EvidenceCreate, db: Session = Depends(get_db)) -> EvidenceResponse:
    investigation = get_investigation(db, investigation_id)
    title, content = payload.title.strip(), payload.content.strip()
    if not title or not content:
        raise HTTPException(status_code=422, detail="Evidence title and content are required")
    item = Evidence(investigation_id=investigation.id, title=title, source_type=payload.sourceType.upper(),
                    content=content, url=payload.url, reliability=payload.reliability.upper())
    db.add(item)
    investigation.invoice_report = None
    append_event(db, investigation.id, "EVIDENCE_ADDED", f"{title} ({payload.sourceType})")
    db.commit()
    return evidence_out(item)


@router.delete("/{investigation_id}/evidence/{evidence_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_evidence(investigation_id: str, evidence_id: str, db: Session = Depends(get_db)) -> Response:
    get_investigation(db, investigation_id)
    item = db.get(Evidence, evidence_id)
    if not item or item.investigation_id != investigation_id:
        raise HTTPException(status_code=404, detail="Evidence not found")
    db.delete(item)
    db.get(Investigation, investigation_id).invoice_report = None
    append_event(db, investigation_id, "EVIDENCE_REMOVED", item.title[:500])
    db.commit()
    return Response(status_code=204)


@router.post("/{investigation_id}/documents", response_model=EvidenceResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(investigation_id: str, file: UploadFile = File(...), db: Session = Depends(get_db)) -> EvidenceResponse:
    investigation = get_investigation(db, investigation_id)
    name = PurePath((file.filename or "upload").replace("\\", "/")).name
    extension = PurePath(name).suffix.lower()
    if extension not in ALLOWED_TYPES:
        raise HTTPException(status_code=415, detail="Supported formats: PDF, DOCX, TXT, PNG and JPG")
    raw = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Files must be 12 MB or smaller")
    try:
        pages = extract_pages(extension, raw)
        content = "\n".join(page["text"] for page in pages)
    except Exception as exc:
        raise HTTPException(status_code=422, detail="The file could not be read. Check its format and try again.") from exc
    content = content.strip()
    if not content:
        raise HTTPException(status_code=422, detail="No readable text was found in this file")
    item = Evidence(investigation_id=investigation.id, title=name[:240], source_type="DOCUMENT",
                    content=content[:MAX_EXTRACTED_CHARS], reliability="UNASSESSED", file_ext=extension,
                    pages_json=json.dumps(pages))
    db.add(item)
    db.flush()
    item.file_path = save_upload(item.id, extension, raw)
    investigation.invoice_report = None  # stale once the evidence changes
    signals = [{**s, "detail": f"{name}: {s['detail']}"} for s in file_signals(extension, raw)]
    if signals:
        _add_findings(investigation, signals)
    notes = f" ({len(content) - MAX_EXTRACTED_CHARS} characters beyond the limit were not stored)" if len(content) > MAX_EXTRACTED_CHARS else ""
    append_event(db, investigation.id, "DOCUMENT_UPLOADED", f"Stored extracted text from {name[:200]}; {len(signals)} file signals{notes}")
    db.commit()
    return evidence_out(item)


def _llm_or_none():
    return get_llm()


@router.post("/{investigation_id}/extract")
def extract_claims(investigation_id: str, db: Session = Depends(get_db)) -> dict:
    investigation = get_investigation(db, investigation_id)
    llm = _llm_or_none()
    try:
        extracted = extract_for_investigation(db, investigation, llm)
    except LLMError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    append_event(db, investigation.id, "CLAIMS_EXTRACTED", f"Extracted {extracted} claims ({'AI' if llm else 'heuristic'})")
    db.commit()
    return {"extracted": extracted, "mode": "ai" if llm else "offline"}


def _background_audit(investigation_id: str) -> None:
    try:
        run_audit(investigation_id, _llm_or_none())
    except Exception:  # failure is already recorded in the audit trail and investigation status
        pass


@router.post("/{investigation_id}/evaluate", status_code=status.HTTP_202_ACCEPTED)
def evaluate_investigation(investigation_id: str, background: BackgroundTasks, db: Session = Depends(get_db)) -> dict:
    """Start an audit. With an API key it runs in the background (poll the investigation status)."""
    investigation = get_investigation(db, investigation_id)
    if investigation.status == "auditing":
        raise HTTPException(status_code=409, detail="An audit is already running for this investigation")
    if _llm_or_none() is None:
        outcome = run_audit(investigation_id, None)  # fast, offline: deterministic invoice audit, claims abstain
        message = ("Invoice audit completed with deterministic checks; AI review is not configured." if outcome.get("invoiceAudit")
                   else "AI auditing is not configured; claims were left unverified.")
        return {"status": "completed", "mode": "offline", "decision": outcome["decision"], "message": message}
    investigation.status = "auditing"
    db.commit()
    background.add_task(_background_audit, investigation_id)
    return {"status": "auditing", "mode": "ai"}


@router.get("/{investigation_id}/audit", response_model=list[AuditResponse])
def list_audit(investigation_id: str, db: Session = Depends(get_db)) -> list[AuditResponse]:
    get_investigation(db, investigation_id)
    events = db.scalars(select(AuditEvent).where(AuditEvent.investigation_id == investigation_id).order_by(AuditEvent.created_at.desc())).all()
    return [AuditResponse(id=e.id, action=e.action, details=e.details, createdAt=e.created_at) for e in events]


def passport_out(passport: TrustPassport, title: str | None = None) -> PassportResponse:
    return PassportResponse(id=passport.id, investigationId=passport.investigation_id, score=passport.score,
                            verdict=passport.verdict, createdAt=passport.created_at, title=title)


@router.get("/{investigation_id}/passport", response_model=list[PassportResponse])
def list_passports(investigation_id: str, db: Session = Depends(get_db)) -> list[PassportResponse]:
    get_investigation(db, investigation_id)
    rows = db.scalars(select(TrustPassport).where(TrustPassport.investigation_id == investigation_id).order_by(TrustPassport.created_at.desc())).all()
    return [passport_out(p) for p in rows]


@router.post("/{investigation_id}/simulate")
def simulate(investigation_id: str, payload: SimulationRequest, db: Session = Depends(get_db)) -> dict:
    """Counterfactual: recompute the outcome with claims removed or their verdicts overridden. Nothing is saved."""
    investigation = get_investigation(db, investigation_id)
    claims = db.scalars(select(Claim).where(Claim.investigation_id == investigation_id).order_by(Claim.id)).all()
    rows = []
    for claim in claims:
        if claim.id in payload.excludeClaimIds:
            continue
        row = {"id": claim.id, "status": claim.status, "confidence": claim.confidence, "result": claim.result}
        override = payload.overrides.get(claim.id)
        if override:
            status_value = str(override.get("status", row["status"])).upper()
            if status_value in {"VERIFIED", "CONTRADICTED", "MIXED", "UNVERIFIED"}:
                row["status"] = status_value
                row["result"] = None
            row["confidence"] = max(0, min(100, int(override.get("confidence", row["confidence"]))))
        rows.append(row)
    outcome = investigation_outcome(rows, load_findings(investigation))
    by_id = {c.id: c for c in claims}
    for item in outcome["claims"]:
        claim = by_id[item["id"]]
        item.update(text=claim.text, status=next(r["status"] for r in rows if r["id"] == claim.id),
                    confidence=next(r["confidence"] for r in rows if r["id"] == claim.id), sources=len(loads(claim.sources)))
    baseline = investigation_outcome(claim_rows(list(claims)), load_findings(investigation))
    return {**outcome, "baseline": {"score": baseline["score"], "decision": baseline["decision"]}}


def _stored_report(investigation: Investigation) -> dict | None:
    report = json.loads(investigation.invoice_report) if investigation.invoice_report else None
    return report if report and report.get("auditStatus") != "NO_INVOICE" else None


@router.get("/{investigation_id}/invoice-report")
def get_invoice_report(investigation_id: str, refresh: bool = False, db: Session = Depends(get_db)) -> dict:
    """The structured invoice audit. Built on demand (deterministic, no model calls) when missing."""
    investigation = get_investigation(db, investigation_id)
    if refresh or not investigation.invoice_report:
        refresh_invoice_report(db, investigation, None)
        db.commit()
    report = json.loads(investigation.invoice_report) if investigation.invoice_report else None
    if not report or report.get("auditStatus") == "NO_INVOICE":
        raise HTTPException(status_code=404, detail="No invoice was identified in this investigation's evidence")
    return report


@router.get("/{investigation_id}/evidence/{evidence_id}/pages/{page}.png")
def evidence_page_image(investigation_id: str, evidence_id: str, page: int, db: Session = Depends(get_db)) -> Response:
    get_investigation(db, investigation_id)
    item = db.get(Evidence, evidence_id)
    if not item or item.investigation_id != investigation_id:
        raise HTTPException(status_code=404, detail="Evidence not found")
    raw = read_upload(item.file_path)
    if raw is None or item.file_ext not in RENDERABLE:
        raise HTTPException(status_code=404, detail="The original file for this evidence is not available")
    try:
        image = render_page(item.file_ext, raw, page)
    except IndexError as exc:
        raise HTTPException(status_code=404, detail="Page not found") from exc
    return Response(image, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@router.get("/{investigation_id}/passport.pdf")
def passport_pdf(investigation_id: str, db: Session = Depends(get_db)) -> Response:
    investigation = get_investigation(db, investigation_id)
    passport = db.scalars(select(TrustPassport).where(TrustPassport.investigation_id == investigation_id).order_by(TrustPassport.created_at.desc())).first()
    if not passport:
        raise HTTPException(status_code=409, detail="Run an audit before exporting a Trust Passport")
    breakdown = json.loads(passport.breakdown or "{}")
    claims = db.scalars(select(Claim).where(Claim.investigation_id == investigation_id).order_by(Claim.id)).all()
    last = db.scalar(select(AuditLedgerEntry).order_by(AuditLedgerEntry.sequence.desc()).limit(1))
    pdf = build_passport_pdf(
        title=investigation.title, objective=investigation.summary, verdict=passport.verdict, score=passport.score,
        reason=breakdown.get("reason", ""), claims=[{"text": c.text, "status": c.status, "confidence": c.confidence, "rationale": c.rationale,
                                                      "sources": loads(c.sources), "issues": loads(c.issues)} for c in claims],
        findings=load_findings(investigation), issued=passport.created_at.strftime("%Y-%m-%d %H:%M UTC"),
        ledger_hash=last.record_hash if last else None, mode=investigation.audit_mode,
        invoice_report=_stored_report(investigation),
    )
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="trust-passport-{investigation_id[:8]}.pdf"'})
