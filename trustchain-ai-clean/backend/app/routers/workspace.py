import json

import networkx as nx
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit_ledger import verify_entries
from app.config import get_settings
from app.database import get_db
from app.models import AuditEvent, AuditLedgerEntry, Claim, Evidence, Investigation, TrustPassport
from app.schemas import AuditLedgerResponse, ConfigResponse, PassportResponse
from app.services.pdf import loads

router = APIRouter(prefix="/api", tags=["workspace"])


@router.get("/config", response_model=ConfigResponse)
def config() -> ConfigResponse:
    settings = get_settings()
    return ConfigResponse(
        aiConfigured=settings.ai_configured,
        provider=settings.llm_provider,
        webSearchAvailable=settings.web_search_available,
        model=settings.model if settings.ai_configured else None,
        maxClaimsPerAudit=settings.max_claims_per_audit,
    )


@router.get("/audit/ledger", response_model=AuditLedgerResponse)
def audit_ledger(db: Session = Depends(get_db)) -> AuditLedgerResponse:
    rows = db.execute(
        select(AuditLedgerEntry, AuditEvent)
        .join(AuditEvent, AuditEvent.id == AuditLedgerEntry.event_id)
        .order_by(AuditLedgerEntry.sequence.asc())
    ).all()
    verified = verify_entries(rows)
    chained_ids = {event.id for _, event in rows}
    events = [
        {
            "id": event.id, "action": event.action, "details": event.details, "investigationId": event.investigation_id,
            "createdAt": event.created_at, "sequence": ledger.sequence, "previousHash": ledger.previous_hash,
            "recordHash": ledger.record_hash, "integrity": "VALID" if verified else "BROKEN",
        }
        for ledger, event in reversed(rows)
    ]
    legacy = [e for e in db.scalars(select(AuditEvent)) if e.id not in chained_ids]
    events.extend(
        {"id": e.id, "action": e.action, "details": e.details, "investigationId": e.investigation_id, "createdAt": e.created_at,
         "sequence": None, "previousHash": None, "recordHash": None, "integrity": "LEGACY_UNCHAINED"}
        for e in legacy
    )
    events.sort(key=lambda event: event["createdAt"], reverse=True)
    return AuditLedgerResponse(events=events, total=len(events), verified=verified, legacyCount=len(legacy))


@router.get("/evidence/graph")
def evidence_graph(investigationId: str | None = None, db: Session = Depends(get_db)) -> dict:
    query = select(Investigation).where(Investigation.status != "archived").order_by(Investigation.created_at.desc())
    if investigationId:
        query = query.where(Investigation.id == investigationId)
    nodes: list[dict] = []
    edges: list[dict] = []
    for inv in db.scalars(query).all():
        inv_id = f"investigation:{inv.id}"
        nodes.append({"id": inv_id, "label": inv.title, "kind": "investigation", "investigationId": inv.id, "status": inv.status})
        for claim in db.scalars(select(Claim).where(Claim.investigation_id == inv.id)):
            cid = f"claim:{claim.id}"
            nodes.append({"id": cid, "label": claim.text, "kind": "claim", "investigationId": inv.id, "status": claim.status})
            edges.append({"id": f"{inv_id}-{cid}", "source": inv_id, "target": cid, "relation": "ASSOCIATED_WITH"})
            # Real support/contradiction links exist only where the audit retrieved a source for this claim.
            for source in loads(claim.sources):
                if source["stance"] not in {"supports", "contradicts"} or source["url"].startswith("provided:"):
                    continue
                sid = f"source:{source['domain']}"
                if not any(n["id"] == sid for n in nodes):
                    nodes.append({"id": sid, "label": source["domain"], "kind": "evidence", "investigationId": inv.id, "status": "RETRIEVED_SOURCE"})
                edges.append({"id": f"{cid}-{sid}", "source": cid, "target": sid,
                              "relation": "SUPPORTED_BY" if source["stance"] == "supports" else "CONTRADICTED_BY"})
        for item in db.scalars(select(Evidence).where(Evidence.investigation_id == inv.id)):
            eid = f"evidence:{item.id}"
            nodes.append({"id": eid, "label": item.title, "kind": "evidence", "investigationId": inv.id, "status": item.reliability})
            edges.append({"id": f"{inv_id}-{eid}", "source": inv_id, "target": eid, "relation": "ASSOCIATED_WITH"})
        if inv.decision:
            did = f"decision:{inv.id}"
            nodes.append({"id": did, "label": inv.decision, "kind": "decision", "investigationId": inv.id, "status": inv.status})
            edges.append({"id": f"{inv_id}-{did}", "source": inv_id, "target": did, "relation": "INFLUENCES"})
    graph = nx.DiGraph()
    for node in nodes:
        graph.add_node(node["id"], **node)
    for edge in edges:
        graph.add_edge(edge["source"], edge["target"], **edge)
    return {"nodes": [a for _, a in graph.nodes(data=True)], "edges": [a for _, _, a in graph.edges(data=True)]}


@router.get("/passports", response_model=list[PassportResponse])
def all_passports(db: Session = Depends(get_db)) -> list[PassportResponse]:
    rows = db.execute(
        select(TrustPassport, Investigation.title)
        .join(Investigation, Investigation.id == TrustPassport.investigation_id)
        .where(Investigation.status != "archived")
        .order_by(TrustPassport.created_at.desc())
    ).all()
    return [PassportResponse(id=p.id, investigationId=p.investigation_id, score=p.score, verdict=p.verdict, createdAt=p.created_at, title=title)
            for p, title in rows]


@router.get("/analytics/outcomes")
def outcome_analytics(db: Session = Depends(get_db)) -> dict:
    claims = db.scalars(select(Claim)).all()
    checked = [c for c in claims if c.checked_at]
    by_status: dict[str, int] = {}
    for claim in claims:
        by_status[claim.status] = by_status.get(claim.status, 0) + 1
    passports = db.scalars(select(TrustPassport).order_by(TrustPassport.created_at)).all()
    domains: dict[str, dict[str, int]] = {}
    for claim in checked:
        for source in loads(claim.sources):
            entry = domains.setdefault(source["domain"], {"supports": 0, "contradicts": 0})
            if source["stance"] in entry:
                entry[source["stance"]] += 1
    top = sorted(domains.items(), key=lambda kv: -(kv[1]["supports"] + kv[1]["contradicts"]))[:8]
    return {
        "claimsByStatus": [{"status": k, "count": v} for k, v in sorted(by_status.items())],
        "checkedClaims": len(checked),
        "averageConfidence": round(sum(c.confidence for c in checked) / len(checked)) if checked else None,
        "scoreHistory": [{"date": p.created_at.date().isoformat(), "score": p.score, "verdict": p.verdict} for p in passports][-30:],
        "topSources": [{"domain": d, **counts} for d, counts in top],
        "auditsRun": len(passports),
    }
